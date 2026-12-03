"""FFmpeg-dependent parts of the narrative pipeline, on tiny synthetic signals.

Skipped as a whole when FFmpeg or FFprobe is not on ``PATH``. Nothing here touches research data or
a configured root; all files live in ``tmp_path``.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import numpy as np
import pytest

from mares.transcription import audio, master, series

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="FFmpeg is not installed")


def tone(freq: float, seconds: float = 0.5, rate: int = 16000) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def write_tone(path: Path, freq: float, seconds: float = 0.5) -> None:
    audio.write_flac(path, tone(freq, seconds), 16000, bits=16)


def listing(folder: Path) -> dict[str, str]:
    return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir") for p in sorted(folder.iterdir())}


# -- audio ---------------------------------------------------------------------------------------


def test_flac_round_trip_keeps_length_and_samples(tmp_path):
    signal = tone(440, 1.25)
    path = tmp_path / "t.flac"
    audio.write_flac(path, signal, 16000, bits=24)
    info = audio.probe(path)
    assert info["sample_rate"] == 16000 and info["channels"] == 1 and info["codec"] == "flac"
    decoded = audio.decode(path, rate=16000, channels=1)
    assert decoded.shape == (len(signal), 1)
    assert np.max(np.abs(decoded[:, 0] - signal)) < 1e-3


def test_decode_resamples_and_downmixes(tmp_path):
    stereo = np.stack([tone(440, 1.0), tone(660, 1.0)], axis=1)
    path = tmp_path / "s.flac"
    audio.write_flac(path, stereo, 16000, bits=16)
    assert audio.decode(path, rate=16000).shape == (16000, 2)
    assert audio.decode(path, rate=8000, channels=1).shape == (8000, 1)


def test_loudness_of_a_real_signal(tmp_path):
    path = tmp_path / "t.flac"
    audio.write_flac(path, tone(1000, 3.0, 48000) * 0.5, 48000, bits=24)
    values = audio.loudness(path)
    assert values["integrated_lufs"] is not None and -40 < values["integrated_lufs"] < -10
    assert values["true_peak_dbtp"] is not None and -20 < values["true_peak_dbtp"] < -13
    assert values["lra_lu"] is not None


# -- series.scan ---------------------------------------------------------------------------------


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    folder = tmp_path / "inbox"
    folder.mkdir()
    write_tone(folder / "pilot_001_maria lopez.flac", 300)
    write_tone(folder / "Pilot_002.flac", 400)
    write_tone(folder / "pilot_003_a.flac", 500)
    shutil.copyfile(folder / "pilot_003_a.flac", folder / "pilot_003_copy.flac")  # same content
    write_tone(folder / "pilot_004_x.flac", 600)  # same id, different content
    write_tone(folder / "pilot_004_y.flac", 700)
    write_tone(folder / "unnumbered.flac", 800)
    (folder / "notes.txt").write_text("not audio", encoding="utf-8")
    (folder / ".hidden.flac").write_bytes(b"ignored")
    (folder / "subfolder").mkdir()
    return folder


def test_scan_accepts_refuses_and_reports(inbox):
    result = series.scan("s1", inbox)
    assert [i.id for i in result.interviews] == ["pilot_001", "pilot_002", "pilot_003"]
    assert result.by_id("pilot_001").source_name == "pilot_001_maria lopez.flac"
    assert result.by_id("pilot_003").source_name == "pilot_003_a.flac"  # first by name is kept
    assert result.by_id("pilot_001").probe["sample_rate"] == 16000
    refused = {r["file"]: r["reason"] for r in result.refused}
    assert refused["pilot_003_copy.flac"].startswith("duplicate") and "pilot_003_a.flac" in refused["pilot_003_copy.flac"]
    assert refused["pilot_004_x.flac"].startswith("conflict") and refused["pilot_004_y.flac"].startswith("conflict")
    assert refused["notes.txt"] == "not a supported audio file type"
    assert refused["unnumbered.flac"].startswith("no interview id")
    assert ".hidden.flac" not in refused and "subfolder" not in refused
    assert "pilot_004" not in {i.id for i in result.interviews}


def test_scan_refuses_unreadable_audio_with_audio_suffix(tmp_path):
    folder = tmp_path / "inbox"
    folder.mkdir()
    (folder / "pilot_005.flac").write_bytes(b"this is not audio at all")
    result = series.scan("s1", folder)
    assert result.interviews == []
    assert result.refused[0]["reason"].startswith("not readable audio")


def test_scan_never_modifies_the_intake_folder(inbox):
    before = listing(inbox)
    mtimes = {p.name: p.stat().st_mtime_ns for p in inbox.iterdir()}
    series.scan("s1", inbox)
    assert listing(inbox) == before
    assert {p.name: p.stat().st_mtime_ns for p in inbox.iterdir()} == mtimes


def test_scan_carries_case_id_over_by_content_hash(inbox, tmp_path):
    first = series.scan("s1", inbox)
    first.by_id("pilot_002").case_id = "case-0000-1"
    store = tmp_path / "store"
    store.mkdir()
    series.save(first, store)
    loaded = series.SeriesIntake.load(store)
    assert loaded.by_id("pilot_002").case_id == "case-0000-1"
    (inbox / "Pilot_002.flac").rename(inbox / "pilot_002_renamed.flac")  # same content, other name
    second = series.scan("s1", inbox, previous=loaded)
    assert second.by_id("pilot_002").case_id == "case-0000-1"
    assert second.by_id("pilot_001").case_id is None
    assert series.scan("s1", inbox).by_id("pilot_002").case_id is None


# -- master --------------------------------------------------------------------------------------


def _speech_with_clicks(seconds: int, rate: int, click_times: list[float]) -> np.ndarray:
    rng = np.random.default_rng(7)
    n = seconds * rate
    parts, total = [], 0
    while total < n:
        length = int(rng.uniform(0.2, 0.5) * rate)
        parts.append(np.full(length, 0.003 if rng.random() < 0.2 else rng.uniform(0.02, 0.1)))
        total += length
    envelope = np.convolve(np.concatenate(parts)[:n], np.hanning(401) / np.hanning(401).sum(), mode="same")
    signal = envelope * rng.standard_normal(n)
    for at in click_times:
        signal[int(round(at * rate))] += 0.6  # a single-sample click
    return signal.astype(np.float32)


def _click_position(x: np.ndarray, expected: int, radius: int) -> int:
    lo = expected - radius
    window = np.abs(np.diff(x[lo : expected + radius]))
    return lo + int(np.argmax(window))


def test_master_keeps_length_loudness_peak_and_timing(tmp_path):
    rate = 48000
    clicks = [10.0, 30.0, 50.0]
    source, target = tmp_path / "in.flac", tmp_path / "out.flac"
    audio.write_flac(source, _speech_with_clicks(60, rate, clicks), rate, bits=24)
    report = master.master(source, target)

    in_frames = audio.decode(source, rate=rate, channels=1).shape[0]
    out = audio.decode(target, rate=rate, channels=1)[:, 0]
    assert len(out) == in_frames  # exactly, not "about"
    assert report["sample_rate"] == rate and report["profile"] == master.PROFILE["name"]

    final = audio.loudness(target)
    assert abs(final["integrated_lufs"] - master.PROFILE["target_lufs"]) <= 1.0
    assert final["true_peak_dbtp"] <= master.PROFILE["max_true_peak_dbtp"] + 1e-6

    source_x = audio.decode(source, rate=rate, channels=1)[:, 0]
    for at in clicks:
        centre = int(at * rate)
        original = _click_position(source_x, centre, 200)
        mastered = _click_position(out, centre, 200)
        assert abs(mastered - original) <= 0.0001 * rate  # within 0.1 ms (4.8 samples)
