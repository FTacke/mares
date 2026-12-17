"""File-based revisions of the human curation of one interview (ADR-0038, ``mares-curation-revision/v1``).

Layout, relative to the interview folder (wherever it is: the central store or a working copy)::

    curation/revisions/<id>.json          immutable revisions; never overwritten, never deleted
    curation/bases/<digest>.player.json   the automatic base (player data v2) a revision is bound to
    curation/bases/<digest>.transcript.json   the canonical automatic transcript of that base (central store)
    curation/draft.json                   the editor's autosave (one file, replaced)
    curation/received/                    incoming files kept unchanged (e.g. a v1.2 transcript.corrections.json)

**Revision.** ``{"schema", "interview_id", "revision", "seq", "parent", "base", "by", "saved_at", "kind",
"operations", "integrity"}`` plus, by kind, ``source`` (migration, import, rebase, restore), ``resolves``
(resolve) and ``note``. ``operations`` is the **complete** state of the curation (the operation list of
:mod:`.curation`), not a delta. ``parent`` is ``{"revision", "sha256"}`` of the previous revision or ``null``.
``base`` is ``{"digest"}`` of the automatic transcript (:func:`.curation.digest`).

**Integrity.** ``integrity.payload_sha256`` is the SHA-256 of the canonical JSON (:func:`canonical`) of the
document without ``revision`` and ``integrity``; ``revision`` is ``NNNN_<by>_<first 8 hex>``. The player
computes the same (shared fixtures). A file that does not parse, has another hash or an id that does not
fit is *damaged*: reported, kept, never used.

**Current state.** The single *head*: a valid revision that no valid revision names as parent and no
``resolve`` revision lists in ``resolves``. Two heads = competing states (``divergent``); nothing is
exported until a person resolves it. There is no pointer file that could disagree with the chain.

**Draft.** ``mares-curation-draft/v1`` with ``parent`` (the head it continues), ``base``, ``by``, ``saved_at``,
``operations`` and the same integrity rule (hash of everything but ``integrity``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import curation

SCHEMA = "mares-curation-revision/v1"
DRAFT_SCHEMA = "mares-curation-draft/v1"
DIR = "curation"
REVISIONS = "revisions"
BASES = "bases"
DRAFT = "draft.json"
RECEIVED = "received"
KINDS = ("edit", "migration", "import", "rebase", "restore", "resolve")
SYSTEM = "MARES"  # `by` of revisions made by the software itself (rebase), never a person's initials
_REV = re.compile(r"^(\d{4})_([A-Za-z0-9]{1,12})_([0-9a-f]{8})$")


class RevisionError(RuntimeError):
    pass


# -- canonical form and identity -----------------------------------------------------------------

def _plain(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def canonical(value: Any) -> bytes:
    """Canonical JSON: sorted keys, no spaces, UTF-8, integral floats as integers (as JavaScript writes them)."""
    return json.dumps(_plain(value), sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _stored(value: Any) -> bytes:
    """A base as kept: sorted keys, numbers exactly as Python reads them (the digest depends on their form)."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def payload_sha256(doc: dict[str, Any]) -> str:
    return hashlib.sha256(canonical({k: v for k, v in doc.items() if k not in ("revision", "integrity")})).hexdigest()


def initials(by: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]", "", by or "")[:12]
    return slug or "X"


def make_revision(interview_id: str, *, seq: int, parent: dict[str, Any] | None, base_digest: str, by: str, kind: str,
                  operations: list[dict[str, Any]], saved_at: str, source: dict[str, Any] | None = None,
                  resolves: list[str] | None = None, note: str | None = None) -> dict[str, Any]:
    if kind not in KINDS:
        raise RevisionError(f"unknown revision kind {kind!r}")
    doc: dict[str, Any] = {
        "schema": SCHEMA, "interview_id": interview_id, "seq": seq,
        "parent": {"revision": parent["revision"], "sha256": parent["integrity"]["payload_sha256"]} if parent else None,
        "base": {"digest": base_digest}, "by": by, "saved_at": saved_at, "kind": kind, "operations": operations}
    if source is not None:
        doc["source"] = source
    if resolves:
        doc["resolves"] = sorted(resolves)
    if note:
        doc["note"] = note
    sha = payload_sha256(doc)
    return {"revision": f"{seq:04d}_{initials(by)}_{sha[:8]}", **doc, "integrity": {"payload_sha256": sha}}


