"""Listening helpers: clip selection, cutting, loudness gain, comparison and speaker pages (synthetic only)."""

from __future__ import annotations

import re
import shutil

import numpy as np
import pytest

from mares.transcription import audio, listening
from mares.transcription.listening import LevelTrack

RATE = 8000
DURATION = 400.0
S0, S1 = "SPEAKER_00", "SPEAKER_01"

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="FFmpeg not on PATH")


def _word(index: int, text: str, start: float, end: float, speaker: str, attribution: str = "assigned") -> dict:
    return {"id": f"w{index:06d}", "text": text, "start": start, "end": end, "probability": 0.9, "speaker": speaker,
            "attribution": attribution, "overlap": False, "timed": True, "origin": "asr", "asr_index": index}


def make_case(*, overlap: bool = False, laughter: bool = False):
    """A 400 s synthetic interview with known situations; returns (doc, diarization, levels)."""
    words: list[dict] = []
    turns: list[dict] = []
    regular: list[list] = []
    exclusive: list[list] = []
    spans: list[tuple[float, float, float]] = []  # start, end, level dBFS

    def speak(speaker, start, end, step, level, text="vale", seg=True, turn=True, length=0.3):
        first = len(words)
        t = start
        while t + length <= end + 1e-9:
            words.append(_word(len(words), text, round(t, 3), round(t + length, 3), speaker))
            t += step
        spans.append((start, end, level))
        if turn:
            turns.append({"id": f"t{len(turns):04d}", "speaker": speaker, "start": start, "end": end, "text": "x",
                          "word_ids": [w["id"] for w in words[first:]], "continues": False, "overlap": False, "uncertain": False})
        if seg:
            regular.append([start, end, speaker])
            exclusive.append([start, end, speaker])

    speak(S0, 20, 80, 0.4, -20)                      # continuous speech
    speak(S0, 100, 130, 0.4, -35)                    # quiet speech
    for k in range(22):                              # dialogue 150-238: S0 long, S1 one short word
        base = 150 + 4 * k
        speak(S0, base, base + 3, 0.4, -20)
        speak(S1, base + 3, base + 3.9, 1.0, -32, length=0.9)
        regular[-1][1] = exclusive[-1][1] = base + 4
    speak(S0, 260, 275, 0.5, -20, seg=False)         # a stretch where the diarization may overlap
    regular.append([260, 275, S0])
    if overlap:
        regular.append([268, 271, S1])
        exclusive.append([260, 268, S0])
        exclusive.append([271, 275, S0])
    else:
        exclusive.append([260, 275, S0])
    speak(S0, 300, 312, 0.5, -20, text="jajaja" if laughter else "vale")
    speak(S1, 330, 380, 0.5, -25)                    # a long S1 stretch
    # decoy: attributed to nobody although the diarization says S1
    words.extend(_word(len(words), "eh", 385 + 0.5 * i, 385.3 + 0.5 * i, None, "unassigned") for i in range(18))
    regular.append([385, 395, S1])
    exclusive.append([385, 395, S1])

    rng = np.random.default_rng(7)
    signal = rng.normal(0, 1e-5, int(DURATION * RATE))
    for start, end, level in spans:
        a, b = int(start * RATE), int(end * RATE)
        signal[a:b] += rng.normal(0, 10 ** (level / 20), b - a)
    doc = {"audio": {"duration": DURATION}, "words": words, "turns": turns,
           "speakers": {S0: {"label": "test_001", "status": "provisional", "basis": "b"},
                        S1: {"label": "INT", "status": "provisional", "basis": "b"}}}
    diarization = {"speakers": [S0, S1], "regular": regular, "exclusive": exclusive}
    return doc, diarization, LevelTrack.from_signal(signal.astype(np.float32), RATE)


def kinds(clips):
    return {c["kind"] for c in clips}


# -- level track ---------------------------------------------------------------------------------


def test_level_track_measures_frame_rms():
    x = np.concatenate([np.full(RATE, 0.1), np.full(RATE, 0.01)]).astype(np.float32)
    track = LevelTrack.from_signal(x, RATE)
    assert track.frame == pytest.approx(0.05)
    assert track.mean_level(0.1, 0.9) == pytest.approx(-20.0, abs=0.01)
    assert track.mean_level(1.1, 1.9) == pytest.approx(-40.0, abs=0.01)
    mask = track.mask([(1.0, 2.0)])
    assert track.seconds(0, 2, mask) == pytest.approx(1.0)
    assert track.mean_level(0, 2, mask) == pytest.approx(-40.0, abs=0.01)
    assert track.median_level(mask) == pytest.approx(-40.0, abs=0.01)


