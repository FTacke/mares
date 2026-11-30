"""The fixed set of standard figures of network_v1 -- the context profile A1 (from the context sheet) and the eleven
network figures for every case, G6 (module D of instrument v1.2) for cases with recorded local encounter spaces; no
automatic combinations.

A figure whose data are missing is not drawn; its entry carries the reason instead (``skipped``; for G6, whose module is
not part of every survey, ``not_applicable``), so nothing pretends to show what was not surveyed.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from mares.network_v0.figures.style import rc, save_figure

from ..places import Area
from .base import TITLES, Context, file_name
from .birth_country import g4, g4_missing, g5, g5_details, g5_missing
from .context_profile import a1, a1_missing
from .local_contexts import g6, g6_details, g6_missing
from .maps import x1
from .matrices import p1, p2, p3, p4, p5
from .networks import g1, g2, g3


@dataclass(frozen=True)
class FigureSpec:
    code: str
    name: str  # file name part, ASCII
    title: str
    inputs: tuple[str, ...]
    draw: Callable
    missing: Callable[[Context], str | None]  # reason why the figure cannot be drawn, or None
    details: Callable[[Context], dict] | None = None  # extra facts for the register (e.g. what a filtered view leaves out)
    absent: str = "skipped"  # register status when not drawn: 'skipped' (data missing) or 'not_applicable' (module absent)


def _no(ctx: Context, test, reason: str) -> str | None:
    return None if any(test(c) for c in ctx.case.contacts) else reason


def _all_unresolved(ctx: Context) -> bool:
    return all(r.area is Area.UNRESOLVED for r in ctx.derived.residence.values())


def _x1_missing(ctx: Context) -> str | None:
    if ctx.geo is None:
        return "keine Kartengrundlagen übergeben"
    if ctx.geo.missing:
        return ctx.geo.missing
    return "kein Wohnort zuordenbar" if _all_unresolved(ctx) else None


FIGURES: tuple[FigureSpec, ...] = (
    FigureSpec("A1", "kontextprofil", TITLES["A1"], ("Kontextbogen",), a1, a1_missing),  # before the network figures
    FigureSpec("G1", "persoenliches_netz", TITLES["G1"], ("A: Nähe", "A: Beziehungstyp"), g1,
               lambda ctx: _no(ctx, lambda c: c.closeness.recorded, "keine erhobene persönliche Nähe")),
    FigureSpec("G2", "geografisches_netz", TITLES["G2"], ("A: Wohnort, Wohnland", "C: bestätigte Verbindungen"), g2,
               lambda ctx: "kein Wohnort zuordenbar" if _all_unresolved(ctx) else None),
    FigureSpec("P1", "wohnort_naehe", TITLES["P1"], ("A: Wohnort, Wohnland", "A: Nähe"), p1,
               lambda ctx: "kein Wohnort zuordenbar" if _all_unresolved(ctx) else _no(ctx, lambda c: c.closeness.recorded, "keine erhobene persönliche Nähe")),
    FigureSpec("P2", "wohnort_haeufigkeit", TITLES["P2"], ("A: Wohnort, Wohnland", "A: Kontakthäufigkeit"), p2,
               lambda ctx: "kein Wohnort zuordenbar" if _all_unresolved(ctx) else _no(ctx, lambda c: c.contact_frequency.recorded, "keine erhobene Kontakthäufigkeit")),
    FigureSpec("P3", "wohnort_kommunikation", TITLES["P3"], ("A: Wohnort, Wohnland", "B: Kommunikationsformen"), p3,
               lambda ctx: None if any(b.forms.recorded for b in ctx.case.communication.values()) else "keine erhobenen Kommunikationsformen"),
    FigureSpec("P4", "wohnort_sprachen", TITLES["P4"], ("A: Wohnort, Wohnland", "B: Sprachen, andere Sprachen"), p4,
               lambda ctx: None if any(b.languages.recorded for b in ctx.case.communication.values()) else "keine erhobenen Sprachen"),
    FigureSpec("P5", "funktionen_naehe", TITLES["P5"], ("A: Bedeutung/Funktionen", "A: Nähe"), p5,
               lambda ctx: _no(ctx, lambda c: c.functions.recorded, "keine erhobenen Beziehungsfunktionen")),
    FigureSpec("G3", "gruppen_zugehoerigkeit", TITLES["G3"], ("C: Gruppen, Mitglieder, Status, Zugehörigkeit", "C: bestätigte Verbindungen"), g3,
               lambda ctx: None if ctx.case.groups else "keine Gruppen erhoben"),
    FigureSpec("X1", "geografische_verteilung", TITLES["X1"],
               ("A: Wohnort, Wohnland", "A: Beziehungstyp", "Ortsverzeichnis", "Basiskarte"), x1, lambda ctx: _x1_missing(ctx)),
    FigureSpec("G4", "gruppen_geburtsland", TITLES["G4"], ("C: Gruppen, Mitglieder, Zugehörigkeit", "C: bestätigte Verbindungen",
               "A: Geburtsland"), g4, g4_missing),
    FigureSpec("G5", "lokale_gruppen_geburtsland", TITLES["G5"], ("C: Gruppen, Mitglieder, Zugehörigkeit", "C: bestätigte Verbindungen",
               "A: Geburtsland", "A: Wohnort, Wohnland"), g5, g5_missing, g5_details),
    FigureSpec("G6", "lokale_begegnungsraeume", TITLES["G6"], ("D: lokale Begegnungsräume", "A: Beziehungstyp",
               "C: Gruppenmitgliedschaften"), g6, g6_missing, g6_details, absent="not_applicable"),
)
FORMATS = ("png", "svg")


SAVE_ATTEMPTS = 5


def _save(figure, stem: Path, formats: tuple[str, ...]) -> list[Path]:
    """Save, retrying briefly when Windows reports a file as temporarily locked (an open preview, a thumbnail or virus
    scanner); after the last attempt the error stands."""
    for attempt in range(SAVE_ATTEMPTS):
        try:
            return save_figure(figure, stem, formats)
        except OSError:
            if attempt == SAVE_ATTEMPTS - 1:
                raise
            time.sleep(0.5 * (attempt + 1))
    raise AssertionError("unreachable")


def render(ctx: Context, target: Path, formats: tuple[str, ...] = ("png",)) -> list[dict]:
    """Draw the standard figures into ``target`` (the case's ``graphics/``); returns one entry per figure."""
    if not formats or not set(formats) <= set(FORMATS):
        raise ValueError(f"formats must be a non-empty subset of {', '.join(FORMATS)}")
    target.mkdir(parents=True, exist_ok=True)
    entries = []
    for spec in FIGURES:
        entry = {"code": spec.code, "title": spec.title, "inputs": list(spec.inputs)}
        if spec.details:
            entry["details"] = spec.details(ctx)
        reason = spec.missing(ctx)
        if reason:
            entries.append({**entry, "status": spec.absent, "reason": reason, "files": []})
            continue
        with rc():
            figure = spec.draw(ctx)
            stem = target / file_name(ctx.code, spec.code, spec.name, "png")
            written = _save(figure, stem.with_suffix(""), formats)
        entries.append({**entry, "status": "rendered", "reason": None, "files": [p.name for p in written]})
    return entries


def expected_files(case_code: str, formats: tuple[str, ...], *, optional: bool = True) -> set[str]:
    """The standard file names of a case; ``optional=False`` leaves out figures that only some surveys have (G6)."""
    return {file_name(case_code, s.code, s.name, f) for s in FIGURES if optional or s.absent == "skipped" for f in formats}
