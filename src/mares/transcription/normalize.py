"""Conservative, documented normalisation of the automatic transcript (ADR-0038, ``mares-normalize/v1``).

Only phenomena with a confirmed rule are normalised; nothing is replaced on suspicion. The raw ASR
(``asr/*.json``) is never touched: normalisation happens when the transcript is built, and every
normalised word keeps what the ASR wrote.

Rule ``backchannel-mhm/v1`` (confirmed by the project lead for Spanish interviews): the ASR writes
the listener signal *mhm* as ``Uh-huh`` -- often as two words (``Uh`` + ``-huh``). Such spellings
become ``mhm``:

* one word: ``uh-huh``, ``uh huh``, ``mm-hmm``, ``mm-hm``, ``mmhm``, ``mhm``, ``m-hm`` (any case);
* two neighbouring words of the same person, at most :data:`MAX_GAP` s apart: ``uh``/``mm``
  (optionally with a trailing hyphen) followed by ``-huh``/``huh``/``-hmm``/``hmm``/``-hm``/``hm``.

Not normalised: ``uh-uh`` (a negation), a lone ``uh``/``ah``/``eh`` (fillers or interjections in
their own right), and any candidate next to recognisably English words (:data:`ENGLISH`) -- a real
English utterance stays as spoken. The case of the first letter and punctuation at the end are
kept (``Uh-huh,`` -> ``Mhm,``).

A merged result keeps the **id of the first word** and the real times (start of the first, end of
the last word); no time is invented. The word records ``asr_text`` (what the ASR wrote, words joined
by a space), ``norm`` (the rule) and ``absorbed`` (ids of the words taken in). ``provenance.normalization``
lists every application and every candidate that was skipped, with the reason.

:func:`transform_model` applies the same rule to an edit model (:mod:`.curation`); a revision made on
the unnormalised transcript is carried over only if this transformation of the old base gives the new
base exactly (ADR-0038 §2).
"""

from __future__ import annotations

import copy
import re
from typing import Any

VERSION = "mares-normalize/v1"
RULE = "backchannel-mhm/v1"
TARGET = "mhm"
MAX_GAP = 0.5  # seconds between the two halves of a split spelling
_LEAD = "¿¡\"'“‘«("
_TRAIL = ",.;:!?…\"'”’»)"
_ONE = re.compile(r"^(uh[- ]?huh|mm[- ]?hmm|mm[- ]?hm|mmhm|m[- ]?hm|mhm)$", re.I)
_FIRST = re.compile(r"^(uh|mm)-?$", re.I)
_SECOND = re.compile(r"^-?(huh|hmm|hm)$", re.I)
_NEVER = re.compile(r"^uh[- ]?uh$", re.I)
# function words that only occur in English; a candidate beside one of them is left as it is
ENGLISH = frozenset("i i'm you the it it's that's yeah yes is are was what know and to of".split())
_CONTEXT_SECONDS = 1.5


def _core(text: str) -> tuple[str, str, str]:
    """``(leading, core, trailing)`` punctuation split of one word."""
    s = text.strip()
    i = 0
    while i < len(s) and s[i] in _LEAD:
        i += 1
    j = len(s)
    while j > i and s[j - 1] in _TRAIL:
        j -= 1
    return s[:i], s[i:j], s[j:]


def _english(word: dict[str, Any] | None) -> bool:
    return word is not None and _core(word["text"])[1].lower() in ENGLISH


def _target(first_text: str, last_text: str) -> str:
    lead, core, _ = _core(first_text)
    trail = _core(last_text)[2]
    return lead + (TARGET.capitalize() if core[:1].isupper() else TARGET) + trail


