"""Listening and review helpers: representative clips, loudness-matched cuts, comparison pages.

Nothing here decides which variant of a recording is better. The helpers make a *fair listening
comparison* possible and say, with measured numbers, why a stretch of the recording was chosen:

* :func:`select_clips` picks a few non-overlapping intervals that show acoustic situations which are
  **actually present** in the recording (continuous speech, quiet speech, a level difference between
  two speakers, speaker changes, overlap, laughter). A situation without measured evidence is never
  claimed; if fewer than four situations are present, evenly spaced windows fill up and say so.
* :func:`cut_clip` cuts one interval sample-accurately; :func:`loudness_matched_gain` returns the static
  gain that equalises integrated loudness without pushing the true peak above -1 dBTP.
* :func:`build_comparison_page` builds one self-contained HTML page (inline CSS and JS, no external
  resource, relative audio paths only) for the project lead to listen through.
* :func:`speaker_samples` / :func:`build_speaker_review_page` give a few unambiguous voice samples per
  technical speaker so the speaker-to-label mapping can be checked by ear.

Everything is deterministic. Reasons are German (technical notes for the project lead), situations
and the UI are Spanish. No path is absolute; locations in the pages are the relative paths the caller
passes in.
"""

from __future__ import annotations

import html
import math
import os
import re
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import quote

import numpy as np

from . import audio

FLOOR_DBFS = -120.0
EDGE_MARGIN = 10.0  # the first and last seconds of a recording are not offered as clips
WINDOW_STEP = 2.0
MIN_CLIPS = 4
BACKCHANNEL_MAX = 1.2
SPEECH_ABOVE_FLOOR_DB = 10.0
SILENCE_LUFS = -69.0  # EBU R128 reports about -70 LUFS for digital silence
LAUGHTER = re.compile(r"\b(ja){2,}\b|\bje(je)+\b|\brisas?\b", re.IGNORECASE)

SITUATION_LABELS = {
    "overlap": "Habla superpuesta",
    "laughter": "Risas",
    "level_diff": "Diferencia de nivel entre hablantes",
    "changes": "Cambios de turno e interjecciones",
    "quiet": "Habla más baja (voz tenue)",
    "continuous": "Habla continua",
    "extra": "muestra adicional",
}
# Order that breaks ties between situations of equal strength.
_PRIORITY = ["overlap", "laughter", "level_diff", "changes", "quiet", "continuous"]


# -- small helpers -------------------------------------------------------------------------------


def _de(value: float, digits: int = 1) -> str:
    """German decimal notation for the technical reasons."""
    return f"{value:.{digits}f}".replace(".", ",")


def hms(seconds: float) -> str:
    total = max(0, int(math.floor(seconds + 1e-9)))
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _rel_path(path: Any) -> str:
    """A relative POSIX path, escaped for an attribute. Anything else is refused."""
    text = str(path)
    if not text or "\\" in text or text.startswith("/") or ":" in text or ".." in text.split("/"):
        raise ValueError("listening pages only take relative POSIX paths without '..' or a scheme")
    return _esc(quote(text, safe="/"))


# -- level track ---------------------------------------------------------------------------------


