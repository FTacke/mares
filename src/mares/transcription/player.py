"""The HTML conversation player for narrative interviews.

Two forms exist:

* **Universal player** (``templates/mares_player.html``, :func:`render_universal_player`): one
  data-free HTML file, ``MARES_Player.html``. It is opened from the file system and then opens
  interview packages from local folders (``transcript.player.json`` or ``transcript.json`` plus the
  audio file). The page contains no transcript; all JSON it loads is treated as untrusted.
* **Legacy per-interview player** (``templates/player.html``, :func:`render_player`): one HTML file
  per interview with the transcript embedded as JSON.

The portable player transcript (``transcript.player.json``, :data:`PLAYER_SCHEMA`, written by
:func:`write_player_json`) is the data both forms use; the embedded form reads it from a
``<script type="application/json" id="mares-data">`` block and plays the audio file
``audio_playback.mp3`` from the same folder. No network access, no external fonts or scripts.

Only what the reader and the editor need goes into the data (v2, ADR-0037): the id, a title, the
duration, a status line, the speakers (keyed by the neutral technical person id, e.g.
``SPEAKER_00``, with display label, kind and confirmation), the turns with their words and times,
the *base digest* that binds corrections to this automatic transcript, the places to review (kind
and times only) and the plain-text transcript for download. Nothing else from the canonical
transcript (provenance, hashes of files, file names, model information, confidence values, cluster
evidence) reaches the data. A word is ``[text, start, end, flags, id]``: times ``null`` for an
untimed word, ``flags`` the bit marks of :data:`.curation.FLAGS` (1: speaker reconstructed from
context, 2: speaker set by a person, 4: text changed by a person, 8: inserted by a person, 16:
inserted by the automatic ASR repair), ``id`` the stable word id. A turn carries ``sp`` (label) and
``k`` (speaker key, ``null`` for unassigned). Version 1 data (``[text, start, end]`` with an optional
``1``) stays readable by the player.

The JSON is embedded with ``<``, ``>``, ``&`` and the line separators U+2028/U+2029 written as
Unicode escape sequences (backslash, ``u``, four hex digits); the script block therefore cannot be closed from inside the data. The page inserts all
transcript text with ``textContent`` only.
"""

from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import Path
from typing import Any

from .transcript import UNKNOWN_LABEL, TranscriptError, label_of, t

PLAYER_SCHEMA = "mares-player-transcript/v2"
PLAYER_SCHEMA_V1 = "mares-player-transcript/v1"
DEFAULT_AUDIO_NAME = "audio_playback.mp3"
INTERVIEWER_LABEL = "INT"
RECONSTRUCTED = "reconstructed"

_PROCESSING = {"automatic": "Transcripción automática", "curated": "Transcripción automática con correcciones humanas"}
_REVIEW = {"unreviewed": "no revisada", "in_review": "en revisión", "reviewed": "revisada"}
_SPEAKERS = {"provisional": "Hablantes provisionales", "confirmed": "Hablantes confirmados"}
_FOOTER = {
    "unreviewed": "Generado automáticamente por MARES · transcripción sin revisión humana",
    "in_review": "Generado automáticamente por MARES · revisión humana en curso",
    "reviewed": "Generado por MARES · transcripción revisada",
}

_TOKEN = re.compile(r"__MARES_(TITLE|DATA)__")
_BACKSLASH = chr(92)
_LINE_SEPARATORS = (chr(0x2028), chr(0x2029))
_SCRIPT_UNSAFE = re.compile("[<>&" + "".join(_LINE_SEPARATORS) + "]")
_SCRIPT_ESCAPES = {ch: f"{_BACKSLASH}u{ord(ch):04x}" for ch in ("<", ">", "&", *_LINE_SEPARATORS)}
_HTML_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;"}


def speaker_kind(label: str, interviewee: str) -> str:
    """Display class of a speaker label: ``int``, ``main`` (the interviewee), ``unk`` or ``third``."""
    if label == INTERVIEWER_LABEL:
        return "int"
    if label == UNKNOWN_LABEL:
        return "unk"
    if label.upper() == interviewee:
        return "main"
    return "third"


def status_text(status: dict[str, Any]) -> str:
    """The Spanish status line, e.g. ``Transcripción automática no revisada · Hablantes provisionales``."""
    head = _PROCESSING.get(status.get("processing"), "Transcripción")
    review = _REVIEW.get(status.get("review"))
    parts = [f"{head} {review}" if review else head]
    speakers = _SPEAKERS.get(status.get("speakers"))
    if speakers:
        parts.append(speakers)
    return " · ".join(parts)


