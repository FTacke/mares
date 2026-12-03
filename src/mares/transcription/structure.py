"""From ASR words and diarization segments to the canonical transcript.

1. **Words** come from the Whisper output in order; a word keeps its index (``asr_index``) and so
   its id. A word whose start lies before the previous timed word (Whisper occasionally emits an
   out-of-order segment) keeps its text but is marked untimed -- the original times stay in the
   ASR file; none are invented.
2. **Speakers per word** come from WSA1 (:mod:`.attribution`, CORAPAN ``wsa1:95f18969247f78ed``):
   the exclusive diarization segment under the word's midpoint, overlap marking from the regular
   segments, and island absorption of at most two words between the same speaker. A word without a
   segment stays unassigned (``UNK``); nothing is filled in from a neighbour.
3. **Turns**: a change of (technical) speaker starts a new turn; Whisper segment boundaries do not.
   A long contribution is split for reading at a sentence end -- preferably one followed by a
   pause -- and the continuation is marked ``continues: true``, which is not a change of speaker.
4. **Speaker labels** are proposed (speaking time: most -> interviewee, second -> ``INT``, further
   voices with a real share -> ``SPK_03``…, tiny clusters -> ``UNK``) and marked *provisional*. A
   person confirms or corrects them in ``speakers.json``; existing entries there are never
   overwritten by a new proposal.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import attribution
from .transcript import SCHEMA, t

STRUCTURE_PARAMS = {
    "version": "mares-turns/v1",
    "split_min_words": 60,
    "split_max_seconds": 75.0,
    "split_max_words": 180,
    "split_pause_seconds": 0.35,
    "long_pause_seconds": 6.0,
    "minor_cluster_share": 0.02,
    "third_speaker_share": 0.05,
}
SENTENCE_END = (".", "?", "!", "…")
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
            words.append({
                "id": f"w{index:06d}", "text": text,
                "start": t(start) if timed else None, "end": t(end) if timed else None,
                "probability": round(float(w["probability"]), 4), "speaker": None, "attribution": "unassigned",
                "overlap": False, "timed": timed, "origin": "asr", "asr_index": index,
            })
            index += 1
    return words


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
            if (gap >= p["long_pause_seconds"] and sentence) or (
                long_enough and sentence and (gap >= p["split_pause_seconds"] or too_long)
            ):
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


def propose_speakers(diarization: dict[str, Any], interviewee: str, p: dict[str, Any] = STRUCTURE_PARAMS) -> dict[str, dict[str, Any]]:
    times = speaking_time(diarization)
    total = sum(times.values()) or 1.0
    ranked = sorted(times, key=lambda sid: (-times[sid], sid))
    proposal: dict[str, dict[str, Any]] = {}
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


def merge_speakers(existing: dict[str, Any] | None, proposal: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Keep every entry a person already made; add proposals only for ids not yet present."""
    speakers = dict((existing or {}).get("speakers", {}))
    for sid, entry in proposal.items():
        if sid not in speakers:
            speakers[sid] = entry
        else:  # refresh the measurements, never the label or status a person set
            speakers[sid] = {**speakers[sid], "speaking_seconds": entry["speaking_seconds"], "share": entry["share"]}
    return speakers


def speakers_status(speakers: dict[str, Any]) -> str:
    return "confirmed" if speakers and all(e.get("status") == "confirmed" for e in speakers.values()) else "provisional"


def assemble(*, interview_id: str, case_id: str | None, asset_sha256: str, duration: float, time_base: dict[str, Any],
             words: list[dict[str, Any]], turns: list[dict[str, Any]], speakers: dict[str, Any],
             provenance: dict[str, Any], review: str = "unreviewed") -> dict[str, Any]:
    used = {w["speaker"] for w in words if w["speaker"] is not None}
    return {
        "schema": SCHEMA,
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
