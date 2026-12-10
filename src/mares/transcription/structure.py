"""From ASR words and diarization segments to the canonical transcript.

1. **Words** come from the Whisper output in order; a word keeps its index (``asr_index``) and so
   its id. A word whose start lies before the previous timed word (Whisper occasionally emits an
   out-of-order segment) keeps its text but is marked untimed -- the original times stay in the
   ASR file; none are invented.
2. **Speakers per word** come from WSA1 (:mod:`.attribution`, CORAPAN ``wsa1:95f18969247f78ed``) --
   the exclusive diarization segment under the word's midpoint -- and, since transcript v2, from the
   speaker-continuity stage on top of it (:mod:`.continuity`, ``mares-sc1``): clusters are grouped
   into persons, and words WSA1 leaves open or isolates are reconstructed where the evidence allows;
   the WSA1 result stays on every word.
3. **Turns**: a change of speaking *person* starts a new turn (v1: of technical speaker);
   Whisper segment boundaries do not.
   A long contribution is split for reading at a sentence end -- preferably one followed by a
   pause -- and the continuation is marked ``continues: true``, which is not a change of speaker.
4. **Speaker labels** are proposed per person (speaking time: most -> interviewee, second ->
   ``INT``, further persons -> ``SPK_03``…; a merged cluster carries its person's label, an unmerged
   minor cluster ``UNK``) and marked *provisional*. A person confirms or corrects them in
   ``speakers.json``; what a person set there is never overwritten by a new proposal.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import attribution
from .transcript import SCHEMA, SCHEMA_V1, t

STRUCTURE_PARAMS = {
    "version": "mares-turns/v2",
    "split_min_words": 60,
    "split_max_seconds": 75.0,
    "split_max_words": 180,
    "split_pause_seconds": 0.35,
    "split_unpunctuated_pause_seconds": 0.8,
    "long_pause_seconds": 6.0,
    "minor_cluster_share": 0.02,
    "third_speaker_share": 0.05,
}
SENTENCE_END = (".", "?", "!", "…")
# origin of a word a consolidation inserted (ADR-0036); base words keep "asr"
INSERTED_ORIGIN = {"reuse": "asr_reuse", "original": "asr_original", "repair_turbo": "asr_repair", "repair_v3": "asr_repair"}
DECISION_TO_ATTRIBUTION = {
    attribution.ACOUSTIC: "assigned",
    attribution.ISLAND_ABSORBED: "assigned",
    attribution.OVERLAP_SECONDARY: "overlap",
    attribution.UNASSIGNED: "unassigned",
}


def asr_words(asr: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten Whisper words; mark out-of-order ones untimed."""
    words: list[dict[str, Any]] = []
    last_start = -1.0
    index = 0
    for segment in asr["segments"]:
        for w in segment["words"]:
            text = w["word"].strip()
            if not text:
                index += 1
                continue
            start, end = float(w["start"]), float(w["end"])
            timed = start >= last_start - 1e-9 and end >= start
            if timed:
                last_start = start
            # A consolidated ASR (ADR-0036) names every word: base words keep "w" + their index,
            # inserted words carry their own id and source.
            inserted = "source_index" in w or "clip" in w
            if inserted:
                origin, asr_index = INSERTED_ORIGIN.get(w.get("source"), "asr_repair"), int(w.get("source_index", w.get("clip_index", 0)))
            else:
                wid = str(w.get("id") or f"w{index:06d}")
                origin, asr_index = "asr", int(wid[1:]) if wid[1:].isdigit() else index
            words.append({
                "id": w.get("id") or f"w{index:06d}", "text": text,
                "start": t(start) if timed else None, "end": t(end) if timed else None,
                "probability": round(float(w["probability"]), 4), "speaker": None, "attribution": "unassigned",
                "overlap": False, "timed": timed, "origin": origin, "asr_index": asr_index,
            })
            index += 1
    return words


def asr_segment_index(asr: dict[str, Any]) -> list[int]:
    """The Whisper segment of each word :func:`asr_words` returns (same order, same skipped words)."""
    out = []
    for number, segment in enumerate(asr["segments"]):
        out += [number for w in segment["words"] if w["word"].strip()]
    return out


