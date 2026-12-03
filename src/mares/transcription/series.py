"""Intake of a narrative interview series: which files are interviews, under which id.

Reads ``INTAKE:inbox/<series>`` and writes ``series.json`` into the series store. Nothing in the
intake folder is moved, renamed, converted or deleted.

**Interview ids are provisional pilot identifiers** taken from the leading ``<letters>_<digits>``
part of a file name (``pilot_001_<anything>`` -> ``pilot_001``). The rest of the name -- often a
person's name -- is never used for anything shown or derived; it stays in ``series.json`` only as
the original name of the submitted file. A later mapping to regular case and interview ids is a
metadata field (``case_id``), not a rename.

Refusals are explicit and block only what they concern:

* a file without a recognisable id;
* two files with the same id but different content (conflict: neither is processed);
* the same content twice (duplicate: the first by name is kept, the other is listed);
* a file that is not readable audio.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mares.core.hashing import sha256_file

from . import audio
from .state import utc_now, write_json_atomic

SERIES_SCHEMA = "mares-narrative-series/v1"
SERIES_FILE = "series.json"
INTERVIEW_ID = re.compile(r"^([A-Za-z]+_\d{3})(?=$|[^0-9])")


def interview_id_from_name(name: str) -> str | None:
    match = INTERVIEW_ID.match(Path(name).stem)
    return match.group(1).lower() if match else None


def interviewee_label(interview_id: str) -> str:
    """Display label of the interviewed person: ``pilot_001`` -> ``PILOT_001``."""
    return interview_id.upper()


@dataclass
class Interview:
    id: str
    source_name: str  # original file name inside the intake folder (may be personal; never displayed)
    sha256: str
    bytes: int
    probe: dict[str, Any]
    case_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source_name": self.source_name,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "probe": self.probe,
            "case_id": self.case_id,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Interview":
        return cls(data["id"], data["source_name"], data["sha256"], data["bytes"], data["probe"], data.get("case_id"))


@dataclass
class SeriesIntake:
    series: str
    interviews: list[Interview] = field(default_factory=list)
    refused: list[dict[str, str]] = field(default_factory=list)
    scanned: str = ""

    def by_id(self, interview_id: str) -> Interview:
        for interview in self.interviews:
            if interview.id == interview_id:
                return interview
        raise KeyError(f"no interview {interview_id!r} in series {self.series}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SERIES_SCHEMA,
            "series": self.series,
            "scanned": self.scanned,
            "interviews": [i.to_dict() for i in sorted(self.interviews, key=lambda i: i.id)],
            "refused": self.refused,
        }

    @classmethod
    def load(cls, store: Path) -> "SeriesIntake":
        import json

        data = json.loads((store / SERIES_FILE).read_text(encoding="utf-8"))
        if data.get("schema") != SERIES_SCHEMA:
            raise ValueError(f"{SERIES_FILE}: unexpected schema {data.get('schema')!r}")
        return cls(data["series"], [Interview.from_dict(i) for i in data["interviews"]], data["refused"], data["scanned"])


def scan(series: str, intake: Path, *, previous: SeriesIntake | None = None) -> SeriesIntake:
    """Inspect the intake folder. Earlier ``case_id`` assignments are carried over by content hash."""
    known_case = {i.sha256: i.case_id for i in previous.interviews} if previous else {}
    result = SeriesIntake(series, scanned=utc_now())
    candidates: dict[str, list[Interview]] = {}
    seen_hash: dict[str, str] = {}
    for path in sorted(p for p in intake.iterdir() if p.is_file()):
        if path.name.startswith(".") or path.suffix.lower() not in audio.AUDIO_SUFFIXES:
            if not path.name.startswith("."):
                result.refused.append({"file": path.name, "reason": "not a supported audio file type"})
            continue
        interview_id = interview_id_from_name(path.name)
        if interview_id is None:
            result.refused.append({"file": path.name, "reason": "no interview id (<letters>_<3 digits>) at the start of the name"})
            continue
        sha = sha256_file(path)
        if sha in seen_hash:
            result.refused.append({"file": path.name, "reason": f"duplicate: same content as {seen_hash[sha]}"})
            continue
        seen_hash[sha] = path.name
        try:
            properties = audio.probe(path)
        except audio.AudioError as error:
            result.refused.append({"file": path.name, "reason": f"not readable audio: {error}"})
            continue
        interview = Interview(interview_id, path.name, sha, path.stat().st_size, properties, known_case.get(sha))
        candidates.setdefault(interview_id, []).append(interview)
    for interview_id, found in sorted(candidates.items()):
        if len(found) > 1:
            names = ", ".join(i.source_name for i in found)
            for i in found:
                result.refused.append({"file": i.source_name, "reason": f"conflict: id {interview_id} is used by several files ({names})"})
            continue
        result.interviews.append(found[0])
    return result


def save(intake: SeriesIntake, store: Path) -> None:
    write_json_atomic(store / SERIES_FILE, intake.to_dict())