class LevelTrack:
    """Frame RMS level (dBFS) of one reference signal, with helpers for speech-only statistics.

    ``dbfs[i]`` is the level of the frame covering ``[i * frame, (i + 1) * frame)`` seconds. A frame
    belongs to an interval when its centre lies inside it.
    """

    def __init__(self, dbfs: np.ndarray, frame: float) -> None:
        self.dbfs = np.asarray(dbfs, dtype=np.float64)
        self.frame = float(frame)

    @classmethod
    def from_signal(cls, samples: np.ndarray, rate: int, frame: float = 0.05) -> "LevelTrack":
        x = np.asarray(samples, dtype=np.float64)
        if x.ndim == 2:
            x = x.mean(axis=1)
        hop = max(1, int(round(rate * frame)))
        if x.size == 0:
            return cls(np.zeros(0), hop / rate)
        idx = np.arange(0, x.size, hop)
        energy = np.add.reduceat(x * x, idx)
        counts = np.diff(np.append(idx, x.size))
        rms = np.sqrt(energy / counts)
        dbfs = 20.0 * np.log10(np.maximum(rms, 1e-12))
        return cls(np.maximum(dbfs, FLOOR_DBFS), hop / rate)

    @property
    def duration(self) -> float:
        return len(self.dbfs) * self.frame

    def _range(self, start: float, end: float) -> tuple[int, int]:
        n = len(self.dbfs)
        i0 = max(0, int(math.ceil(start / self.frame - 0.5)))
        i1 = min(n, int(math.ceil(end / self.frame - 0.5)))
        return i0, max(i0, i1)

    def mask(self, intervals: Iterable[Sequence[float]]) -> np.ndarray:
        """Boolean per frame: True where the frame centre lies in one of the ``(start, end)`` intervals."""
        m = np.zeros(len(self.dbfs), dtype=bool)
        for start, end in intervals:
            i0, i1 = self._range(start, end)
            m[i0:i1] = True
        return m

    def seconds(self, start: float, end: float, mask: np.ndarray | None = None) -> float:
        """Seconds of ``[start, end)`` that are flagged in ``mask`` (all of it without a mask)."""
        i0, i1 = self._range(start, end)
        count = (i1 - i0) if mask is None else int(mask[i0:i1].sum())
        return count * self.frame

    def coverage(self, start: float, end: float, mask: np.ndarray) -> float:
        i0, i1 = self._range(start, end)
        return float(mask[i0:i1].mean()) if i1 > i0 else 0.0

    def mean_level(self, start: float, end: float, mask: np.ndarray | None = None) -> float | None:
        """Mean frame level (dBFS) of ``[start, end)``, restricted to the flagged frames if a mask is given."""
        i0, i1 = self._range(start, end)
        frames = self.dbfs[i0:i1]
        if mask is not None:
            frames = frames[mask[i0:i1]]
        return float(frames.mean()) if frames.size else None

    def median_level(self, mask: np.ndarray) -> float | None:
        frames = self.dbfs[mask[: len(self.dbfs)]]
        return float(np.median(frames)) if frames.size else None


# -- clip selection ------------------------------------------------------------------------------


def _duration(doc: dict) -> float:
    value = (doc.get("audio") or {}).get("duration")
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    ends = [w["end"] for w in doc.get("words", []) if w.get("timed") and w.get("end") is not None]
    return float(max(ends)) if ends else 0.0


def _timed(words: Iterable[dict]) -> list[dict]:
    out = [w for w in words if w.get("timed") and w.get("start") is not None and w.get("end") is not None]
    return sorted(out, key=lambda w: (w["start"], w["end"]))


