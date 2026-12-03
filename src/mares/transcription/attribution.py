"""Word speaker attribution WSA1 (``wsa1:95f18969247f78ed``): a port of CORAPAN's rule.

Origin: CORAPAN (sibling project of the same author), ``src/corapan_playground/diarization/
word_attribution.py`` at commit ``d217cdde77be8bf7392261128a196b293e2b59a4`` (file sha256
``7738964b751d68c335b455c83541f8f9894acb4c35014f2c429badb05a0aba91``), applied there as in
``src/corapan_playground/pipeline/word_speaker_attribution.py``. This module is a port, not a new
method: algorithm, thresholds and parameter id are identical.

The interface works in seconds. Internally every time is converted to integer milliseconds with
``int(round(seconds * 1000))`` (Python's half-to-even rounding, CORAPAN's ``seconds_to_ms``), and the
rule then runs on exactly the integers CORAPAN's rule runs on. That is what guarantees identity:
CORAPAN's diarization foundation and its ASR words are stored in integer ms.

Per word, five dimensions are kept apart:

1. ``acoustic_speaker``   -- the exclusive-view speaker at the word midpoint (``None`` = no label);
2. ``active_speakers``    -- every speaker whose REGULAR view covers >= ``active_cover`` of the word;
3. ``lexical_speaker``    -- the acoustic speaker, unless the island rule gives the word back;
4. ``continuity_speaker`` -- the speaker whose contribution the word continues;
5. ``decision``           -- ``ACOUSTIC``, ``OVERLAP_SECONDARY`` (another speaker is active over the
                             word), ``ISLAND_ABSORBED`` or ``UNASSIGNED`` (no exclusive label; never
                             filled from a neighbour).

Island rule: a run of at most ``island_max_words`` labelled words of speaker T, preceded by speaker A
(majority of the last ``context`` labelled words) and followed by A (majority of the next
``context``), T != A, where A's REGULAR view covers >= ``island_a_cover`` of the run's time: the
run's lexical and continuity speaker become A; ``acoustic_speaker`` stays T. No lexical cue is used.

Untimed words: CORAPAN feeds the rule only words with integer times and end > start (its
``timed_words`` filter). Here such words (``None``, or a span empty after rounding to ms) are left
out of the rule in the same way -- they neither break nor extend a run -- and get decision
``UNASSIGNED`` with no speaker. Segment rows that are empty after rounding are dropped, as
CORAPAN's ``_rows`` does.
"""

from __future__ import annotations

import bisect
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

SCHEMA = "corapan-word-speaker-attribution/v1"
FROZEN_PARAMS_ID = "wsa1:95f18969247f78ed"
ACTIVE_COVER = 0.3
ISLAND_MAX_WORDS = 2
ISLAND_A_COVER = 0.5
CONTEXT = 3

ACOUSTIC = "ACOUSTIC"
OVERLAP_SECONDARY = "OVERLAP_SECONDARY"
ISLAND_ABSORBED = "ISLAND_ABSORBED"
UNASSIGNED = "UNASSIGNED"

Row = tuple[int, int, str]  # (start_ms, end_ms, speaker), the internal form


@dataclass(frozen=True)
class Params:
    island_max_words: int = ISLAND_MAX_WORDS
    island_a_cover: float = ISLAND_A_COVER
    active_cover: float = ACTIVE_COVER
    context: int = CONTEXT
    absorb_islands: bool = True

    def describe(self) -> dict[str, Any]:
        return {
            "island_max_words": self.island_max_words,
            "island_a_cover": self.island_a_cover,
            "active_cover": self.active_cover,
            "context": self.context,
            "absorb_islands": self.absorb_islands,
        }

    def id(self) -> str:
        return "wsa1:" + hashlib.sha256(json.dumps(self.describe(), sort_keys=True).encode()).hexdigest()[:16]