def attribute_words(words: list[dict[str, Any]], diarization: dict[str, Any]) -> dict[str, int]:
    spans = [(w["start"], w["end"]) if w["timed"] else None for w in words]
    rows = attribution.attribute(spans, diarization["regular"], diarization["exclusive"])
    counts: dict[str, int] = {}
    for word, row in zip(words, rows):
        decision = row["decision"]
        counts[decision] = counts.get(decision, 0) + 1
        word["attribution"] = DECISION_TO_ATTRIBUTION[decision]
        word["speaker"] = row["continuity_speaker"] if decision != attribution.UNASSIGNED else None
        word["overlap"] = decision == attribution.OVERLAP_SECONDARY or len(row.get("active_speakers") or []) > 1
    return counts


def _ends_sentence(text: str) -> bool:
    return text.rstrip("\"'»”)").endswith(SENTENCE_END)


def _split(group: list[dict[str, Any]], p: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Split one speaker's contribution for reading; never across a speaker change."""
    parts: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for i, word in enumerate(group):
        if current:
            prev = current[-1]
            gap = (word["start"] - prev["end"]) if (word["timed"] and prev["timed"]) else 0.0
            first = next((w for w in current if w["timed"]), None)
            span = (prev["end"] - first["start"]) if (first and prev["timed"]) else 0.0
            sentence = _ends_sentence(prev["text"])
            long_enough = len(current) >= p["split_min_words"]
            too_long = len(current) >= p["split_max_words"] or span >= p["split_max_seconds"]
            # without punctuation (some ASR output has almost none) a long pause has to do
            if (gap >= p["long_pause_seconds"] and sentence) or (
                long_enough and sentence and (gap >= p["split_pause_seconds"] or too_long)
            ) or (long_enough and gap >= p["split_unpunctuated_pause_seconds"]) or (too_long and gap >= p["split_pause_seconds"]):
                parts.append(current)
                current = []
        current.append(word)
    if current:
        parts.append(current)
    return parts


def build_turns(words: list[dict[str, Any]], p: dict[str, Any] = STRUCTURE_PARAMS) -> list[dict[str, Any]]:
    groups: list[list[dict[str, Any]]] = []
    for word in words:
        if groups and groups[-1][-1]["speaker"] == word["speaker"]:
            groups[-1].append(word)
        else:
            groups.append([word])
    turns: list[dict[str, Any]] = []
    for group in groups:
        for k, part in enumerate(_split(group, p)):
            timed = [w for w in part if w["timed"]]
            turns.append({
                "id": f"t{len(turns) + 1:04d}",
                "speaker": part[0]["speaker"],
                "start": timed[0]["start"] if timed else None,
                "end": max(w["end"] for w in timed) if timed else None,
                "text": " ".join(w["text"] for w in part),
                "word_ids": [w["id"] for w in part],
                "continues": k > 0,
                "overlap": any(w["overlap"] for w in part),
                "uncertain": part[0]["speaker"] is None,
            })
    return turns


def speaking_time(diarization: dict[str, Any]) -> dict[str, float]:
    total: dict[str, float] = {sid: 0.0 for sid in diarization["speakers"]}
    for start, end, sid in diarization["exclusive"]:
        total[sid] = total.get(sid, 0.0) + max(0.0, float(end) - float(start))
    return total


def propose_speakers(diarization: dict[str, Any], interviewee: str, persons: dict[str, dict[str, Any]] | None = None,
                     p: dict[str, Any] = STRUCTURE_PARAMS) -> dict[str, dict[str, Any]]:
    """Automatic label proposal per technical cluster.

    Without ``persons`` (v1): every cluster ranked by its own speaking time. With ``persons`` (from
    :func:`.continuity.consolidate`): main clusters are ranked by the speaking time of the person
    (main cluster plus merged ones); merged clusters carry their person's label, minor ones ``UNK``.
    """
    times = speaking_time(diarization)
    total = sum(times.values()) or 1.0
    proposal: dict[str, dict[str, Any]] = {}
    if persons is None:
        ranked = sorted(times, key=lambda sid: (-times[sid], sid))
        third = 3
        for rank, sid in enumerate(ranked):
            share = times[sid] / total
            if rank == 0:
                label, basis = interviewee, "most speaking time"
            elif rank == 1 and share >= p["minor_cluster_share"]:
                label, basis = "INT", "second most speaking time"
            elif share >= p["third_speaker_share"]:
                label, basis = f"SPK_{third:02d}", f"further voice with {share:.0%} of speaking time"
                third += 1
            else:
                label, basis = "UNK", f"minor cluster ({share:.1%} of speaking time); possibly not a separate person"
            proposal[sid] = {"label": label, "status": "provisional", "basis": f"automatic proposal: {basis}",
                             "speaking_seconds": round(times[sid], 1), "share": round(share, 4)}
        return proposal
    person_time: dict[str, float] = {}
    for sid, entry in persons.items():
        if entry["person"]:
            person_time[entry["person"]] = person_time.get(entry["person"], 0.0) + times.get(sid, 0.0)
    ranked = sorted(person_time, key=lambda sid: (-person_time[sid], sid))
    labels = {}
    for rank, sid in enumerate(ranked):
        share = person_time[sid] / total
        labels[sid] = (interviewee, "most speaking time") if rank == 0 else ("INT", "second most speaking time") if rank == 1 \
            else (f"SPK_{rank + 1:02d}", f"further person with {share:.0%} of speaking time")
    for sid, entry in persons.items():
        share = times.get(sid, 0.0) / total
        if entry["role"] == "main":
            label, basis = labels[sid]
        elif entry["role"] == "merged":
            label, basis = labels[entry["person"]][0], f"merged into {entry['person']}: {entry['basis']}"
        else:
            label, basis = "UNK", f"minor cluster ({share:.1%} of speaking time), not merged: {entry['basis']}"
        proposal[sid] = {"label": label, "status": "provisional", "basis": f"automatic proposal: {basis}",
                         "role": entry["role"], "speaking_seconds": round(times.get(sid, 0.0), 1), "share": round(share, 4)}
        if entry["role"] == "merged":
            proposal[sid]["merged_into"] = entry["person"]
        for key in ("embedding", "nearest_person"):
            if key in entry:
                proposal[sid][key] = entry[key]
    return proposal


MEASURED = ("speaking_seconds", "share", "role", "merged_into", "embedding", "nearest_person")


def _automatic(entry: dict[str, Any]) -> bool:
    return entry.get("status") != "confirmed" and str(entry.get("basis", "")).startswith("automatic proposal")


def merge_speakers(existing: dict[str, Any] | None, proposal: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Keep every label a person set; refresh automatic proposals and the measurements.

    A label stays as it is when it is confirmed or was set by hand (its basis no longer starts with
    ``automatic proposal``); an automatic proposal is replaced by the current one. Role and merge
    target always follow the current consolidation (which itself respects hand decisions).
    """
    speakers = dict((existing or {}).get("speakers", {}))
    for sid, entry in proposal.items():
        if sid not in speakers or _automatic(speakers[sid]):
            kept = {k: v for k, v in speakers.get(sid, {}).items() if k == "merge"}
            speakers[sid] = {**entry, **kept}
        else:
            current = {k: v for k, v in speakers[sid].items() if k not in MEASURED}
            speakers[sid] = {**current, **{k: entry[k] for k in MEASURED if k in entry}}
    for sid, entry in speakers.items():  # a merged cluster always shows its person's label
        target = entry.get("merged_into")
        if entry.get("role") == "merged" and target in speakers:
            entry["label"] = speakers[target]["label"]
    return speakers


def speakers_status(speakers: dict[str, Any]) -> str:
    return "confirmed" if speakers and all(e.get("status") == "confirmed" for e in speakers.values()) else "provisional"


def assemble(*, interview_id: str, case_id: str | None, asset_sha256: str, duration: float, time_base: dict[str, Any],
             words: list[dict[str, Any]], turns: list[dict[str, Any]], speakers: dict[str, Any],
             provenance: dict[str, Any], review: str = "unreviewed") -> dict[str, Any]:
    used = {w["speaker"] for w in words if w["speaker"] is not None}
    schema = SCHEMA if not words or "rule" in words[0] else SCHEMA_V1
    return {
        "schema": schema,
        "interview_id": interview_id,
        "case_id": case_id,
        "language": "es",
        "audio": {"asset_sha256": asset_sha256, "duration": t(duration), "time_base": time_base},
        "status": {"processing": "automatic", "review": review, "speakers": speakers_status({k: v for k, v in speakers.items() if k in used})},
        "speakers": {sid: {k: v for k, v in entry.items()} for sid, entry in sorted(speakers.items())},
        "turns": turns,
        "words": words,
        "corrections": [],
        "provenance": provenance,
    }


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
