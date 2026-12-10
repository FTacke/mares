"""ASR completeness: is there speech that no transcribed word covers? (ADR-0036)

Whisper's long-form decoding can drop the rest of a 30 s window (the next segment starts where
the window ends, although speech goes on) or squeeze a passage into a few words with stretched
timestamps. A check on empty minutes sees neither. This module compares the words of one ASR
result with evidence of speech that does not come from the ASR:

* **DiariZen regular segments** -- the primary speech evidence (the diarization runs on the
  unmodified 16 kHz original);
* **frame level** of the same audio against the recording's own noise floor -- secondary evidence
  that marks a diarized stretch as clearly voiced;
* **the second ASR result** (RE-USE studio version) -- words there that no word of the base result
  matches *nearby in time*. A word elsewhere in the interview is never evidence of coverage.

Neither diarization nor level is a reference: both can call laughter, noise or breathing speech.
A finding is therefore a *candidate* for repair, never proof of a loss.

**Coverage.** A word covers its own interval, capped at ``word_cap`` seconds from its start (a
stretched timestamp must not cover a whole passage), widened by ``word_pad`` on both sides. Words
in a repetition loop (identical consecutive segments, high compression ratio, one token repeated)
cover nothing. Frames are ``frame`` seconds long.

**Findings.** Uncovered speech frames are joined across holes up to ``join_seconds``; a run is a
finding when its uncovered speech reaches ``min_speech_seconds`` (or the second ASR has
``min_alt_words`` unmatched words in it). Classes:

* ``urgent``  -- at least ``urgent_seconds`` of uncovered speech, or ``urgent_alt_words`` unmatched
  words of the second ASR;
* ``minor``   -- at least ``minor_seconds`` uncovered speech or ``minor_alt_words`` unmatched words;
* ``ambiguous`` -- the rest (short, or only one kind of evidence).

Only times, counts and classes leave this module -- never text.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

import numpy as np

PARAMS: dict[str, Any] = {
    "version": "asr-completeness/v1",
    "frame": 0.1,
    "word_pad": 0.25,
    "word_cap": 1.2,
    "long_word_seconds": 2.5,
    "join_seconds": 1.0,
    "min_speech_seconds": 0.8,
    "min_alt_words": 1,
    "minor_seconds": 1.5,
    "minor_alt_words": 3,
    "urgent_seconds": 4.0,
    "urgent_alt_words": 8,
    "voiced_above_floor_db": 12.0,
    "floor_percentile": 10,
    "alt_match_seconds": 1.0,
    "loop_identical_segments": 3,
    "loop_min_segment_words": 3,
    "loop_compression_ratio": 2.4,
    "loop_token_run": 6,
    "edge_seconds": 10.0,
}


def norm(word: str) -> str:
    """Comparison form of a word: lower case, no accents, no punctuation. Output is never changed."""
    word = unicodedata.normalize("NFD", word.lower())
    word = "".join(ch for ch in word if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^\w]+", "", word)


def words_of(asr: dict[str, Any]) -> list[dict[str, Any]]:
    """Flat word list with segment number; words without letters or digits are skipped."""
    out = []
    for number, segment in enumerate(asr["segments"]):
        for index, w in enumerate(segment["words"]):
            n = norm(w["word"])
            if n:
                out.append({"n": n, "start": float(w["start"]), "end": float(w["end"]), "p": float(w.get("probability", 1.0)),
                            "segment": number, "index": index, **({"id": w["id"]} if "id" in w else {})})
    return out


def loop_segments(asr: dict[str, Any], p: dict[str, Any] = PARAMS) -> set[int]:
    """Segments that look like a repetition loop: their words count as no coverage."""
    segments = asr["segments"]
    bad: set[int] = set()
    # Repeated short segments ("sí." "sí." "sí.") are ordinary backchannels in a conversation, not
    # a loop: only segments of several words count.
    texts = [" ".join(norm(w) for w in s.get("text", "").split() if norm(w)) for s in segments]
    run = 1
    for i in range(1, len(segments) + 1):
        if i < len(segments) and len(texts[i].split()) >= p["loop_min_segment_words"] and texts[i] == texts[i - 1]:
            run += 1
            continue
        if run >= p["loop_identical_segments"]:
            bad.update(range(i - run, i))
        run = 1
    for i, s in enumerate(segments):
        if float(s.get("compression_ratio", 0.0)) > p["loop_compression_ratio"]:
            bad.add(i)
        tokens = [norm(w["word"]) for w in s["words"]]
        streak = 1
        for a, b in zip(tokens, tokens[1:]):
            streak = streak + 1 if a and a == b else 1
            if streak >= p["loop_token_run"]:
                bad.add(i)
                break
    return bad


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(np.int8), [0]])))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def speech_frames(regular: Iterable[Iterable[Any]], n: int, frame: float) -> np.ndarray:
    mask = np.zeros(n, dtype=bool)
    for row in regular:
        start, end = float(row[0]), float(row[1])
        mask[max(0, int(start / frame)) : min(n, int(np.ceil(end / frame)))] = True
    return mask


def voiced_frames(level_db: np.ndarray | None, n: int, p: dict[str, Any] = PARAMS) -> np.ndarray | None:
    """Frames clearly above the recording's own noise floor (``None`` without a level)."""
    if level_db is None:
        return None
    level = np.full(n, -120.0)
    level[: min(n, len(level_db))] = level_db[:n]
    floor = float(np.percentile(level_db, p["floor_percentile"]))
    return level >= floor + p["voiced_above_floor_db"]