def candidates(words: list[dict[str, Any]], *, gap: float = MAX_GAP) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Groups to normalise and skipped candidates for a word list (``id``, ``text``, ``start``, ``end``,
    ``speaker``). A group is ``{"ids", "text"}``; a skip ``{"id", "reason"}``."""
    groups, skipped = [], []
    i, n = 0, len(words)

    def near(j: int, k: int) -> dict[str, Any] | None:  # neighbour k of word j, same person, close in time
        if not 0 <= k < n or words[k]["speaker"] != words[j]["speaker"]:
            return None
        a, b = (words[k], words[j]) if k < j else (words[j], words[k])
        if a["end"] is not None and b["start"] is not None and b["start"] - a["end"] > _CONTEXT_SECONDS:
            return None
        return words[k]

    while i < n:
        core = _core(words[i]["text"])[1]
        size = 0
        if _NEVER.match(core):
            skipped.append({"id": words[i]["id"], "reason": "uh-uh is a negation"})
        elif _ONE.match(core):
            size = 1
        elif _FIRST.match(core) and i + 1 < n and _SECOND.match(_core(words[i + 1]["text"])[1]):
            a, b = words[i], words[i + 1]
            if a["speaker"] != b["speaker"]:
                skipped.append({"id": a["id"], "reason": "the two parts belong to different speakers"})
            elif a["end"] is not None and b["start"] is not None and b["start"] - a["end"] > gap:
                skipped.append({"id": a["id"], "reason": f"pause over {gap} s between the parts"})
            elif _core(a["text"])[2] or _core(b["text"])[0]:
                skipped.append({"id": a["id"], "reason": "punctuation between the parts"})
            else:
                size = 2
        if size:
            if _english(near(i, i - 1)) or _english(near(i + size - 1, i + size)):
                skipped.append({"id": words[i]["id"], "reason": "English context"})
            else:
                ids = [w["id"] for w in words[i:i + size]]
                text = _target(words[i]["text"], words[i + size - 1]["text"])
                if size > 1 or text != words[i]["text"]:
                    groups.append({"ids": ids, "text": text})
            i += size
        else:
            i += 1
    return groups, skipped


def apply_to_transcript(doc: dict[str, Any]) -> dict[str, Any]:
    """Normalise a freshly built automatic transcript in place; returns the provenance entry."""
    words = doc["words"]
    groups, skipped = candidates(words)
    by_id = {w["id"]: w for w in words}
    absorbed: dict[str, str] = {}
    for g in groups:
        first, last = by_id[g["ids"][0]], by_id[g["ids"][-1]]
        first["asr_text"] = " ".join(by_id[i]["text"] for i in g["ids"])
        first["norm"] = RULE
        if len(g["ids"]) > 1:
            first["absorbed"] = g["ids"][1:]
            timed = first["timed"] and last["timed"]
            first["end"] = last["end"] if timed else first["end"]
            probs = [by_id[i]["probability"] for i in g["ids"] if by_id[i].get("probability") is not None]
            first["probability"] = min(probs) if probs else first.get("probability")
            for wid in g["ids"][1:]:
                absorbed[wid] = first["id"]
        first["text"] = g["text"]
    if absorbed:
        doc["words"] = [w for w in words if w["id"] not in absorbed]
        for turn in doc["turns"]:
            turn["word_ids"] = [i for i in turn["word_ids"] if i not in absorbed]
    kept = {w["id"]: w for w in doc["words"]}
    doc["turns"] = [t for t in doc["turns"] if t["word_ids"]]
    for turn in doc["turns"]:
        turn["text"] = " ".join(kept[i]["text"] for i in turn["word_ids"])
        timed = [kept[i] for i in turn["word_ids"] if kept[i]["timed"]]
        if timed:
            turn["start"], turn["end"] = timed[0]["start"], max(w["end"] for w in timed)
    entry = {"version": VERSION, "rules": [RULE], "max_gap": MAX_GAP,
             "applied": [{"id": g["ids"][0], "absorbed": g["ids"][1:], "rule": RULE} for g in groups],
             "skipped": skipped, "counts": {"applied": len(groups), "absorbed": len(absorbed), "skipped": len(skipped)}}
    doc.setdefault("provenance", {})["normalization"] = entry
    return entry


def transform_model(model: dict[str, Any], applied: list[dict[str, Any]], flag: int) -> dict[str, Any]:
    """The same normalisation on an edit model (:mod:`.curation`), driven by the recorded applications
    of the new transcript; used to prove that a new base derives from an old one (ADR-0038 §2)."""
    m = copy.deepcopy(model)
    index = {w["id"]: w for w in m["words"]}
    gone: set[str] = set()
    for a in applied:
        ids = [a["id"], *a["absorbed"]]
        if not all(i in index for i in ids):
            raise KeyError(f"normalised words {ids} are not in the old base")
        first, last = index[ids[0]], index[ids[-1]]
        first["text"] = _target(first["text"], last["text"])
        if len(ids) > 1 and first["timed"] and last["timed"]:
            first["end"] = last["end"]
        first["flags"] |= flag
        for wid in ids[1:]:
            gone.add(wid)
            m["breaks"].pop(wid, None)
    m["words"] = [w for w in m["words"] if w["id"] not in gone]
    return m