def build_player_data(doc: dict[str, Any], *, txt: str, audio_name: str = DEFAULT_AUDIO_NAME, base: str | None = None,
                      review: list[dict[str, Any]] | None = None, revision: str | None = None) -> dict[str, Any]:
    """Reduce the canonical transcript to the compact data the player needs (see the module docstring).

    ``base``: digest of the *automatic* transcript the editor binds corrections to (for a curated
    transcript, the digest of the automatic one it was derived from). ``review``: places to check
    (times and kinds only, no text). ``revision``: the curation revision a curated view shows (ADR-0038).
    An untimed token with a coarse interval carries it as a sixth element ``[start, end]``.
    """
    from . import curation
    if not audio_name or any(ch in audio_name for ch in '/\\:"<>|?*'):
        raise ValueError("audio_name must be a plain file name in the folder of the player")
    interview_id = str(doc["interview_id"])
    interviewee = interview_id.upper()
    words = {word["id"]: word for word in doc["words"]}

    model = curation.model_from_transcript(doc)
    flags = {w["id"]: w["flags"] for w in model["words"]}
    speakers: dict[str, dict[str, Any]] = {}
    for key, entry in model["speakers"].items():  # every person, also one without words yet (for the editor)
        speakers[key] = {"kind": speaker_kind(entry["label"], interviewee), "name": entry["label"],
                         "confirmed": entry["status"] == "confirmed"}
    turns: list[dict[str, Any]] = []
    for turn in doc["turns"]:
        label = label_of(doc, turn["speaker"])
        key = turn["speaker"] if turn["speaker"] is not None else "UNK"
        if key not in speakers:
            speakers[key] = {"kind": speaker_kind(label, interviewee), "name": label, "confirmed": False}
        packed: list[list[Any]] = []
        for word_id in turn["word_ids"]:
            try:
                word = words[word_id]
            except KeyError:
                raise TranscriptError(f"turn {turn['id']}: unknown word {word_id}") from None
            if word["timed"] and word["start"] is not None and word["end"] is not None:
                entry: list[Any] = [word["text"], t(word["start"]), t(word["end"])]
            else:
                entry = [word["text"], None, None]
            entry += [flags[word_id], word_id]
            if not word["timed"] and word.get("span"):
                entry.append([t(word["span"][0]), t(word["span"][1])])
            packed.append(entry)
        turns.append(
            {
                "s": t(turn["start"]),
                "e": t(turn["end"]),
                "sp": label,
                "k": turn["speaker"],
                "c": bool(turn["continues"]),
                "o": bool(turn["overlap"]),
                "u": bool(turn["uncertain"]),
                "w": packed,
            }
        )

    status = doc["status"]
    return {
        "schema": PLAYER_SCHEMA,
        "id": interview_id,
        "title": f"MARES – Entrevista {interviewee}",
        "duration": t(doc["audio"]["duration"]),
        "status": {key: status.get(key) for key in ("processing", "review", "speakers")},
        "statusText": status_text(status),
        "footer": _FOOTER.get(status.get("review"), _FOOTER["unreviewed"]),
        "base": base or curation.digest(model),
        **({"revision": revision} if revision else {}),
        "speakers": speakers,
        "turns": turns,
        "review": [{k: r[k] for k in ("id", "kind", "s", "e") if k in r} for r in (review or [])],
        "txt": txt,
        "audio": audio_name,
    }


def player_json(data: dict[str, Any]) -> str:
    """The portable ``transcript.player.json`` text: compact, UTF-8 characters kept, key order fixed."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def write_player_json(path: Path | str, doc: dict[str, Any], txt: str, audio_name: str = DEFAULT_AUDIO_NAME,
                      base: str | None = None, review: list[dict[str, Any]] | None = None, revision: str | None = None) -> Path:
    """Write ``transcript.player.json`` for ``doc`` to ``path`` (deterministic, UTF-8, no trailing newline)."""
    target = Path(path)
    target.write_bytes(player_json(build_player_data(doc, txt=txt, audio_name=audio_name, base=base, review=review,
                                                     revision=revision)).encode("utf-8"))
    return target


def data_json(data: dict[str, Any]) -> str:
    """JSON for a ``<script type="application/json">`` block: valid JSON that cannot end the block."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return _SCRIPT_UNSAFE.sub(lambda match: _SCRIPT_ESCAPES[match.group()], raw)


def load_template() -> str:
    """The legacy per-interview template (with the ``__MARES_*__`` placeholders)."""
    return resources.files("mares.transcription").joinpath("templates", "player.html").read_text(encoding="utf-8")


def load_universal_template() -> str:
    return resources.files("mares.transcription").joinpath("templates", "mares_player.html").read_text(encoding="utf-8")


def render_universal_player() -> str:
    """The data-free universal player page ``MARES_Player.html`` (deterministic, no placeholders)."""
    return load_universal_template()


def write_universal_player(path: Path | str) -> Path:
    """Write the universal player to ``path`` (UTF-8, LF line ends)."""
    target = Path(path)
    target.write_bytes(render_universal_player().encode("utf-8"))
    return target


def render_player(data: dict[str, Any]) -> str:
    """The complete legacy per-interview HTML page for ``data`` (deterministic)."""
    title = "".join(_HTML_ESCAPES.get(ch, ch) for ch in data["title"])
    payload = data_json(data)

    def fill(match: re.Match[str]) -> str:
        return title if match.group(1) == "TITLE" else payload

    return _TOKEN.sub(fill, load_template())


def write_player(path: Path | str, doc: dict[str, Any], txt: str, audio_name: str = DEFAULT_AUDIO_NAME) -> Path:
    """Write the legacy per-interview player page for ``doc`` to ``path`` (UTF-8, LF line ends)."""
    target = Path(path)
    page = render_player(build_player_data(doc, txt=txt, audio_name=audio_name))
    target.write_bytes(page.encode("utf-8"))
    return target