def coverage(words: list[dict[str, Any]], n: int, p: dict[str, Any] = PARAMS, skip_segments: set[int] = frozenset()) -> np.ndarray:
    frame = p["frame"]
    mask = np.zeros(n, dtype=bool)
    for w in words:
        if w["segment"] in skip_segments:
            continue
        start = w["start"] - p["word_pad"]
        end = min(w["end"], w["start"] + p["word_cap"]) + p["word_pad"]
        mask[max(0, int(start / frame)) : min(n, int(np.ceil(end / frame)))] = True
    return mask


def unmatched_alt(base: list[dict[str, Any]], alt: list[dict[str, Any]], p: dict[str, Any] = PARAMS) -> list[dict[str, Any]]:
    """Words of the second ASR that no base word with the same form matches within ``alt_match_seconds``."""
    starts = np.array([w["start"] for w in base]) if base else np.zeros(0)
    out = []
    for w in alt:
        lo = int(np.searchsorted(starts, w["start"] - p["alt_match_seconds"]))
        hi = int(np.searchsorted(starts, w["start"] + p["alt_match_seconds"], side="right"))
        if not any(base[k]["n"] == w["n"] for k in range(lo, hi)):
            out.append(w)
    return out


def evidence(diarization: dict[str, Any], n: int, *, level_db: np.ndarray | None = None, vad: list[list[float]] | None = None,
             p: dict[str, Any] = PARAMS) -> tuple[np.ndarray, np.ndarray | None]:
    """Speech frames and voiced frames.

    With a VAD result, a frame is speech when at least two of diarization, VAD and level say so
    (each source alone can mistake noise or laughter for speech). Without it the diarization is
    the speech evidence and the level only qualifies it (``voiced``).
    """
    frame = p["frame"]
    diar = speech_frames(diarization["regular"], n, frame)
    voiced = voiced_frames(level_db, n, p)
    if vad is None:
        return diar, voiced
    v = speech_frames(vad, n, frame)
    votes = diar.astype(np.int8) + v.astype(np.int8) + (voiced.astype(np.int8) if voiced is not None else 0)
    return votes >= 2, voiced