# -- clip selection ------------------------------------------------------------------------------


def test_select_clips_is_deterministic_bounded_and_non_overlapping():
    doc, diar, levels = make_case(overlap=True, laughter=True)
    first = listening.select_clips(doc, diar, levels)
    assert first == listening.select_clips(doc, diar, levels)
    assert 4 <= len(first) <= 6
    assert [c["key"] for c in first] == list("ABCDEF")[: len(first)]
    ordered = sorted(first, key=lambda c: c["start"])
    assert ordered == first
    for c in first:
        assert c["start"] >= 10 and c["end"] <= DURATION - 10
        assert c["end"] - c["start"] == pytest.approx(30.0)
        assert c["situation"] and c["reason"]
    for a, b in zip(first, first[1:]):
        assert b["start"] >= a["end"] + 5.0


def test_select_clips_reports_present_situations_with_numbers():
    doc, diar, levels = make_case(overlap=True, laughter=True)
    clips = {c["kind"]: c for c in listening.select_clips(doc, diar, levels)}
    assert {"continuous", "quiet", "overlap", "laughter"} <= set(clips)
    assert clips["continuous"]["situation"] == "Habla continua"
    assert clips["quiet"]["start"] < 130 and clips["quiet"]["end"] > 100 and "dB unter" in clips["quiet"]["reason"]
    assert 230 < clips["overlap"]["end"] and clips["overlap"]["start"] < 275
    assert "3,0 s" in clips["overlap"]["reason"]
    assert "jajaja" not in " ".join(c["reason"] for c in clips.values())  # counts, never the text
    for c in clips.values():
        assert re.search(r"\d", c["reason"])


def test_select_clips_claims_nothing_without_evidence():
    doc, diar, levels = make_case(overlap=False, laughter=False)
    clips = listening.select_clips(doc, diar, levels)
    assert "overlap" not in kinds(clips)
    assert "laughter" not in kinds(clips)
    assert not any("Überlappende" in c["reason"] for c in clips)
    doc, diar, levels = make_case(overlap=True, laughter=False)
    assert "laughter" not in kinds(listening.select_clips(doc, diar, levels))
    doc, diar, levels = make_case(overlap=False, laughter=True)
    assert "laughter" in kinds(listening.select_clips(doc, diar, levels))


def test_select_clips_detects_speaker_changes_and_level_difference():
    doc, diar, levels = make_case()
    clips = {c["kind"]: c for c in listening.select_clips(doc, diar, levels)}
    assert "changes" in clips and "kurze Einwürfe" in clips["changes"]["reason"]
    assert "level_diff" in clips
    assert 148 <= clips["level_diff"]["start"] and clips["level_diff"]["end"] <= 240
    assert "12," in clips["level_diff"]["reason"] or "11," in clips["level_diff"]["reason"]


def test_select_clips_fills_with_even_windows_when_nothing_special_exists():
    rng = np.random.default_rng(1)
    signal = rng.normal(0, 1e-3, 200 * RATE).astype(np.float32)
    doc = {"audio": {"duration": 200.0}, "words": [], "turns": [], "speakers": {}}
    clips = listening.select_clips(doc, {"speakers": [], "regular": [], "exclusive": []}, LevelTrack.from_signal(signal, RATE))
    assert len(clips) == 4
    assert {c["situation"] for c in clips} == {"muestra adicional"}
    assert all("keine besondere Situation" in c["reason"] for c in clips)
    for a, b in zip(clips, clips[1:]):
        assert b["start"] >= a["end"] + 5.0
    assert clips[0]["start"] >= 10 and clips[-1]["end"] <= 190


def test_select_clips_short_recording_does_not_fail():
    signal = np.zeros(20 * RATE, dtype=np.float32)
    doc = {"audio": {"duration": 20.0}, "words": [], "turns": []}
    clips = listening.select_clips(doc, {"regular": []}, LevelTrack.from_signal(signal, RATE))
    assert all(0 <= c["start"] < c["end"] <= 20 for c in clips)


# -- cutting and gain ----------------------------------------------------------------------------


