"""Optional browser tests of the universal player ``MARES_Player.html``.

Run only where Playwright and a browser are available (the repository does not depend on it; the
normal suite skips this module). Synthetic data only. The page is opened from ``file://`` like a
researcher would open it; interview packages are chosen through the folder input
(``set_input_files`` with a directory). Audio is a generated sine tone (``ffmpeg`` on the PATH);
without ``ffmpeg`` the audio-dependent tests are skipped.

Chromium-based browsers (Edge, Chrome, bundled Chromium) are always tried; Firefox runs when
Playwright's Firefox build is installed (``playwright install firefox``). Set ``MARES_PLAYER_BROWSERS``
(comma separated: ``chromium``, ``firefox``) to restrict the run and ``MARES_PLAYER_CHROMIUM``
(``msedge``, ``chrome``, ``bundled``; the first that launches is used) to pick the Chromium flavour.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from test_transcription_player import make_turn, make_word  # noqa: E402

from mares.transcription import export, player  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") is not None
needs_audio = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg is not on the PATH")
BROWSERS = [b for b in os.environ.get("MARES_PLAYER_BROWSERS", "chromium,firefox").split(",") if b]

VOCAB = ["casa", "grande", "río", "Ñandú", "tiempo", "pueblo", "vecino", "camino"]
STATUS = {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"}


# -- synthetic data ---------------------------------------------------------------------------------


def make_doc(interview_id="test_001", *, n_turns=8, words_per_turn=10, step=0.5, vocab=VOCAB, review="unreviewed",
             reconstructed=(), v2=False, texts=None, labels=None) -> dict:
    """A canonical synthetic transcript; ``reconstructed`` lists word indices; ``texts`` overrides word texts."""
    words, turns, index = [], [], 0
    for turn_no in range(n_turns):
        speaker = "SPEAKER_01" if turn_no % 2 == 0 else "SPEAKER_00"
        group = []
        for _ in range(words_per_turn):
            start = round(1.0 + index * step, 3)
            text = (texts or {}).get(index, vocab[index % len(vocab)])
            word = make_word(index, text, start, round(start + step * 0.8, 3), speaker)
            if index in reconstructed:
                word["attribution"] = "reconstructed"
            group.append(word)
            index += 1
        words += group
        turns.append(make_turn(turn_no, speaker, group, continues=turn_no % 6 == 5))
    labels = labels or {"SPEAKER_00": interview_id.upper(), "SPEAKER_01": "INT"}
    doc = {
        "schema": "mares-narrative-transcript/v1",
        "interview_id": interview_id,
        "case_id": None,
        "language": "es",
        "audio": {"asset_sha256": "0" * 64, "duration": round(1.0 + index * step + 2.0, 3), "time_base": {}},
        "status": {**STATUS, "review": review},
        "speakers": {sid: {"label": label, "status": "provisional", "basis": "x"} for sid, label in labels.items()},
        "turns": turns,
        "words": words,
        "corrections": [],
        "provenance": {},
    }
    if v2:
        doc["schema"] = "mares-narrative-transcript/v2"
        for word in doc["words"]:
            word.update({"acoustic_speaker": word["speaker"], "wsa1": None, "rule": None})
    return doc


_audio_cache: dict[float, bytes] = {}


def write_audio(path, duration: float) -> None:
    key = round(duration, 3)
    if key not in _audio_cache:
        if HAVE_FFMPEG:
            import tempfile  # noqa: PLC0415
            from pathlib import Path  # noqa: PLC0415

            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "a.mp3"
                subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=330:duration={key}",
                     "-ac", "1", "-b:a", "16k", str(out)],
                    check=True,
                )
                _audio_cache[key] = out.read_bytes()
        else:
            _audio_cache[key] = b"not really audio"
    path.write_bytes(_audio_cache[key])


def write_package(folder, doc, *, kind="player", audio="audio_playback.mp3", audio_duration=None, decoys=True):
    """One interview folder: player JSON and/or canonical JSON, audio, and the usual neighbours."""
    folder.mkdir(parents=True, exist_ok=True)
    txt = export.to_txt(doc)
    if kind in ("player", "both"):
        player.write_player_json(folder / "transcript.player.json", doc, txt)
    if kind in ("canonical", "both"):
        (folder / "transcript.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    if audio:
        write_audio(folder / audio, doc["audio"]["duration"] if audio_duration is None else audio_duration)
    if decoys:
        for name in ("manifest.json", "speakers.json", "selection.json"):
            (folder / name).write_text('{"schema": "mares-decoy/v1"}', encoding="utf-8")
        for rel in ("qa/report.json", "asr/words.json"):
            (folder / rel).parent.mkdir(exist_ok=True)
            (folder / rel).write_text("not even json", encoding="utf-8")
        for rel in ("enhancement/studio.flac", "source/original.wav", "review/samples/clip.flac"):
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(b"fLaC" + bytes(2000))
    return folder


# -- browser plumbing ---------------------------------------------------------------------------------

INSTRUMENT = """
(() => {
  window.__created = []; window.__revoked = []; window.__reads = [];
  const create = URL.createObjectURL.bind(URL);
  URL.createObjectURL = (obj) => { const u = create(obj); window.__created.push([u, obj && obj.name ? obj.name : 'blob']); return u; };
  const revoke = URL.revokeObjectURL.bind(URL);
  URL.revokeObjectURL = (u) => { window.__revoked.push(u); return revoke(u); };
  for (const m of ['text', 'arrayBuffer', 'stream', 'slice']) {
    const orig = Blob.prototype[m];
    Blob.prototype[m] = function (...a) { window.__reads.push(this.name || 'blob'); return orig.apply(this, a); };
  }
  for (const m of ['readAsText', 'readAsArrayBuffer', 'readAsDataURL', 'readAsBinaryString']) {
    const orig = FileReader.prototype[m];
    FileReader.prototype[m] = function (b) { window.__reads.push((b && b.name) || 'blob'); return orig.call(this, b); };
  }
})();
"""


def _launch(playwright, name):
    if name == "chromium":
        flavours = os.environ.get("MARES_PLAYER_CHROMIUM", "msedge,chrome,bundled").split(",")
        for options in ({} if flavour == "bundled" else {"channel": flavour} for flavour in flavours):
            try:
                return playwright.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"], **options), options
            except Exception:  # noqa: BLE001 - try the next flavour
                continue
        return None, None
    try:
        prefs = {"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0}
        return playwright.firefox.launch(firefox_user_prefs=prefs), {}
    except Exception:  # noqa: BLE001
        return None, None


@pytest.fixture(scope="module", params=BROWSERS)
def browser(request):
    with sync_api.sync_playwright() as playwright:
        instance, options = _launch(playwright, request.param)
        if instance is None:
            pytest.skip(f"{request.param} is not available to Playwright")
        print(f"\n[browser] {request.param} {options.get('channel', 'bundled')} {instance.version}")
        yield instance
        instance.close()


@pytest.fixture(scope="module")
def player_file(tmp_path_factory):
    return player.write_universal_player(tmp_path_factory.mktemp("player") / "MARES_Player.html")


@pytest.fixture()
def page(browser, player_file):
    context = browser.new_context(accept_downloads=True, viewport={"width": 1100, "height": 800})
    context.add_init_script(INSTRUMENT)
    page = context.new_page()
    page.problems = []
    requests: list[str] = []
    page.on("pageerror", lambda error: page.problems.append(f"pageerror: {error}"))
    page.on("console", lambda msg: page.problems.append(f"console: {msg.text}") if msg.type == "error" else None)
    page.on("request", lambda request: requests.append(request.url))
    page.goto(player_file.as_uri())
    yield page
    assert not page.problems
    assert [u for u in requests if not u.startswith(("file:", "blob:", "data:"))] == []
    context.close()


def pick_folder(page, folder):
    page.set_input_files("#pick-dir", str(folder))


def wait_player(page, timeout=15000):
    page.wait_for_selector("#v-player", state="visible", timeout=timeout)
    page.wait_for_function("document.querySelectorAll('#transcript .w').length > 0", timeout=timeout)


def wait_audio(page):
    page.wait_for_function("document.getElementById('audio').readyState >= 1", timeout=15000)


def start_message(page) -> str:
    page.wait_for_selector("#start-msg", state="visible", timeout=10000)
    return page.inner_text("#start-msg")


def snapshot(page) -> dict:
    return page.evaluate(
        """() => ({
          title: document.getElementById('title').textContent, doctitle: document.title,
          sub: document.getElementById('sub').textContent,
          status: document.getElementById('foot-status').textContent, note: document.getElementById('foot-note').textContent,
          turns: Array.from(document.querySelectorAll('#transcript .turn')).map(t => ({
            cls: t.className, who: t.querySelector('.who').textContent, ts: t.querySelector('.ts').textContent,
            flags: Array.from(t.querySelectorAll('.flag')).map(f => f.title),
            words: Array.from(t.querySelectorAll('.w')).map(w => [w.textContent, w.className, w.title, w.dataset.k || null])
          }))
        })"""
    )


def disallowed_reads(page) -> list[str]:
    reads = page.evaluate("window.__reads")
    return [name for name in reads if name not in ("transcript.player.json", "transcript.json")]


# -- opening packages ---------------------------------------------------------------------------------


@needs_audio
def test_single_interview_folder_opens_directly(page, tmp_path):
    doc = make_doc("test_001", reconstructed={3, 4})
    pick_folder(page, write_package(tmp_path / "test_001", doc))
    wait_player(page)
    assert page.inner_text("#title") == "MARES – Entrevista TEST_001"
    assert page.title() == "MARES – Entrevista TEST_001"
    assert page.locator("#transcript .w").count() == len(doc["words"])
    assert set(page.eval_on_selector_all(".who", "els => els.map(e => e.textContent.replace(' (cont.)', ''))")) == {"INT", "TEST_001"}
    assert page.locator(".turn.cont").count() == 1
    assert page.locator(".turn.k-int").count() == 4 and page.locator(".turn.k-main").count() == 4
    assert "Transcripción automática no revisada · Hablantes provisionales" in page.inner_text("#sub")
    wait_audio(page)
    assert page.evaluate("document.getElementById('audio').src").startswith("blob:")
    assert disallowed_reads(page) == []


@needs_audio
def test_series_folder_lists_interviews_and_switches_without_reloading(page, tmp_path):
    serie = tmp_path / "serie"
    write_package(serie / "test_001", make_doc("test_001"))
    write_package(serie / "test_002", make_doc("test_002", n_turns=4, review="in_review", vocab=["mesa", "silla"]), kind="canonical")
    (serie / "superseded" / "old").mkdir(parents=True)
    write_audio(serie / "superseded" / "old" / "audio_playback.mp3", 5)
    # an older transcript kept inside a package (reference/) is part of that package, not an interview of its own
    (serie / "test_001" / "reference" / "wsa1-v1").mkdir(parents=True)
    (serie / "test_001" / "reference" / "wsa1-v1" / "transcript.json").write_text(json.dumps(make_doc("test_001")), encoding="utf-8")
    page.evaluate("window.__marker = 42")
    pick_folder(page, serie)
    page.wait_for_selector("#v-list", state="visible")
    items = page.locator(".pitem")
    assert items.count() == 2
    page.wait_for_function("Array.from(document.querySelectorAll('.pmeta')).every(e => e.textContent !== '…')")
    assert page.locator(".pitem .pid").all_inner_texts() == ["test_001", "test_002"]
    metas = page.locator(".pitem .pmeta").all_inner_texts()
    assert "no revisada" in metas[0] and "en revisión" in metas[1]
    assert metas[0].startswith("00:00:") and metas[1].startswith("00:00:")

    items.nth(0).click()
    wait_player(page)
    assert page.inner_text("#title").endswith("TEST_001")
    wait_audio(page)
    first_audio = page.evaluate("document.getElementById('audio').src")
    page.click("#back-sel")
    page.wait_for_selector("#v-list", state="visible")
    assert page.evaluate("document.getElementById('audio').getAttribute('src')") is None
    assert first_audio in page.evaluate("window.__revoked")
    assert page.locator("#transcript .w").count() == 0

    items.nth(1).click()
    wait_player(page)
    assert page.inner_text("#title").endswith("TEST_002")
    assert "en revisión" in page.inner_text("#sub")
    wait_audio(page)
    assert page.evaluate("document.getElementById('audio').src") != first_audio
    page.click("#back-sel")
    page.wait_for_selector("#v-list", state="visible")
    assert page.evaluate("window.__marker") == 42   # the HTML file was never reopened
    assert len(page.evaluate("window.__revoked")) >= 2
    assert disallowed_reads(page) == []              # no flac/wav/mp3 was ever read into memory


@needs_audio
def test_back_from_a_single_package_returns_to_the_start_view(page, tmp_path):
    pick_folder(page, write_package(tmp_path / "test_001", make_doc()))
    wait_player(page)
    wait_audio(page)
    url = page.evaluate("document.getElementById('audio').src")
    page.click("#back-sel")
    page.wait_for_selector("#v-start", state="visible")
    assert page.evaluate("document.getElementById('audio').getAttribute('src')") is None
    assert url in page.evaluate("window.__revoked")
    assert page.is_visible("#open-dir")
    pick_folder(page, tmp_path / "test_001")     # the same folder again works
    wait_player(page)


@needs_audio
def test_player_json_wins_over_the_canonical_file(page, tmp_path):
    folder = write_package(tmp_path / "pkg", make_doc("test_001"), kind="player")
    other = make_doc("test_009", vocab=["otra", "cosa"])
    (folder / "transcript.json").write_text(json.dumps(other), encoding="utf-8")
    pick_folder(page, folder)
    wait_player(page)
    assert page.inner_text("#title").endswith("TEST_001")
    assert "otra" not in page.inner_text("#transcript")
    assert disallowed_reads(page) == []


@needs_audio
def test_canonical_v1_and_v2_give_the_same_view_as_the_player_json(page, tmp_path):
    snaps = {}
    for name, v2 in (("v1", False), ("v2", True)):
        doc = make_doc("test_001", v2=v2, reconstructed={2, 5, 6} if v2 else (), review="in_review")
        for kind in ("player", "canonical"):
            pick_folder(page, write_package(tmp_path / f"{name}_{kind}", doc, kind=kind))
            wait_player(page)
            snaps[(name, kind)] = snapshot(page)
            page.click("#back-sel")
            page.wait_for_selector("#v-start", state="visible")
        assert snaps[(name, "player")] == snaps[(name, "canonical")]
    assert "en revisión" in snaps[("v2", "canonical")]["sub"]
    assert "revisión humana en curso" in snaps[("v2", "canonical")]["note"]
    flat = [w for turn in snaps[("v2", "canonical")]["turns"] for w in turn["words"]]
    assert [i for i, w in enumerate(flat) if " rc" in f" {w[1]}"] == [2, 5, 6]
    assert all("hablante reconstruido por contexto" in flat[i][2] for i in (2, 5, 6))
    assert not any("rc" in w[1].split() for w in [w for turn in snaps[("v1", "canonical")]["turns"] for w in turn["words"]])


@needs_audio
def test_reconstructed_words_are_marked_subtly(page, tmp_path):
    pick_folder(page, write_package(tmp_path / "p", make_doc(v2=True, reconstructed={1, 2})))
    wait_player(page)
    assert page.locator(".w.rc").count() == 2
    style = page.eval_on_selector(".w.rc", "e => getComputedStyle(e).textDecorationLine + ' ' + getComputedStyle(e).textDecorationStyle")
    assert "underline" in style and "dotted" in style
    assert page.eval_on_selector(".w.rc", "e => e.title") == "hablante reconstruido por contexto"
    assert page.eval_on_selector(".w:not(.rc)", "e => getComputedStyle(e).textDecorationLine") == "none"


@needs_audio
def test_other_audio_name_is_accepted_when_it_is_the_only_playable_file(page, tmp_path):
    folder = write_package(tmp_path / "pkg", make_doc(), audio=None)
    write_audio(folder / "entrevista final.mp3", make_doc()["audio"]["duration"])
    pick_folder(page, folder)
    wait_player(page)
    wait_audio(page)
    assert page.evaluate("window.__created.some(c => c[1] === 'entrevista final.mp3')")


# -- messages ---------------------------------------------------------------------------------------------


def test_no_package_message(page, tmp_path):
    folder = tmp_path / "nothing"
    (folder / "qa").mkdir(parents=True)
    (folder / "manifest.json").write_text("{}", encoding="utf-8")
    (folder / "qa" / "x.json").write_text("{}", encoding="utf-8")
    pick_folder(page, folder)
    assert "No se encontró ninguna entrevista" in start_message(page)


def test_missing_transcript_message(page, tmp_path):
    folder = tmp_path / "pkg"
    folder.mkdir()
    write_audio(folder / "audio_playback.mp3", 5)
    pick_folder(page, folder)
    assert "Falta la transcripción" in start_message(page)


def test_missing_audio_message(page, tmp_path):
    pick_folder(page, write_package(tmp_path / "pkg", make_doc(), audio=None))
    assert "Falta el archivo de audio" in start_message(page)


@needs_audio
def test_ambiguous_audio_is_not_guessed(page, tmp_path):
    folder = write_package(tmp_path / "pkg", make_doc(), audio=None)
    write_audio(folder / "a.mp3", 5)
    write_audio(folder / "b.mp3", 5)
    pick_folder(page, folder)
    message = start_message(page)
    assert "Audio ambiguo" in message and "selección manual" in message
    assert page.is_hidden("#v-player")


@needs_audio
def test_ambiguous_package_in_a_series_is_listed_but_not_openable(page, tmp_path):
    serie = tmp_path / "serie"
    write_package(serie / "test_001", make_doc("test_001"))
    folder = write_package(serie / "test_002", make_doc("test_002"), audio=None)
    write_audio(folder / "x.mp3", 5)
    write_audio(folder / "y.mp3", 5)
    pick_folder(page, serie)
    page.wait_for_selector("#v-list", state="visible")
    ambiguous = page.locator('.pitem[data-state="ambiguous"]')
    assert ambiguous.count() == 1 and ambiguous.is_disabled()
    assert "Audio ambiguo" in ambiguous.inner_text()
    page.locator('.pitem[data-state="ok"]').click()
    wait_player(page)


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("{not json", "no es un JSON válido"),
        (json.dumps({"schema": "mares-narrative-transcript/v9"}), "Versión de transcripción no admitida"),
        (json.dumps({"schema": "mares-player-transcript/v9"}), "Versión de transcripción no admitida"),
        (json.dumps({"hello": "world"}), "no es una transcripción de MARES"),
        (json.dumps([1, 2, 3]), "no contiene una transcripción de MARES"),
        (json.dumps({"schema": "mares-player-transcript/v1", "id": "x"}), "no tiene el formato esperado"),
        (json.dumps({"schema": "mares-player-transcript/v2", "id": "x"}), "no tiene el formato esperado"),
    ],
)
@needs_audio
def test_broken_transcripts_give_a_clear_message(page, tmp_path, content, expected):
    folder = tmp_path / "pkg"
    folder.mkdir()
    write_audio(folder / "audio_playback.mp3", 5)
    (folder / "transcript.json").write_text(content, encoding="utf-8")
    pick_folder(page, folder)
    assert expected in start_message(page)
    assert page.is_hidden("#v-player")


@needs_audio
def test_broken_transcript_in_a_series_reports_in_the_list(page, tmp_path):
    serie = tmp_path / "serie"
    write_package(serie / "test_001", make_doc("test_001"))
    bad = serie / "test_002"
    bad.mkdir(parents=True)
    write_audio(bad / "audio_playback.mp3", 5)
    (bad / "transcript.json").write_text("{oops", encoding="utf-8")
    pick_folder(page, serie)
    page.wait_for_selector("#v-list", state="visible")
    page.wait_for_function("document.querySelectorAll('.pmeta')[1].textContent.indexOf('JSON') >= 0")
    page.locator(".pitem").nth(1).click()
    page.wait_for_selector("#list-msg", state="visible")
    assert "no es un JSON válido" in page.inner_text("#list-msg")
    assert page.is_visible("#v-list")


# -- manual selection ------------------------------------------------------------------------------------


@needs_audio
def test_manual_selection_with_non_standard_names(page, tmp_path):
    doc = make_doc("test_001")
    write_audio(tmp_path / "mi grabación (final).mp3", doc["audio"]["duration"])
    player.write_player_json(tmp_path / "datos de prueba.json", doc, export.to_txt(doc))
    page.click("summary")
    page.click("#open-manual")
    assert "Falta la transcripción" in start_message(page)
    page.set_input_files("#pick-json", str(tmp_path / "datos de prueba.json"))
    page.click("#open-manual")
    assert "Falta el audio" in start_message(page)
    page.set_input_files("#pick-audio", str(tmp_path / "mi grabación (final).mp3"))
    page.click("#open-manual")
    wait_player(page)
    wait_audio(page)
    assert page.inner_text("#title").endswith("TEST_001")
    page.click("#back-sel")
    page.wait_for_selector("#v-start", state="visible")
    assert page.evaluate("document.getElementById('audio').getAttribute('src')") is None


@needs_audio
def test_manual_selection_accepts_a_canonical_file_and_warns_about_unknown_audio_formats(page, tmp_path):
    doc = make_doc("test_001", v2=True)
    write_audio(tmp_path / "grabacion.xyz", doc["audio"]["duration"])
    (tmp_path / "t.json").write_text(json.dumps(doc), encoding="utf-8")
    page.click("summary")
    page.set_input_files("#pick-json", str(tmp_path / "t.json"))
    page.set_input_files("#pick-audio", str(tmp_path / "grabacion.xyz"))
    page.click("#open-manual")
    wait_player(page)
    assert "puede no reproducir el formato" in page.inner_text("#notice")
    page.problems.clear()    # the browser may also report a media error for the unknown extension


def test_manual_selection_with_a_broken_json(page, tmp_path):
    (tmp_path / "t.json").write_text("<<<", encoding="utf-8")
    (tmp_path / "a.mp3").write_bytes(b"x")
    page.click("summary")
    page.set_input_files("#pick-json", str(tmp_path / "t.json"))
    page.set_input_files("#pick-audio", str(tmp_path / "a.mp3"))
    page.click("#open-manual")
    assert "no es un JSON válido" in start_message(page)


# -- time base ---------------------------------------------------------------------------------------------


@needs_audio
def test_duration_mismatch_blocks_until_confirmed(page, tmp_path):
    doc = make_doc("test_001")      # about 12 s
    pick_folder(page, write_package(tmp_path / "pkg", doc, audio_duration=60))
    page.wait_for_selector("#gate", state="visible", timeout=15000)
    assert "00:01:00" in page.inner_text("#gate-text")
    assert page.evaluate("document.getElementById('audio').paused")
    assert page.evaluate("document.getElementById('v-player').inert")
    page.click("#gate-ok")
    assert page.is_hidden("#gate")
    assert "Aviso" in page.inner_text("#notice")
    assert not page.evaluate("document.getElementById('v-player').inert")


@needs_audio
def test_duration_mismatch_can_go_back(page, tmp_path):
    pick_folder(page, write_package(tmp_path / "pkg", make_doc(), audio_duration=60))
    page.wait_for_selector("#gate", state="visible", timeout=15000)
    page.click("#gate-back")
    page.wait_for_selector("#v-start", state="visible")
    assert page.is_hidden("#gate")


@needs_audio
def test_small_duration_difference_is_not_blocking(page, tmp_path):
    doc = make_doc("test_001")
    pick_folder(page, write_package(tmp_path / "pkg", doc, audio_duration=doc["audio"]["duration"] + 1.2))
    wait_player(page)
    wait_audio(page)
    page.wait_for_timeout(500)
    assert page.is_hidden("#gate")


# -- playback ------------------------------------------------------------------------------------------------


@needs_audio
def test_audio_and_word_sync(page, tmp_path):
    doc = make_doc("test_001", n_turns=24, words_per_turn=12)
    pick_folder(page, write_package(tmp_path / "pkg", doc))
    wait_player(page)
    wait_audio(page)
    timed = [w for w in doc["words"] if w["timed"]]
    k = len(timed) // 2
    page.click(f'.w[data-k="{k}"]')
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - timed[k]["start"]) <= 0.05
    assert page.evaluate("+document.querySelector('.w.cur').dataset.k") == k
    assert page.locator(".turn.on").count() == 1
    page.click("#fwd")
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - (timed[k]["start"] + 10)) <= 0.05
    page.click("#back")
    page.click("#back")
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - (timed[k]["start"] - 10)) <= 0.05
    page.locator(".turn .ts").nth(5).click()
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - doc["turns"][5]["start"]) <= 0.05
    page.select_option("#rate", "1.5")
    assert page.evaluate("document.getElementById('audio').playbackRate") == 1.5
    page.click("#play")
    page.wait_for_function("document.getElementById('audio').currentTime > %s + 0.4" % doc["turns"][5]["start"], timeout=10000)
    assert page.inner_text("#play-text") == "Pausa"
    page.click("#play")
    page.wait_for_function("document.getElementById('audio').paused && document.getElementById('play-text').textContent === 'Reproducir'")
    # the chosen speed survives switching to another interview
    page.click("#back-sel")
    pick_folder(page, tmp_path / "pkg")
    wait_player(page)
    assert page.evaluate("document.getElementById('audio').playbackRate") == 1.5


@needs_audio
def test_keyboard_and_follow_toggle(page, tmp_path):
    doc = make_doc("test_001", n_turns=60, words_per_turn=12)
    pick_folder(page, write_package(tmp_path / "pkg", doc))
    wait_player(page)
    wait_audio(page)
    page.locator("footer").click()
    page.evaluate("window.scrollTo(0, 0)")
    page.keyboard.press("ArrowRight")
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 5) <= 0.1
    page.keyboard.press("ArrowLeft")
    assert abs(page.evaluate("document.getElementById('audio').currentTime")) <= 0.1
    page.keyboard.press("Space")
    page.wait_for_function("!document.getElementById('audio').paused", timeout=10000)
    page.keyboard.press("Space")
    page.wait_for_function("document.getElementById('audio').paused")
    # follow on: a far jump scrolls the page; follow off: it does not
    far = 12 * 50
    assert page.evaluate("window.scrollY") == 0
    page.uncheck("#follow")
    page.evaluate(f"document.getElementById('audio').currentTime = {1 + far * 0.5}")
    page.wait_for_function(f"document.querySelector('.w.cur') !== null")
    page.wait_for_timeout(600)
    assert page.evaluate("window.scrollY") == 0
    page.check("#follow")
    page.wait_for_function("window.scrollY > 100", timeout=10000)


@needs_audio
def test_search(page, tmp_path):
    doc = make_doc("test_001", n_turns=24, words_per_turn=12)
    pick_folder(page, write_package(tmp_path / "pkg", doc))
    wait_player(page)
    page.fill("#q", "ñandu")
    page.wait_for_function("document.getElementById('qcount').textContent.indexOf(' / ') > 0")
    assert page.locator(".hit").count() == len(doc["words"]) // len(VOCAB)
    assert page.locator(".hit-cur").count() == 1
    first = page.inner_text("#qcount")
    page.press("#q", "Enter")
    assert page.inner_text("#qcount") != first
    page.fill("#q", "casa grande")
    page.wait_for_function("document.querySelectorAll('.hit').length > 0")
    assert page.locator(".hit").count() % 2 == 0
    page.press("#q", "Escape")
    assert page.locator(".hit").count() == 0
    page.fill("#q", "zzzz")
    page.wait_for_function("document.getElementById('qcount').textContent === 'Sin resultados'")
    # a new interview starts without the old search
    page.click("#back-sel")
    pick_folder(page, tmp_path / "pkg")
    wait_player(page)
    assert page.input_value("#q") == "" and page.locator(".hit").count() == 0


# -- TXT export ------------------------------------------------------------------------------------------------


def edge_case_doc(*, v2=False) -> dict:
    """Spans that need rounding, a zero-length turn, an untimed turn, flags, a null speaker, in review."""
    words = [
        make_word(0, "Uno", 1.9999999, 2.0000001, "SPEAKER_01"),
        make_word(1, "dos", 2.5, 2.5, "SPEAKER_00"),
        make_word(2, "tres", 59.9996, 60.0004, "SPEAKER_00"),
        make_word(3, "añadida", None, None, "SPEAKER_00", timed=False),
        make_word(4, "cuatro", 3599.5, 3600.4, None, attribution="unassigned"),
        make_word(5, "cinco", 3601.0, 3601.2, "SPEAKER_02", attribution="overlap"),
        make_word(6, "seis", 3601.2, 3602.9, "SPEAKER_02", attribution="overlap"),
    ]
    turns = [
        make_turn(1, "SPEAKER_01", words[0:1]),
        make_turn(2, "SPEAKER_00", words[1:2], continues=True),
        make_turn(3, "SPEAKER_00", words[2:3]),
        make_turn(4, "SPEAKER_00", words[3:4]),
        make_turn(5, None, words[4:5], uncertain=True),
        make_turn(6, "SPEAKER_02", words[5:7], overlap=True, uncertain=True, continues=True),
    ]
    doc = {
        "schema": "mares-narrative-transcript/v1",
        "interview_id": "test_001",
        "case_id": None,
        "language": "es",
        "audio": {"asset_sha256": "0" * 64, "duration": 3603.2, "time_base": {}},
        "status": {"processing": "automatic", "review": "in_review", "speakers": "provisional"},
        "speakers": {
            "SPEAKER_00": {"label": "TEST_001", "status": "provisional", "basis": "x"},
            "SPEAKER_01": {"label": "INT", "status": "provisional", "basis": "x"},
            "SPEAKER_02": {"label": "SPK_03", "status": "provisional", "basis": "x"},
        },
        "turns": turns,
        "words": words,
        "corrections": [],
        "provenance": {},
    }
    doc["status"]["speakers"] = "confirmed"
    if v2:
        doc["schema"] = "mares-narrative-transcript/v2"
        doc["words"][1]["attribution"] = "reconstructed"
        for word in doc["words"]:
            word.update({"acoustic_speaker": word["speaker"], "wsa1": None, "rule": None})
    return doc


def download_txt(page, tmp_path) -> bytes:
    with page.expect_download() as download:
        page.click("#dl")
    target = tmp_path / "downloaded.txt"
    download.value.save_as(str(target))
    assert download.value.suggested_filename == "test_001_transcript.txt"
    return target.read_bytes()


@needs_audio
@pytest.mark.parametrize("v2", [False, True])
def test_txt_of_a_canonical_file_equals_the_python_export(page, tmp_path, v2):
    doc = edge_case_doc(v2=v2)
    expected = export.to_txt(doc)
    assert "(cont.)" in expected and "[solapamiento, atribución incierta]" in expected and "sin marca temporal" in expected
    # a short tone stands in for the hour-long audio: confirm the time-base notice to reach the player
    folder = write_package(tmp_path / "pkg", doc, kind="canonical", audio_duration=30)
    pick_folder(page, folder)
    page.wait_for_selector("#gate", state="visible", timeout=15000)
    page.click("#gate-ok")
    assert download_txt(page, tmp_path) == expected.encode("utf-8")


@needs_audio
def test_txt_of_the_player_json_is_the_embedded_text(page, tmp_path):
    doc = make_doc("test_001")
    pick_folder(page, write_package(tmp_path / "pkg", doc, kind="player"))
    wait_player(page)
    assert download_txt(page, tmp_path) == export.to_txt(doc).encode("utf-8")


@needs_audio
def test_txt_of_a_normal_canonical_file(page, tmp_path):
    doc = make_doc("test_001", n_turns=12, v2=True, reconstructed={4})
    pick_folder(page, write_package(tmp_path / "pkg", doc, kind="canonical"))
    wait_player(page)
    assert download_txt(page, tmp_path) == export.to_txt(doc).encode("utf-8")


# -- robustness ------------------------------------------------------------------------------------------------


NASTY = ['</script><script>window.__pwned=1</script>', '<img src=x onerror="window.__pwned=2">', "שלום עולם", "😀🙂", 'comillas "dobles" y \'simples\'',
         "&amp; &lt;b&gt;", "__MARES_DATA__", "a b", "‮override"]


@needs_audio
@pytest.mark.parametrize("kind", ["player", "canonical"])
def test_special_characters_render_as_text(page, tmp_path, kind):
    texts = {i: text for i, text in enumerate(NASTY)}
    labels = {"SPEAKER_00": "TEST_001", "SPEAKER_01": "<b>INT</b>"}
    doc = make_doc("test_001", n_turns=3, words_per_turn=4, texts=texts, labels=labels)
    pick_folder(page, write_package(tmp_path / "pkg", doc, kind=kind))
    wait_player(page)
    shown = page.eval_on_selector_all("#transcript .w", "els => els.map(e => e.textContent)")
    assert shown[: len(NASTY)] == NASTY
    assert page.evaluate("window.__pwned") is None
    assert page.locator("#transcript img, #transcript script, #transcript b").count() == 0
    assert "<b>INT</b>" in page.eval_on_selector_all(".who", "els => els.map(e => e.textContent)")


@needs_audio
@pytest.mark.parametrize("kind", ["player", "canonical"])
def test_long_interview_loads_in_reasonable_time(page, tmp_path, kind):
    doc = make_doc("test_001", n_turns=800, words_per_turn=25, step=0.05)
    folder = write_package(tmp_path / "pkg", doc, kind=kind)
    started = time.perf_counter()
    pick_folder(page, folder)
    page.wait_for_function("document.querySelectorAll('#transcript .w').length === 20000", timeout=30000)
    elapsed = time.perf_counter() - started
    assert elapsed < 12, f"{elapsed:.1f}s"
    page.fill("#q", "nandu")
    page.wait_for_function("document.getElementById('qcount').textContent.indexOf(' / ') > 0", timeout=10000)
    wait_audio(page)
    page.click('.w[data-k="12345"]')
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - (1 + 12345 * 0.05)) <= 0.05


@needs_audio
def test_narrow_screen_has_no_horizontal_overflow(page, tmp_path):
    page.set_viewport_size({"width": 390, "height": 800})
    pick_folder(page, write_package(tmp_path / "pkg", make_doc()))
    wait_player(page)
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    page.click("#back-sel")
    page.wait_for_selector("#v-start", state="visible")
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def test_start_view_offers_the_folder_picker(page):
    assert page.is_visible("#open-dir")
    assert page.inner_text("#open-dir") == "Abrir entrevista"
    assert page.get_attribute("#pick-dir", "webkitdirectory") is not None
    assert page.get_attribute("#pick-dir", "multiple") is not None
    assert page.get_attribute("#pick-audio", "type") == "file" and page.get_attribute("#pick-json", "type") == "file"
    assert page.title() == "MARES Player"