def seconds_to_ms(value: float) -> int:
    """Seconds -> integer ms, ``int(round(x * 1000))`` (half-to-even), as CORAPAN converts."""
    return int(round(float(value) * 1000))


def _rows_ms(rows: Iterable[Sequence[Any]]) -> list[Row]:
    """Seconds rows -> sorted ms rows, empty rows dropped (CORAPAN ``word_speaker_attribution._rows``)."""
    out = []
    for start, end, speaker in rows:
        s, e = seconds_to_ms(start), seconds_to_ms(end)
        if e > s:
            out.append((s, e, str(speaker)))
    return sorted(out)


def _word_span_ms(word: Sequence[float] | None) -> tuple[int, int] | None:
    if word is None:
        return None
    s, e = seconds_to_ms(word[0]), seconds_to_ms(word[1])
    return (s, e) if e > s else None


# --- CORAPAN word_attribution.py, unchanged except for names (ms throughout) ----------------------


def _midpoint_labels(spans: Sequence[tuple[int, int]], exclusive: Sequence[Row]) -> list[str | None]:
    rows = sorted(exclusive)
    starts = [s for s, _, _ in rows]
    out = []
    for ws, we in spans:
        mid = (ws + we) / 2.0
        i = bisect.bisect_right(starts, mid) - 1
        out.append(rows[i][2] if i >= 0 and rows[i][0] <= mid < rows[i][1] else None)
    return out


class _Cover:
    """Per speaker sorted, merged regular intervals; cover(spk, s, e) = covered share of [s, e)."""

    def __init__(self, regular: Sequence[Row]):
        by: dict[str, list[tuple[int, int]]] = {}
        for s, e, k in sorted(regular):
            if e <= s:
                continue
            iv = by.setdefault(k, [])
            if iv and s <= iv[-1][1]:
                iv[-1] = (iv[-1][0], max(iv[-1][1], e))
            else:
                iv.append((s, e))
        self.by = by
        self.starts = {k: [a for a, _ in v] for k, v in by.items()}

    def cover(self, spk: str, s: int, e: int) -> float:
        iv = self.by.get(spk)
        if not iv or e <= s:
            return 0.0
        i = max(0, bisect.bisect_right(self.starts[spk], s) - 1)
        tot = 0
        while i < len(iv) and iv[i][0] < e:
            o = min(iv[i][1], e) - max(iv[i][0], s)
            if o > 0:
                tot += o
            i += 1
        return tot / (e - s)

    def active(self, s: int, e: int, threshold: float) -> list[str]:
        return sorted(k for k in self.by if self.cover(k, s, e) >= threshold)


def _attribute_ms(spans: Sequence[tuple[int, int]], regular: Sequence[Row], exclusive: Sequence[Row],
                  params: Params) -> list[dict[str, Any]]:
    """CORAPAN ``word_attribution.attribute`` on timed ms spans (``word_id`` handling left out)."""
    acoustic = _midpoint_labels(spans, exclusive)
    cov = _Cover(regular)
    rows: list[dict[str, Any]] = []
    for (s, e), lab in zip(spans, acoustic):
        act = cov.active(s, e, params.active_cover)
        decision = UNASSIGNED if lab is None else (OVERLAP_SECONDARY if any(x != lab for x in act) else ACOUSTIC)
        rows.append({"acoustic_speaker": lab, "active_speakers": act, "lexical_speaker": lab,
                     "continuity_speaker": lab, "decision": decision})
    if params.absorb_islands:
        labelled = [i for i, lab in enumerate(acoustic) if lab is not None]
        # runs over the labelled words only (an unlabelled word neither breaks nor extends a run)
        runs: list[tuple[str, int, int]] = []  # (label, first position in labelled, last position)
        for p, i in enumerate(labelled):
            lab = acoustic[i]
            if runs and runs[-1][0] == lab:
                runs[-1] = (lab, runs[-1][1], p)
            else:
                runs.append((lab, p, p))
        for r in range(1, len(runs) - 1):
            t, p0, p1 = runs[r]
            if p1 - p0 + 1 > params.island_max_words:
                continue
            before = [acoustic[labelled[q]] for q in range(max(0, p0 - params.context), p0)]
            after = [acoustic[labelled[q]] for q in range(p1 + 1, min(len(labelled), p1 + 1 + params.context))]
            if not before or not after:
                continue
            a_ = Counter(before).most_common(1)[0][0]
            if a_ == t or Counter(after).most_common(1)[0][0] != a_:
                continue
            idx = [labelled[q] for q in range(p0, p1 + 1)]
            s, e = spans[idx[0]][0], spans[idx[-1]][1]
            if cov.cover(a_, s, e) < params.island_a_cover:
                continue
            for i in idx:
                rows[i]["lexical_speaker"] = a_
                rows[i]["continuity_speaker"] = a_
                rows[i]["decision"] = ISLAND_ABSORBED
    return rows