@needs_ffmpeg
def test_cut_clip_is_sample_accurate_and_atomic(tmp_path):
    rate = 16000
    x = np.zeros(10 * rate, dtype=np.float32)
    x[int(3.25 * rate)] = 0.9
    src = tmp_path / "src.flac"
    audio.write_flac(src, x, rate, bits=24)
    out = tmp_path / "clips" / "clip.flac"
    listening.cut_clip(src, 3.0, 4.0, out, fade=0.0)
    got = audio.decode(out, rate=rate, channels=1)[:, 0]
    assert len(got) == rate
    assert int(np.argmax(np.abs(got))) == int(0.25 * rate)
    assert got[int(0.25 * rate)] == pytest.approx(0.9, abs=1e-3)
    assert not list(out.parent.glob("*.partial*"))
    info = audio.probe(out)
    assert info["sample_rate"] == rate and info["channels"] == 1

    listening.cut_clip(src, 3.0, 4.0, out, gain_db=-6.0, fade=0.01)  # overwrites atomically
    got = audio.decode(out, rate=rate, channels=1)[:, 0]
    assert len(got) == rate
    assert int(np.argmax(np.abs(got))) == int(0.25 * rate)
    assert got[int(0.25 * rate)] == pytest.approx(0.9 * 10 ** (-6 / 20), abs=2e-3)


