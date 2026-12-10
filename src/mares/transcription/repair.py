"""Targeted repair of a studio version: confirmed passages replaced from the mastered original.

RE-USE can suppress quiet speech (ADR-0034). When a listener confirms that a finding lost speech
content, that passage -- and only that passage -- is taken from the equally mastered original
instead (ADR-0035). Everything else stays bit-identical to the studio version, the time line is
unchanged (both versions are sample-aligned, checked by the timing stage), and nothing is guessed:
the passages come from ``repairs.json`` in the interview folder, written by a person.

``repairs.json`` (``mares-audio-repairs/v1``)::

    {"schema": "mares-audio-repairs/v1", "interview_id": "pilot_002", "studio": "reuse",
     "donor": "original_studio",
     "repairs": [{"id": "R1", "finding": "reuse@171.23", "start": 170.35, "end": 173.57,
                  "fade_in": 0.15, "fade_out": 0.10, "basis": "...", "decided_by": "...", "at": "..."}]}

``start``/``end`` delimit the passage played fully from the donor; the cross-fades lie outside it
(``start - fade_in`` .. ``start`` and ``end`` .. ``end + fade_out``) and are linear (equal gain):
at both seams the two versions carry the same, time-aligned signal or near silence, so equal-gain
fades keep the level constant. The donor is matched in level to the studio version by the median
level difference of the same speaker's undisturbed segments nearby, limited to ±3 dB.

Since v1.2 (ADR-0035, amended): repairs whose regions (fades included) overlap or lie less than
``MERGE_GAP`` apart are joined into one region (:func:`regions`) -- one donor passage, the outer
fades, one level match over the speakers of the joined findings -- instead of being refused; a fade
that would reach beyond the recording is shortened to the edge. The repaired master is always made
from the unchanged studio version and the repair list, never from an earlier repaired master, so the
result is reproducible.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA = "mares-audio-repairs/v1"
FILE = "repairs.json"
DONORS = {"original_studio": "enhancement/original_studio.flac"}
METHOD = {"version": "splice/v1", "fade": "linear (equal gain)", "level_match": "median same-speaker level difference within ±120 s, "
          "segments attenuated by less than 6 dB, frames 50 ms, limited to ±3 dB"}
MERGE_GAP = 0.5
LEVEL_WINDOW = 120.0
LEVEL_MAX_DB = 3.0
LEVEL_UNDISTURBED_DB = 6.0
FRAME = 0.05


class RepairError(ValueError):
    pass


def read(folder: Path) -> dict[str, Any] | None:
    """The interview's repair list, validated; ``None`` when it has none."""
    path = folder / FILE
    if not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("schema") != SCHEMA:
        raise RepairError(f"{FILE}: unknown schema {doc.get('schema')!r}")
    if doc.get("donor") not in DONORS:
        raise RepairError(f"{FILE}: unknown donor {doc.get('donor')!r}")
    ids = set()
    for r in sorted(doc.get("repairs", []), key=lambda r: r["start"]):
        for key in ("id", "start", "end", "fade_in", "fade_out", "decided_by"):
            if r.get(key) in (None, ""):
                raise RepairError(f"{FILE}: repair {r.get('id')!r} lacks {key!r}")
        if not (0 <= r["fade_in"] <= 1 and 0 <= r["fade_out"] <= 1 and r["end"] > r["start"] >= 0):
            raise RepairError(f"{FILE}: repair {r['id']!r} has an invalid interval or fade")
        if r["id"] in ids:
            raise RepairError(f"{FILE}: repair id {r['id']!r} repeated")
        ids.add(r["id"])
    return doc


def regions(repairs: list[dict[str, Any]], duration: float) -> list[dict[str, Any]]:
    """Repairs as splice regions: overlapping or near ones joined, fades kept inside the recording."""
    out: list[dict[str, Any]] = []
    for r in sorted(repairs, key=lambda r: r["start"]):
        if r["end"] > duration:
            raise RepairError(f"repair {r['id']!r} lies outside the recording")
        fade_in, fade_out = min(r["fade_in"], r["start"]), min(r["fade_out"], max(0.0, duration - r["end"]))
        if out and r["start"] - fade_in <= out[-1]["end"] + out[-1]["fade_out"] + MERGE_GAP:
            last = out[-1]
            if r["end"] > last["end"]:
                last["end"], last["fade_out"] = r["end"], fade_out
            last["members"].append(r["id"])
            last["findings"].append(r.get("finding"))
            last["id"] = "+".join(last["members"])
            continue
        out.append({"id": r["id"], "start": r["start"], "end": r["end"], "fade_in": fade_in, "fade_out": fade_out,
                    "members": [r["id"]], "findings": [r.get("finding")]})
    return out


