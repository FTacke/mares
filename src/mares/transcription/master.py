"""Studio mastering: one reproducible FFmpeg chain for every enhancement variant.

The same profile is applied to every model output so that a listening comparison is not decided by
loudness. Steps, in order:

1. ``highpass`` 70 Hz (rumble, handling noise) and two gentle bell EQs: -2 dB at 250 Hz (boxiness),
   +1.5 dB at 3.5 kHz (presence);
2. ``deesser`` with moderate intensity;
3. ``dynaudnorm`` -- *speaker levelling*: a per-frame gain from a smoothed window of a few
   seconds, so a quiet and a loud voice approach the same level. Its ``threshold`` keeps frames
   whose peak stays below -40 dBFS (pauses, residual noise) from being raised, and ``maxgain`` caps the boost
   at 20 dB. Synthetic check: a 16.7 dB gap between two "voices" shrinks to about 5 dB;
4. ``acompressor`` 2:1 with soft knee for the remaining short-term dynamics (no look-ahead, so no
   delay);
5. ``loudnorm`` two-pass to -19 LUFS integrated (linear mode when the measurement permits),
   resampled back to the input rate;
6. a static gain so the true peak is at most -1 dBTP, measured after the fact.

None of these filters shifts the signal in time; that is measured (``qa.timing``) rather than
assumed. Mono in, mono out; sample rate as delivered by the model.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import audio

PROFILE = {
    "name": "mares-studio-v1",
    "target_lufs": -19.0,
    "max_true_peak_dbtp": -1.0,
    "lra_lu": 7.0,
    "pre": (
        "highpass=f=70:poles=2,"
        "equalizer=f=250:t=q:w=1.0:g=-2,"
        "equalizer=f=3500:t=q:w=1.0:g=1.5,"
        "deesser=i=0.35:m=0.5:f=0.5,"
        "dynaudnorm=f=250:g=11:p=0.6:m=10:r=0.0:t=0.01:s=0,"
        "acompressor=threshold=-22dB:ratio=2:attack=15:release=250:knee=4:makeup=1"
    ),
}

_JSON_BLOCK = re.compile(r"\{\s*\"input_i\".*?\}", re.S)


def _loudnorm_measure(path: Path, pre: str, target: dict[str, float]) -> dict[str, Any]:
    flt = f"{pre},loudnorm=I={target['I']}:TP={target['TP']}:LRA={target['LRA']}:print_format=json"
    result = audio.run([audio.tool("ffmpeg"), "-hide_banner", "-nostats", "-nostdin", "-i", str(path), "-af", flt, "-f", "null", "-"])
    match = _JSON_BLOCK.search(result.stderr.decode("utf-8", "replace"))
    if match is None:
        raise audio.AudioError("loudnorm measurement not found")
    return json.loads(match.group(0))


def master(path_in: Path, path_out: Path, *, profile: dict[str, Any] = PROFILE) -> dict[str, Any]:
    """Master ``path_in`` (mono) into ``path_out`` (FLAC 24 bit at the input rate)."""
    info = audio.probe(path_in)
    rate = info["sample_rate"]
    target = {"I": profile["target_lufs"], "TP": profile["max_true_peak_dbtp"] - 0.5, "LRA": profile["lra_lu"]}
    measured = _loudnorm_measure(path_in, profile["pre"], target)
    second = (
        f"loudnorm=I={target['I']}:TP={target['TP']}:LRA={target['LRA']}"
        f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
        f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
        f":offset={measured['target_offset']}:linear=true"
    )
    chain = f"{profile['pre']},{second},aresample={rate}:resampler=soxr:precision=28"
    stage = path_out.with_name(path_out.stem + ".stage1.flac")
    audio.run([audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(path_in),
               "-af", chain, "-ac", "1", "-ar", str(rate), "-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", str(stage)])
    first = audio.loudness(stage)
    gain_db = 0.0
    if first["true_peak_dbtp"] is not None and first["true_peak_dbtp"] > profile["max_true_peak_dbtp"]:
        gain_db = profile["max_true_peak_dbtp"] - first["true_peak_dbtp"] - 0.05
    tmp = path_out.with_name(path_out.name + ".partial.flac")
    audio.run([audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(stage),
               "-af", f"volume={gain_db:.3f}dB", "-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24", str(tmp)])
    stage.unlink()
    tmp.replace(path_out)
    final = audio.loudness(path_out)
    out_info = audio.probe(path_out)
    return {
        "profile": profile["name"],
        "filter_chain": chain,
        "first_pass": {k: measured[k] for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")},
        "normalization_type": measured.get("normalization_type"),
        "static_gain_db": round(gain_db, 3),
        "result": final,
        "sample_rate": out_info["sample_rate"],
        "duration": out_info["duration"],
    }