def _merge(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for s, e in sorted(intervals):
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def overlap_intervals(regular: Sequence[Sequence[Any]]) -> list[tuple[float, float]]:
    """Merged intervals in which regular segments of two *different* speakers are active together."""
    segs = sorted(((float(s), float(e), spk) for s, e, spk in regular), key=lambda r: (r[0], r[1]))
    out: list[tuple[float, float]] = []
    for i, (s1, e1, a) in enumerate(segs):
        for s2, e2, b in segs[i + 1:]:
            if s2 >= e1:
                break
            if a != b and min(e1, e2) > s2:
                out.append((s2, min(e1, e2)))
    return _merge(out)


def _overlap_seconds(intervals: list[tuple[float, float]], start: float, end: float) -> float:
    return sum(max(0.0, min(e, end) - max(s, start)) for s, e in intervals)


def _conflicts(start: float, end: float, chosen: list[dict], gap: float) -> bool:
    return any(start < c["end"] + gap and c["start"] < end + gap for c in chosen)


def select_clips(
    doc: dict,
    diarization: dict,
    levels: LevelTrack,
    *,
    count: int = 6,
    clip_seconds: float = 30.0,
    min_gap: float = 5.0,
) -> list[dict]:
    """Choose about four to six non-overlapping intervals that show situations really present.

    Returns ``[{"key": "A", "start": s, "end": e, "situation": "<Spanish label>", "reason":
    "<German one-liner with the measured numbers>", "kind": "<machine name>"}, ...]`` in time order.
    The intervals depend only on the transcript, the diarization and the reference level track, so
    they are identical for every variant of the recording. The first and last 10 s are never used
    (less on a very short recording).
    """
    duration = _duration(doc) or levels.duration
    margin = EDGE_MARGIN
    if duration < 2 * margin + clip_seconds:
        margin = min(EDGE_MARGIN, duration * 0.1)
    clip = min(float(clip_seconds), duration - 2 * margin)
    if clip < 1.0 or count < 1:
        return []

    words = _timed(doc.get("words", []))
    mids = np.array([(w["start"] + w["end"]) / 2 for w in words])
    starts = np.array([w["start"] for w in words])
    ends = np.array([w["end"] for w in words])
    spk_of = [w.get("speaker") for w in words]
    pure = [w.get("attribution") == "assigned" and not w.get("overlap") and w.get("speaker") is not None for w in words]
    laugh = np.array([bool(LAUGHTER.search(w.get("text") or "")) for w in words], dtype=bool)

    # Frames of words that carry no signal (an ASR word over silence) are not speech levels: only
    # frames clearly above the recording's noise floor count.
    speech_mask = levels.mask(zip(starts, ends))
    if levels.dbfs.size:
        speech_mask &= levels.dbfs > np.percentile(levels.dbfs, 5) + SPEECH_ABOVE_FLOOR_DB
    speech_median = levels.median_level(speech_mask)
    spk_masks: dict[str, np.ndarray] = {}
    speech_time: dict[str, float] = {}
    for i, w in enumerate(words):
        if pure[i]:
            speech_time[w["speaker"]] = speech_time.get(w["speaker"], 0.0) + (w["end"] - w["start"])
    for spk in sorted(speech_time):
        spk_masks[spk] = levels.mask((w["start"], w["end"]) for i, w in enumerate(words) if pure[i] and w["speaker"] == spk)
    main_speaker = max(sorted(speech_time), key=lambda s: speech_time[s]) if speech_time else None

    turns = sorted((t for t in doc.get("turns", []) if t.get("start") is not None and t.get("end") is not None),
                   key=lambda t: (t["start"], t["end"]))
    # A change is a turn whose speaker differs from the previous turn's speaker.
    change_turns: list[tuple[float, float, bool]] = []  # (mid, length, is_backchannel)
    for prev, cur in zip(turns, turns[1:]):
        if cur.get("speaker") is not None and prev.get("speaker") is not None and cur["speaker"] != prev["speaker"]:
            length = cur["end"] - cur["start"]
            change_turns.append(((cur["start"] + cur["end"]) / 2, length, length <= BACKCHANNEL_MAX))
    change_mids = np.array([c[0] for c in change_turns])
    change_back = np.array([c[2] for c in change_turns], dtype=bool)

    overlaps = overlap_intervals(diarization.get("regular", []))

    cands: dict[str, list[tuple[float, float, float, str]]] = {k: [] for k in _PRIORITY}  # strength, score, start, reason
    first, last = margin, duration - margin - clip
    grid = list(np.arange(first, last + 1e-9, WINDOW_STEP)) if last >= first else [first]
    if grid[-1] < last - 1e-9:
        grid.append(last)
    for start in grid:
        start = round(float(start), 3)
        end = round(start + clip, 3)
        inside = (mids >= start) & (mids < end)
        idx = np.flatnonzero(inside)
        n_words = len(idx)

        # continuous speech of the main speaker, nobody else in the window
        if main_speaker is not None and n_words >= 10 and all(spk_of[i] == main_speaker and not words[i].get("overlap") for i in idx):
            density = n_words / clip
            if density >= 1.0:
                pauses = [max(0.0, starts[b] - ends[a]) for a, b in zip(idx, idx[1:])]
                pause = max(pauses) if pauses else 0.0
                cands["continuous"].append((min(density / 4.0, 1.0), density, start,
                    f"Fließende Rede von {main_speaker}: {n_words} Wörter in {_de(clip, 0)} s "
                    f"({_de(density)} Wörter/s), längste Pause {_de(pause)} s, kein anderer Sprecher im Fenster."))

        # quietest speech relative to the recording's median speech level
        if speech_median is not None and n_words:
            cov = levels.coverage(start, end, speech_mask)
            level = levels.mean_level(start, end, speech_mask)
            if cov >= 0.5 and level is not None and level - speech_median <= -2.0:
                rel = level - speech_median
                cands["quiet"].append((min(-rel / 10.0, 1.0), -rel, start,
                    f"Leise Sprache: mittlerer Sprachpegel {_de(level)} dBFS, {_de(-rel)} dB unter dem Median "
                    f"der Sprachpegel der Aufnahme ({_de(speech_median)} dBFS); Wortabdeckung {_de(cov * 100, 0)} %."))

        # level difference between two speakers inside the window
        measured = []
        for spk, mask in spk_masks.items():
            if levels.seconds(start, end, mask) >= 3.0:
                lv = levels.mean_level(start, end, mask)
                if lv is not None:
                    measured.append((lv, spk))
        if len(measured) >= 2:
            (lo, lo_spk), (hi, hi_spk) = min(measured), max(measured)
            diff = hi - lo
            if diff >= 3.0:
                cands["level_diff"].append((min(diff / 12.0, 1.0), diff, start,
                    f"Pegelunterschied {_de(diff)} dB zwischen {hi_spk} ({_de(hi)} dBFS) und {lo_spk} ({_de(lo)} dBFS), "
                    f"je mindestens 3 s Sprache im Fenster."))

        # speaker changes and short interjections
        if change_mids.size:
            sel = (change_mids >= start) & (change_mids < end)
            changes = int(sel.sum())
            back = int((sel & change_back).sum())
            if changes >= 3:
                cands["changes"].append((min(changes / 10.0, 1.0), changes + 0.01 * back, start,
                    f"{changes} Sprecherwechsel in {_de(clip, 0)} s, davon {back} kurze Einwürfe "
                    f"(≤ {_de(BACKCHANNEL_MAX)} s) des jeweils anderen Sprechers."))

        # overlapping speech according to the regular diarization
        seconds = _overlap_seconds(overlaps, start, end)
        if seconds >= 1.0:
            cands["overlap"].append((min(seconds / 5.0, 1.0), seconds, start,
                f"Überlappende Sprache: {_de(seconds)} s, in denen zwei diarisierte Segmente "
                f"verschiedener Sprecher gleichzeitig aktiv sind."))

        # laughter: only a transcript pattern, the acoustics are not verified
        hits = int((laugh & inside).sum())
        if hits >= 1:
            cands["laughter"].append((min(hits / 5.0, 1.0), hits, start,
                f"{hits} Wörter mit Lachmuster im Transkript (Treffer im Text, Akustik nicht geprüft)."))

    best: list[tuple[float, int, str]] = []
    for kind, rows in cands.items():
        if rows:
            rows.sort(key=lambda r: (-r[0], -r[1], r[2]))
            best.append((-rows[0][0], _PRIORITY.index(kind), kind))
    chosen: list[dict] = []
    for _, _, kind in sorted(best):
        if len(chosen) >= count:
            break
        for strength, score, start, reason in cands[kind]:
            end = round(start + clip, 3)
            if not _conflicts(start, end, chosen, min_gap):
                chosen.append({"start": start, "end": end, "situation": SITUATION_LABELS[kind], "reason": reason, "kind": kind})
                break

    # Fill with evenly spaced windows if too few situations are present.
    target = min(MIN_CLIPS, count)
    if len(chosen) < target and last >= first:
        slots = [first + (last - first) * (i + 0.5) / (2 * count) for i in range(2 * count)] if last > first else [first]
        while len(chosen) < target:
            free = [round(s, 3) for s in slots if not _conflicts(s, s + clip, chosen, min_gap)]
            if not free:
                break
            # the slot farthest from everything already chosen; ties go to the earlier one
            def spacing(s: float) -> float:
                return min((abs(s - c["start"]) for c in chosen), default=duration)
            start = max(free, key=lambda s: (spacing(s), -s))
            end = round(start + clip, 3)
            cov = levels.coverage(start, end, speech_mask) if len(levels.dbfs) else 0.0
            level = levels.mean_level(start, end, speech_mask)
            numbers = f"Wortabdeckung {_de(cov * 100, 0)} %" + (f", mittlerer Sprachpegel {_de(level)} dBFS" if level is not None else "")
            chosen.append({"start": start, "end": end, "situation": SITUATION_LABELS["extra"], "kind": "extra",
                           "reason": f"Gleichmäßig verteiltes Fenster; keine besondere Situation nachgewiesen ({numbers})."})

    chosen.sort(key=lambda c: c["start"])
    for i, c in enumerate(chosen):
        c["key"] = chr(ord("A") + i)
    return [{k: c[k] for k in ("key", "start", "end", "situation", "reason", "kind")} for c in chosen]


# -- cutting and loudness ------------------------------------------------------------------------


def cut_clip(src: Path, start: float, end: float, out: Path, *, gain_db: float = 0.0, fade: float = 0.01) -> None:
    """Cut ``[start, end)`` seconds of ``src`` sample-accurately into a mono 16-bit FLAC at the source rate.

    The cut is decode-side (``atrim`` on the decoded stream, in whole samples), not input seeking.
    A short fade at both ends avoids clicks; an optional static gain is applied. ``out`` is written
    atomically (partial file, then rename).
    """
    if not end > start >= 0:
        raise ValueError("a clip needs 0 <= start < end")
    rate = int(audio.probe(Path(src))["sample_rate"])
    first, last = int(round(start * rate)), int(round(end * rate))
    length = (last - first) / rate
    fade = max(0.0, min(float(fade), length / 2))
    chain = [f"asetpts=PTS-STARTPTS", f"atrim=start_sample={first}:end_sample={last}", "asetpts=PTS-STARTPTS"]
    if gain_db:
        chain.append(f"volume={gain_db:.4f}dB")
    if fade > 0:
        chain.append(f"afade=t=in:st=0:d={fade:.6f}")
        chain.append(f"afade=t=out:st={length - fade:.6f}:d={fade:.6f}")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".partial.flac")
    audio.run([
        audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-i", str(src), "-vn", "-map", "0:a:0", "-af", ",".join(chain),
        "-ac", "1", "-ar", str(rate), "-c:a", "flac", "-sample_fmt", "s16", str(tmp),
    ])
    os.replace(tmp, out)


