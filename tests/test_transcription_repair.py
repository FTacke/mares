"""Targeted repair of a studio version from the mastered original (synthetic signals only)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mares.transcription import audio, pipeline, repair

RATE = 8000


def _repair(**kw):
    return {"id": "R1", "finding": "reuse@2.00", "start": 2.0, "end": 3.0, "fade_in": 0.1, "fade_out": 0.05, "decided_by": "PL"} | kw


def _write_repairs(folder: Path, repairs: list[dict], **kw) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    doc = {"schema": repair.SCHEMA, "interview_id": "pilot_000", "studio": "reuse", "donor": "original_studio", "repairs": repairs} | kw
    (folder / repair.FILE).write_text(json.dumps(doc), encoding="utf-8")


def test_weights_are_one_inside_linear_in_the_fades_and_zero_elsewhere():
    w = repair.weights(5 * RATE, RATE, [_repair()])
    t = np.arange(5 * RATE) / RATE
    assert np.all(w[(t >= 2.0) & (t <= 3.0)] == 1.0)
    assert np.all(w[(t < 1.9) | (t > 3.05)] == 0.0)
    assert w[int(1.95 * RATE)] == pytest.approx(0.5, abs=1e-3)
    assert w[int(3.025 * RATE)] == pytest.approx(0.5, abs=1e-3)
    assert np.all(np.diff(w[(t >= 1.9) & (t < 2.0)]) > 0)


def test_splice_takes_donor_inside_keeps_studio_outside_and_the_length():
    rng = np.random.default_rng(0)
    studio = (0.1 * rng.standard_normal(5 * RATE)).astype(np.float32)
    donor = (0.1 * rng.standard_normal(5 * RATE)).astype(np.float32)
    out = repair.splice(studio, donor, RATE, [_repair()], {"R1": 0.0})
    assert out.shape == studio.shape
    inside = slice(int(2.0 * RATE) + 1, int(3.0 * RATE))
    assert np.allclose(out[inside], donor[inside])
    assert repair.outside_unchanged(studio, out, RATE, [_repair()]) == 0
    gained = repair.splice(studio, donor, RATE, [_repair()], {"R1": -6.0})
    assert np.allclose(gained[inside], donor[inside] * 10 ** (-6 / 20), atol=1e-6)


def test_splice_refuses_versions_of_different_length():
    with pytest.raises(repair.RepairError):
        repair.splice(np.zeros(100, np.float32), np.zeros(101, np.float32), RATE, [_repair(start=0.001, end=0.002, fade_in=0, fade_out=0)], {})


def test_level_gain_follows_the_same_speaker_and_is_limited():
    t = np.arange(20 * RATE) / RATE
    tone = np.sin(2 * np.pi * 220 * t).astype(np.float32) * 0.2
    donor = tone.copy()
    studio = tone * 10 ** (-2 / 20)                       # studio 2 dB quieter for speaker A
    studio[10 * RATE:] = tone[10 * RATE:] * 10 ** (5 / 20)  # and 5 dB louder for speaker B
    exclusive = [[1.0, 8.0, "A"], [11.0, 18.0, "B"]]
    a = repair.level_gain_db(studio, donor, RATE, exclusive, "A", 9.0)
    assert a["gain_db"] == pytest.approx(-2.0, abs=0.05) and not a["limited"]
    b = repair.level_gain_db(studio, donor, RATE, exclusive, "B", 9.0)
    assert b["gain_db"] == pytest.approx(3.0) and b["limited"] and b["measured_db"] == pytest.approx(5.0, abs=0.05)
    assert repair.level_gain_db(studio, donor, RATE, exclusive, "C", 9.0) == {"gain_db": 0.0, "frames": 0, "measured_db": None, "limited": False}


def test_read_validates_the_repair_list(tmp_path):
    assert repair.read(tmp_path) is None
    _write_repairs(tmp_path, [_repair()])
    assert repair.read(tmp_path)["repairs"][0]["id"] == "R1"
    _write_repairs(tmp_path, [_repair(), _repair(id="R1", start=2.9, end=4.0)])
    with pytest.raises(repair.RepairError, match="repeated"):
        repair.read(tmp_path)
    _write_repairs(tmp_path, [_repair(decided_by="")])
    with pytest.raises(repair.RepairError, match="decided_by"):
        repair.read(tmp_path)
    _write_repairs(tmp_path, [_repair(end=1.0)])
    with pytest.raises(repair.RepairError, match="invalid"):
        repair.read(tmp_path)
    _write_repairs(tmp_path, [_repair()], donor="resemble_studio")
    with pytest.raises(repair.RepairError, match="donor"):
        repair.read(tmp_path)


def _selection_ctx(tmp_path: Path) -> SimpleNamespace:
    records = {"qa_reuse": SimpleNamespace(details={"passed": True, "failures": []}),
               "loss_reuse": SimpleNamespace(status="done", details={"severe": False, "missing_word_share": 0.005, "findings_with_words": 2,
                                                                     "words_in_findings": 5, "words_missing_in_findings": 3})}
    return SimpleNamespace(manifest=lambda iid: SimpleNamespace(stages=records), folder=lambda iid: tmp_path / iid)


def test_repaired_content_loss_keeps_the_studio_version(tmp_path):
    ctx = _selection_ctx(tmp_path)
    review = tmp_path / "pilot_000" / "qa" / "loss_review.json"
    review.parent.mkdir(parents=True)
    review.write_text(json.dumps({"findings": [{"id": "reuse@2.00", "judgement": "content_lost"}]}), encoding="utf-8")
    assert pipeline.automatic_selection(ctx, "pilot_000")["studio"] == "original"   # confirmed loss, no repair
    _write_repairs(tmp_path / "pilot_000", [_repair()])
    chosen = pipeline.automatic_selection(ctx, "pilot_000")
    assert chosen["studio"] == "reuse"
    assert any("repaired from the mastered original (reuse@2.00" in r for r in chosen["reasons"])
    _write_repairs(tmp_path / "pilot_000", [_repair(finding="reuse@9.99")])          # a repair elsewhere does not count
    assert pipeline.automatic_selection(ctx, "pilot_000")["studio"] == "original"


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="FFmpeg is not installed")
def test_apply_repairs_writes_a_lossless_master_identical_outside_the_passage(tmp_path):
    rate = 16000
    t = np.arange(6 * rate) / rate
    speech = (0.3 * np.sin(2 * np.pi * 200 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t))).astype(np.float32)
    studio = speech.copy()
    studio[int(2.0 * rate):int(3.0 * rate)] = 0.0                                   # the studio version lost a passage
    folder = tmp_path / "pilot_000"
    audio.write_flac(folder / "enhancement/reuse_studio.flac", studio, rate)
    audio.write_flac(folder / "enhancement/original_studio.flac", speech, rate)
    (folder / "diarization").mkdir(parents=True)
    (folder / "diarization/dz2v2.json").write_text(json.dumps({"exclusive": [[0.5, 1.8, "SPEAKER_00"], [2.0, 3.0, "SPEAKER_00"],
                                                                               [3.5, 5.5, "SPEAKER_00"]]}), encoding="utf-8")
    (folder / "qa").mkdir()
    (folder / "qa/loss_review.json").write_text(json.dumps({"findings": [{"id": "reuse@2.00", "cluster": "SPEAKER_00",
                                                                          "judgement": "content_lost"}]}), encoding="utf-8")
    _write_repairs(folder, [_repair(start=1.95, end=3.05)])
    ctx = SimpleNamespace(folder=lambda iid: folder)
    record = pipeline._apply_repairs(ctx, "pilot_000", folder, "enhancement/reuse_studio.flac", repair.read(folder))
    out = audio.decode(folder / "audio_studio.flac", rate=rate, channels=1).ravel()
    ref_studio = audio.decode(folder / "enhancement/reuse_studio.flac", rate=rate, channels=1).ravel()
    ref_speech = audio.decode(folder / "enhancement/original_studio.flac", rate=rate, channels=1).ravel()
    assert len(out) == len(ref_studio)
    assert record["outside_changed_samples"] == 0
    assert record["regions"][0]["level"]["gain_db"] == pytest.approx(0.0, abs=0.05)
    inside = slice(int(2.0 * rate), int(3.0 * rate))
    assert np.allclose(out[inside], ref_speech[inside], atol=1e-4)                 # the passage is back, on the same time line
    assert np.array_equal(out[: int(1.80 * rate)], ref_studio[: int(1.80 * rate)])


def test_overlapping_and_near_repairs_are_joined_into_one_region():
    reps = [_repair(id="R1", start=2.0, end=3.0, fade_in=0.1, fade_out=0.1), _repair(id="R2", start=3.3, end=4.0, fade_in=0.1, fade_out=0.2),
            _repair(id="R3", start=8.0, end=8.5, fade_in=0.1, fade_out=0.1)]
    regs = repair.regions(reps, 10.0)
    assert [r["members"] for r in regs] == [["R1", "R2"], ["R3"]]
    assert (regs[0]["start"], regs[0]["end"], regs[0]["fade_in"], regs[0]["fade_out"]) == (2.0, 4.0, 0.1, 0.2)
    assert regs[0]["id"] == "R1+R2"


def test_fades_at_the_recording_edges_are_shortened_not_refused():
    regs = repair.regions([_repair(id="R1", start=0.05, end=1.0, fade_in=0.2, fade_out=0.1),
                           _repair(id="R2", start=9.0, end=9.95, fade_in=0.1, fade_out=0.3)], 10.0)
    assert regs[0]["fade_in"] == pytest.approx(0.05) and regs[1]["fade_out"] == pytest.approx(0.05)
    with pytest.raises(repair.RepairError, match="outside"):
        repair.regions([_repair(id="R9", start=9.0, end=10.5)], 10.0)


def test_splice_of_several_regions_is_deterministic_and_untouched_outside():
    rate = 1000
    rng = np.random.default_rng(0)
    studio = rng.normal(0, 0.1, 10 * rate).astype(np.float32)
    donor = rng.normal(0, 0.1, 10 * rate).astype(np.float32)
    regs = repair.regions([_repair(id="R1", start=2.0, end=3.0), _repair(id="R2", start=6.0, end=6.5)], 10.0)
    one = repair.splice(studio, donor, rate, regs, {"R1": -1.0, "R2": 0.5})
    two = repair.splice(studio, donor, rate, regs, {"R1": -1.0, "R2": 0.5})
    assert np.array_equal(one, two)
    assert repair.outside_unchanged(studio, one, rate, regs) == 0
    assert len(one) == len(studio)
