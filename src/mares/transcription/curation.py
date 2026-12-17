"""Human curation of a transcript: corrections as versioned operations (ADR-0037).

Automatic results are never edited in place. A person's decisions live in
``transcript.corrections.json`` (:data:`SCHEMA`); the curated transcript
(``transcript.curated.json``) and every export are *derived* from the automatic transcript plus
those decisions. The offline player (editor mode) writes the same file; it applies the operations
with a JavaScript port of :func:`apply`, and shared synthetic fixtures check that both give the same
result (``examples/synthetic/curation/``).

**Edit model.** Both sides first reduce a transcript to the same model:

* ``speakers`` -- key -> ``{"label", "status"}``; the key is the technical id of a person
  (``SPEAKER_00``) or one a person added (``M1``…); unassigned words have speaker ``null`` (UNK);
* ``words`` -- in order, each ``{"id", "text", "start", "end", "timed", "speaker"}`` plus the marks
  ``flags`` (see :data:`FLAGS`) and, for words without own times, an optional ``span``
  (``[start, end]``, a coarse interval -- never highlighted as a word time);
* ``breaks`` -- word id -> kind of the boundary *before* that word: ``auto`` (a reading split of the
  automatic transcript), ``paragraph`` or ``turn`` (set by a person);
* ``joins`` -- word ids before which a person removed a boundary.

Turns are derived: a new turn starts at a change of speaker -- always -- or at a break that is not
joined. ``continues`` marks a turn of the same speaker as the one before (a reading split, not a
change of speaker). When a speaker correction makes two neighbouring turns the same person, the
boundary between them disappears unless a person set it (``paragraph``/``turn``).

**Binding.** The file names the interview and the *base digest* (:func:`digest`) of the automatic
transcript it was made on. Every operation also records the state it expects (``prev``). When the
base changed, each operation is applied only if the words it names still exist with that state;
otherwise it is a *conflict*: reported, not applied, never moved to other words, and the file is
kept as it is. A conflict is resolved by a person (in the editor, an operation can be dropped
explicitly).

Only ids, labels and the corrected text go into the file; no audio, no provenance.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

SCHEMA = "mares-transcript-corrections/v1"
# v1.2 kept the operations in one file next to the transcript; since v1.3 they live in revisions
# (:mod:`.revisions`). The name stays known for the migration of such files.
FILE = "transcript.corrections.json"
CURATED = "transcript.curated.json"
AUTO_PLAYER = "transcript.auto.player.json"  # v1.2 only; replaced by curation/bases/ (ADR-0038)
OPS = ("set_speaker", "break", "join", "text", "delete", "insert", "split_word", "merge_words", "replace", "mark",
       "speaker_label", "speaker_confirm", "speaker_add", "review", "interview_review")
MARKS = ("uncertain", "reception", "content")
# an annotation token (ADR-0038 §5): not a spoken word, text in square brackets
ANNOTATION = re.compile(r"^\[[^\[\]\n\r\t]{1,40}\]\Z")
ANNOTATIONS = ("[inaudible]", "[pausa]", "[risas]", "[llanto]", "[tos]", "[suspiro]", "[ruido]")  # offered by the editor
# reading view (Lectura): what may count as a pure reception signal (ADR-0038 §6)
RECEPTION = frozenset({"mhm", "ajá", "aja", "sí", "si", "ya", "vale", "claro", "ok", "okey", "ah", "aha"})
RECEPTION_MAX_TOKENS = 3
BREAK_KINDS = ("paragraph", "turn")
REVIEW_STATES = ("checked", "accepted", "open")
INTERVIEW_REVIEW = ("unreviewed", "in_review", "reviewed")
# word marks (bit flags, also in the player data): 1 speaker reconstructed from context, 2 speaker
# set by a person, 4 text changed by a person, 8 inserted by a person, 16 inserted by the automatic
# ASR repair; since v1.3 (ADR-0038) 32 uncertain, 64 annotation, 128 normalised (mares-normalize), 256 marked as a
# reception signal, 512 marked as content (both by a person, for the reading view)
FLAGS = {"reconstructed": 1, "manual_speaker": 2, "edited": 4, "manual_word": 8, "asr_repair": 16,
         "uncertain": 32, "annotation": 64, "normalized": 128, "reception": 256, "content": 512}
MARK_FLAGS = {"uncertain": 32, "reception": 256, "content": 512}
_ID = re.compile(r"^[A-Za-z0-9_.:@-]{1,64}\Z")  # \Z: no trailing newline
MAX_TEXT = 200


class CurationError(ValueError):
    pass


# -- model ---------------------------------------------------------------------------------------

def model_from_transcript(doc: dict[str, Any]) -> dict[str, Any]:
    """Edit model of a canonical transcript (v1 or v2)."""
    v2 = doc.get("schema", "").endswith("/v2")
    speakers = {sid: {"label": e["label"], "status": e.get("status", "provisional")}
                for sid, e in sorted(doc["speakers"].items()) if not v2 or e.get("role") == "main"}
    words = []
    for w in doc["words"]:
        # a curated transcript keeps the marks a person's decision would otherwise hide: the automatic attribution
        # under a manual speaker (``attribution_auto``) and a changed text (``edited``)
        flags = (FLAGS["reconstructed"] if "reconstructed" in (w.get("attribution"), w.get("attribution_auto")) else 0) \
            | (FLAGS["edited"] if w.get("edited") else 0) \
            | (FLAGS["asr_repair"] if w.get("origin", "asr") not in ("asr", "manual") else 0) \
            | (FLAGS["manual_speaker"] if w.get("attribution") == "manual" or w.get("rule") == "manual" else 0) \
            | (FLAGS["manual_word"] if w.get("origin") == "manual" else 0) \
            | (FLAGS["uncertain"] if w.get("uncertain") else 0) \
            | (FLAGS["annotation"] if w.get("kind") == "annotation" else 0) \
            | (FLAGS["normalized"] if w.get("norm") else 0) \
            | (FLAGS["reception"] if w.get("reading") == "reception" else 0) \
            | (FLAGS["content"] if w.get("reading") == "content" else 0)
        words.append({"id": w["id"], "text": w["text"], "start": w["start"], "end": w["end"], "timed": bool(w["timed"]),
                      "speaker": w["speaker"], "flags": flags,
                      **({"span": list(w["span"])} if w.get("span") else {}),
                      **({"replaces": list(w["replaces"])} if w.get("replaces") else {})})
    breaks = {t["word_ids"][0]: "auto" for t in doc["turns"] if t["continues"]}
    return {"speakers": speakers, "words": words, "breaks": breaks, "joins": [], "review": {}, "interview_review": None}


def model_from_player(data: dict[str, Any]) -> dict[str, Any]:
    """Edit model of a portable ``transcript.player.json`` (v2); equal to :func:`model_from_transcript` of its source."""
    if data.get("schema") != "mares-player-transcript/v2":
        raise CurationError("editing needs player data v2 (with word ids)")
    speakers = {k: {"label": v["name"], "status": "confirmed" if v.get("confirmed") else "provisional"}
                for k, v in sorted(data["speakers"].items()) if k != "UNK"}
    words, breaks = [], {}
    for turn in data["turns"]:
        for i, entry in enumerate(turn["w"]):
            text, start, end, flags, wid = entry[:5]
            if i == 0 and turn["c"]:
                breaks[wid] = "auto"
            words.append({"id": wid, "text": text, "start": start, "end": end, "timed": start is not None,
                          "speaker": turn["k"], "flags": flags, **({"span": list(entry[5])} if len(entry) > 5 and entry[5] else {})})
    return {"speakers": speakers, "words": words, "breaks": breaks, "joins": [], "review": {}, "interview_review": None}


def digest(model: dict[str, Any]) -> str:
    """Identity of an automatic transcript for binding corrections: words, speakers per word, reading splits."""
    payload = {"speakers": sorted(model["speakers"]),
               "words": [[w["id"], w["text"], w["start"], w["end"], w["speaker"]] for w in model["words"]],
               "breaks": sorted(k for k, v in model["breaks"].items() if v == "auto")}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def turns(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Derived turns: ``{"speaker", "word_ids", "continues", "kind"}`` (kind of the boundary that opened it)."""
    out: list[dict[str, Any]] = []
    joins = set(model["joins"])
    prev = None
    for w in model["words"]:
        kind = None
        if prev is None:
            kind = "start"
        elif w["speaker"] != prev["speaker"]:
            kind = "speaker"
        elif w["id"] in model["breaks"] and w["id"] not in joins:
            kind = model["breaks"][w["id"]]
        if kind:
            out.append({"speaker": w["speaker"], "word_ids": [w["id"]], "continues": kind not in ("start", "speaker"), "kind": kind})
        else:
            out[-1]["word_ids"].append(w["id"])
        prev = w
    return out