MAX_TRUE_PEAK_DBTP = -1.0


def loudness_matched_gain(path: Path, target_lufs: float) -> dict[str, Any]:
    """Static gain (dB) that brings ``path`` to ``target_lufs`` without the true peak exceeding -1 dBTP.

    Keys: ``gain_db`` (rounded to 0.01 dB), ``measured_lufs``, ``measured_true_peak_dbtp``,
    ``target_lufs``, ``limited_by_peak`` (the gain was reduced below what the target needs),
    ``expected_lufs`` and ``expected_true_peak_dbtp`` after the gain. A silent clip (no loudness, or at the
    R128 floor) gets ``gain_db`` 0.0 and ``measured_lufs`` None.
    """
    m = audio.loudness(Path(path))
    lufs, peak = m["integrated_lufs"], m["true_peak_dbtp"]
    result: dict[str, Any] = {"gain_db": 0.0, "measured_lufs": lufs, "measured_true_peak_dbtp": peak,
                              "target_lufs": float(target_lufs), "limited_by_peak": False,
                              "expected_lufs": lufs, "expected_true_peak_dbtp": peak}
    if lufs is None or lufs <= SILENCE_LUFS:
        result["measured_lufs"] = None if lufs is None or lufs <= SILENCE_LUFS else lufs
        result["expected_lufs"] = result["measured_lufs"]
        return result
    gain = float(target_lufs) - lufs
    if peak is not None and gain > MAX_TRUE_PEAK_DBTP - peak:
        gain = MAX_TRUE_PEAK_DBTP - peak
        result["limited_by_peak"] = True
    gain = round(gain, 2)
    result["gain_db"] = gain
    result["expected_lufs"] = round(lufs + gain, 2)
    if peak is not None:
        result["expected_true_peak_dbtp"] = round(peak + gain, 2)
    return result


