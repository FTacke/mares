"""Automatic checks: time integrity of audio versions, signal loss, ASR differences.

Nothing here judges how a version *sounds*; that is a listening decision. These measurements
decide only whether a version may serve as listening and ASR basis on the common time axis
(``released`` vs ``not released`` for technical reasons), and they give the listener hints.

**Time integrity** (:func:`timing`). Both signals are reduced to a smoothed log-energy envelope at
1 kHz from a 16 kHz decode. The lag of the candidate against the reference is measured

* globally (whole recording),
* in sliding windows (10 s, hop 5 s) over the whole recording -- a shifted chunk, a changed pause
  or drift shows up locally even when the total length is identical,
* in windows centred on every known chunk boundary of the model run.

A window counts as *reliable* when the reference window carries speech-like dynamics and the
normalised correlation peak is high enough; unreliable windows are reported, not used for the
verdict. Positive lag = candidate late.

**Signal loss** (:func:`signal_loss`, v1): 50 ms frames where the reference carries a word (Whisper
word times of the original) at a normal level and the candidate is suddenly much quieter than its
own speech level; runs of at least 0.3 s are listed. The pilot (ADR-0034) showed this to be of low
specificity: Whisper stretches word times into pauses, so most flagged frames are background
between words, which an enhancement is meant to remove; and quiet secondary speech is never
looked at. It is kept as a level hint only.

**Speech attenuation** (:func:`speech_attenuation`, v2): per diarized speech segment, the level of
the candidate against the *equally mastered* original (same loudness profile, so only the model's
effect remains), and the original ASR words in the segment that the candidate's ASR no longer
contains. Segments attenuated by at least ``min_db`` are *findings*; findings with words are the
ones a listener has to judge. Only counts and times leave this module.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from . import audio

ENV_RATE = 1000
ANALYSIS_RATE = 16000
TIMING = {
    "window_seconds": 10.0,
    "hop_seconds": 5.0,
    "max_lag_ms": 600,
    "min_correlation": 0.6,
    "min_envelope_std_db": 4.0,
    "tolerance_ms": 10.0,
    "max_abs_lag_ms": 20.0,
    "max_median_ms": 5.0,
    "max_drift_ms": 5.0,
    "min_reliable_share": 0.6,
}
LOSS = {"frame": 0.05, "drop_db": 20.0, "reference_within_db": 8.0, "min_seconds": 0.3}


def envelope(x16: np.ndarray) -> np.ndarray:
    hop = ANALYSIS_RATE // ENV_RATE
    n = len(x16) // hop
    energy = np.sqrt(np.mean(x16[: n * hop].reshape(n, hop).astype(np.float64) ** 2, axis=1))
    log = 20 * np.log10(energy + 1e-5)
    kernel = np.hanning(15)
    return np.convolve(log, kernel / kernel.sum(), mode="same")


def _xcorr_lag(a: np.ndarray, b: np.ndarray, max_lag: int) -> tuple[float, float]:
    """Lag of ``b`` against ``a`` in envelope samples (positive: b late) and the peak coefficient."""
    n = min(len(a), len(b))
    a = a[:n] - a[:n].mean()
    b = b[:n] - b[:n].mean()
    size = 1 << int(np.ceil(np.log2(2 * n)))
    corr = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    corr = np.concatenate([corr[-max_lag:], corr[: max_lag + 1]])
    k = int(np.argmax(corr))
    peak = corr[k] / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12)
    shift = 0.0
    if 0 < k < len(corr) - 1:
        y0, y1, y2 = corr[k - 1], corr[k], corr[k + 1]
        den = y0 - 2 * y1 + y2
        if den != 0:
            shift = 0.5 * (y0 - y2) / den
    return k - max_lag + shift, float(peak)


def load_analysis(path: Path) -> np.ndarray:
    return audio.decode(path, rate=ANALYSIS_RATE, channels=1)[:, 0]


def timing(reference: np.ndarray, candidate: np.ndarray, *, boundaries: Iterable[float] = (), p: dict[str, Any] = TIMING) -> dict[str, Any]:
    """Time integrity of ``candidate`` against ``reference`` (both mono, 16 kHz)."""
    ref_env, cand_env = envelope(reference), envelope(candidate)
    max_lag = p["max_lag_ms"]
    global_lag, global_corr = _xcorr_lag(ref_env, cand_env, max_lag)
    win = int(p["window_seconds"] * ENV_RATE)
    hop = int(p["hop_seconds"] * ENV_RATE)

    def window_at(start: int) -> dict[str, Any] | None:
        a, b = ref_env[start : start + win], cand_env[start : start + win]
        if len(a) < win // 2 or len(b) < win // 2:
            return None
        lag, corr = _xcorr_lag(a, b, max_lag)
        lively = float(np.std(a)) >= p["min_envelope_std_db"]
        return {"start": round(start / ENV_RATE, 2), "lag_ms": round(lag, 1), "corr": round(corr, 3),
                "reliable": bool(lively and corr >= p["min_correlation"]), "speechlike": lively}

    windows = [w for w in (window_at(s) for s in range(0, max(len(ref_env) - win // 2, 1), hop)) if w]
    boundary_windows = []
    for boundary in boundaries:
        start = int(max(0.0, boundary - p["window_seconds"] / 2) * ENV_RATE)
        w = window_at(start)
        if w:
            boundary_windows.append({"boundary": round(boundary, 3), **w})
    reliable = [w for w in windows if w["reliable"]]
    speechlike = [w for w in windows if w["speechlike"]]
    lags = np.array([w["lag_ms"] for w in reliable]) if reliable else np.array([0.0])
    times = np.array([w["start"] for w in reliable]) if reliable else np.array([0.0])
    drift = 0.0
    if len(reliable) >= 3 and times.max() > times.min():
        slope = np.polyfit(times, lags, 1)[0]
        drift = float(slope * (times.max() - times.min()))
    outliers = [w for w in reliable if abs(w["lag_ms"] - float(np.median(lags))) > p["tolerance_ms"]]
    reliable_boundaries = [w for w in boundary_windows if w["reliable"]]
    worst_boundary = max((abs(w["lag_ms"]) for w in reliable_boundaries), default=0.0)
    share = len(reliable) / max(len(speechlike), 1)
    failures = []
    if abs(float(np.median(lags))) > p["max_median_ms"]:
        failures.append(f"median lag {np.median(lags):.1f} ms")
    if float(np.max(np.abs(lags))) > p["max_abs_lag_ms"]:
        failures.append(f"local lag up to {np.max(np.abs(lags)):.1f} ms")
    if worst_boundary > p["max_abs_lag_ms"]:
        failures.append(f"chunk boundary lag up to {worst_boundary:.1f} ms")
    if abs(drift) > p["max_drift_ms"]:
        failures.append(f"drift {drift:.1f} ms over the recording")
    if share < p["min_reliable_share"]:
        failures.append(f"only {share:.0%} of speech windows measurable")
    if len(candidate) != len(reference):
        failures.append(f"length differs by {len(candidate) - len(reference)} samples at 16 kHz")
    return {
        "parameters": p,
        "frames_reference": int(len(reference)), "frames_candidate": int(len(candidate)),
        "global": {"lag_ms": round(global_lag, 1), "corr": round(global_corr, 3)},
        "windows": {"count": len(windows), "speechlike": len(speechlike), "reliable": len(reliable),
                    "median_lag_ms": round(float(np.median(lags)), 1),
                    "p95_abs_lag_ms": round(float(np.percentile(np.abs(lags), 95)), 1),
                    "max_abs_lag_ms": round(float(np.max(np.abs(lags))), 1),
                    "drift_ms": round(drift, 1), "outliers": outliers[:50], "outlier_count": len(outliers)},
        "boundaries": {"count": len(boundary_windows), "reliable": len(reliable_boundaries),
                       "max_abs_lag_ms": round(worst_boundary, 1),
                       "worst": sorted(reliable_boundaries, key=lambda w: -abs(w["lag_ms"]))[:5]},
        "passed": not failures,
        "failures": failures,
    }


def frame_db(x: np.ndarray, rate: int, frame: float) -> np.ndarray:
    hop = int(rate * frame)
    n = len(x) // hop
    return 20 * np.log10(np.sqrt(np.mean(x[: n * hop].reshape(n, hop).astype(np.float64) ** 2, axis=1)) + 1e-7)


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(np.int8), [0]])))
    return list(zip(edges[::2], edges[1::2]))


def signal_loss(reference: np.ndarray, candidate: np.ndarray, words: list[tuple[float, float]], p: dict[str, Any] = LOSS) -> dict[str, Any]:
    """Stretches where the original carries a word at normal level and the candidate drops out."""
    ref_db, cand_db = frame_db(reference, ANALYSIS_RATE, p["frame"]), frame_db(candidate, ANALYSIS_RATE, p["frame"])
    n = min(len(ref_db), len(cand_db))
    ref_db, cand_db = ref_db[:n], cand_db[:n]
    speech = np.zeros(n, dtype=bool)
    for start, end in words:
        speech[int(start / p["frame"]) : int(np.ceil(end / p["frame"]))] = True
    if not speech.any():
        return {"speech_seconds": 0.0, "lost_seconds": 0.0, "spans": [], "parameters": p}
    ref_med, cand_med = float(np.median(ref_db[speech])), float(np.median(cand_db[speech]))
    normal = speech & (ref_db >= ref_med - p["reference_within_db"])
    lost = normal & (cand_db <= cand_med - p["drop_db"])
    spans = [{"start": round(s * p["frame"], 2), "seconds": round((e - s) * p["frame"], 2)}
             for s, e in _runs(lost) if (e - s) * p["frame"] >= p["min_seconds"]]
    return {
        "speech_seconds": round(float(speech.sum()) * p["frame"], 1),
        "reference_speech_median_db": round(ref_med, 1), "candidate_speech_median_db": round(cand_med, 1),
        "lost_seconds": round(sum(s["seconds"] for s in spans), 2),
        "spans": spans[:100], "span_count": len(spans), "parameters": p,
    }


# -- ASR -----------------------------------------------------------------------------------------

def _norm(word: str) -> str:
    word = unicodedata.normalize("NFD", word.lower())
    word = "".join(ch for ch in word if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^\w]+", "", word)


def _words(asr: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"n": _norm(w["word"]), "start": w["start"], "end": w["end"], "p": w["probability"]}
            for s in asr["segments"] for w in s["words"] if _norm(w["word"])]


def asr_sanity(asr: dict[str, Any]) -> dict[str, Any]:
    """CORAPAN-style plausibility: segment order, repetition runs, sparse stretches. Counts only."""
    segments = asr["segments"]
    order = sum(1 for a, b in zip(segments, segments[1:]) if b["start"] < a["start"] - 0.5)
    longest, run_seconds, run_start = 1, 0.0, 0
    for i in range(1, len(segments)):
        same = segments[i]["text"].strip() and segments[i]["text"].strip() == segments[i - 1]["text"].strip()
        if not same:
            run_start = i
            continue
        if i - run_start + 1 > longest:
            longest, run_seconds = i - run_start + 1, segments[i]["end"] - segments[run_start]["start"]
    words = _words(asr)
    low = sum(1 for w in words if w["p"] < 0.5)
    duration = asr["audio"]["duration"]
    per_minute = np.zeros(int(duration // 60) + 1)
    for w in words:
        per_minute[min(int(w["start"] // 60), len(per_minute) - 1)] += 1
    return {
        "segments": len(segments), "words": len(words), "out_of_order_segments": order,
        "longest_identical_segment_run": longest, "identical_run_seconds": round(run_seconds, 1),
        "high_compression_segments": sum(1 for s in segments if s["compression_ratio"] > 2.4),
        "words_below_p05": low, "words_below_p05_share": round(low / max(len(words), 1), 4),
        "words_per_minute_p10_p50_p90": [round(float(v), 1) for v in np.percentile(per_minute, [10, 50, 90])],
        "empty_minutes": int(np.sum(per_minute[:-1] == 0)),
        "first_word": words[0]["start"] if words else None, "last_word_end": words[-1]["end"] if words else None,
        "covers_until_end_s": round(duration - words[-1]["end"], 1) if words else None,
    }


def compare_asr(reference: dict[str, Any], other: dict[str, Any], *, min_run: int = 3) -> dict[str, Any]:
    """Alignment of two ASR results on normalised words: counts, missing/added runs, timing deltas.

    Text never leaves this function -- only counts and times.
    """
    a, b = _words(reference), _words(other)
    matcher = difflib.SequenceMatcher(a=[w["n"] for w in a], b=[w["n"] for w in b], autojunk=False)
    counts = {"equal": 0, "replace_ref": 0, "replace_other": 0, "delete": 0, "insert": 0}
    missing_runs, added_runs, deltas = [], [], []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            counts["equal"] += i2 - i1
            deltas += [b[j1 + k]["start"] - a[i1 + k]["start"] for k in range(i2 - i1)]
        elif tag == "replace":
            counts["replace_ref"] += i2 - i1
            counts["replace_other"] += j2 - j1
        elif tag == "delete":
            counts["delete"] += i2 - i1
            if i2 - i1 >= min_run:
                missing_runs.append({"start": a[i1]["start"], "end": a[i2 - 1]["end"], "words": i2 - i1})
        elif tag == "insert":
            counts["insert"] += j2 - j1
            if j2 - j1 >= min_run:
                added_runs.append({"start": b[j1]["start"], "end": b[j2 - 1]["end"], "words": j2 - j1})
    deltas_ms = np.abs(np.array(deltas)) * 1000 if deltas else np.array([0.0])
    return {
        "reference_words": len(a), "other_words": len(b), "counts": counts,
        "difference_share_of_reference": round((counts["replace_ref"] + counts["delete"]) / max(len(a), 1), 4),
        "missing_runs": missing_runs[:50], "missing_run_count": len(missing_runs),
        "added_runs": added_runs[:50], "added_run_count": len(added_runs),
        "matched_word_start_delta_ms": {"median": round(float(np.median(deltas_ms)), 1),
                                        "p95": round(float(np.percentile(deltas_ms, 95)), 1)},
        "note": "diagnostic only: without a human reference transcript this is not a WER of either version",
    }


# -- speech attenuation (v2) ---------------------------------------------------------------------

ATTENUATION = {"version": "speech-attenuation/v2", "frame": 0.02, "min_db": 10.0, "min_segment_seconds": 0.1,
               "severe_missing_word_share": 0.03}


def missing_words(reference: dict[str, Any], other: dict[str, Any]) -> list[tuple[float, float, bool]]:
    """Per normalised word of ``reference``: (start, end, missing in ``other``) by alignment."""
    a, b = _words(reference), _words(other)
    matcher = difflib.SequenceMatcher(a=[w["n"] for w in a], b=[w["n"] for w in b], autojunk=False)
    gone = [False] * len(a)
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag in ("delete", "replace"):
            for k in range(i1, i2):
                gone[k] = True
    return [(w["start"], w["end"], g) for w, g in zip(a, gone)]


def speech_attenuation(reference: np.ndarray, candidate: np.ndarray, diarization: dict[str, Any], asr_reference: dict[str, Any],
                       asr_candidate: dict[str, Any] | None = None, p: dict[str, Any] = ATTENUATION) -> dict[str, Any]:
    """Diarized segments in which ``candidate`` is much quieter than ``reference`` (both mastered alike)."""
    ref_db, cand_db = frame_db(reference, ANALYSIS_RATE, p["frame"]), frame_db(candidate, ANALYSIS_RATE, p["frame"])
    n = min(len(ref_db), len(cand_db))
    active = np.zeros(n, dtype=np.int16)
    for start, end, _ in diarization["regular"]:
        active[int(float(start) / p["frame"]):int(float(end) / p["frame"])] += 1
    words = missing_words(asr_reference, asr_candidate) if asr_candidate else [
        (w["start"], w["end"], False) for w in _words(asr_reference)]
    mids = np.array([(s + e) / 2 for s, e, _ in words]) if words else np.zeros(0)
    gone = np.array([g for _, _, g in words], dtype=bool)
    findings, per_cluster = [], {}
    for start, end, cluster in diarization["exclusive"]:
        a, b = int(float(start) / p["frame"]), min(int(float(end) / p["frame"]), n)
        if (b - a) * p["frame"] < p["min_segment_seconds"]:
            continue
        r = 10 * np.log10(np.mean(10 ** (ref_db[a:b] / 10)))
        c = 10 * np.log10(np.mean(10 ** (cand_db[a:b] / 10)))
        drop = float(r - c)
        inside = (mids >= start) & (mids < end)
        n_words, n_gone = int(inside.sum()), int((inside & gone).sum())
        stats = per_cluster.setdefault(cluster, {"segments": 0, "seconds": 0.0, "attenuated_segments": 0, "attenuated_seconds": 0.0,
                                                 "words": 0, "words_in_attenuated": 0, "missing_in_attenuated": 0, "drops": []})
        stats["segments"] += 1
        stats["seconds"] += float(end) - float(start)
        stats["words"] += n_words
        stats["drops"].append(drop)
        if drop >= p["min_db"]:
            stats["attenuated_segments"] += 1
            stats["attenuated_seconds"] += float(end) - float(start)
            stats["words_in_attenuated"] += n_words
            stats["missing_in_attenuated"] += n_gone
            findings.append({"start": round(float(start), 2), "end": round(float(end), 2), "cluster": cluster,
                             "overlap": bool((active[a:b] > 1).mean() > 0.5), "attenuation_db": round(drop, 1),
                             "words": n_words, "missing_in_candidate_asr": n_gone if asr_candidate else None})
    for stats in per_cluster.values():
        drops = np.array(stats.pop("drops"))
        stats["attenuation_db_p50_p90"] = [round(float(np.median(drops)), 1), round(float(np.percentile(drops, 90)), 1)]
        stats["seconds"] = round(stats["seconds"], 1)
        stats["attenuated_seconds"] = round(stats["attenuated_seconds"], 1)
    with_words = [f for f in findings if f["words"]]
    corroborated = sum(f["missing_in_candidate_asr"] or 0 for f in findings)
    return {
        "parameters": p, "asr_corroboration": asr_candidate is not None, "per_cluster": per_cluster,
        "findings": findings, "finding_count": len(findings), "findings_with_words": len(with_words),
        "words_in_findings": sum(f["words"] for f in findings), "words_missing_in_findings": corroborated,
        "missing_word_share": round(corroborated / max(len(words), 1), 4),
        "severe": corroborated / max(len(words), 1) >= p["severe_missing_word_share"],
    }

