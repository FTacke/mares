"""Per-interview manifest: which stage ran, on what, with which parameters, producing what.

A stage is *current* when

* its recorded parameter digest equals the digest of the parameters the code would use now,
* the content hashes of its inputs equal what the upstream stages recorded (or what the files
  hash to now), and
* every recorded output still exists with the recorded hash.

Anything else is *stale* and is said so with a reason; nothing is treated as valid because a file
happens to exist. Outputs that a re-run would replace are moved to ``superseded/`` first -- a
generative model output cannot be reproduced bit for bit, so it is never silently overwritten.

Locations inside the manifest are POSIX paths relative to the interview folder; the folder itself
is addressed by a :class:`mares.core.refs.StorageRef` elsewhere. No absolute path is stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from mares.core.hashing import sha256_file

MANIFEST_SCHEMA = "mares-narrative-manifest/v1"
MANIFEST_NAME = "manifest.json"
SUPERSEDED_DIR = "superseded"

DONE = "done"
FAILED = "failed"


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def digest(value: Any) -> str:
    """A short, stable digest of a JSON-serialisable value (parameters, configurations)."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".partial")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _rel(path: str) -> str:
    if "\\" in path or path.startswith("/") or ".." in path.split("/") or ":" in path:
        raise ValueError(f"manifest paths are relative POSIX paths inside the interview: {path!r}")
    return path


@dataclass
class StageRecord:
    stage: str
    status: str
    params_digest: str
    inputs: dict[str, str] = field(default_factory=dict)  # name -> sha256 (or digest of an upstream record)
    outputs: dict[str, str] = field(default_factory=dict)  # relative path -> sha256
    started: str = ""
    finished: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "params_digest": self.params_digest,
            "inputs": dict(sorted(self.inputs.items())),
            "outputs": dict(sorted(self.outputs.items())),
            "started": self.started,
            "finished": self.finished,
            "details": self.details,
        }

    @classmethod
    def from_dict(cls, stage: str, data: Mapping[str, Any]) -> "StageRecord":
        return cls(
            stage=stage,
            status=data["status"],
            params_digest=data["params_digest"],
            inputs=dict(data.get("inputs", {})),
            outputs=dict(data.get("outputs", {})),
            started=data.get("started", ""),
            finished=data.get("finished", ""),
            details=dict(data.get("details", {})),
        )


class Manifest:
    """``manifest.json`` of one interview folder."""

    def __init__(self, folder: Path, interview_id: str, data: dict[str, Any] | None = None) -> None:
        self.folder = Path(folder)
        self.interview_id = interview_id
        data = data or {}
        self.meta: dict[str, Any] = dict(data.get("meta", {}))
        self.stages: dict[str, StageRecord] = {
            name: StageRecord.from_dict(name, record) for name, record in data.get("stages", {}).items()
        }
        self.history: list[dict[str, Any]] = list(data.get("history", []))

    @classmethod
    def load(cls, folder: Path, interview_id: str) -> "Manifest":
        path = Path(folder) / MANIFEST_NAME
        if not path.is_file():
            return cls(folder, interview_id)
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema") != MANIFEST_SCHEMA or data.get("interview_id") != interview_id:
            raise ValueError(f"{interview_id}: {MANIFEST_NAME} has another schema or interview id")
        return cls(folder, interview_id, data)

    def save(self) -> None:
        write_json_atomic(
            self.folder / MANIFEST_NAME,
            {
                "schema": MANIFEST_SCHEMA,
                "interview_id": self.interview_id,
                "meta": self.meta,
                "stages": {name: self.stages[name].to_dict() for name in sorted(self.stages)},
                "history": self.history,
            },
        )

    # -- validity ------------------------------------------------------------------------------

    def check(self, stage: str, params_digest: str, inputs: Mapping[str, str]) -> tuple[bool, str]:
        """Whether ``stage`` is current for these parameters and inputs, and why not."""
        record = self.stages.get(stage)
        if record is None:
            return False, "never ran"
        if record.status != DONE:
            return False, f"last run {record.status}"
        if record.params_digest != params_digest:
            return False, "parameters changed"
        if dict(record.inputs) != dict(inputs):
            changed = sorted(set(record.inputs) ^ set(inputs) | {k for k in inputs if record.inputs.get(k) != inputs[k]})
            return False, "inputs changed: " + ", ".join(changed)
        for rel, expected in record.outputs.items():
            path = self.folder / rel
            if not path.is_file():
                return False, f"output missing: {rel}"
            if sha256_file(path) != expected:
                return False, f"output changed on disk: {rel}"
        return True, "current"

    def output_hash(self, stage: str, rel: str) -> str:
        """The recorded hash of an upstream output; a missing stage or output is an error."""
        record = self.stages.get(stage)
        if record is None or record.status != DONE or rel not in record.outputs:
            raise LookupError(f"{self.interview_id}: stage {stage!r} has no recorded output {rel!r}")
        return record.outputs[rel]

    def record(
        self,
        stage: str,
        params_digest: str,
        inputs: Mapping[str, str],
        outputs: Iterable[str],
        *,
        started: str,
        details: Mapping[str, Any] | None = None,
    ) -> StageRecord:
        record = StageRecord(
            stage=stage,
            status=DONE,
            params_digest=params_digest,
            inputs=dict(inputs),
            outputs={_rel(rel): sha256_file(self.folder / rel) for rel in outputs},
            started=started,
            finished=utc_now(),
            details=dict(details or {}),
        )
        self.stages[stage] = record
        self.history.append({"stage": stage, "status": DONE, "at": record.finished, "params_digest": params_digest})
        self.save()
        return record

    def record_failure(self, stage: str, params_digest: str, started: str, reason: str) -> None:
        self.stages[stage] = StageRecord(stage, FAILED, params_digest, started=started, finished=utc_now(), details={"reason": reason})
        self.history.append({"stage": stage, "status": FAILED, "at": utc_now(), "reason": reason})
        self.save()

    def invalidate(self, stage: str, reason: str) -> None:
        if stage in self.stages:
            self.history.append({"stage": stage, "status": "invalidated", "at": utc_now(), "reason": reason})
            del self.stages[stage]
            self.save()

    # -- protecting earlier outputs ------------------------------------------------------------

    def set_aside(self, rels: Iterable[str]) -> list[str]:
        """Move existing files that a re-run would replace into ``superseded/<stamp>/``.

        Only files listed by the caller are touched, never by pattern. Returns what was moved.
        """
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        moved = []
        for rel in rels:
            source = self.folder / _rel(rel)
            if source.is_file():
                target = self.folder / SUPERSEDED_DIR / stamp / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
                moved.append(rel)
        if moved:
            self.history.append({"stage": "set_aside", "at": utc_now(), "moved": moved, "to": f"{SUPERSEDED_DIR}/{stamp}"})
            self.save()
        return moved