# -- comparison page -----------------------------------------------------------------------------

_CSS = """
:root{--ink:#1F2933;--rule:#E6E9ED;--accent:#0072B2;--muted:#5B6672;--bg:#fff}
*{box-sizing:border-box}
body{margin:0;padding:24px 28px 48px;color:var(--ink);background:var(--bg);font:15px/1.5 system-ui,"Segoe UI",Roboto,Arial,sans-serif;max-width:1400px}
h1{font-size:1.5rem;margin:0 0 4px}
h2{font-size:1.2rem;margin:32px 0 6px;padding-top:12px;border-top:2px solid var(--ink)}
h3{font-size:.95rem;margin:16px 0 4px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.meta,.note,.small{color:var(--muted);font-size:.85rem}
ul{margin:4px 0 8px;padding-left:20px}
dl.legend{display:grid;grid-template-columns:max-content 1fr;gap:2px 14px;margin:4px 0 8px}
dl.legend dt{font-weight:600}
dl.legend dd{margin:0}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;margin-top:8px}
th,td{border-bottom:1px solid var(--rule);padding:8px 10px;vertical-align:top;text-align:left}
th{font-size:.85rem;border-bottom:2px solid var(--ink)}
td.clip{min-width:260px;max-width:340px}
td.clip .key{font-weight:700;color:var(--accent);margin-right:6px}
td.clip .sit{font-weight:600}
td.cell{min-width:210px}
audio{width:100%;min-width:190px;height:34px}
.lufs{font-size:.8rem;color:var(--muted)}
button{font:inherit;font-size:.82rem;margin-top:6px;padding:3px 10px;border:1px solid var(--accent);color:var(--accent);background:#fff;border-radius:3px;cursor:pointer}
button:hover,button.on{background:var(--accent);color:#fff}
.opts{margin:14px 0}
.box{border:1px solid var(--rule);border-left:4px solid var(--accent);padding:10px 14px;margin:14px 0}
pre{background:#F6F8FA;border:1px solid var(--rule);padding:8px 10px;overflow-x:auto;font-size:.85rem}
.badge{display:inline-block;padding:0 8px;border:1px solid var(--rule);border-radius:10px;font-size:.8rem}
.badge.confirmed{border-color:var(--accent);color:var(--accent)}
.card{border:1px solid var(--rule);padding:10px 14px;margin:14px 0}
.card h2{margin:0 0 4px;padding:0;border:0;font-size:1.05rem}
.sample{display:flex;gap:10px;align-items:center;margin:4px 0}
.sample span{min-width:150px;font-size:.85rem;color:var(--muted)}
footer{margin-top:40px;padding-top:10px;border-top:1px solid var(--rule);color:var(--muted);font-size:.85rem}
"""

