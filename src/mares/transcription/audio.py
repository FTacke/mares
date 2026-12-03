"""Audio input and output through FFmpeg, and the measurements the pipeline relies on.

The **time base** of an interview is the decoded PCM of its original file as FFmpeg produces it:
sample 0 is the first sample FFmpeg outputs (encoder delay and priming removed as the container
declares them). Every working copy, model input and listening version is derived from that one
decode, so a second on any of them is the same second of the recording.

FFmpeg and FFprobe are found on ``PATH``; there is no configured location and no bundled binary.
Nothing here writes into an intake folder.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

AUDIO_SUFFIXES = {".wav", ".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".mp4", ".aif", ".aiff"}


class AudioError(RuntimeError):
    pass


def tool(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise AudioError(f"{name} is not on PATH; install FFmpeg (it provides ffmpeg and ffprobe)")
    return found


def run(args: list[str]) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True)
    if result.returncode != 0:
        # stderr of FFmpeg names files; only its last line is kept, and callers do not log it as is.
        tail = result.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no message"]
        raise AudioError(f"{Path(args[0]).stem} failed (exit {result.returncode}): {tail[0]}")
    return result


def ffmpeg_version() -> str:
    out = run([tool("ffmpeg"), "-hide_banner", "-version"]).stdout.decode("utf-8", "replace")
    return out.splitlines()[0] if out else "unknown"


def probe(path: Path) -> dict[str, Any]:
    """Container and first audio stream properties."""
    out = run(
        [
            tool("ffprobe"), "-v", "error", "-select_streams", "a:0",
            "-show_entries",
            "format=format_name,duration,bit_rate:stream=codec_name,sample_rate,channels,channel_layout,bit_rate,start_time,duration",
            "-of", "json", str(path),
        ]
    ).stdout
    data = json.loads(out)
    streams = data.get("streams") or []
    if not streams:
        raise AudioError("no audio stream")
    stream, fmt = streams[0], data.get("format", {})
    try:
        if int(stream.get("sample_rate") or 0) <= 0 or int(stream.get("channels") or 0) <= 0:
            raise AudioError("no decodable audio stream (sample rate or channel count is zero)")
    except ValueError as error:
        raise AudioError("no decodable audio stream") from error

    def num(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    return {
        "container": fmt.get("format_name"),
        "codec": stream.get("codec_name"),
        "sample_rate": int(stream["sample_rate"]),
        "channels": int(stream["channels"]),
        "channel_layout": stream.get("channel_layout"),
        "bit_rate": num(stream.get("bit_rate")) or num(fmt.get("bit_rate")),
        "start_time": num(stream.get("start_time")),
        "duration": num(stream.get("duration")) or num(fmt.get("duration")),
    }


def decode(path: Path, *, rate: int, channels: int | None = None, start: float | None = None, seconds: float | None = None) -> np.ndarray:
    """Decode to float32 PCM, shape ``(frames, channels)``. ``channels=None`` keeps the source layout."""
    args = [tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start is not None:
        args += ["-ss", f"{start:.6f}"]
    args += ["-i", str(path)]
    if seconds is not None:
        args += ["-t", f"{seconds:.6f}"]
    args += ["-vn", "-map", "0:a:0", "-af", "aresample=resampler=soxr:precision=28", "-ar", str(rate)]
    if channels is not None:
        args += ["-ac", str(channels)]
    args += ["-f", "f32le", "-acodec", "pcm_f32le", "-"]
    raw = run(args).stdout
    data = np.frombuffer(raw, dtype="<f4")
    if channels is None:
        channels = probe(path)["channels"]
    return data.reshape(-1, channels).copy()


def write_flac(path: Path, samples: np.ndarray, rate: int, *, bits: int = 24) -> None:
    """Write mono or multi-channel float PCM as FLAC (lossless, ``bits`` per sample)."""
    samples = np.asarray(samples, dtype="<f4")
    if samples.ndim == 1:
        samples = samples[:, None]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".partial.flac")
    fmt = {16: "s16", 24: "s32"}[bits]
    args = [
        tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "f32le", "-ar", str(rate), "-ac", str(samples.shape[1]), "-i", "-",
        "-c:a", "flac", "-sample_fmt", fmt,
    ]
    if bits == 24:
        args += ["-bits_per_raw_sample", "24"]
    args += [str(tmp)]
    result = subprocess.run(args, input=samples.tobytes(), capture_output=True)
    if result.returncode != 0:
        raise AudioError(f"writing FLAC failed (exit {result.returncode})")
    tmp.replace(path)


# -- channel analysis --------------------------------------------------------------------------


def db(value: float) -> float:
    return float(20 * np.log10(max(float(value), 1e-12)))


@dataclass
class ChannelDecision:
    method: str  # "mono_source" | "mean" | "left" | "right"
    reason: str
    measurements: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"method": self.method, "reason": self.reason, "measurements": self.measurements}


DEAD_CHANNEL_DB = 20.0  # a channel this much quieter than the other carries nothing usable
ANTIPHASE_CORRELATION = -0.3  # summing would cancel speech


def analyse_channels(stereo: np.ndarray, rate: int) -> ChannelDecision:
    """Decide how the model input is derived from a (multi-)channel original, with the numbers.

    The mean of the channels keeps everything either microphone picked up (both voices in a
    two-microphone set-up), so it is the rule. Exceptions are measured, not assumed: a channel
    that carries (almost) nothing, and channels in opposite phase, where a sum would cancel.
    """
    if stereo.shape[1] == 1:
        return ChannelDecision("mono_source", "the original has one channel", {})
    if stereo.shape[1] != 2:
        return ChannelDecision("mean", f"{stereo.shape[1]} channels are averaged", {"channels": stereo.shape[1]})
    left, right = stereo[:, 0].astype(np.float64), stereo[:, 1].astype(np.float64)
    rms_l, rms_r = np.sqrt(np.mean(left**2)), np.sqrt(np.mean(right**2))
    corr = float(np.corrcoef(left, right)[0, 1]) if rms_l > 0 and rms_r > 0 else 0.0
    # Level difference per second: a two-microphone recording shows a bimodal pattern.
    hop = rate
    n = len(left) // hop
    win_l = np.sqrt(np.mean(left[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9
    win_r = np.sqrt(np.mean(right[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9
    diff = 20 * np.log10(win_l / win_r)
    measurements = {
        "rms_left_dbfs": round(db(rms_l), 2),
        "rms_right_dbfs": round(db(rms_r), 2),
        "correlation": round(corr, 4),
        "side_dbfs": round(db(np.sqrt(np.mean((left - right) ** 2)) / 2), 2),
        "level_difference_db_p10_p50_p90": [round(float(v), 2) for v in np.percentile(diff, [10, 50, 90])] if n else None,
        "identical_channels": bool(np.allclose(left, right, atol=1e-6)),
    }
    gap = db(rms_l) - db(rms_r)
    if measurements["identical_channels"]:
        return ChannelDecision("mean", "both channels are identical (dual mono)", measurements)
    if abs(gap) >= DEAD_CHANNEL_DB:
        side = "left" if gap > 0 else "right"
        return ChannelDecision(side, f"the other channel is {abs(gap):.1f} dB quieter and carries no usable signal", measurements)
    if corr <= ANTIPHASE_CORRELATION:
        side = "left" if gap >= 0 else "right"
        return ChannelDecision(side, f"channels are in opposite phase (correlation {corr:.2f}); a sum would cancel speech", measurements)
    return ChannelDecision("mean", "mean of both channels keeps what either channel recorded", measurements)


def to_mono(stereo: np.ndarray, decision: ChannelDecision) -> np.ndarray:
    if decision.method == "mono_source":
        return stereo[:, 0].copy()
    if decision.method == "left":
        return stereo[:, 0].copy()
    if decision.method == "right":
        return stereo[:, 1].copy()
    return stereo.mean(axis=1).astype(np.float32)


# -- measurements ------------------------------------------------------------------------------

_EBU_SUMMARY = re.compile(r"I:\s+(-?[\d.]+|-inf) LUFS.*?LRA:\s+(-?[\d.]+) LU.*?Peak:\s+(-?[\d.]+|-inf) dBFS", re.S)  # path-literal-ok: EBU R128 summary


def loudness(path: Path) -> dict[str, float | None]:
    """Integrated loudness (LUFS), loudness range (LU) and true peak (dBTP) after ITU-R BS.1770."""
    result = run(
        [tool("ffmpeg"), "-hide_banner", "-nostats", "-nostdin", "-i", str(path), "-map", "0:a:0",
         "-af", "ebur128=peak=true", "-f", "null", "-"]
    )
    text = result.stderr.decode("utf-8", "replace")
    summary = text[text.rfind("Summary:"):]
    match = _EBU_SUMMARY.search(summary)
    if match is None:
        raise AudioError("could not read the EBU R128 summary")

    def value(s: str) -> float | None:
        return None if s == "-inf" else float(s)

    return {"integrated_lufs": value(match.group(1)), "lra_lu": value(match.group(2)), "true_peak_dbtp": value(match.group(3))}
