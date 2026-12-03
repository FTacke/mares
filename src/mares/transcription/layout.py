"""Where a narrative interview series lives.

Two locations, both resolved through :class:`mares.core.roots.Roots`, never through a path:

* the **intake folder** of a series: ``INTAKE:inbox/<series>`` -- read only, originals stay there;
* the **series store**: the place where derivatives, transcripts and players of the series are
  kept.

The store's regular home is ``PRIMARY:derived/transcripts/narratives/<series>``, after the
originals were preserved. Preservation is not implemented yet (``docs/architecture/
intake-preservation.md``), so while ``PRIMARY`` is not configured a *declared transitional store*
``INTAKE:narratives/<series>`` is used (ADR-0033). It is a deliberate, documented exception, not a
fallback: if ``PRIMARY`` is configured, this module refuses until the regular route exists, rather
than writing somewhere else.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from mares.core.refs import StorageRef
from mares.core.roots import RootState, Roots

SERIES_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
TRANSITIONAL_PREFIX = "narratives"


class LayoutError(RuntimeError):
    """The series cannot be placed; never answered by writing somewhere else."""


@dataclass(frozen=True)
class SeriesLocation:
    series: str
    intake: StorageRef
    store: StorageRef
    transitional: bool

    def describe(self) -> str:
        kind = "transitional store (ADR-0033)" if self.transitional else "regular store"
        return f"{self.series}: intake {self.intake.root}:{self.intake.rel}, {kind} {self.store.root}:{self.store.rel}"


def locate(series: str, roots: Roots) -> SeriesLocation:
    if not SERIES_NAME.fullmatch(series):
        raise LayoutError(f"not a series folder name: {series!r}")
    intake = StorageRef("INTAKE", f"inbox/{series}")
    primary = roots.state("PRIMARY")
    if primary is RootState.NOT_CONFIGURED:
        return SeriesLocation(series, intake, StorageRef("INTAKE", f"{TRANSITIONAL_PREFIX}/{series}"), True)
    raise LayoutError(
        "PRIMARY is configured, but the regular route (preservation, then derived/transcripts) is not "
        "implemented yet; the transitional store is only for a PRIMARY that does not exist (ADR-0033). "
        f"PRIMARY state: {primary.value}"
    )


def intake_dir(location: SeriesLocation, roots: Roots) -> Path:
    path = roots.resolve(location.intake)
    if not path.is_dir():
        raise LayoutError(f"{location.series}: intake folder {location.intake.root}:{location.intake.rel} does not exist")
    return path


def store_dir(location: SeriesLocation, roots: Roots, *, create: bool = False) -> Path:
    path = roots.resolve(location.store, writable=create)
    if create:
        path.mkdir(parents=True, exist_ok=True)
    elif not path.is_dir():
        raise LayoutError(f"{location.series}: no series store yet ({location.store.root}:{location.store.rel}); run intake first")
    return path


def workspace_dir(roots: Roots, *parts: str) -> Path:
    """Regenerable working files (HPC bundles, temporary clips) below ``WORKSPACE``."""
    path = roots.require("WORKSPACE", writable=True).joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path