# -- validation ----------------------------------------------------------------------------------

def _need(cond: bool, problems: list[str], message: str) -> None:
    if not cond:
        problems.append(message)


def _text_ok(value: Any) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_TEXT and value == value.strip() and not any(ch in value for ch in "\n\r\t")


def _token_ok(token: dict[str, Any]) -> bool:
    """A new word or annotation token: one line of text; an annotation is ``[…]``, a word is not."""
    kind = token.get("kind", "word")
    if kind == "annotation":
        return isinstance(token.get("text"), str) and bool(ANNOTATION.match(token["text"]))
    return kind == "word" and _text_ok(token.get("text")) and not ANNOTATION.match(token["text"])


def replace_case(words: list[str], new: list[dict[str, Any]]) -> str:
    """How a replacement keeps times: ``each`` (word for word), ``one`` (several words -> one) or
    ``span`` (new tokens without own times, the interval of the replaced words as ``span``)."""
    if any(t.get("kind") == "annotation" for t in new):
        return "span"
    if len(new) == len(words):
        return "each"
    if len(new) == 1:
        return "one"
    return "span"


def validate(doc: Any) -> None:
    """Shape of a corrections file; raises :class:`CurationError` listing every problem."""
    problems: list[str] = []
    if not isinstance(doc, dict):
        raise CurationError("a corrections file is a JSON object")
    _need(doc.get("schema") == SCHEMA, problems, f"schema must be {SCHEMA}")
    _need(isinstance(doc.get("interview_id"), str) and bool(_ID.match(doc.get("interview_id") or "")), problems, "interview_id")
    base = doc.get("base")
    _need(isinstance(base, dict) and isinstance(base.get("digest"), str) and re.fullmatch(r"[0-9a-f]{64}", base.get("digest", "")) is not None,
          problems, "base.digest must be a sha256")
    ops = doc.get("operations")
    _need(isinstance(ops, list), problems, "operations must be a list")
    seen: set[str] = set()
    for k, op in enumerate(ops if isinstance(ops, list) else []):
        where = f"operation {k + 1}"
        if not isinstance(op, dict):
            problems.append(f"{where}: not an object")
            continue
        oid, kind = op.get("id"), op.get("op")
        _need(isinstance(oid, str) and bool(_ID.match(oid or "")) and oid not in seen, problems, f"{where}: id missing, invalid or repeated")
        seen.add(oid if isinstance(oid, str) else "")
        _need(kind in OPS, problems, f"{where}: unknown op {kind!r}")
        _need(isinstance(op.get("by"), str) and 0 < len(op.get("by", "")) <= 40, problems, f"{where}: by (initials) missing")
        ids = op.get("words")
        if kind in ("set_speaker", "delete", "merge_words"):
            _need(isinstance(ids, list) and ids and all(isinstance(i, str) and _ID.match(i) for i in ids)
                  and len(ids) == len(set(ids)), problems, f"{where}: words must be a list of word ids")
            _need(isinstance(op.get("prev"), list) and isinstance(ids, list) and len(op.get("prev")) == len(ids), problems,
                  f"{where}: prev must give the expected state of every word")
        if kind == "set_speaker":
            _need("speaker" in op and (op["speaker"] is None or (isinstance(op["speaker"], str) and _ID.match(op["speaker"]))), problems,
                  f"{where}: speaker (a key, or null for UNK)")
        if kind in ("break", "join"):
            _need(isinstance(op.get("before"), str) and bool(_ID.match(op.get("before", ""))), problems, f"{where}: before")
        if kind == "break":
            _need(op.get("kind") in BREAK_KINDS, problems, f"{where}: kind must be one of {BREAK_KINDS}")
        if kind in ("text", "split_word"):
            _need(isinstance(op.get("word"), str) and bool(_ID.match(op.get("word", ""))), problems, f"{where}: word")
            _need(isinstance(op.get("prev"), str), problems, f"{where}: prev text")
        if kind in ("text", "merge_words"):
            _need(_text_ok(op.get("text")), problems, f"{where}: text must be one line of 1-{MAX_TEXT} characters")
        if kind == "split_word":
            texts = op.get("texts")
            _need(isinstance(texts, list) and 2 <= len(texts) <= 10 and all(_text_ok(t) for t in texts), problems, f"{where}: texts")
        if kind == "insert":
            ws = op.get("new")
            _need("after" in op and (op["after"] is None or (isinstance(op["after"], str) and _ID.match(op["after"]))), problems,
                  f"{where}: after (a word id, or null for the beginning)")
            _need(isinstance(ws, list) and 0 < len(ws) <= 200 and all(isinstance(w, dict) and isinstance(w.get("id"), str)
                                                                       and re.fullmatch(r"m[0-9A-Za-z_.-]{1,40}", w["id"]) and _token_ok(w)
                                                                       for w in ws) and len({w["id"] for w in ws}) == len(ws), problems,
                  f"{where}: new words need distinct ids m… and text")
            span = op.get("span")
            _need(span is None or (isinstance(span, list) and len(span) == 2 and all(isinstance(x, (int, float)) for x in span)
                                   and 0 <= span[0] <= span[1]), problems, f"{where}: span must be [start, end] or null")
        if kind in ("speaker_label", "speaker_add"):
            _need(isinstance(op.get("speaker"), str) and bool(_ID.match(op.get("speaker", ""))), problems, f"{where}: speaker")
            _need(isinstance(op.get("label"), str) and re.fullmatch(r"[A-Za-z0-9_ÁÉÍÓÚÑáéíóúñ .-]{1,32}", op.get("label", "")) is not None,
                  problems, f"{where}: label")
        if kind == "replace":
            ws, prev, new = op.get("words"), op.get("prev"), op.get("new")
            ok = (isinstance(ws, list) and 0 < len(ws) <= 200 and all(isinstance(i, str) and _ID.match(i) for i in ws)
                  and len(ws) == len(set(ws)) and isinstance(prev, list) and len(prev) == len(ws) and all(isinstance(t, str) for t in prev)
                  and isinstance(new, list) and 0 < len(new) <= 200 and all(isinstance(t, dict) and isinstance(t.get("id"), str) and _token_ok(t) for t in new)
                  and len({t["id"] for t in new}) == len(new))
            _need(ok, problems, f"{where}: replace needs words, prev (their texts) and new tokens with id and text")
            if ok:
                case = replace_case(ws, new)
                if case == "each":
                    _need([t["id"] for t in new] == ws, problems, f"{where}: a word-for-word replacement keeps the word ids")
                elif case == "one":
                    _need(new[0]["id"] == ws[0], problems, f"{where}: a replacement by one word keeps the id of the first")
                else:
                    _need(all(re.fullmatch(r"m[0-9A-Za-z_.-]{1,40}", t["id"]) for t in new), problems, f"{where}: new tokens need ids m…")
        if kind == "mark":
            ws, prev = op.get("words"), op.get("prev")
            _need(isinstance(ws, list) and ws and all(isinstance(i, str) and _ID.match(i) for i in ws) and len(ws) == len(set(ws))
                  and isinstance(prev, list) and len(prev) == len(ws) and all(isinstance(b, bool) for b in prev), problems,
                  f"{where}: mark needs words and prev (their current state)")
            _need(op.get("mark") in MARKS and isinstance(op.get("value"), bool), problems, f"{where}: mark must be one of {MARKS} with value true/false")
        if kind == "speaker_confirm":
            _need(isinstance(op.get("speaker"), str), problems, f"{where}: speaker")
        if kind == "review":
            _need(isinstance(op.get("target"), str) and bool(_ID.match(op.get("target", ""))), problems, f"{where}: target")
            _need(op.get("status") in REVIEW_STATES, problems, f"{where}: status")
        if kind == "interview_review":
            _need(op.get("status") in INTERVIEW_REVIEW, problems, f"{where}: status")
    if problems:
        raise CurationError("; ".join(problems[:20]) + (f" (+{len(problems) - 20} more)" if len(problems) > 20 else ""))