def as_corrections(doc: dict[str, Any]) -> dict[str, Any]:
    """The operation list of a revision or draft in the form :func:`.curation.apply` takes."""
    return {"schema": curation.SCHEMA, "interview_id": doc["interview_id"], "base": dict(doc["base"]), "operations": doc["operations"]}


def check(doc: Any, *, interview_id: str | None = None, draft: bool = False) -> list[str]:
    """Problems of a revision (or draft) document; empty when it is valid and intact."""
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    problems = []
    if doc.get("schema") != (DRAFT_SCHEMA if draft else SCHEMA):
        return [f"schema is not {DRAFT_SCHEMA if draft else SCHEMA}"]
    integrity = doc.get("integrity")
    if not isinstance(integrity, dict) or integrity.get("payload_sha256") != payload_sha256(doc):
        problems.append("integrity check failed (changed or incomplete)")
    if interview_id is not None and doc.get("interview_id") != interview_id:
        problems.append(f"belongs to interview {doc.get('interview_id')!r}")
    base = doc.get("base")
    if not isinstance(base, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(base.get("digest", ""))):
        problems.append("base.digest missing")
    if not draft:
        m = _REV.match(str(doc.get("revision", "")))
        if not m or int(m.group(1)) != doc.get("seq") or m.group(2) != initials(str(doc.get("by", ""))) \
                or (isinstance(integrity, dict) and m.group(3) != str(integrity.get("payload_sha256", ""))[:8]):
            problems.append("revision id does not fit its content")
        if doc.get("kind") not in KINDS:
            problems.append("unknown kind")
        parent = doc.get("parent")
        if parent is not None and not (isinstance(parent, dict) and _REV.match(str(parent.get("revision", "")))
                                       and re.fullmatch(r"[0-9a-f]{64}", str(parent.get("sha256", "")))):
            problems.append("parent must be null or {revision, sha256}")
    if not isinstance(doc.get("by"), str) or not doc.get("by"):
        problems.append("by missing")
    try:
        curation.validate(as_corrections(doc))
    except (curation.CurationError, KeyError, TypeError) as e:
        problems.append(f"operations: {e}")
    return problems


# -- the store of one interview folder -----------------------------------------------------------

