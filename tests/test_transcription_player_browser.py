"""Optional browser smoke test of the HTML player.

Runs only where Playwright (and a Chromium-based browser) is available; the repository does not
depend on it, so the normal suite skips this module. Synthetic data only; the page is opened from
``file://`` like a researcher would open it. A short sine MP3 is generated if ``ffmpeg`` is on the
PATH; without it the audio-dependent checks are skipped.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from test_transcription_player import make_turn, make_word  # noqa: E402

from mares.transcription import player  # noqa: E402
from mares.transcription.transcript import validate  # noqa: E402

N_TURNS = 24
WORDS_PER_TURN = 12
STEP = 0.5
VOCAB = ["casa", "grande", "río", "Ñandú", "tiempo", "pueblo", "vecino", "camino"]


def synthetic_doc() -> dict:
    words, turns, index = [], [], 0
    for turn_no in range(N_TURNS):
        speaker = "SPEAKER_01" if turn_no % 2 == 0 else "SPEAKER_00"
        group = []
        for _ in range(WORDS_PER_TURN):
            start = round(1.0 + index * STEP, 3)
            word = make_word(index, VOCAB[index % len(VOCAB)], start, round(start + STEP * 0.8, 3), speaker)
            group.append(word)
            index += 1
        words += group
        turns.append(make_turn(turn_no, speaker, group, continues=turn_no % 6 == 5))
    doc = {
        "schema": "mares-narrative-transcript/v1",
        "interview_id": "test_001",
        "case_id": None,
        "language": "es",
        "audio": {"asset_sha256": "0" * 64, "duration": 1.0 + index * STEP + 2.0, "time_base": {}},
        "status": {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"},
        "speakers": {
            "SPEAKER_00": {"label": "TEST_001", "status": "provisional", "basis": "x"},
            "SPEAKER_01": {"label": "INT", "status": "provisional", "basis": "x"},
        },
        "turns": turns,
        "words": words,
        "corrections": [],
        "provenance": {},
    }
    validate(doc)
    return doc


@pytest.fixture()
def page_url(tmp_path):
    doc = synthetic_doc()
    txt = "\n".join(turn["text"] for turn in doc["turns"]) + "\n"
    (tmp_path / "expected.txt").write_bytes(txt.encode("utf-8"))
    player.write_player(tmp_path / "player.html", doc, txt)
    if shutil.which("ffmpeg"):
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=330:duration={doc['audio']['duration']}",
             "-ac", "1", "-b:a", "64k", str(tmp_path / "audio_playback.mp3")],
            check=True,
        )
    return (tmp_path / "player.html").as_uri(), doc, tmp_path


@pytest.fixture()
def browser():
    with sync_api.sync_playwright() as playwright:
        for options in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
            try:
                instance = playwright.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"], **options)
                break
            except Exception:  # noqa: BLE001 - try the next browser flavour
                continue
        else:
            pytest.skip("no Chromium-based browser available to Playwright")
        yield instance
        instance.close()


def test_player_in_a_browser(page_url, browser):
    url, doc, folder = page_url
    page = browser.new_context(accept_downloads=True).new_page()
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.goto(url)

    assert page.locator(".w").count() == len(doc["words"])
    labels = set(page.eval_on_selector_all(".who", "els => els.map(e => e.textContent.replace(' (cont.)', ''))"))
    assert labels == {"INT", "TEST_001"}
    assert page.locator(".turn.cont").count() == N_TURNS // 6

    page.fill("#q", "ñandu")
    page.wait_for_function("document.getElementById('qcount').textContent.indexOf(' / ') > 0")
    assert page.locator(".hit").count() == len(doc["words"]) // len(VOCAB)

    with page.expect_download() as download:
        page.click("#dl")
    target = folder / "downloaded.txt"
    download.value.save_as(str(target))
    assert target.read_bytes() == (folder / "expected.txt").read_bytes()
    assert download.value.suggested_filename == "test_001_transcript.txt"

    if (folder / "audio_playback.mp3").exists():
        page.wait_for_function("document.getElementById('audio').readyState >= 1")
        timed = [word for word in doc["words"] if word["timed"]]
        k = len(timed) // 2
        page.click(f'.w[data-k="{k}"]')
        assert abs(page.evaluate("document.getElementById('audio').currentTime") - timed[k]["start"]) <= 0.05
        assert page.evaluate("+document.querySelector('.w.cur').dataset.k") == k
        page.select_option("#rate", "1.5")
        assert page.evaluate("document.getElementById('audio').playbackRate") == 1.5

    assert not problems
