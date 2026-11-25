"""Processing a network_v1 case: read -> validate -> derive -> the standard figures (eleven; G6 with module D).

Locations (logical references only):

* the case: ``ROOT:network_v1/{pilots,cases,student_pilot}/<case_code>`` in ``INTAKE`` (interim) or ``PRIMARY`` (target); never
  ``BACKUP``, ``EXCHANGE`` or ``WORKSPACE``
* the map sources of X1: the place directory ``ROOT:network_v1/reference/gazetteer.csv`` in the root of the case and
  the basemap ``WORKSPACE:cache/basemaps/...`` (read only; if one is missing, X1 is skipped with the reason)
* the finished figures: the case's ``graphics/`` -- the standard files and nothing else; a re-run replaces exactly
  these files and never deletes anything. A figure that no longer applies (G6 after module D lost its entries) is moved
  out of ``graphics/`` into the run folder (``superseded_graphics/``), so it never looks current
* everything technical (validation report, derived tables, figure register, run record): ``WORKSPACE/runs/<RUN-ID>/``

A case with validation errors gets no figures. Test cases are processed like any case; whether a case may enter
empirical overviews is :func:`~.case.is_empirical`, decided by its metadata.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from mares.core import ids
from mares.core.hashing import sha256_file
from mares.core.refs import StorageRef
from mares.core.roots import Roots
from mares.network_v0.run import _RunFolder, _software, _utc  # version-neutral run helpers

from . import DATASET_VERSION, codes
from .case import Case, is_empirical, read_case
from .figures import FIGURES, expected_files, render
from .figures.base import Context, Geo, file_name, scheme_for
from .figures.maps import BASEMAP, BASEMAP_SOURCE, GAZETTEER, X1Error, read_basemap, read_gazetteer
from .gazetteer import GEONAMES_CACHE, complete_gazetteer
from .places import AREA_LABELS, PRIMARY_LABELS
from .validate import FAILED, Validation, validate

ALLOWED_ROOTS = ("INTAKE", "PRIMARY")
TREE = "network_v1"
KINDS = ("pilots", "cases", "student_pilot")  # student_pilot: a separate corpus (case.CORPORA)


class PipelineError(RuntimeError):
    """The run cannot start (a location outside the allowed roots, a missing case folder ...)."""


@dataclass(frozen=True)
class CaseResult:
    case_ref: StorageRef
    run_id: str
    run_ref: StorageRef
    status: str  # COMPLETED | FAILED_VALIDATION
    validation: Validation
    figures: list[dict]
    record: dict


def check_case_ref(ref: StorageRef) -> None:
    if ref.root not in ALLOWED_ROOTS:
        raise PipelineError(f"{ref.root} is not a permitted location of case data; use one of {', '.join(ALLOWED_ROOTS)}")
    parts = ref.parts
    if len(parts) != 3 or parts[0] != TREE or parts[1] not in KINDS:
        raise PipelineError(f"a case is addressed as ROOT:{TREE}/<{'|'.join(KINDS)}>/<case>, not {ref.root}:{ref.rel}")


def list_cases(roots: Roots, root: str) -> list[tuple[StorageRef, dict]]:
    """Every case folder of the tree in ``root`` with its metadata (unreadable metadata = an empty dict)."""
    if root not in ALLOWED_ROOTS:
        raise PipelineError(f"{root} holds no case data; use one of {', '.join(ALLOWED_ROOTS)}")
    found = []
    for kind in KINDS:
        base = roots.resolve(StorageRef(root, f"{TREE}/{kind}"))
        if not base.is_dir():
            continue
        for folder in sorted(p for p in base.iterdir() if p.is_dir()):
            try:
                meta = json.loads((folder / "data" / "metadata.json").read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                meta = {}
            found.append((StorageRef(root, f"{TREE}/{kind}/{folder.name}"), meta if isinstance(meta, dict) else {}))
    return found


def empirical_cases(roots: Roots, root: str) -> list[tuple[StorageRef, dict]]:
    """The filter for empirical overviews, case counts and statistics: metadata decide, not folder names."""
    return [(ref, meta) for ref, meta in list_cases(roots, root) if is_empirical(meta)]


def _csv(header: list[str], rows: list[list[object]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def load_geo(roots: Roots, root: str, residences: Iterable[tuple[str | None, str | None]] = ()) -> Geo:
    """The map sources of X1. A missing file is an explicit state (X1 is skipped with the reason, never drawn from
    elsewhere); a malformed place directory or basemap stops the run. Before reading, the recorded ``residences``
    (place, ISO3) missing from the place directory are added from local GeoNames data (ADR-0028)."""
    gazetteer_ref, basemap_ref = StorageRef(root, GAZETTEER), StorageRef("WORKSPACE", BASEMAP)
    gazetteer_path, basemap_path = roots.resolve(gazetteer_ref), roots.resolve(basemap_ref)
    completion = None
    residences = list(residences)
    if residences and basemap_path.is_file() and gazetteer_path.is_file():
        try:
            completion = complete_gazetteer(roots.resolve(gazetteer_ref, writable=True), residences, read_basemap(basemap_path),
                                            roots.resolve(StorageRef("WORKSPACE", GEONAMES_CACHE), writable=True))
        except (X1Error, ValueError, KeyError) as error:
            raise PipelineError(f"map sources of X1 unusable: {error}") from error
    missing = [f"{label} fehlt ({ref.root}:{ref.rel})" for label, ref, path in
               (("Ortsverzeichnis", gazetteer_ref, gazetteer_path), ("Basiskarte", basemap_ref, basemap_path)) if not path.is_file()]
    if missing:
        return Geo(missing="; ".join(missing))
    try:
        gazetteer, countries = read_gazetteer(gazetteer_path), read_basemap(basemap_path)
    except (X1Error, ValueError, KeyError) as error:
        raise PipelineError(f"map sources of X1 unusable: {error}") from error
    sources = {
        "gazetteer": {"ref": gazetteer_ref.to_dict(), "sha256": sha256_file(gazetteer_path)},
        "basemap": {"ref": basemap_ref.to_dict(), "sha256": sha256_file(basemap_path), "source": BASEMAP_SOURCE}}
    if completion is not None:
        sources["gazetteer"]["completion"] = completion.to_dict()
    return Geo(gazetteer, countries, sources=sources)


def derived_tables(case: Case, validation: Validation) -> dict[str, str]:
    """Derived features as CSV: one row per contact, one row per pair with a statement."""
    d = validation.derived
    contacts = []
    for c in case.contacts:
        r = d.residence[c.id]
        b = case.communication.get(c.id)
        contacts.append([
            c.id, c.closeness.raw, codes.closeness_value(c.closeness) if c.closeness.recorded else "",
            c.closeness.missing.value if c.closeness.missing else "", r.area.value, AREA_LABELS[r.area], r.primary.value,
            PRIMARY_LABELS[r.primary], r.basis, ", ".join(case.groups_of(c.id)),
            codes.language_use_label(b.language_use.values) if b and b.language_use.recorded else "",
        ])
    pairs = [[p.a, p.b, p.state, " | ".join(p.sources)] for p in sorted(d.pairs.values(), key=lambda p: (p.a, p.b))]
    return {
        "derived/contacts.csv": _csv(["contact_id", "closeness_raw", "closeness", "closeness_missing", "area", "area_label", "primary",
                                      "primary_label", "area_basis", "groups", "language_use"], contacts),
        "derived/pairs.csv": _csv(["contact_a", "contact_b", "state", "sources"], pairs),
    }


def local_contexts_table(case: Case) -> str:
    """Module D as recorded, one row per encounter space (participants are reported, groups are never expanded)."""
    rows = [[d.id, d.activity, d.participants.value or "", d.participants.raw, ", ".join(d.contact_ids.values),
             ", ".join(d.group_refs.values)] for d in case.local_contexts]
    return _csv(["context_id", "activity", "participants_approx", "participants_raw", "contact_ids", "group_refs"], rows)


def set_aside_not_applicable(graphics: Path, case_code: str, figures: list[dict], out: _RunFolder) -> list[str]:
    """Move the files of figures that do not apply to the case any more (``not_applicable``) from ``graphics/`` into
    the run folder: nothing is deleted, and an outdated figure never stands among the current ones."""
    moved = []
    specs = {s.code: s for s in FIGURES}
    for entry in figures:
        if entry["status"] != "not_applicable":
            continue
        spec = specs[entry["code"]]
        for ext in ("png", "svg"):
            name = file_name(case_code, spec.code, spec.name, ext)
            source = graphics / name
            if source.is_file():
                target = out.path(f"superseded_graphics/{name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
                moved.append(name)
        entry["superseded_files"] = [n for n in moved if n.startswith(f"{case_code}_{spec.code}_")]
    return moved


def _report_md(case: Case, validation: Validation) -> str:
    lines = [f"# Prüfbericht network_v1 · {case.code or case.folder.name}", "", f"Status: **{validation.status}** · "
             f"{len(validation.errors)} Fehler · {len(validation.warnings)} Warnungen · {len(validation.notes)} Hinweise", ""]
    for title, items in (("Fehler", validation.errors), ("Warnungen", validation.warnings), ("Hinweise", validation.notes)):
        lines += [f"## {title}", ""] + ([f"- `{f.code}` {f.message} ({f.ref})" for f in items] or ["- keine"]) + [""]
    if validation.derived:
        lines += ["## Abdeckung der Kontaktpaare", "", "```", json.dumps(validation.derived.coverage.to_dict(), ensure_ascii=False), "```", ""]
    lines.append("Eine bestandene technische Prüfung ist keine wissenschaftliche Validierung.")
    return "\n".join(lines) + "\n"


def process_case(
    roots: Roots,
    case_ref: StorageRef,
    *,
    formats: tuple[str, ...] = ("png",),
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> CaseResult:
    check_case_ref(case_ref)
    folder = roots.resolve(case_ref)
    if not (folder / "data").is_dir():
        raise PipelineError(f"{case_ref.root}:{case_ref.rel} has no data/ folder")
    residences = [(c.residence_place, c.residence_country_iso3) for c in read_case(folder).contacts]
    geo = load_geo(roots, case_ref.root, residences)  # sources first: a malformed one leaves no empty run folder
    started = clock()
    run_id = ids.new_run_id(started)
    run_ref = StorageRef("WORKSPACE", f"runs/{run_id}")
    run_dir = roots.resolve(run_ref, writable=True)
    run_dir.mkdir(parents=True, exist_ok=False)
    out = _RunFolder(run_dir)

    case = read_case(folder)
    validation = validate(case)
    out.write_text("validation_report.json", json.dumps(validation.to_dict(), indent=2, ensure_ascii=False) + "\n")
    out.write_text("validation_report.md", _report_md(case, validation))
    figures: list[dict] = []
    foreign: list[str] = []
    if validation.status != FAILED:
        for rel, text in derived_tables(case, validation).items():
            out.write_text(rel, text)
        if case.local_contexts:
            out.write_text("derived/local_contexts.csv", local_contexts_table(case))
        graphics = roots.resolve(case_ref.child("graphics"), writable=True)
        figures = render(Context(case, validation.derived, geo, scheme_for(case)), graphics, formats)
        set_aside_not_applicable(graphics, case.code, figures, out)
        allowed = expected_files(case.code, ("png", "svg"))
        foreign = sorted(p.name for p in graphics.iterdir() if p.name not in allowed)
        out.write_text("figures_index.json", json.dumps({
            "format": "mares-network-v1-figures/v1", "case_code": case.code, "graphics": case_ref.child("graphics").to_dict(),
            "figures": figures, "standard_set": [f"{s.code} {s.title}" for s in FIGURES],
            "foreign_files_in_graphics": foreign, "map_sources": geo.sources or {"missing": geo.missing},
        }, indent=2, ensure_ascii=False) + "\n")
    status = "FAILED_VALIDATION" if validation.status == FAILED else "COMPLETED"
    data_files = sorted(p for p in (folder / "data").iterdir() if p.is_file())
    record = {
        "format": "mares-run-record/v0-draft",
        "pipeline": DATASET_VERSION,
        "run_id": run_id,
        "started": _utc(started),
        "finished": _utc(clock()),
        "status": status,
        "case": {"ref": case_ref.to_dict(), "case_code": case.code, "case_type": case.metadata.get("case_type"),
                 "provenance": case.metadata.get("provenance"), "empirical_analysis_eligible": case.metadata.get("empirical_analysis_eligible"),
                 "empirical": is_empirical(case.metadata)},
        "inputs": [{"ref": case_ref.child("data", p.name).to_dict(), "sha256": sha256_file(p), "size": p.stat().st_size} for p in data_files],
        "validation": validation.to_dict()["counts"] | {"status": validation.status},
        "coverage": validation.derived.coverage.to_dict() if validation.derived else None,
        "instrument_rules": case.instrument.version,  # the code lists applied (v1 unless the case names v1.2)
        "module_d": {"status": case.metadata.get("module_d_status"), "local_contexts": len(case.local_contexts)}
        if case.instrument.module_d else None,
        "figures": [{k: f[k] for k in ("code", "status", "reason", "files", "details", "superseded_files") if k in f} for f in figures],
        "foreign_files_in_graphics": foreign,
        "map_sources": geo.sources or {"missing": geo.missing},
        "software": _software(),
        "note": "Technische Prüfung, keine wissenschaftliche Validierung.",
    }
    record["outputs"] = out.outputs(run_ref)
    out.write_text("run_record.json", json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    return CaseResult(case_ref, run_id, run_ref, status, validation, figures, record)