@needs_ffmpeg
def test_cut_clip_applies_fades_and_rejects_bad_interval(tmp_path):
    rate = 16000
    src = tmp_path / "tone.flac"
    audio.write_flac(src, 0.5 * np.sin(2 * np.pi * 440 * np.arange(4 * rate) / rate), rate, bits=24)
    out = tmp_path / "c.flac"
    listening.cut_clip(src, 1.0, 2.0, out, fade=0.05)
    got = audio.decode(out, rate=rate, channels=1)[:, 0]
    assert abs(got[0]) < 0.01 and abs(got[-1]) < 0.01
    assert np.abs(got[rate // 2 - 800: rate // 2 + 800]).max() > 0.45
    with pytest.raises(ValueError):
        listening.cut_clip(src, 2.0, 1.0, out)


@needs_ffmpeg
def test_loudness_matched_gain_hits_target_and_respects_peak(tmp_path):
    rate = 48000
    tone = np.sin(2 * np.pi * 1000 * np.arange(5 * rate) / rate)
    quiet = tmp_path / "quiet.flac"
    audio.write_flac(quiet, (10 ** (-30 / 20) * tone).astype(np.float32), rate, bits=24)
    g = listening.loudness_matched_gain(quiet, -23.0)
    assert not g["limited_by_peak"]
    assert g["measured_lufs"] + g["gain_db"] == pytest.approx(-23.0, abs=0.01)
    assert g["expected_lufs"] == pytest.approx(-23.0, abs=0.01)
    assert set(g) >= {"gain_db", "measured_lufs", "measured_true_peak_dbtp", "target_lufs", "limited_by_peak",
                      "expected_lufs", "expected_true_peak_dbtp"}

    loud = tmp_path / "loud.flac"
    audio.write_flac(loud, (10 ** (-3 / 20) * tone).astype(np.float32), rate, bits=24)
    g = listening.loudness_matched_gain(loud, 0.0)
    assert g["limited_by_peak"]
    assert g["expected_true_peak_dbtp"] <= -1.0 + 0.01
    assert g["gain_db"] < -g["measured_lufs"]

    silent = tmp_path / "silent.flac"
    audio.write_flac(silent, np.zeros(rate, dtype=np.float32), rate, bits=24)
    g = listening.loudness_matched_gain(silent, -23.0)
    assert g["gain_db"] == 0.0 and g["measured_lufs"] is None


@needs_ffmpeg
def test_gain_applied_by_cut_clip_matches_the_prediction(tmp_path):
    rate = 48000
    src = tmp_path / "s.flac"
    audio.write_flac(src, (10 ** (-30 / 20) * np.sin(2 * np.pi * 1000 * np.arange(6 * rate) / rate)).astype(np.float32), rate, bits=24)
    plain = tmp_path / "plain.flac"
    listening.cut_clip(src, 0.5, 5.5, plain, fade=0.01)
    gain = listening.loudness_matched_gain(plain, -23.0)
    matched = tmp_path / "matched.flac"
    listening.cut_clip(src, 0.5, 5.5, matched, gain_db=gain["gain_db"], fade=0.01)
    assert audio.loudness(matched)["integrated_lufs"] == pytest.approx(-23.0, abs=0.3)


# -- comparison page -----------------------------------------------------------------------------

EVIL = '<script>alert(1)</script>"&'


def _interviews():
    return [{
        "id": "test_001" + EVIL, "duration": 1011.5, "summary": ["QA " + EVIL, "ok"],
        "variants": [{"key": "original", "label": "Original" + EVIL, "note": "n" + EVIL},
                     {"key": "resemble", "label": "Resemble Enhance + mastering", "note": "n2"}],
        "clips": [{"key": "A", "start": 70.2, "end": 100.2, "situation": "Habla continua" + EVIL, "reason": "Grund " + EVIL,
                   "files": {"original": {"path": "clips/A_original.flac", "lufs": -23.04},
                             "resemble": "clips/A resemble.flac"}},
                  {"key": "B", "start": 3700, "end": 3730, "situation": "s", "reason": "r", "files": {"original": "clips/B.flac"}}],
    }]


def test_comparison_page_escapes_and_is_self_contained():
    page = listening.build_comparison_page("Titel" + EVIL, _interviews())
    assert "<script>alert" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert 'alert(1)</script>' not in page
    assert "http://" not in page and "https://" not in page and "//" not in page.replace("</", "")
    assert not re.search(r"<(link|img|iframe)\b|@import|url\(", page)
    srcs = re.findall(r'\bsrc="([^"]*)"', page)
    assert srcs == ["clips/A_original.flac", "clips/A%20resemble.flac", "clips/B.flac"]
    assert re.findall(r'<audio controls preload="none"', page).__len__() == 3
    assert "00:01:10–00:01:40" in page and "01:01:40–01:02:10" in page
    assert "00:16:51" in page and "-23.0 LUFS" in page
    assert "no sustituyen la escucha" in page and "dirección del proyecto" in page
    assert page.count('class="seq"') == 2 and 'id="samepos"' in page
    assert "#1F2933" in page and "#E6E9ED" in page and "#0072B2" in page


@pytest.mark.parametrize("bad", ["C" + ":/x.flac", "/" + "home/x.flac", "../x.flac", "a\\b.flac", "/abs.flac", "ftp" + "://h/x.flac"])
def test_pages_refuse_non_relative_paths(bad):
    interviews = _interviews()
    interviews[0]["clips"][0]["files"]["original"] = bad
    with pytest.raises(ValueError):
        listening.build_comparison_page("t", interviews)
    with pytest.raises(ValueError):
        listening.build_speaker_review_page("x", {S0: {"label": "L", "status": "provisional"}}, {S0: [{"start": 1, "end": 4}]}, {S0: [bad]})


# -- speaker review ------------------------------------------------------------------------------


def test_speaker_samples_avoid_overlap_and_respect_lengths():
    doc, diar, _ = make_case(overlap=True)
    samples = listening.speaker_samples(doc, diar, per_speaker=4, min_len=2.5, max_len=6.0)
    assert set(samples) == {S0, S1}
    assert len(samples[S0]) == 4
    words = doc["words"]
    for spk, rows in samples.items():
        assert rows == sorted(rows, key=lambda r: r["start"])
        for r in rows:
            assert 2.5 <= r["end"] - r["start"] <= 6.0 + 1e-6
            assert r["words_assigned_share"] >= 0.8
            for s, e, who in diar["regular"]:
                if who != spk:
                    assert not (s < r["end"] and r["start"] < e)
            inside = [w for w in words if r["start"] <= (w["start"] + w["end"]) / 2 < r["end"]]
            assert inside and all(w["speaker"] == spk for w in inside)
    # spread: S0 draws from all four quarters; the unassigned decoy is never used
    quarters = {int((r["start"] + r["end"]) / 2 // (DURATION / 4)) for r in samples[S0]}
    assert quarters == {0, 1, 2, 3}
    assert all(r["start"] < 385 for r in samples[S1])
    assert listening.speaker_samples(doc, diar) == samples  # deterministic


def test_speaker_samples_without_a_qualifying_segment_are_empty():
    doc = {"audio": {"duration": 30.0}, "words": [], "turns": []}
    diar = {"speakers": [S0], "regular": [[0, 10, S0]], "exclusive": [[0, 10, S0]]}
    assert listening.speaker_samples(doc, diar) == {S0: []}


def test_speaker_review_page_content_and_escaping():
    speakers = {S0: {"label": "test_001" + EVIL, "status": "provisional", "basis": "automatic proposal: most speaking time" + EVIL, "share": 0.62},
                S1: {"label": "INT", "status": "confirmed", "basis": "b", "share": 0.3}}
    samples = {S0: [{"start": 20.0, "end": 24.0, "words_assigned_share": 1.0}], S1: []}
    files = {S0: ["speakers/SPEAKER_00_1.flac"], S1: []}
    page = listening.build_speaker_review_page("test_001" + EVIL, speakers, samples, files)
    assert "<script>alert" not in page and "&lt;script&gt;alert(1)" in page
    assert "http://" not in page and "https://" not in page
    assert re.findall(r'\bsrc="([^"]*)"', page) == ["speakers/SPEAKER_00_1.flac"]
    for needle in ("SPEAKER_00", "SPEAKER_01", "provisional", "confirmado", "62.0 %", "speakers.json", "--set SPEAKER_00=INT --confirm",
                   "python -m mares.transcription render", "GPU", "Projektleitung", "Sin muestras"):
        assert needle in page
