"""The standalone HTML conversation player for a narrative interview.

The player is one HTML file with embedded CSS and JavaScript (``templates/player.html``). It reads
the transcript as JSON from a ``<script type="application/json" id="mares-data">`` block and plays
the audio file ``audio_playback.mp3`` from the same folder. No network access, no external fonts or
scripts.

Only what the reader needs goes into the page: the id, a title, the duration, a status line, the
speaker labels, the turns with their words and times, and the plain-text transcript for download.
Nothing else from the canonical transcript (provenance, hashes, file names, model information,
confidence values, technical speaker ids) reaches the HTML.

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

PLAYER_DATA_VERSION = 1
DEFAULT_AUDIO_NAME = "audio_playback.mp3"
INTERVIEWER_LABEL = "INT"

_PROCESSING = {"automatic": "Transcripción automática"}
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


def build_player_data(doc: dict[str, Any], *, txt: str, audio_name: str = DEFAULT_AUDIO_NAME) -> dict[str, Any]:
    """Reduce the canonical transcript to the compact data the player needs (see the module docstring)."""
    if not audio_name or any(ch in audio_name for ch in '/\\:"<>|?*'):
        raise ValueError("audio_name must be a plain file name in the folder of the player")
    interview_id = str(doc["interview_id"])
    interviewee = interview_id.upper()
    words = {word["id"]: word for word in doc["words"]}

    speakers: dict[str, dict[str, str]] = {}
    turns: list[dict[str, Any]] = []
    for turn in doc["turns"]:
        label = label_of(doc, turn["speaker"])
        if label not in speakers:
            speakers[label] = {"kind": speaker_kind(label, interviewee), "name": label}
        packed: list[list[Any]] = []
        for word_id in turn["word_ids"]:
            try:
                word = words[word_id]
            except KeyError:
                raise TranscriptError(f"turn {turn['id']}: unknown word {word_id}") from None
            if word["timed"] and word["start"] is not None and word["end"] is not None:
                packed.append([word["text"], t(word["start"]), t(word["end"])])
            else:
                packed.append([word["text"], None, None])
        turns.append(
            {
                "s": t(turn["start"]),
                "e": t(turn["end"]),
                "sp": label,
                "c": bool(turn["continues"]),
                "o": bool(turn["overlap"]),
                "u": bool(turn["uncertain"]),
                "w": packed,
            }
        )

    status = doc["status"]
    return {
        "v": PLAYER_DATA_VERSION,
        "id": interview_id,
        "title": f"MARES – Entrevista {interviewee}",
        "duration": t(doc["audio"]["duration"]),
        "statusText": status_text(status),
        "footer": _FOOTER.get(status.get("review"), _FOOTER["unreviewed"]),
        "speakers": speakers,
        "turns": turns,
        "txt": txt,
        "audio": audio_name,
    }


def data_json(data: dict[str, Any]) -> str:
    """JSON for a ``<script type="application/json">`` block: valid JSON that cannot end the block."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return _SCRIPT_UNSAFE.sub(lambda match: _SCRIPT_ESCAPES[match.group()], raw)


def load_template() -> str:
    return resources.files("mares.transcription").joinpath("templates", "player.html").read_text(encoding="utf-8")


def render_player(data: dict[str, Any]) -> str:
    """The complete HTML page for ``data`` (deterministic)."""
    title = "".join(_HTML_ESCAPES.get(ch, ch) for ch in data["title"])
    payload = data_json(data)

    def fill(match: re.Match[str]) -> str:
        return title if match.group(1) == "TITLE" else payload

    return _TOKEN.sub(fill, load_template())


def write_player(path: Path | str, doc: dict[str, Any], txt: str, audio_name: str = DEFAULT_AUDIO_NAME) -> Path:
    """Write the player page for ``doc`` to ``path`` (UTF-8, LF line ends)."""
    target = Path(path)
    page = render_player(build_player_data(doc, txt=txt, audio_name=audio_name))
    target.write_bytes(page.encode("utf-8"))
    return target