def detect(base_asr: dict[str, Any], diarization: dict[str, Any], duration: float, *, level_db: np.ndarray | None = None,
           alt_asr: dict[str, Any] | None = None, vad: list[list[float]] | None = None, p: dict[str, Any] = PARAMS) -> dict[str, Any]:
    """Findings of speech without words in ``base_asr``. Times and counts only."""
    frame = p["frame"]
    n = int(np.ceil(duration / frame))
    base = words_of(base_asr)
    loops = loop_segments(base_asr, p)
    speech, voiced = evidence(diarization, n, level_db=level_db, vad=vad, p=p)
    covered = coverage(base, n, p, loops)
    alt = words_of(alt_asr) if alt_asr else []
    extra = unmatched_alt(base, alt, p) if alt else []
    extra_mask = np.zeros(n, dtype=bool)
    for w in extra:
        extra_mask[max(0, int(w["start"] / frame)) : min(n, int(np.ceil(w["end"] / frame)))] = True
    # A word of the second ASR where the base has no word at all (raw intervals, no padding) is
    # evidence of its own: a short omission inside running speech is otherwise hidden by the
    # tolerance around the neighbouring words.
    starts = np.array([w["start"] for w in base]) if base else np.zeros(0)
    alone = np.zeros(n, dtype=bool)
    for w in extra:
        k = int(np.searchsorted(starts, w["end"]))  # base words starting before this word ends
        if not any(base[j]["end"] > w["start"] for j in range(max(0, k - 20), k)):  # none overlaps it in time
            a, b = max(0, int(w["start"] / frame)), min(n, max(int(np.ceil(w["end"] / frame)), int(w["start"] / frame) + 1))
            alone[a:b] = True
    uncovered = ((speech | extra_mask) & ~covered) | alone
    # join runs across short holes
    joined = uncovered.copy()
    hole = int(round(p["join_seconds"] / frame))
    runs = _runs(uncovered)
    for (a0, a1), (b0, _b1) in zip(runs, runs[1:]):
        if b0 - a1 <= hole:
            joined[a1:b0] = True
    long_words = [w for w in base if w["end"] - w["start"] >= p["long_word_seconds"]]
    seg_bounds = [(float(s["start"]), float(s["end"])) for s in base_asr["segments"]]
    findings = []
    for a, b in _runs(joined):
        start, end = a * frame, min(b * frame, duration)
        gap_speech = float((uncovered[a:b] & speech[a:b]).sum()) * frame
        gap_voiced = float((uncovered[a:b] & speech[a:b] & voiced[a:b]).sum()) * frame if voiced is not None else None
        alt_in = [w for w in extra if w["start"] < end and w["end"] > start]
        if gap_speech < p["min_speech_seconds"] and len(alt_in) < p["min_alt_words"]:
            continue
        inside_long = [w for w in long_words if w["start"] < end and w["end"] > start]
        base_in = [w for w in base if w["start"] < end and w["end"] > start]
        within_segment = any(s0 <= start and end <= s1 for s0, s1 in seg_bounds)
        if inside_long:
            pattern = "stretched_timestamps"
            # the passage starts where the stretched word starts: a repair must be able to replace it
            start = min(start, min(w["start"] for w in inside_long))
            end = max(end, max(w["end"] for w in inside_long))
        elif any(base[k]["segment"] in loops for k in range(len(base)) if start <= base[k]["start"] < end):
            pattern = "repetition_loop"
        elif within_segment:
            pattern = "sparse_segment"
        else:
            pattern = "between_segments"
        if start <= p["edge_seconds"]:
            pattern += "@start"
        elif end >= duration - p["edge_seconds"]:
            pattern += "@end"
        if gap_speech >= p["urgent_seconds"] or len(alt_in) >= p["urgent_alt_words"]:
            klass = "urgent"
        elif gap_speech >= p["minor_seconds"] or len(alt_in) >= p["minor_alt_words"]:
            klass = "minor"
        else:
            klass = "ambiguous"
        if klass != "ambiguous" and gap_speech < p["min_speech_seconds"]:
            klass = "ambiguous"  # words of the second ASR without diarized speech: needs a listener
        findings.append({
            "id": f"gap@{start:.1f}", "start": round(start, 2), "end": round(end, 2), "class": klass, "pattern": pattern,
            "uncovered_speech_seconds": round(gap_speech, 2),
            "uncovered_voiced_seconds": None if gap_voiced is None else round(gap_voiced, 2),
            "base_words_inside": len(base_in), "alt_unmatched_words": len(alt_in),
            "long_words_inside": len(inside_long),
        })
    speech_s = float(speech.sum()) * frame
    unc_s = float((uncovered & speech).sum()) * frame
    by_class = {k: sum(1 for f in findings if f["class"] == k) for k in ("urgent", "minor", "ambiguous")}
    return {
        "parameters": p, "evidence": "diarization+vad+level (2 of 3)" if vad is not None else "diarization (level qualifies)",
        "base_words": len(base), "alt_words": len(alt) if alt_asr else None, "alt_unmatched_words": len(extra) if alt_asr else None,
        "loop_segments": len(loops), "long_words": len(long_words),
        "speech_seconds": round(speech_s, 1), "uncovered_speech_seconds": round(unc_s, 1),
        "uncovered_speech_share": round(unc_s / speech_s, 4) if speech_s else 0.0,
        "findings": findings, "finding_count": len(findings), "by_class": by_class,
        "seconds_by_class": {k: round(sum(f["uncovered_speech_seconds"] for f in findings if f["class"] == k), 1) for k in by_class},
    }