_COMPARE_JS = """
(function(){
  var all=[].slice.call(document.querySelectorAll('audio'));
  var same=document.getElementById('samepos');
  var seq=null;
  function rowOf(a){return a.closest('tr');}
  function setPos(a,pos){
    if(a.readyState>=1){a.currentTime=pos;}
    else{a.addEventListener('loadedmetadata',function f(){a.removeEventListener('loadedmetadata',f);a.currentTime=pos;});}
  }
  function label(b,on){b.textContent=on?b.getAttribute('data-stop'):b.getAttribute('data-go');b.classList.toggle('on',on);}
  function stopSeq(){if(seq){label(seq.btn,false);seq=null;}}
  function step(){
    if(!seq){return;}
    if(seq.i>=seq.list.length){stopSeq();return;}
    var a=seq.list[seq.i];a.currentTime=0;
    var p=a.play();if(p&&p.catch){p.catch(function(){stopSeq();});}
  }
  all.forEach(function(a){
    a.addEventListener('play',function(){
      var row=rowOf(a),pos=null;
      all.forEach(function(o){
        if(o===a||o.paused){return;}
        if(pos===null&&rowOf(o)===row){pos=o.currentTime;}
        o.pause();
      });
      if(pos!==null&&same&&same.checked&&!(seq&&seq.row===row)){setPos(a,pos);}
    });
    a.addEventListener('ended',function(){
      if(seq&&seq.list[seq.i]===a){seq.i+=1;step();}
    });
  });
  [].slice.call(document.querySelectorAll('button.seq')).forEach(function(b){
    b.addEventListener('click',function(){
      var row=rowOf(b);
      if(seq&&seq.row===row){all.forEach(function(o){o.pause();});stopSeq();return;}
      all.forEach(function(o){o.pause();});
      stopSeq();
      seq={row:row,btn:b,list:[].slice.call(row.querySelectorAll('audio')),i:0};
      label(b,true);step();
    });
  });
})();
"""


def _duration_text(value: Any) -> str:
    if isinstance(value, (int, float)):
        return hms(float(value))
    return str(value or "")


def _cell(entry: Any) -> str:
    if entry is None:
        return '<td class="cell"><span class="note">—</span></td>'
    if isinstance(entry, dict):
        path, lufs = entry.get("path"), entry.get("lufs")
        gain = entry.get("gain_db")
    else:
        path, lufs, gain = entry, None, None
    if not path:
        return '<td class="cell"><span class="note">—</span></td>'
    info = []
    if isinstance(lufs, (int, float)):
        info.append(f"{lufs:.1f} LUFS")
    if isinstance(gain, (int, float)) and gain:
        info.append(f"ganancia {gain:+.1f} dB")
    meas = f'<div class="lufs">{_esc(" · ".join(info))}</div>' if info else ""
    return f'<td class="cell"><audio controls preload="none" src="{_rel_path(path)}"></audio>{meas}</td>'