@dataclass
class State:
    revisions: dict[str, dict[str, Any]] = field(default_factory=dict)
    damaged: list[dict[str, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    heads: list[str] = field(default_factory=list)
    draft: dict[str, Any] | None = None
    draft_problem: str | None = None

    @property
    def head(self) -> dict[str, Any] | None:
        return self.revisions[self.heads[0]] if len(self.heads) == 1 else None

    @property
    def divergent(self) -> bool:
        return len(self.heads) > 1

    def chain(self, rev: str) -> list[str]:
        out = []
        while rev and rev in self.revisions and rev not in out:
            out.append(rev)
            parent = self.revisions[rev].get("parent")
            rev = parent["revision"] if parent else None
        return out


def _read_only(path: Path) -> None:
    path.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)


class Store:
    """The ``curation/`` folder of one interview folder."""

    def __init__(self, folder: Path, interview_id: str) -> None:
        self.folder = Path(folder)
        self.interview_id = interview_id
        self.root = self.folder / DIR

    # -- reading
    def scan(self) -> State:
        state = State()
        rdir = self.root / REVISIONS
        for path in sorted(rdir.glob("*.json")) if rdir.is_dir() else []:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                state.damaged.append({"file": path.name, "reason": f"unreadable ({type(e).__name__})"})
                continue
            problems = check(doc, interview_id=self.interview_id)
            if not problems and path.stem != doc["revision"]:
                problems.append("file name does not match the revision id")
            if problems:
                state.damaged.append({"file": path.name, "reason": "; ".join(problems)})
                continue
            state.revisions[doc["revision"]] = doc
        named, resolved = set(), set()
        for rid, doc in state.revisions.items():
            parent = doc.get("parent")
            if parent:
                named.add(parent["revision"])
                pdoc = state.revisions.get(parent["revision"])
                if pdoc is None:
                    state.problems.append(f"{rid}: previous revision {parent['revision']} is missing")
                elif pdoc["integrity"]["payload_sha256"] != parent["sha256"]:
                    state.problems.append(f"{rid}: previous revision {parent['revision']} has another content")
            resolved.update(doc.get("resolves", []))
        state.heads = sorted(r for r in state.revisions if r not in named and r not in resolved)
        draft_path = self.root / DRAFT
        if draft_path.is_file():
            try:
                draft = json.loads(draft_path.read_text(encoding="utf-8"))
                problems = check(draft, interview_id=self.interview_id, draft=True)
            except (UnicodeDecodeError, json.JSONDecodeError):
                draft, problems = None, ["unreadable"]
            if problems:
                state.draft_problem = "; ".join(problems)
            else:
                state.draft = draft
        return state

    def base_player(self, digest: str) -> dict[str, Any] | None:
        path = self.root / BASES / f"{digest}.player.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def base_transcript(self, digest: str) -> dict[str, Any] | None:
        path = self.root / BASES / f"{digest}.transcript.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def base_model(self, digest: str) -> dict[str, Any] | None:
        t = self.base_transcript(digest)
        if t is not None:
            return curation.model_from_transcript(t)
        p = self.base_player(digest)
        return curation.model_from_player(p) if p is not None else None

    # -- writing (never overwrites)
    def _write_new(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() == data:
                return
            raise RevisionError(f"{path.name} exists with other content; nothing is overwritten")
        tmp = path.with_name(f".{path.name}.partial")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():  # appeared meanwhile
            tmp.unlink()
            raise RevisionError(f"{path.name} appeared while writing; nothing is overwritten")
        os.replace(tmp, path)
        if path.read_bytes() != data:
            raise RevisionError(f"{path.name} does not read back as written")

    def write_revision(self, doc: dict[str, Any]) -> Path:
        problems = check(doc, interview_id=self.interview_id)
        if problems:
            raise RevisionError("; ".join(problems))
        path = self.root / REVISIONS / f"{doc['revision']}.json"
        self._write_new(path, json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8") + b"\n")
        if check(json.loads(path.read_text(encoding="utf-8")), interview_id=self.interview_id):
            raise RevisionError(f"{path.name} does not verify after writing")
        return path

    def _keep_base_file(self, path: Path, text: str, digest: str, digest_of: Any) -> None:
        """A base is written once per digest. A file already there with the same model stays as it is, even if
        parts outside the model differ (e.g. the review list); one with another model is an error."""
        if path.is_file():
            try:
                same = digest_of(json.loads(path.read_text(encoding="utf-8"))) == digest
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise RevisionError(f"{path.name} exists and cannot be read; nothing is overwritten") from exc
            if not same:
                raise RevisionError(f"{path.name} exists with another base; nothing is overwritten")
            return
        self._write_new(path, text)

    def write_base(self, *, player_data: dict[str, Any] | None = None, transcript: dict[str, Any] | None = None) -> str:
        """Keep the automatic base a revision is bound to (written once per digest, never replaced)."""
        digest = None
        if transcript is not None:
            digest = curation.digest(curation.model_from_transcript(transcript))
            self._keep_base_file(self.root / BASES / f"{digest}.transcript.json", _stored(transcript), digest,
                                 lambda doc: curation.digest(curation.model_from_transcript(doc)))
        if player_data is not None:
            d = curation.digest(curation.model_from_player(player_data))
            if digest is not None and d != digest:
                raise RevisionError("player data and transcript of a base disagree")
            digest = d
            if player_data.get("base") != digest:
                raise RevisionError("player data names another base")
            self._keep_base_file(self.root / BASES / f"{digest}.player.json", _stored(player_data), digest,
                                 lambda doc: curation.digest(curation.model_from_player(doc)))
        if digest is None:
            raise ValueError("nothing to keep")
        return digest

    def receive(self, source: Path) -> tuple[Path, str]:
        """Keep an incoming file unchanged in ``received/`` (name: modification time, hash, original name)."""
        data = Path(source).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        rdir = self.root / RECEIVED
        for existing in rdir.glob(f"*_{sha[:12]}_*") if rdir.is_dir() else []:
            if not existing.name.endswith(".sha256") and existing.read_bytes() == data:
                return existing, sha
        import datetime as _dt

        stamp = _dt.datetime.fromtimestamp(Path(source).stat().st_mtime, _dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
        path = rdir / f"{stamp}_{sha[:12]}_{Path(source).name}"
        self._write_new(path, data)
        (rdir / f"{path.name}.sha256").write_text(f"{sha}  {path.name}\n", encoding="ascii")
        _read_only(path)
        return path, sha

    # -- committing
    def commit(self, *, by: str, kind: str, operations: list[dict[str, Any]], base_digest: str, saved_at: str,
               expected_head: str | None | bool = False, parent: str | None | bool = False, source: dict[str, Any] | None = None,
               resolves: list[str] | None = None, note: str | None = None, allow_conflicts: bool = False) -> dict[str, Any]:
        """Write a new revision after checking it. ``expected_head`` (the head the caller started from; ``False`` =
        do not check) guards against stale states; ``parent`` defaults to the current head."""
        state = self.scan()
        if state.problems:
            raise RevisionError("the revision chain has problems: " + "; ".join(state.problems))
        if expected_head is not False and (state.heads != ([expected_head] if expected_head else [])):
            raise RevisionError(f"the curation changed since it was opened (now: {', '.join(state.heads) or 'none'}); "
                                "nothing was written")
        if parent is False:
            if state.divergent and kind != "resolve":
                raise RevisionError(f"competing states {', '.join(state.heads)}: resolve first (curate resolve)")
            parent_doc = state.head
        else:
            parent_doc = state.revisions[parent] if parent else None
        model = self.base_model(base_digest)
        if model is None:
            raise RevisionError(f"the automatic base {base_digest[:12]} is not kept in curation/bases/")
        _m, result = curation.apply(model, {"schema": curation.SCHEMA, "interview_id": self.interview_id,
                                            "base": {"digest": base_digest}, "operations": operations})
        if result["conflicts"] and not allow_conflicts:
            raise RevisionError(f"{len(result['conflicts'])} operation(s) do not fit the base: "
                                + "; ".join(f"{c['id']} {c['reason']}" for c in result["conflicts"][:5]))
        doc = make_revision(self.interview_id, seq=(parent_doc["seq"] + 1) if parent_doc else 1, parent=parent_doc,
                            base_digest=base_digest, by=by, kind=kind, operations=operations, saved_at=saved_at,
                            source=source, resolves=resolves, note=note)
        self.write_revision(doc)
        return doc


# -- migration of a v1.2 corrections file --------------------------------------------------------

def migrate_legacy(store: Store, legacy: Path, *, base_transcript: dict[str, Any] | None, base_player: dict[str, Any] | None,
                   by: str, at: str) -> dict[str, Any]:
    """Take a ``transcript.corrections.json`` (ADR-0037) into the revisions without changing it.

    The file is kept unchanged in ``received/``. Its operations, persons and times are kept as they are;
    the revision carries the file's ``editor`` and ``saved_at``. With no revision yet it becomes the
    first revision (``migration``); otherwise it becomes a separate root (``import``) and is reported as a
    competing state -- it is never laid over newer work. A file already migrated is not taken twice.
    """
    received, sha = store.receive(legacy)
    doc = json.loads(Path(legacy).read_text(encoding="utf-8"))
    curation.validate(doc)
    if doc["interview_id"] != store.interview_id:
        raise RevisionError(f"{legacy.name} belongs to {doc['interview_id']!r}")
    state = store.scan()
    for rev in state.revisions.values():
        if (rev.get("source") or {}).get("sha256") == sha:
            return {"status": "already migrated", "revision": rev["revision"], "received": received.name}
    digest = doc["base"]["digest"]
    if store.base_model(digest) is None:
        if base_transcript is not None and curation.digest(curation.model_from_transcript(base_transcript)) == digest:
            store.write_base(transcript=base_transcript, player_data=base_player)
        else:
            raise RevisionError(f"the automatic base {digest[:12]} of {legacy.name} is not available; nothing was migrated")
    editors = sorted({op["by"] for op in doc["operations"]})
    person = doc.get("editor") or (editors[0] if len(editors) == 1 else by)
    source = {"file": legacy.name, "sha256": sha, "schema": doc["schema"], "received": received.name,
              "saved_at": doc.get("saved_at"), "editor": doc.get("editor"), "imported": doc.get("imported"),
              "migrated_by": by, "migrated_at": at}
    first = not state.revisions
    rev = store.commit(by=person, kind="migration" if first else "import", operations=doc["operations"], base_digest=digest,
                       saved_at=doc.get("saved_at") or at, parent=None, source=source, allow_conflicts=True)
    return {"status": "migrated" if first else "imported as competing state", "revision": rev["revision"], "received": received.name}


# -- carrying a revision over to a new automatic base --------------------------------------------

def _ids_of(op: dict[str, Any]) -> list[str]:
    ids = list(op.get("words") or [])
    ids += [op[k] for k in ("word", "before", "after") if op.get(k)]
    return ids


def rebase(old_model: dict[str, Any], new_model: dict[str, Any], operations: list[dict[str, Any]], applied: list[dict[str, Any]],
           *, interview_id: str, old_digest: str, new_digest: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Translate the operations of a revision from ``old_model`` to ``new_model`` when the new base is the
    normalisation (``applied`` from ``provenance.normalization``) of the old one -- proven, not assumed.

    Returns ``(operations, log)``; raises :class:`RevisionError` when the bases are not related this way or
    an operation cannot be carried over unchanged in meaning (``log["conflicts"]`` names them).
    """
    from . import normalize

    flag = curation.FLAGS["normalized"]
    old_ids = {w["id"]: w for w in old_model["words"]}
    todo = [a for a in applied if not (old_ids.get(a["id"], {}).get("flags", 0) & flag and not any(i in old_ids for i in a["absorbed"]))]
    try:
        derived = normalize.transform_model(old_model, todo, flag)
    except KeyError as e:
        raise RevisionError(f"the new base is not the normalisation of the old one ({e})") from e
    if curation.digest(derived) != new_digest:
        raise RevisionError("the new base is not the normalisation of the old one (digest differs); "
                            "corrections are not carried over by equal word ids alone")
    groups = {a["id"]: [a["id"], *a["absorbed"]] for a in todo if a["absorbed"]}
    member = {i: k for k, ids in groups.items() for i in ids}
    deleted: dict[str, set[str]] = {k: set() for k in groups}
    out, conflicts, merged = [], [], []
    for op in operations:
        touched = [i for i in _ids_of(op) if i in member]
        if not touched:
            out.append(op)
            continue
        kind = op["op"]
        if kind == "delete":
            rest = [(w, p) for w, p in zip(op["words"], op["prev"]) if w not in member]
            for w in op["words"]:
                if w in member:
                    deleted[member[w]].add(w)
            done = [k for k in {member[w] for w in op["words"] if w in member} if deleted[k] == set(groups[k])]
            keep_ids = [w for w, _ in rest] + done
            if keep_ids:
                prev = [p for _, p in rest] + [next(w for w in new_model["words"] if w["id"] == k)["text"] for k in done]
                out.append({**op, "words": keep_ids, "prev": prev})
            merged.append({"op": op["id"], "groups": sorted({member[w] for w in op["words"] if w in member}), "completed": sorted(done)})
            continue
        if kind == "set_speaker":
            gs = {member[w] for w in touched}
            if all(set(groups[k]) <= set(op["words"]) for k in gs):
                pairs = [(w, p) for w, p in zip(op["words"], op["prev"]) if w not in member or w in groups]
                out.append({**op, "words": [w for w, _ in pairs], "prev": [p for _, p in pairs]})
                continue
        if kind == "insert" and op.get("after") in member and groups[member[op["after"]]][-1] == op["after"]:
            out.append({**op, "after": member[op["after"]]})
            continue
        if kind in ("break", "join") and op.get("before") in groups:
            out.append(op)
            continue
        conflicts.append({"id": op["id"], "op": kind, "reason": "touches words the normalisation joined"})
    partial = [k for k, d in deleted.items() if d and d != set(groups[k])]
    for k in partial:
        conflicts.append({"id": k, "op": "delete", "reason": "only part of a normalised word was deleted"})
    log = {"from_base": old_digest, "to_base": new_digest, "transform": normalize.VERSION, "groups": len(groups),
           "operations": len(operations), "carried": len(out), "merged_deletes": merged, "conflicts": conflicts}
    if conflicts:
        raise RevisionError(f"{len(conflicts)} operation(s) cannot be carried over: "
                            + "; ".join(f"{c['id']} {c['reason']}" for c in conflicts[:5]), ) from None
    # proof: the old revision on the old base, normalised, equals the new revision on the new base
    before, r0 = curation.apply(old_model, {"schema": curation.SCHEMA, "interview_id": interview_id, "base": {"digest": old_digest}, "operations": operations})
    after, r1 = curation.apply(new_model, {"schema": curation.SCHEMA, "interview_id": interview_id, "base": {"digest": new_digest}, "operations": out})
    if r0["conflicts"] or r1["conflicts"]:
        raise RevisionError("the revision does not apply cleanly on one of the bases")
    present = {w["id"] for w in before["words"]}
    still = [a for a in todo if all(i in present for i in [a["id"], *a["absorbed"]])]
    expected = normalize.transform_model(before, still, flag)
    def shape(m: dict[str, Any]) -> Any:
        return ([(w["id"], w["text"], w["start"], w["end"], w["speaker"], w["flags"]) for w in m["words"]],
                curation.turns(m), m["speakers"], m["review"], m["interview_review"])
    if shape(expected) != shape(after):
        raise RevisionError("carrying the revision over would change its result; nothing was written")
    log["proof"] = "normalised(old base + revision) == new base + carried revision"
    return out, log


# -- copying between an interview folder and a working copy ---------------------------------------

def sync(a: Store, b: Store) -> dict[str, Any]:
    """Make both folders hold every valid revision and base of the other. Files are immutable: only
    missing ones are copied; a name with other content is a conflict. Drafts are never copied."""
    copied: list[str] = []
    for src, dst in ((a, b), (b, a)):
        state = src.scan()
        for rid, doc in state.revisions.items():
            path = dst.root / REVISIONS / f"{rid}.json"
            if not path.exists():
                dst.write_revision(doc)
                copied.append(f"{'→' if src is a else '←'} revisions/{rid}.json")
        bdir = src.root / BASES
        for path in sorted(bdir.glob("*.json")) if bdir.is_dir() else []:
            target = dst.root / BASES / path.name
            if not target.exists():
                dst._write_new(target, path.read_bytes())
                copied.append(f"{'→' if src is a else '←'} bases/{path.name}")
            elif target.read_bytes() != path.read_bytes():
                raise RevisionError(f"bases/{path.name} differs between the folders")
        rdir = src.root / RECEIVED
        for path in sorted(rdir.iterdir()) if rdir.is_dir() else []:
            target = dst.root / RECEIVED / path.name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                copied.append(f"{'→' if src is a else '←'} received/{path.name}")
    sa, sb = a.scan(), b.scan()
    return {"copied": copied, "heads": sa.heads, "same": sa.heads == sb.heads and set(sa.revisions) == set(sb.revisions),
            "damaged": {"a": sa.damaged, "b": sb.damaged}}


def resolve_ops(state: State, chosen: str) -> list[dict[str, Any]]:
    return copy.deepcopy(state.revisions[chosen]["operations"])