def weights(n: int, rate: int, repairs: list[dict[str, Any]]) -> np.ndarray:
    """Donor weight per sample: 0 = studio version, 1 = donor, linear ramps in the fades."""
    w = np.zeros(n, dtype=np.float64)
    t = np.arange(n) / rate
    for r in repairs:
        a, b = r["start"] - r["fade_in"], r["end"] + r["fade_out"]
        if a < 0 or b > n / rate:
            raise RepairError(f"repair {r['id']!r} lies outside the recording")
        w = np.maximum(w, np.where((t >= r["start"]) & (t <= r["end"]), 1.0, 0.0))
        if r["fade_in"] > 0:
            w = np.maximum(w, np.where((t >= a) & (t < r["start"]), (t - a) / r["fade_in"], 0.0))
        if r["fade_out"] > 0:
            w = np.maximum(w, np.where((t > r["end"]) & (t <= b), (b - t) / r["fade_out"], 0.0))
    return w


def _frame_db(x: np.ndarray, rate: int) -> np.ndarray:
    h = int(FRAME * rate)
    n = len(x) // h
    frames = x[: n * h].reshape(n, h).astype(np.float64)
    return 20 * np.log10(np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-9)


def level_gain_db(studio: np.ndarray, donor: np.ndarray, rate: int, exclusive: list, speaker: str | None, around: float) -> dict[str, Any]:
    """Gain for the donor so that the same speaker sounds as loud as in the studio version nearby.

    Uses that speaker's exclusive segments within ±``LEVEL_WINDOW`` s of ``around`` where the studio
    version is not itself attenuated (difference below ``LEVEL_UNDISTURBED_DB``), frame by frame.
    """
    diffs = []
    for start, end, who in exclusive:
        if speaker is not None and who != speaker:
            continue
        if end < around - LEVEL_WINDOW or start > around + LEVEL_WINDOW or end - start < 2 * FRAME:
            continue
        a, b = int(start * rate), int(end * rate)
        s, d = _frame_db(studio[a:b], rate), _frame_db(donor[a:b], rate)
        keep = (d > -50) & (np.abs(d - s) < LEVEL_UNDISTURBED_DB)
        diffs.extend((s - d)[keep].tolist())
    if not diffs:
        return {"gain_db": 0.0, "frames": 0, "measured_db": None, "limited": False}
    measured = float(np.median(diffs))
    gain = float(np.clip(measured, -LEVEL_MAX_DB, LEVEL_MAX_DB))
    return {"gain_db": round(gain, 2), "frames": len(diffs), "measured_db": round(measured, 2), "limited": gain != measured}


def splice(studio: np.ndarray, donor: np.ndarray, rate: int, repairs: list[dict[str, Any]], gains: dict[str, float]) -> np.ndarray:
    """Studio version with the repaired passages taken from the (level-matched) donor."""
    if studio.shape != donor.shape:
        raise RepairError(f"studio and donor differ in length ({studio.shape} vs {donor.shape})")
    out = studio.astype(np.float64).copy()
    for r in repairs:
        one = weights(len(studio), rate, [r])
        idx = np.nonzero(one)[0]
        g = 10 ** (gains.get(r["id"], 0.0) / 20)
        out[idx] = (1 - one[idx]) * studio[idx] + one[idx] * donor[idx] * g
    return out.astype(np.float32)


def outside_unchanged(studio: np.ndarray, result: np.ndarray, rate: int, repairs: list[dict[str, Any]]) -> int:
    """Number of samples outside all repair regions (fades included) that differ: must be 0."""
    w = weights(len(studio), rate, repairs)
    mask = w == 0
    return int(np.count_nonzero(studio[mask] != result[mask]))