# --- seconds interface -------------------------------------------------------------------------


def attribute(words: Sequence[Sequence[float] | None], regular: Sequence[Sequence[Any]],
              exclusive: Sequence[Sequence[Any]], params: Params = Params()) -> list[dict[str, Any]]:
    """One result per word, in input order.

    ``words``: ``(start_s, end_s)`` or ``None`` (untimed). ``regular`` / ``exclusive``:
    ``(start_s, end_s, speaker)`` rows of the two diarization views.
    """
    spans = [_word_span_ms(w) for w in words]
    timed = [i for i, span in enumerate(spans) if span is not None]
    core = _attribute_ms([spans[i] for i in timed], _rows_ms(regular), _rows_ms(exclusive), params)
    out: list[dict[str, Any]] = [
        {"acoustic_speaker": None, "active_speakers": [], "lexical_speaker": None,
         "continuity_speaker": None, "decision": UNASSIGNED}
        for _ in spans
    ]
    for i, row in zip(timed, core):
        out[i] = row
    return out


def island_absorbed_exclusive(exclusive: Sequence[Sequence[Any]], words: Sequence[Sequence[float] | None],
                              rows: Sequence[dict[str, Any]]) -> tuple[list[tuple[float, float, str]], int]:
    """The exclusive rows with every segment that carries ONLY absorbed island words (by midpoint)
    relabelled to the continuing speaker, adjacent same-speaker rows merged (CORAPAN
    ``island_absorbed_exclusive``). ``rows`` is the result of :func:`attribute` for ``words``.
    Returns ``(rows in seconds, number of relabelled segments)``; untimed words take no part."""
    pairs = [(span, row) for span, row in ((_word_span_ms(w), r) for w, r in zip(words, rows)) if span is not None]
    mids = [(s + e) / 2.0 for (s, e), _ in pairs]
    ex = _rows_ms(exclusive)
    starts = [s for s, _, _ in ex]
    seg_words: dict[int, list[int]] = {}
    for k, m in enumerate(mids):
        i = bisect.bisect_right(starts, m) - 1
        if i >= 0 and ex[i][0] <= m < ex[i][1]:
            seg_words.setdefault(i, []).append(k)
    out = list(ex)
    changed = 0
    for i, ks in seg_words.items():
        if ks and all(pairs[k][1]["decision"] == ISLAND_ABSORBED for k in ks):
            targets = {pairs[k][1]["lexical_speaker"] for k in ks}
            if len(targets) == 1:
                s, e, _ = out[i]
                out[i] = (s, e, targets.pop())
                changed += 1
    merged: list[Row] = []
    for s, e, k in out:
        if merged and merged[-1][2] == k and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e), k)
        else:
            merged.append((s, e, k))
    return [(s / 1000.0, e / 1000.0, k) for s, e, k in merged], changed


def summary(rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    return dict(Counter(r["decision"] for r in rows))
