"""ASR repair and consolidation: from completeness findings to one consolidated ASR (ADR-0036).

**Plan** (:func:`plan`). Every finding of :mod:`.completeness` first gets the cheap candidate --
the words of the second ASR result (RE-USE studio version) inside it that no base word matches
nearby. A finding is sent to targeted re-decoding of the original audio when

* it is ``urgent`` (a long passage gets an independent decode of the unmodified recording, even if
  the second ASR has words for it), or
* the second ASR offers no acceptable candidate and the finding has voiced uncovered speech or
  words of the second ASR.

A finding becomes one or more *clips*: the finding is cut into cores of at most ``core_max``
seconds, every clip is its core plus ``context`` seconds on both sides (one Whisper window, no
long-form seek). Of a clip's words only those whose midpoint lies in the core are used.

**Candidates and checks** (:func:`evaluate`). A candidate is the words one source offers for one
finding, after dropping

* words that repeat a kept base word of the same form within ``duplicate_seconds`` (the seam), and
* words overlapping a kept base word by more than half of the shorter one (base words stay).

It passes when it is not a repetition loop, has no stretched words (share below
``max_long_word_share``), at most ``max_words_per_second`` words per second of its span, no
segment that is likely silence (``no_speech_prob`` above ``max_no_speech`` with ``avg_logprob``
below ``min_logprob``) and at least ``min_supported_share`` of its words lie on speech evidence.
It *resolves* the finding when the uncovered speech in it drops to ``resolved_share`` of what it
was or below the minimum of a finding.

**Decision** (:func:`decide`). The re-decoded original is preferred (the original is the
unmodified acoustic evidence; ASR policy of ADR-0034); its agreement with the second ASR is kept as
corroboration. Without an acceptable re-decode the second ASR's candidate is used. A higher mean
probability or more words never decide by themselves. Without an acceptable candidate the finding
stays open. Base words are never removed, except *stretched* ones (``long_word_seconds`` or a
loop) that the accepted candidate contains itself: those are superseded and kept in the record.

**Output** (:func:`consolidate`): ``asr/consolidated.json`` -- Whisper-shaped segments whose words
carry ``id`` (base words keep ``w`` + their index, so their ids do not change), ``source`` and, for
inserted words, ``source_index`` or clip and local times; plus ``repairs`` with one record per
finding. Text never leaves the documents; reports carry counts and times.
"""

from __future__ import annotations

import difflib
from typing import Any

import numpy as np

from . import completeness as C

SCHEMA = "mares-asr-consolidated/v1"
PLAN_SCHEMA = "mares-asr-repair-plan/v1"
PARAMS: dict[str, Any] = {
    "version": "asr-consolidation/v1",
    "core_max": 22.0,
    "context": 3.0,
    "margin": 0.5,
    "duplicate_seconds": 1.0,
    "max_long_word_share": 0.2,
    "max_words_per_second": 6.0,
    "max_no_speech": 0.6,
    "min_logprob": -1.0,
    "min_supported_share": 0.5,
    "resolved_share": 0.5,
    "corroboration_ratio": 0.5,
    "redecode_min_voiced_seconds": 0.5,
}
SOURCE_PREFIX = {"original": "wo", "reuse": "wr", "repair_turbo": "wt", "repair_v3": "wv"}
TURBO = {
    "config_id": "turbo-clip/v1",
    "model": {"repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
              "model_bin_sha256": "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"},
    "decode": {"language": "es", "beam_size": 3, "word_timestamps": True, "vad_filter": False, "condition_on_previous_text": False},
}


# -- word lists ----------------------------------------------------------------------------------

def indexed_words(asr: dict[str, Any], source: str) -> list[dict[str, Any]]:
    """Every non-empty word with its running index (as :func:`.structure.asr_words` counts) and segment."""
    out, index = [], 0
    for number, segment in enumerate(asr["segments"]):
        for w in segment["words"]:
            if w["word"].strip():
                out.append({"word": w["word"], "start": float(w["start"]), "end": float(w["end"]),
                            "probability": float(w.get("probability", 1.0)), "n": C.norm(w["word"]), "segment": number,
                            "source": source, "source_index": index})
            index += 1
    return out