def build_comparison_page(title: str, interviews: list[dict]) -> str:
    """Self-contained HTML for a blind-able listening comparison of recording variants.

    Each interview dict: ``{"id": "PILOT_001", "duration": 1011.5 | "00:16:51", "summary": [str, ...],
    "variants": [{"key", "label", "note"}, ...], "clips": [{"key", "start", "end", "situation",
    "reason", "files": {variant_key: "rel/path.flac" | {"path", "lufs", "gain_db"}}}, ...]}``.
    A missing file for a variant renders as a dash. Paths must be relative POSIX paths.
    """
    parts = [
        '<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_esc(title)}</title><style>{_CSS}</style></head><body>",
        f"<h1>{_esc(title)}</h1>",
        '<p class="meta">Comparación de escucha de variantes de audio · MARES</p>',
        '<div class="opts"><label><input type="checkbox" id="samepos" checked> '
        "Misma posición: al reproducir otra variante de la misma fila, continuar en el mismo punto</label></div>",
    ]
    for n, interview in enumerate(interviews):
        iid = _esc(interview.get("id", ""))
        anchor = re.sub(r"[^A-Za-z0-9_-]", "_", str(interview.get("id", ""))) or "x"
        variants = list(interview.get("variants", []))
        parts.append(f'<section id="i{n}_{anchor}"><h2>{iid}</h2>')
        dur = _duration_text(interview.get("duration"))
        if dur:
            parts.append(f'<p class="meta">Duración: {_esc(dur)}</p>')
        summary = interview.get("summary") or []
        if summary:
            parts.append("<h3>Control de calidad automático</h3><ul>" + "".join(f"<li>{_esc(s)}</li>" for s in summary) + "</ul>")
        if variants:
            parts.append('<h3>Variantes</h3><dl class="legend">' + "".join(
                f"<dt>{_esc(v.get('label', v.get('key')))}</dt><dd>{_esc(v.get('note', ''))}</dd>" for v in variants) + "</dl>")
        head = "".join(f"<th>{_esc(v.get('label', v.get('key')))}</th>" for v in variants)
        parts.append(f'<div class="scroll"><table><thead><tr><th>Fragmento</th>{head}</tr></thead><tbody>')
        for clip in interview.get("clips", []):
            files = clip.get("files", {})
            interval = f"{hms(clip['start'])}–{hms(clip['end'])}"
            first = (
                f'<td class="clip"><span class="key">{_esc(clip.get("key"))}</span>{_esc(interval)}'
                f'<div class="sit">{_esc(clip.get("situation"))}</div>'
                f'<div class="small">{_esc(clip.get("reason"))}</div>'
                '<button type="button" class="seq" data-go="Reproducir todas las variantes en secuencia" '
                'data-stop="Detener">Reproducir todas las variantes en secuencia</button></td>'
            )
            parts.append("<tr>" + first + "".join(_cell(files.get(v.get("key"))) for v in variants) + "</tr>")
        parts.append("</tbody></table></div></section>")
    parts.append(
        "<footer>Las mediciones automáticas (niveles, LUFS, diferencias) no sustituyen la escucha. "
        "La elección de la variante la decide la dirección del proyecto. "
        "Hinweis: Die Wahl der Variante trifft die Projektleitung; die Zahlen sind technische Anhaltspunkte.</footer>"
    )
    parts.append(f"<script>{_COMPARE_JS}</script></body></html>\n")
    return "\n".join(parts)


# -- speaker review ------------------------------------------------------------------------------


def speaker_samples(
    doc: dict,
    diarization: dict,
    *,
    per_speaker: int = 4,
    min_len: float = 2.5,
    max_len: float = 6.0,
    min_share: float = 0.8,
) -> dict[str, list[dict]]:
    """Short, unambiguous voice samples per technical speaker id.

    A sample is an exclusive diarization segment of at least ``min_len`` s, shortened to ``max_len``
    around its centre, in which no other speaker's regular segment is active and at least
    ``min_share`` of the words are ``assigned`` to that speaker. Samples are spread over the
    recording (one per equal part first). Returns ``{speaker: [{"start", "end",
    "words_assigned_share", "n_words"}, ...]}`` in time order; a speaker without a qualifying
    segment gets an empty list (nothing is invented).
    """
    speakers = list(diarization.get("speakers") or sorted({s for _, _, s in diarization.get("exclusive", [])}))
    regular = [(float(s), float(e), spk) for s, e, spk in diarization.get("regular", [])]
    words = _timed(doc.get("words", []))
    duration = _duration(doc) or max((e for _, e, _ in regular), default=0.0) or 1.0
    result: dict[str, list[dict]] = {}
    for spk in speakers:
        others = [(s, e) for s, e, who in regular if who != spk]
        cands: list[dict] = []
        for s, e, who in diarization.get("exclusive", []):
            if who != spk or e - s < min_len:
                continue
            s, e = float(s), float(e)
            if e - s > max_len:
                centre = (s + e) / 2
                s, e = centre - max_len / 2, centre + max_len / 2
            s, e = round(s, 3), round(e, 3)
            if any(o_s < e and s < o_e for o_s, o_e in others):
                continue
            inside = [w for w in words if s <= (w["start"] + w["end"]) / 2 < e]
            if not inside:
                continue
            share = sum(1 for w in inside if w.get("speaker") == spk and w.get("attribution") == "assigned") / len(inside)
            if share >= min_share:
                cands.append({"start": s, "end": e, "words_assigned_share": round(share, 3), "n_words": len(inside)})
        picked: list[dict] = []
        bins = max(1, per_speaker)
        for b in range(bins):
            lo, hi = duration * b / bins, duration * (b + 1) / bins
            pool = [c for c in cands if lo <= (c["start"] + c["end"]) / 2 < hi or (b == bins - 1 and (c["start"] + c["end"]) / 2 >= hi)]
            if pool and len(picked) < per_speaker:
                picked.append(min(pool, key=lambda c: (-c["words_assigned_share"], -(c["end"] - c["start"]), c["start"])))
        while len(picked) < per_speaker:
            rest = [c for c in cands if c not in picked]
            if not rest:
                break
            picked.append(max(rest, key=lambda c: (min((abs(c["start"] - p["start"]) for p in picked), default=0.0),
                                                   c["words_assigned_share"], -c["start"])))
        result[spk] = sorted(picked, key=lambda c: c["start"])
    return result