# -- application ---------------------------------------------------------------------------------

def _apply_one(m: dict[str, Any], op: dict[str, Any]) -> str | None:
    """Apply ``op`` to ``m`` in place; returns a conflict reason (then ``m`` is unchanged)."""
    index = {w["id"]: i for i, w in enumerate(m["words"])}
    kind = op["op"]

    def words_of(ids: list[str]) -> list[dict[str, Any]] | None:
        return [m["words"][index[i]] for i in ids] if all(i in index for i in ids) else None

    if kind == "set_speaker":
        ws = words_of(op["words"])
        if ws is None:
            return "word not found"
        if [w["speaker"] for w in ws] != op["prev"]:
            return "speaker of a word changed since the correction was made"
        if op["speaker"] is not None and op["speaker"] not in m["speakers"]:
            return "unknown speaker"
        for w in ws:
            w["speaker"] = op["speaker"]
            w["flags"] |= FLAGS["manual_speaker"]
        return None
    if kind == "break":
        if op["before"] not in index:
            return "word not found"
        m["breaks"][op["before"]] = op["kind"]
        if op["before"] in m["joins"]:
            m["joins"].remove(op["before"])
        return None
    if kind == "join":
        i = index.get(op["before"])
        if i is None or i == 0:
            return "word not found"
        if m["words"][i - 1]["speaker"] != m["words"][i]["speaker"]:
            return "the turns have different speakers"
        if op["before"] not in m["joins"]:
            m["joins"].append(op["before"])
        if m["breaks"].get(op["before"]) in BREAK_KINDS:
            del m["breaks"][op["before"]]
        return None
    if kind == "text":
        i = index.get(op["word"])
        if i is None:
            return "word not found"
        w = m["words"][i]
        if w["text"] != op["prev"]:
            return "text of the word changed since the correction was made"
        w["text"] = op["text"]
        w["flags"] |= FLAGS["edited"]
        return None
    if kind == "delete":
        ws = words_of(op["words"])
        if ws is None:
            return "word not found"
        if [w["text"] for w in ws] != op["prev"]:
            return "text of a word changed since the correction was made"
        gone = set(op["words"])
        for wid in op["words"]:  # a boundary before a deleted word moves to the next remaining word
            kind_before = m["breaks"].pop(wid, None)
            j = index[wid] + 1
            while j < len(m["words"]) and m["words"][j]["id"] in gone:
                j += 1
            if kind_before and j < len(m["words"]):
                m["breaks"].setdefault(m["words"][j]["id"], kind_before)
            if wid in m["joins"]:
                m["joins"].remove(wid)
        m["words"] = [w for w in m["words"] if w["id"] not in gone]
        return None
    if kind == "insert":
        new_ids = [w["id"] for w in op["new"]]
        if any(i in index for i in new_ids):
            return "inserted word id already exists"
        if op["after"] is not None and op["after"] not in index:
            return "word not found"
        at = 0 if op["after"] is None else index[op["after"]] + 1
        neighbour = m["words"][at - 1] if at > 0 else (m["words"][0] if m["words"] else None)
        speaker = op.get("speaker", neighbour["speaker"] if neighbour else None)
        if speaker is not None and speaker not in m["speakers"]:
            return "unknown speaker"
        new = [{"id": w["id"], "text": w["text"], "start": None, "end": None, "timed": False, "speaker": speaker,
                "flags": FLAGS["manual_word"] | (FLAGS["annotation"] if w.get("kind") == "annotation" else 0),
                **({"span": list(op["span"])} if op.get("span") else {})} for w in op["new"]]
        m["words"][at:at] = new
        return None
    if kind == "split_word":
        i = index.get(op["word"])
        if i is None:
            return "word not found"
        w = m["words"][i]
        if w["text"] != op["prev"]:
            return "text of the word changed since the correction was made"
        span = [w["start"], w["end"]] if w["timed"] else w.get("span")
        parts = [{"id": f"{w['id']}.{k + 1}", "text": text, "start": None, "end": None, "timed": False, "speaker": w["speaker"],
                  "flags": w["flags"] | FLAGS["edited"], **({"span": span} if span else {})} for k, text in enumerate(op["texts"])]
        if any(p["id"] in index for p in parts):
            return "split word id already exists"
        if w["id"] in m["breaks"]:
            m["breaks"][parts[0]["id"]] = m["breaks"].pop(w["id"])
        m["words"][i:i + 1] = parts
        return None
    if kind == "merge_words":
        ws = words_of(op["words"])
        if ws is None:
            return "word not found"
        positions = [index[i] for i in op["words"]]
        if positions != list(range(positions[0], positions[0] + len(positions))):
            return "words to merge are not neighbours"
        if [w["text"] for w in ws] != op["prev"]:
            return "text of a word changed since the correction was made"
        if len({w["speaker"] for w in ws}) != 1:
            return "words to merge have different speakers"
        first, last = ws[0], ws[-1]
        timed = first["timed"] and last["timed"]
        merged = {**first, "text": op["text"], "start": first["start"] if timed else None, "end": last["end"] if timed else None,
                  "timed": timed, "flags": first["flags"] | FLAGS["edited"]}
        for w in ws[1:]:
            m["breaks"].pop(w["id"], None)
        m["words"][positions[0]:positions[-1] + 1] = [merged]
        return None
    if kind == "replace":
        ws = words_of(op["words"])
        if ws is None:
            return "word not found"
        positions = [index[i] for i in op["words"]]
        if positions != list(range(positions[0], positions[0] + len(positions))):
            return "words to replace are not neighbours"
        if [w["text"] for w in ws] != op["prev"]:
            return "text of a word changed since the correction was made"
        if len({w["speaker"] for w in ws}) != 1:
            return "words to replace belong to different speakers"
        case = replace_case(op["words"], op["new"])
        if case == "each":
            for w, t in zip(ws, op["new"]):
                if w["text"] != t["text"]:
                    w["text"] = t["text"]
                    w["flags"] |= FLAGS["edited"]
            return None
        first, last = ws[0], ws[-1]
        if case == "one":
            timed = first["timed"] and last["timed"]
            merged = {**first, "text": op["new"][0]["text"], "start": first["start"] if timed else None,
                      "end": last["end"] if timed else None, "timed": timed, "flags": first["flags"] | FLAGS["edited"]}
            if not timed:
                merged["span"] = _span_of(ws)
                if merged["span"] is None:
                    del merged["span"]
            for w in ws[1:]:
                m["breaks"].pop(w["id"], None)
                if w["id"] in m["joins"]:
                    m["joins"].remove(w["id"])
            m["words"][positions[0]:positions[-1] + 1] = [merged]
            return None
        new_ids = [t["id"] for t in op["new"]]
        if any(i in index and i not in op["words"] for i in new_ids):
            return "new token id already exists"
        span = _span_of(ws)
        keep = FLAGS["manual_speaker"]  # new tokens are a person's words: no automatic marks carried over
        tokens = [{"id": t["id"], "text": t["text"], "start": None, "end": None, "timed": False, "speaker": first["speaker"],
                   "flags": (first["flags"] & keep) | FLAGS["edited"] | FLAGS["manual_word"]
                   | (FLAGS["annotation"] if t.get("kind") == "annotation" else 0),
                   **({"span": span} if span else {}), "replaces": list(op["words"])} for t in op["new"]]
        kind_before = m["breaks"].pop(first["id"], None)
        for w in ws[1:]:
            m["breaks"].pop(w["id"], None)
        for w in ws:
            if w["id"] in m["joins"]:
                m["joins"].remove(w["id"])
        if kind_before:
            m["breaks"][tokens[0]["id"]] = kind_before
        m["words"][positions[0]:positions[-1] + 1] = tokens
        return None
    if kind == "mark":
        ws = words_of(op["words"])
        if ws is None:
            return "word not found"
        bit = MARK_FLAGS[op["mark"]]
        if [bool(w["flags"] & bit) for w in ws] != op["prev"]:
            return "mark of a word changed since the correction was made"
        other = {"reception": MARK_FLAGS["content"], "content": MARK_FLAGS["reception"]}.get(op["mark"], 0)
        for w in ws:
            if op["value"]:
                w["flags"] = (w["flags"] | bit) & ~other
            else:
                w["flags"] &= ~bit
        return None
    if kind == "speaker_add":
        if op["speaker"] in m["speakers"]:
            return "speaker exists already"
        m["speakers"][op["speaker"]] = {"label": op["label"], "status": "confirmed"}
        return None
    if kind == "speaker_label":
        if op["speaker"] not in m["speakers"]:
            return "unknown speaker"
        m["speakers"][op["speaker"]]["label"] = op["label"]
        return None
    if kind == "speaker_confirm":
        if op["speaker"] not in m["speakers"]:
            return "unknown speaker"
        m["speakers"][op["speaker"]]["status"] = "confirmed"
        return None
    if kind == "review":
        m["review"][op["target"]] = op["status"]
        return None
    if kind == "interview_review":
        m["interview_review"] = op["status"]
        return None
    return f"unknown op {kind}"


