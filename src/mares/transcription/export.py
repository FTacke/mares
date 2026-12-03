"""Plain-text and Markdown versions of a canonical transcript.

Both are derived deterministically from the canonical JSON and carry the same content: a short
header (interview, language, duration, status) and one paragraph per turn with its time span and
speaker label. No line breaks inside a turn, no technical metadata in the conversation text.

Times are shown as ``HH:MM:SS``: the start is rounded down and the end up, so an interval never
reads as zero seconds; the exact values stay in the JSON. A reading split of one contribution is
labelled ``(cont.)`` -- it is not a change of speaker.
"""

from __future__ import annotations

import math
from typing import Any

from .transcript import label_of

LANGUAGE = {"es": "español"}
REVIEW = {"unreviewed": "transcripción automática no revisada", "in_review": "transcripción automática en revisión",
          "reviewed": "transcripción revisada"}
SPEAKERS = {"provisional": "asignación automática provisional", "confirmed": "asignación confirmada"}


def clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def span(start: float | None, end: float | None) -> str:
    if start is None or end is None:
        return "sin marca temporal"
    a = math.floor(start + 1e-9)
    b = max(math.ceil(end - 1e-9), a + 1)
    return f"{clock(a)}–{clock(b)}"


def title(doc: dict[str, Any]) -> str:
    return f"MARES – Entrevista {doc['interview_id'].upper()}"


def header_lines(doc: dict[str, Any]) -> list[str]:
    return [
        f"Idioma: {LANGUAGE.get(doc['language'], doc['language'])}",
        f"Duración: {clock(math.ceil(doc['audio']['duration']))}",
        f"Estado: {REVIEW[doc['status']['review']]}",
        f"Hablantes: {SPEAKERS[doc['status']['speakers']]}",
    ]


def turn_label(doc: dict[str, Any], turn: dict[str, Any]) -> str:
    label = label_of(doc, turn["speaker"])
    marks = []
    if turn["continues"]:
        label += " (cont.)"
    if turn["overlap"]:
        marks.append("solapamiento")
    if turn["uncertain"]:
        marks.append("atribución incierta")
    return label + (f" [{', '.join(marks)}]" if marks else "")


def to_txt(doc: dict[str, Any]) -> str:
    lines = [title(doc), *header_lines(doc), ""]
    for turn in doc["turns"]:
        lines += [f"[{span(turn['start'], turn['end'])}] {turn_label(doc, turn)}:", turn["text"], ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def _md_escape(text: str) -> str:
    """Keep transcript text literal in Markdown (no emphasis, links or headings from speech)."""
    out = []
    for ch in text:
        out.append("\\" + ch if ch in "\\`*_[]<>#|" else ch)
    return "".join(out)


def to_markdown(doc: dict[str, Any]) -> str:
    head = header_lines(doc)
    lines = [f"# {title(doc)}", "", *[line + "  " for line in head[:-1]], head[-1], "", "---", ""]
    for turn in doc["turns"]:
        lines += [f"**{_md_escape(turn_label(doc, turn))}** · {span(turn['start'], turn['end'])}", "", _md_escape(turn["text"]), ""]
    return "\n".join(lines).rstrip("\n") + "\n"


def consistency(doc: dict[str, Any], txt: str, md: str) -> list[str]:
    """Every turn appears with the same label, span and text in TXT and Markdown, in order."""
    problems = []
    tpos = mpos = 0
    for turn in doc["turns"]:
        t_head = f"[{span(turn['start'], turn['end'])}] {turn_label(doc, turn)}:\n{turn['text']}\n"
        m_head = f"**{_md_escape(turn_label(doc, turn))}** · {span(turn['start'], turn['end'])}\n\n{_md_escape(turn['text'])}\n"
        tpos = txt.find(t_head, tpos)
        mpos = md.find(m_head, mpos)
        if tpos < 0 or mpos < 0:
            problems.append(f"turn {turn['id']}: missing or out of order in {'TXT' if tpos < 0 else 'Markdown'}")
            tpos, mpos = max(tpos, 0), max(mpos, 0)
    return problems