def build_speaker_review_page(interview_label: str, speakers: dict, samples: dict, sample_files: dict) -> str:
    """Self-contained HTML (Spanish UI) to check the speaker mapping by ear.

    ``speakers`` is the ``speakers`` mapping of the transcript or of ``speakers.json`` (``label``,
    ``status``, ``basis``, ``share``); ``samples`` comes from :func:`speaker_samples`;
    ``sample_files[speaker]`` is the list of relative audio paths in the order of ``samples[speaker]``.
    """
    status_text = {"provisional": "provisional", "confirmed": "confirmado"}
    cards = []
    for sid in sorted(speakers):
        entry = speakers[sid] or {}
        status = str(entry.get("status", ""))
        share = entry.get("share")
        share_text = f"{share * 100:.1f} %" if isinstance(share, (int, float)) else "—"
        rows = []
        files = list(sample_files.get(sid, []))
        for sample, path in zip(samples.get(sid, []), files):
            if not path:
                continue
            assigned = f"{sample.get('words_assigned_share', 0) * 100:.0f}"
            rows.append(
                f'<div class="sample"><span>{_esc(hms(sample["start"]))}–{_esc(hms(sample["end"]))} · '
                f'{_esc(assigned)} % asignadas</span>'
                f'<audio controls preload="none" src="{_rel_path(path)}"></audio></div>'
            )
        body = "".join(rows) or '<p class="note">Sin muestras inequívocas para este hablante.</p>'
        cards.append(
            f'<div class="card"><h2>{_esc(sid)} → {_esc(entry.get("label", ""))} '
            f'<span class="badge {_esc(status)}">{_esc(status_text.get(status, status))}</span></h2>'
            f'<p class="meta">Tiempo de habla: {_esc(share_text)} · Base: {_esc(entry.get("basis", ""))}</p>{body}</div>'
        )
    example = (
        '{\n  "speakers": {\n    "SPEAKER_00": {"label": "PILOT_001", "status": "confirmed", "basis": "..."},\n'
        '    "SPEAKER_01": {"label": "INT", "status": "confirmed", "basis": "..."}\n  }\n}'
    )
    how = (
        '<div class="box"><h3>Cómo cambiar la asignación</h3>'
        "<p>Escuche las muestras. Si una etiqueta no corresponde a la voz, edite <code>speakers.json</code> de la entrevista "
        "(las etiquetas solo se cambian ahí; las palabras y los turnos no se tocan):</p>"
        f"<pre>{_esc(example)}</pre>"
        "<p>o ejecute:</p>"
        "<pre>python -m mares.transcription speakers &lt;SERIES&gt; &lt;ID&gt; --set SPEAKER_00=INT --confirm</pre>"
        "<p>y después regenere las salidas:</p>"
        "<pre>python -m mares.transcription render &lt;SERIES&gt;</pre>"
        "<p>La regeneración no necesita GPU.</p>"
        '<p class="small">Für die Projektleitung: Zuordnung in <code>speakers.json</code> ändern oder den Befehl oben nutzen, '
        "danach <code>render</code> ausführen; das Neuerzeugen braucht keine GPU.</p></div>"
    )
    page = [
        '<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Revisión de hablantes · {_esc(interview_label)}</title><style>{_CSS}</style></head><body>",
        f"<h1>Revisión de hablantes · {_esc(interview_label)}</h1>",
        '<p class="meta">Identificadores técnicos, etiqueta actual y muestras de voz</p>',
        how,
        *cards,
        "<footer>Las muestras se eligieron automáticamente (segmentos sin otro hablante activo); no sustituyen la escucha. "
        "La confirmación de las etiquetas la decide la dirección del proyecto.</footer>",
        "<script>(function(){var all=[].slice.call(document.querySelectorAll('audio'));all.forEach(function(a){"
        "a.addEventListener('play',function(){all.forEach(function(o){if(o!==a){o.pause();}});});});})();</script>",
        "</body></html>\n",
    ]
    return "\n".join(page)
