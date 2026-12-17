"""The canonical narrative transcript (``mares-narrative-transcript/v1``).

The canonical JSON is the one authoritative form of a transcript; TXT, Markdown and the player are
derived from it deterministically. Shape::

    {
      "schema": "mares-narrative-transcript/v1",
      "interview_id": "pilot_001",
      "case_id": null,                      # later mapping to a regular case, metadata only
      "language": "es",
      "audio": {"asset_sha256": ..., "duration": 1011.48, "time_base": {...}},
      "status": {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"},
      "speakers": {"SPEAKER_00": {"label": "PILOT_001", "status": "provisional", "basis": "..."}},
      "turns": [{"id": "t0001", "speaker": "SPEAKER_00", "start": 2.31, "end": 7.88,
                 "text": "...", "word_ids": ["w000001", ...], "continues": false,
                 "overlap": false, "uncertain": false}],
      "words": [{"id": "w000001", "text": "Bueno", "start": 2.31, "end": 2.6,
                 "probability": 0.93, "speaker": "SPEAKER_00", "attribution": "assigned",
                 "overlap": false, "timed": true, "origin": "asr", "asr_index": 0}],
      "corrections": [],
      "provenance": {...}
    }

Rules:

* Times are seconds (floats, rounded to milliseconds -- the ASR word timestamps are no finer).
* ``speaker`` on words and turns is the *technical* id (``SPEAKER_00``) or ``null`` (unassigned).
  The display label comes only from ``speakers`` (``speakers.json``); relabelling never touches
  words or turns.
* Word ids are stable: ``w`` + the index of the word in the ASR output, so a word keeps its id
  through every regeneration. A word added by a later correction gets a new id and ``timed: false``
  -- no invented timestamp.
* ``continues: true`` marks a turn that only splits a long contribution of the same speaker for
  reading; it is not a change of speaker.

Version 2 (``mares-narrative-transcript/v2``, ADR-0034) adds the speaker-continuity stage
(:mod:`.continuity`). Turns are unchanged; every word additionally keeps its evidence:

* ``acoustic_speaker`` -- the DiariZen cluster at the word's midpoint (or ``null``),
* ``wsa1`` / ``wsa1_speaker`` -- the WSA1 decision and the cluster WSA1 assigned (or ``null``),
* ``rule`` -- the continuity rule that set ``speaker`` (``null`` = acoustic, as WSA1 had it).

``speaker`` is now the *person*, named by the id of its main cluster; ``attribution`` adds
``reconstructed`` (speaker set from context or partial acoustic evidence, not from the midpoint).
Every ``speakers`` entry carries ``role`` (``main`` / ``merged`` / ``minor``) and, when merged,
``merged_into``; only ``main`` clusters appear as speakers of words and turns. ``provenance``
gains ``continuity`` (method, parameters, expected number of speakers, cluster decisions). Version 1
documents stay readable (:func:`validate` accepts both).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SCHEMA_V1 = "mares-narrative-transcript/v1"
SCHEMA = "mares-narrative-transcript/v2"
SCHEMAS = (SCHEMA_V1, SCHEMA)
TIME_DECIMALS = 3

WORD_FIELDS_V1 = {"id", "text", "start", "end", "probability", "speaker", "attribution", "overlap", "timed", "origin", "asr_index"}
WORD_FIELDS = WORD_FIELDS_V1 | {"acoustic_speaker", "wsa1", "wsa1_speaker", "rule"}
# only in a curated transcript (ADR-0037): ``edited`` (text changed by a person, ``true``) and ``attribution_auto``
# (the automatic attribution under a manual speaker, kept so the mark "reconstructed" is not lost)
WORD_FIELDS_CURATED = {"edited", "attribution_auto"}
# v1.3 (ADR-0038), optional: normalisation of the automatic transcript (``asr_text``, ``norm``, ``absorbed``,
# :mod:`.normalize`) and, in a curated transcript, ``uncertain`` (true), ``kind`` (``annotation``: not a spoken
# word), ``reading`` (``reception``/``content``: a person's mark for the reading view), ``span`` (coarse interval
# of an untimed token) and ``replaces`` (ids of the words a replacement took away)
WORD_FIELDS_CURATED = WORD_FIELDS_CURATED | {"asr_text", "norm", "absorbed", "uncertain", "kind", "reading", "span", "replaces"}
_TRAIL = ",.;:!?…"


def display(word: dict[str, Any]) -> str:
    """How a word appears in turn texts and exports: an uncertain word as ``[¿word?]`` (punctuation after it
    stays outside), everything else as written."""
    text = word["text"]
    if not word.get("uncertain") or word.get("kind") == "annotation":
        return text
    core = text.rstrip(_TRAIL)
    return f"[¿{core}?]{text[len(core):]}" if core else text


def is_word(word: dict[str, Any]) -> bool:
    """A spoken word (annotations such as ``[risas]`` are not; they never count as words)."""
    return word.get("kind") != "annotation"
TURN_FIELDS = {"id", "speaker", "start", "end", "text", "word_ids", "continues", "overlap", "uncertain"}
ATTRIBUTIONS_V1 = {"assigned", "overlap", "unassigned"}
ATTRIBUTIONS = ATTRIBUTIONS_V1 | {"reconstructed", "manual"}  # manual: set by a person (curation, ADR-0037)
SPEAKER_ROLES = {"main", "merged", "minor"}
REVIEW_STATES = {"unreviewed", "in_review", "reviewed"}
SPEAKER_STATES = {"provisional", "confirmed"}

UNKNOWN_LABEL = "UNK"


class TranscriptError(ValueError):
    pass


def t(value: float | None) -> float | None:
    return None if value is None else round(float(value), TIME_DECIMALS)


def validate(doc: dict[str, Any]) -> None:
    """Structural and referential checks. Raises :class:`TranscriptError` with every problem found."""
    problems: list[str] = []
    if doc.get("schema") not in SCHEMAS:
        problems.append(f"schema is {doc.get('schema')!r}, expected one of {SCHEMAS}")
    for key in ("interview_id", "language", "audio", "status", "speakers", "turns", "words", "provenance"):
        if key not in doc:
            problems.append(f"missing key {key!r}")
    if problems:
        raise TranscriptError("; ".join(problems))

    duration = doc["audio"].get("duration")
    if not isinstance(duration, (int, float)) or duration <= 0:
        problems.append("audio.duration must be a positive number of seconds")
    status = doc["status"]
    if status.get("review") not in REVIEW_STATES:
        problems.append(f"status.review must be one of {sorted(REVIEW_STATES)}")
    if status.get("speakers") not in SPEAKER_STATES:
        problems.append(f"status.speakers must be one of {sorted(SPEAKER_STATES)}")

    v2 = doc["schema"] == SCHEMA
    word_fields = WORD_FIELDS if v2 else WORD_FIELDS_V1
    attributions = ATTRIBUTIONS if v2 else ATTRIBUTIONS_V1
    speakers = doc["speakers"]
    for sid, entry in speakers.items():
        if not isinstance(entry, dict) or not entry.get("label"):
            problems.append(f"speaker {sid}: needs a label")
        elif v2 and entry.get("role") not in SPEAKER_ROLES:
            problems.append(f"speaker {sid}: role must be one of {sorted(SPEAKER_ROLES)}")
        elif v2 and entry.get("role") == "merged" and speakers.get(entry.get("merged_into") or "", {}).get("role") != "main":
            problems.append(f"speaker {sid}: merged_into must name a main speaker")
    persons = {sid for sid, e in speakers.items() if not v2 or (isinstance(e, dict) and e.get("role") == "main")}

    words: dict[str, dict] = {}
    previous_start = -1.0
    for word in doc["words"]:
        if set(word) - (WORD_FIELDS_CURATED if v2 else set()) != word_fields:
            problems.append(f"word {word.get('id')}: fields {sorted((set(word) - WORD_FIELDS_CURATED) ^ word_fields)} differ from the schema")
            continue
        if word["id"] in words:
            problems.append(f"word {word['id']}: duplicate id")
        words[word["id"]] = word
        if word["speaker"] is not None and word["speaker"] not in persons:
            problems.append(f"word {word['id']}: unknown speaker {word['speaker']}")
        if v2 and (word["speaker"] is None) != (word["attribution"] == "unassigned"):
            problems.append(f"word {word['id']}: attribution 'unassigned' exactly when there is no speaker")
        if word["attribution"] not in attributions:
            problems.append(f"word {word['id']}: attribution {word['attribution']!r}")
        if word["timed"]:
            if word["start"] is None or word["end"] is None or word["end"] < word["start"]:
                problems.append(f"word {word['id']}: timed word needs start <= end")
            elif word["start"] < previous_start - 1e-9:
                problems.append(f"word {word['id']}: words are not in time order")
            else:
                previous_start = word["start"]
            if word["end"] is not None and duration and word["end"] > duration + 0.5:
                problems.append(f"word {word['id']}: ends after the audio")
        elif word["start"] is not None or word["end"] is not None:
            problems.append(f"word {word['id']}: an untimed word carries no times")

    used: set[str] = set()
    turn_ids: set[str] = set()
    for turn in doc["turns"]:
        if set(turn) != TURN_FIELDS:
            problems.append(f"turn {turn.get('id')}: fields {sorted(set(turn) ^ TURN_FIELDS)} differ from the schema")
            continue
        if turn["id"] in turn_ids:
            problems.append(f"turn {turn['id']}: duplicate id")
        turn_ids.add(turn["id"])
        if turn["speaker"] is not None and turn["speaker"] not in persons:
            problems.append(f"turn {turn['id']}: unknown speaker {turn['speaker']}")
        if not turn["word_ids"]:
            problems.append(f"turn {turn['id']}: has no words")
        for wid in turn["word_ids"]:
            if wid not in words:
                problems.append(f"turn {turn['id']}: unknown word {wid}")
            elif wid in used:
                problems.append(f"turn {turn['id']}: word {wid} is in two turns")
            else:
                used.add(wid)
                if words[wid]["speaker"] != turn["speaker"]:
                    problems.append(f"turn {turn['id']}: word {wid} has another speaker")
        if turn["start"] is not None and turn["end"] is not None and turn["end"] < turn["start"]:
            problems.append(f"turn {turn['id']}: end before start")
        expected = " ".join(display(words[w]) for w in turn["word_ids"] if w in words)
        if turn["text"] != expected:
            problems.append(f"turn {turn['id']}: text does not equal its words")
    missing = set(words) - used
    if missing:
        problems.append(f"{len(missing)} words belong to no turn")
    if problems:
        raise TranscriptError("; ".join(problems[:20]) + (f" (+{len(problems) - 20} more)" if len(problems) > 20 else ""))


def label_of(doc: dict[str, Any], speaker: str | None) -> str:
    if speaker is None:
        return UNKNOWN_LABEL
    return doc["speakers"][speaker]["label"]


def load(path: Path) -> dict[str, Any]:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    validate(doc)
    return doc