def clip_words(repair: dict[str, Any], source: str, clips: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Words of a re-decode per finding: only those whose midpoint lies in their clip's core."""
    out: dict[str, list[dict[str, Any]]] = {}
    for clip in repair["clips"]:
        spec = clips.get(clip["id"])
        if spec is None:
            continue
        k = 0
        for number, seg in enumerate(clip["segments"]):
            for w in seg["words"]:
                k += 1
                mid = (float(w["start"]) + float(w["end"])) / 2
                if not w["word"].strip() or not (spec["core_start"] <= mid < spec["core_end"]):
                    continue
                out.setdefault(spec["finding"], []).append({
                    "word": w["word"], "start": float(w["start"]), "end": float(w["end"]),
                    "probability": float(w.get("probability", 1.0)), "n": C.norm(w["word"]),
                    "segment": f"{clip['id']}:{number}", "source": source, "clip": clip["id"], "clip_index": k - 1,
                    "local_start": w.get("local_start"), "local_end": w.get("local_end"),
                    "seg_stats": {key: seg.get(key) for key in ("avg_logprob", "no_speech_prob", "compression_ratio")},
                    "seg_text": seg.get("text", ""),
                })
    return out


# -- plan ----------------------------------------------------------------------------------------

def clips_for(finding: dict[str, Any], duration: float, p: dict[str, Any] = PARAMS) -> list[dict[str, Any]]:
    start, end = finding["start"], finding["end"]
    pieces = max(1, int(np.ceil((end - start) / p["core_max"])))
    step = (end - start) / pieces
    out = []
    for k in range(pieces):
        core_start, core_end = start + k * step, start + (k + 1) * step
        # the outer cores reach ``margin`` beyond the finding: a missing word half inside a covered edge counts
        core_start -= p["margin"] if k == 0 else 0.0
        core_end += p["margin"] if k == pieces - 1 else 0.0
        out.append({"finding": finding["id"], "core_start": round(core_start, 3), "core_end": round(core_end, 3),
                    "start": round(max(0.0, core_start - p["context"]), 3), "end": round(min(duration, core_end + p["context"]), 3)})
    return out


def plan(findings: list[dict[str, Any]], tier0: dict[str, dict[str, Any]], duration: float, p: dict[str, Any] = PARAMS) -> dict[str, Any]:
    """Which findings are re-decoded, as clips with ids ``c001``…; ``tier0``: :func:`evaluate` of the second ASR per finding."""
    clips, reasons = [], {}
    for f in findings:
        alt = tier0.get(f["id"])
        if f["class"] == "urgent":
            why = "urgent: an independent decode of the original"
        elif alt and alt["passed"] and alt["resolves"]:
            continue
        elif (f.get("uncovered_voiced_seconds") or 0) >= p["redecode_min_voiced_seconds"] or f["alt_unmatched_words"]:
            why = "no acceptable candidate from the second ASR"
        else:
            continue
        reasons[f["id"]] = why
        clips += clips_for(f, duration, p)
    for i, c in enumerate(clips, 1):
        c["id"] = f"c{i:03d}"
    return {"schema": PLAN_SCHEMA, "params": p, "config": TURBO, "findings": reasons, "clips": clips}


# -- evaluation ----------------------------------------------------------------------------------

def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def evaluate(finding: dict[str, Any], words: list[dict[str, Any]], base: list[dict[str, Any]], speech: np.ndarray,
             covered_base: np.ndarray, p: dict[str, Any] = PARAMS, cp: dict[str, Any] = C.PARAMS,
             loop_flags: set[Any] | None = None) -> dict[str, Any]:
    """Check one source's words for one finding. ``speech``/``covered_base``: frame masks of :mod:`.completeness`."""
    frame = cp["frame"]
    lo, hi = finding["start"] - p["margin"], finding["end"] + p["margin"]
    near = [b for b in base if b["end"] > lo - p["duplicate_seconds"] and b["start"] < hi + p["duplicate_seconds"]]
    stretched = {b["source_index"] for b in near if b["end"] - b["start"] >= cp["long_word_seconds"]
                 or (loop_flags and b["segment"] in loop_flags)}
    kept = [b for b in near if b["source_index"] not in stretched]
    chosen, duplicates, conflicts = [], 0, 0
    for w in words:
        mid = (w["start"] + w["end"]) / 2
        if not lo <= mid <= hi:
            continue
        if any(b["n"] == w["n"] and abs(b["start"] - w["start"]) <= p["duplicate_seconds"] for b in kept):
            duplicates += 1
            continue
        if any(_overlap(w["start"], w["end"], b["start"], b["end"]) > 0.5 * max(min(w["end"] - w["start"], b["end"] - b["start"]), 1e-3)
               for b in kept):
            conflicts += 1
            continue
        chosen.append(w)
    superseded = sorted(b["source_index"] for b in near if b["source_index"] in stretched
                        and any(w["n"] == b["n"] for w in chosen))
    problems = []
    if not chosen:
        problems.append("no words")
    n = len(speech)
    a, b = max(0, int(finding["start"] / frame)), min(n, int(np.ceil(finding["end"] / frame)))
    before = float((speech[a:b] & ~covered_base[a:b]).sum()) * frame
    after = before
    if chosen:
        span = max(chosen[-1]["end"] - chosen[0]["start"], 0.5)
        long_share = sum(1 for w in chosen if w["end"] - w["start"] >= cp["long_word_seconds"]) / len(chosen)
        if long_share > p["max_long_word_share"]:
            problems.append("stretched words")
        if len(chosen) / span > p["max_words_per_second"]:
            problems.append("too many words per second")
        segs = {}
        for w in chosen:
            segs.setdefault(w["segment"], w)
        for w in segs.values():
            st = w.get("seg_stats") or {}
            if (st.get("no_speech_prob") or 0) > p["max_no_speech"] and (st.get("avg_logprob") or 0) < p["min_logprob"]:
                problems.append("likely silence (no_speech_prob, avg_logprob)")
                break
            if (st.get("compression_ratio") or 0) > cp["loop_compression_ratio"]:
                problems.append("repetition (compression ratio)")
                break
        fake = {"segments": [{"text": "".join(w["word"] for w in chosen if w["segment"] == s), "words": [w for w in chosen if w["segment"] == s]}
                             for s in dict.fromkeys(w["segment"] for w in chosen)]}
        if C.loop_segments(fake, cp):
            problems.append("repetition loop")
        supported = 0
        for w in chosen:
            fa, fb = max(0, int(w["start"] / frame)), min(n, max(int(np.ceil(w["end"] / frame)), int(w["start"] / frame) + 1))
            supported += bool(speech[fa:fb].any())
        if supported / len(chosen) < p["min_supported_share"]:
            problems.append("words where no speech is evidenced")
        cover = covered_base.copy()
        cover |= C.coverage([{**w, "segment": -1} for w in chosen], n, cp)
        after = float((speech[a:b] & ~cover[a:b]).sum()) * frame
    resolves = bool(chosen) and (after <= before * p["resolved_share"] or after < cp["min_speech_seconds"])
    return {"source": words[0]["source"] if words else None, "words": chosen, "superseded": superseded,
            "dropped_duplicates": duplicates, "dropped_conflicts": conflicts, "problems": problems,
            "passed": not problems, "resolves": resolves,
            "uncovered_before": round(before, 2), "uncovered_after": round(after, 2)}


def agreement(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> float | None:
    if not a or not b:
        return None
    return round(difflib.SequenceMatcher(a=[w["n"] for w in a], b=[w["n"] for w in b], autojunk=False).ratio(), 3)


def decide(finding: dict[str, Any], candidates: dict[str, dict[str, Any]], alt_name: str = "reuse",
           p: dict[str, Any] = PARAMS) -> dict[str, Any]:
    """Choose a candidate (or none) for one finding; see the module docstring."""
    alt = candidates.get(alt_name)
    order = [s for s in ("repair_turbo", "repair_v3") if s in candidates] + ([alt_name] if alt else [])
    chosen = next((s for s in order if candidates[s]["passed"]), None)
    record: dict[str, Any] = {"finding": finding["id"], "class": finding["class"], "pattern": finding["pattern"],
                              "start": finding["start"], "end": finding["end"],
                              "candidates": {s: {k: c[k] for k in ("passed", "resolves", "problems", "uncovered_before", "uncovered_after",
                                                                    "dropped_duplicates", "dropped_conflicts")} | {"words": len(c["words"])}
                                             for s, c in candidates.items()}}
    if chosen is None:
        record.update({"decision": "open", "source": None,
                       "reason": "no acceptable candidate" if candidates else "no candidate (not re-decoded)"})
        return record
    c = candidates[chosen]
    ratio = agreement(c["words"], alt["words"]) if alt and chosen != alt_name else None
    if chosen == alt_name:
        uncertainty = "second ASR only (same model on the studio version)"
    elif ratio is not None and ratio >= p["corroboration_ratio"]:
        uncertainty = "re-decode corroborated by the second ASR"
    elif alt and alt["words"]:
        uncertainty = "re-decode and second ASR disagree"
    else:
        uncertainty = "re-decode only"
    record.update({"decision": "inserted" if c["resolves"] else "inserted_partial", "source": chosen,
                   "agreement_with_second_asr": ratio, "uncertainty": uncertainty,
                   "reason": "accepted" + ("" if c["resolves"] else ": speech without words remains")})
    return record


# -- consolidation --------------------------------------------------------------------------------

def _word_id(w: dict[str, Any], base_name: str) -> str:
    if w["source"] == base_name:
        return f"w{w['source_index']:06d}"
    if "clip" in w:
        return f"{SOURCE_PREFIX[w['source']]}{w['clip'][1:]}_{w['clip_index']:03d}"
    return f"{SOURCE_PREFIX[w['source']]}{w['source_index']:06d}"


def build(base_asr: dict[str, Any], base_name: str, decisions: list[dict[str, Any]],
          candidates: dict[str, dict[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Consolidated segments: base words (minus superseded ones) and the accepted inserted words, in time order."""
    base = indexed_words(base_asr, base_name)
    superseded: set[int] = set()
    inserted: list[dict[str, Any]] = []
    for d in decisions:
        if d["decision"] not in ("inserted", "inserted_partial"):
            continue
        c = candidates[d["finding"]][d["source"]]
        superseded.update(c["superseded"])
        inserted += [{**w, "finding": d["finding"]} for w in c["words"]]
        d["inserted_ids"] = [_word_id(w, base_name) for w in c["words"]]
        d["superseded_ids"] = [f"w{i:06d}" for i in c["superseded"]]
    rows = [w for w in base if w["source_index"] not in superseded] + inserted
    rows.sort(key=lambda w: (w["start"], 0 if w["source"] == base_name else 1))
    segments: list[dict[str, Any]] = []
    for w in rows:
        key = (w["source"], w["segment"])
        if not segments or segments[-1]["_key"] != key:
            src = base_asr["segments"][w["segment"]] if w["source"] == base_name else w.get("seg_stats") or {}
            segments.append({"_key": key, "source": w["source"], "words": [],
                             **{k: src.get(k) for k in ("avg_logprob", "no_speech_prob", "compression_ratio", "temperature") if k in src},
                             **({"finding": w["finding"]} if "finding" in w else {})})
        out = {"id": _word_id(w, base_name), "word": w["word"], "start": round(w["start"], 3), "end": round(w["end"], 3),
               "probability": round(w["probability"], 6), "source": w["source"]}
        if w["source"] != base_name:
            out |= {k: w[k] for k in ("source_index", "clip", "clip_index", "local_start", "local_end") if k in w}
        segments[-1]["words"].append(out)
    for s in segments:
        s.pop("_key")
        s["start"], s["end"] = s["words"][0]["start"], max(w["end"] for w in s["words"])
        s["text"] = "".join(w["word"] for w in s["words"])
    return segments


# -- one pass ------------------------------------------------------------------------------------

def analyse(base_asr: dict[str, Any], base_name: str, alt_asr: dict[str, Any] | None, alt_name: str | None,
            diarization: dict[str, Any], duration: float, *, level_db: np.ndarray | None, vad: list[list[float]] | None,
            p: dict[str, Any] = PARAMS, cp: dict[str, Any] = C.PARAMS) -> dict[str, Any]:
    """Detection on the base ASR and the cheap candidate (second ASR) per finding."""
    detection = C.detect(base_asr, diarization, duration, level_db=level_db, alt_asr=alt_asr, vad=vad, p=cp)
    n = int(np.ceil(duration / cp["frame"]))
    speech, _ = C.evidence(diarization, n, level_db=level_db, vad=vad, p=cp)
    loops = C.loop_segments(base_asr, cp)
    covered = C.coverage(C.words_of(base_asr), n, cp, loops)
    base = indexed_words(base_asr, base_name)
    alt_words = indexed_words(alt_asr, alt_name) if alt_asr is not None else []
    tier0 = {f["id"]: evaluate(f, alt_words, base, speech, covered, p, cp, loops) for f in detection["findings"]} if alt_words else {}
    return {"detection": detection, "tier0": tier0, "speech": speech, "covered": covered, "base": base, "loops": loops}


def summary(detection: dict[str, Any]) -> dict[str, Any]:
    keys = ("evidence", "base_words", "alt_words", "alt_unmatched_words", "loop_segments", "long_words", "speech_seconds",
            "uncovered_speech_seconds", "uncovered_speech_share", "finding_count", "by_class", "seconds_by_class")
    return {k: detection.get(k) for k in keys}


def run(base_asr: dict[str, Any], base_name: str, alt_asr: dict[str, Any] | None, alt_name: str | None,
        diarization: dict[str, Any], duration: float, repair_plan: dict[str, Any], repairs: dict[str, dict[str, Any]], *,
        level_db: np.ndarray | None, vad: list[list[float]] | None, p: dict[str, Any] = PARAMS,
        cp: dict[str, Any] = C.PARAMS) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Consolidated segments and the completeness report (before, decisions, after). ``repairs``: source name -> re-decode document."""
    a = analyse(base_asr, base_name, alt_asr, alt_name, diarization, duration, level_db=level_db, vad=vad, p=p, cp=cp)
    clips = {c["id"]: c for c in repair_plan.get("clips", [])}
    per_source = {name: clip_words(doc, name, clips) for name, doc in repairs.items()}
    candidates: dict[str, dict[str, dict[str, Any]]] = {}
    decisions = []
    for f in a["detection"]["findings"]:
        cands: dict[str, dict[str, Any]] = {}
        if f["id"] in a["tier0"]:
            cands[alt_name] = a["tier0"][f["id"]]
        for name, words in per_source.items():
            if f["id"] in repair_plan.get("findings", {}):
                cands[name] = evaluate(f, words.get(f["id"], []), a["base"], a["speech"], a["covered"], p, cp, a["loops"])
                cands[name]["source"] = name
        candidates[f["id"]] = cands
        d = decide(f, cands, alt_name or "reuse", p)
        d["redecoded"] = f["id"] in repair_plan.get("findings", {})
        d |= {k: f[k] for k in ("uncovered_speech_seconds", "uncovered_voiced_seconds", "alt_unmatched_words", "base_words_inside")}
        decisions.append(d)
    segments = build(base_asr, base_name, decisions, candidates)
    after = C.detect({"segments": segments}, diarization, duration, level_db=level_db, alt_asr=alt_asr, vad=vad, p=cp)
    before_ids = {(f["start"], f["end"]) for f in a["detection"]["findings"]}
    for f in after["findings"]:
        f["new"] = not any(s <= f["end"] and f["start"] <= e for s, e in before_ids)
    inserted = [d for d in decisions if d["decision"].startswith("inserted")]
    report = {
        "before": summary(a["detection"]), "after": summary(after),
        "decisions": decisions, "remaining": after["findings"],
        "totals": {"findings": len(decisions), "inserted": sum(1 for d in decisions if d["decision"] == "inserted"),
                   "inserted_partial": sum(1 for d in decisions if d["decision"] == "inserted_partial"),
                   "open": sum(1 for d in decisions if d["decision"] == "open"),
                   "rejected_candidates": sum(1 for d in decisions for c in d["candidates"].values() if not c["passed"]),
                   "words_inserted": sum(len(d.get("inserted_ids", [])) for d in inserted),
                   "words_superseded": sum(len(d.get("superseded_ids", [])) for d in inserted),
                   "remaining_urgent_minor": sum(1 for f in after["findings"] if f["class"] in ("urgent", "minor")),
                   "new_findings": sum(1 for f in after["findings"] if f["new"])},
    }
    return segments, report