def _span_of(ws: list[dict[str, Any]]) -> list[float] | None:
    """The time interval of the words a replacement takes away (own times or their spans)."""
    starts = [w["start"] if w["timed"] else (w.get("span") or [None])[0] for w in ws]
    ends = [w["end"] if w["timed"] else (w.get("span") or [None, None])[1] for w in ws]
    starts, ends = [x for x in starts if x is not None], [x for x in ends if x is not None]
    return [min(starts), max(ends)] if starts and ends else None


def apply(model: dict[str, Any], corrections: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply a corrections file to the edit model of its automatic transcript.

    Returns the curated model and ``{"base_matches", "applied", "conflicts"}``. A conflicting
    operation is skipped and reported; it is never applied to other words.
    """
    validate(corrections)
    m = copy.deepcopy(model)
    applied, conflicts = [], []
    for op in corrections["operations"]:
        reason = _apply_one(m, op)  # checks everything before it changes anything
        if reason is None:
            applied.append(op["id"])
        else:
            conflicts.append({"id": op["id"], "op": op["op"], "reason": reason})
    return m, {"base_matches": corrections["base"]["digest"] == digest(model), "applied": applied, "conflicts": conflicts}


def _bare(text: str) -> str:
    return text.strip().strip("¿¡,.;:!?…\"'“”«»()").lower()


def reading_hidden(model: dict[str, Any]) -> list[bool]:
    """Per derived turn: hidden in the reading view (Lectura)? A pure display filter (ADR-0038 §6).

    A person's mark decides first (``content`` on any word -> shown; ``reception`` on every spoken word ->
    hidden). Otherwise a turn is hidden only when it is clearly a reception signal: 1 to
    :data:`RECEPTION_MAX_TOKENS` spoken words, all in :data:`RECEPTION`, no question mark, between two
    turns of the same other person, and the turn before does not end with a question.
    """
    by_id = {w["id"]: w for w in model["words"]}
    ts = turns(model)
    out = []
    for k, t in enumerate(ts):
        ws = [by_id[i] for i in t["word_ids"]]
        spoken = [w for w in ws if not w["flags"] & FLAGS["annotation"]]
        if any(w["flags"] & FLAGS["content"] for w in ws) or not spoken:
            out.append(False)
            continue
        if all(w["flags"] & FLAGS["reception"] for w in spoken):
            out.append(True)
            continue
        before, after = (ts[k - 1] if k > 0 else None), (ts[k + 1] if k + 1 < len(ts) else None)
        auto = (t["speaker"] is not None and len(spoken) <= RECEPTION_MAX_TOKENS
                and all(_bare(w["text"]) in RECEPTION for w in spoken) and not any("?" in w["text"] for w in spoken)
                and before is not None and after is not None and before["speaker"] == after["speaker"]
                and before["speaker"] not in (None, t["speaker"])
                and "?" not in by_id[before["word_ids"][-1]]["text"])
        out.append(auto)
    return out


def labels_of_lines(model: dict[str, Any]) -> list[tuple[str, str]]:
    """``(label, text)`` per derived turn -- what a reader sees; used to compare player and Python."""
    from .transcript import display

    text = {w["id"]: display({"text": w["text"], "uncertain": bool(w["flags"] & FLAGS["uncertain"]),
                              "kind": "annotation" if w["flags"] & FLAGS["annotation"] else "word"}) for w in model["words"]}
    out = []
    for t in turns(model):
        label = model["speakers"][t["speaker"]]["label"] if t["speaker"] is not None else "UNK"
        out.append((label, " ".join(text[i] for i in t["word_ids"])))
    return out


# -- curated canonical transcript ----------------------------------------------------------------

def to_transcript(auto: dict[str, Any], model: dict[str, Any], corrections: dict[str, Any], result: dict[str, Any],
                  corrections_sha256: str) -> dict[str, Any]:
    """The curated canonical transcript: the automatic one with the applied decisions (same schema)."""
    from .structure import speakers_status
    from .transcript import display
    from .transcript import t as rt

    before = {w["id"]: w for w in auto["words"]}
    words = []
    for w in model["words"]:
        src = before.get(w["id"])
        parent = before.get(w["id"].rsplit(".", 1)[0]) if src is None and "." in w["id"] else None
        if src is not None:
            out = dict(src)
        elif parent is not None:  # a part of a word a person split: keeps the word's origin and evidence
            out = {k: v for k, v in parent.items() if k not in ("edited", "attribution_auto")}
            out.update(id=w["id"], probability=None)
            src = parent
        else:  # inserted by a person
            out = {"id": w["id"], "probability": None, "origin": "manual", "asr_index": -1, "overlap": False,
                   "acoustic_speaker": None, "wsa1": None, "wsa1_speaker": None, "rule": None}
        # the marks round-trip exactly (model_from_transcript): ``rule: manual`` = speaker set by a person
        manual_speaker = bool(w["flags"] & FLAGS["manual_speaker"])
        out.update({"text": w["text"], "start": rt(w["start"]) if w["timed"] else None, "end": rt(w["end"]) if w["timed"] else None,
                    "timed": w["timed"], "speaker": w["speaker"]})
        if w["flags"] & FLAGS["edited"]:
            out["edited"] = True
        for key in ("uncertain", "kind", "reading", "span", "replaces"):
            out.pop(key, None)
        if w["flags"] & FLAGS["uncertain"]:
            out["uncertain"] = True
        if w["flags"] & FLAGS["annotation"]:
            out["kind"] = "annotation"
        if w["flags"] & FLAGS["reception"]:
            out["reading"] = "reception"
        elif w["flags"] & FLAGS["content"]:
            out["reading"] = "content"
        if not w["timed"] and w.get("span"):
            out["span"] = [rt(w["span"][0]), rt(w["span"][1])]
        if w.get("replaces"):
            out["replaces"] = list(w["replaces"])
        if manual_speaker:
            if src is not None and src.get("attribution") == "reconstructed":
                out["attribution_auto"] = "reconstructed"
            out["attribution"] = "manual" if w["speaker"] is not None else "unassigned"
            out["rule"] = "manual"
        elif w["speaker"] is None:
            out["attribution"] = "unassigned"
        elif src is None:  # inserted: belongs to the speaker of its place, not set by a person as such
            out["attribution"] = "assigned"
        elif out["attribution"] == "unassigned":
            out["attribution"] = "assigned"
        words.append(out)
    by_id = {w["id"]: w for w in words}
    speakers = copy.deepcopy(auto["speakers"])
    for key, entry in model["speakers"].items():
        if key not in speakers:
            speakers[key] = {"label": entry["label"], "status": entry["status"], "role": "main", "basis": "added in curation"}
        else:
            speakers[key]["label"], speakers[key]["status"] = entry["label"], entry["status"]
    for entry in speakers.values():  # merged clusters show their person's label
        if entry.get("role") == "merged" and entry.get("merged_into") in speakers:
            entry["label"] = speakers[entry["merged_into"]]["label"]
    out_turns = []
    for k, tr in enumerate(turns(model), 1):
        timed = [by_id[i] for i in tr["word_ids"] if by_id[i]["timed"]]
        out_turns.append({"id": f"t{k:04d}", "speaker": tr["speaker"], "start": timed[0]["start"] if timed else None,
                          "end": max(w["end"] for w in timed) if timed else None,
                          "text": " ".join(display(by_id[i]) for i in tr["word_ids"]), "word_ids": list(tr["word_ids"]),
                          "continues": tr["continues"], "overlap": any(by_id[i]["overlap"] for i in tr["word_ids"]),
                          "uncertain": tr["speaker"] is None})
    used = {w["speaker"] for w in words if w["speaker"] is not None}
    ops = {op["id"]: op for op in corrections["operations"]}
    doc = copy.deepcopy({k: v for k, v in auto.items() if k not in ("words", "turns", "speakers")})
    doc.update({"speakers": dict(sorted(speakers.items())), "turns": out_turns, "words": words,
                "corrections": [{"id": i, "op": ops[i]["op"], "by": ops[i]["by"], "at": ops[i].get("at")} for i in result["applied"]]})
    doc["status"] = {"processing": "curated", "review": model["interview_review"] or auto["status"]["review"],
                     "speakers": speakers_status({k: v for k, v in speakers.items() if k in used})}
    doc["provenance"] = {**auto["provenance"], "curation": {"file": FILE, "sha256": corrections_sha256, "schema": SCHEMA,
                                                            "base_digest": corrections["base"]["digest"], "base_matches": result["base_matches"],
                                                            "applied": len(result["applied"]), "reviews": model["review"]}}
    return doc
