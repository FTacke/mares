"""Optional browser tests of the editor mode of the universal player (ADR-0037).

Run only where Playwright and a browser are available (the repository does not depend on it; the
normal suite skips this module). Synthetic data only: the shared curation fixtures
(``examples/synthetic/curation``, written by ``tests/curation_fixtures.py``) and generated long
interviews. The page is opened from ``file://``; audio is a generated sine tone (``ffmpeg``).

The central check: the JavaScript port of the curation semantics gives, for every case of
``cases.json``, the result Python gives (``mares.transcription.curation`` is the reference), and a
curated transcript exported by the page equals what Python builds from the same corrections.
Browser selection: see ``test_transcription_player_universal_browser``.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import curation_fixtures  # noqa: E402
from test_transcription_player_universal_browser import (  # noqa: E402, F401
    browser,
    make_doc,
    needs_audio,
    page,
    pick_folder,
    player_file,
    wait_audio,
    wait_player,
    write_audio,
    write_package,
)

from mares.transcription import curation, export, player  # noqa: E402

CURATION = Path(__file__).resolve().parents[1] / "examples" / "synthetic" / "curation"
CASES = json.loads((CURATION / "cases.json").read_text(encoding="utf-8"))
PLAYER_RAW = json.loads((CURATION / "transcript.player.json").read_text(encoding="utf-8"))
BY_NAME = {case["name"]: case for case in CASES}
A, B = "SPEAKER_00", "SPEAKER_01"


# -- helpers --------------------------------------------------------------------------------------


def synth_package(tmp_path: Path, name: str = "synth_0000") -> Path:
    folder = tmp_path / name
    folder.mkdir(parents=True)
    shutil.copy(CURATION / "transcript.player.json", folder / "transcript.player.json")
    write_audio(folder / "audio_playback.mp3", 12.0)
    return folder


def open_editor(page, folder: Path, *, initials: str | None = None) -> None:
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    if initials:
        page.evaluate("window.__initials = %s" % json.dumps(initials))


def open_panel(page, tab: str) -> None:
    if page.is_hidden("#drawer"):
        page.click("#t-panel")
    page.click(f"#tab-{tab}")
    page.wait_for_selector(f"#pane-{tab}", state="visible")


def lines(page) -> list[list[str]]:
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('#transcript .turn')).map(t =>
             [t.querySelector('.who').textContent.replace(' (cont.)', ''),
              Array.from(t.querySelectorAll('.w')).map(w => w.textContent).join(' ')])"""
    )


def word(page, wid: str):
    return page.locator(f'.w[data-id="{wid}"]')


def answer_initials(page, text: str = "XX") -> None:
    """The initials dialog appears with the first correction of a session."""
    page.wait_for_selector("#dlg", state="visible")
    assert "iniciales" in page.inner_text("#dlg-title").lower()
    page.fill("#dlg-input", text)
    page.click("#dlg-actions .btn.primary")
    page.wait_for_selector("#dlg", state="hidden")


def select_word(page, wid: str) -> None:
    word(page, wid).click()


def asks_initials(page) -> bool:
    return page.is_visible("#dlg") and "iniciales" in page.inner_text("#dlg-title").lower()


def edit_with_key(page, wid: str, key: str) -> None:
    """Select a word and press a key; the first direct correction of a session asks for initials."""
    select_word(page, wid)
    page.keyboard.press(key)
    if asks_initials(page):
        answer_initials(page)


def download_text(page, selector: str) -> tuple[str, str]:
    """Click a download button and capture the file; saving asks for initials if the session has none yet."""
    with page.expect_download() as info:
        page.click(selector)
        if asks_initials(page):
            answer_initials(page)
    path = Path(info.value.path())
    return info.value.suggested_filename, path.read_text(encoding="utf-8")


def load_corrections(page, tmp_path: Path, corrections: dict, name: str = "c.json") -> None:
    target = tmp_path / name
    target.write_text(json.dumps(corrections, ensure_ascii=False), encoding="utf-8")
    page.set_input_files("#pick-corr", str(target))


def python_result(case_name: str):
    """(automatic transcript, model, curated model, result) of a shared case, by the Python reference."""
    auto = curation_fixtures.base_transcript()
    model = curation.model_from_transcript(auto)
    curated, result = curation.apply(model, BY_NAME[case_name]["corrections"])
    return auto, model, curated, result


def model_words(model: dict) -> list[list]:
    return [[w["id"], w["text"], w["start"], w["end"], w["timed"], w["speaker"], w["flags"]] for w in model["words"]]


# -- the JavaScript port equals the Python reference ----------------------------------------------


def test_port_gives_the_python_result_for_every_shared_case(page):
    failures = []
    for case in CASES:
        got = json.loads(page.evaluate("([raw, corr]) => window.MaresEditor.run(raw, corr)", [PLAYER_RAW, case["corrections"]]))
        want = case["expected"]
        for key in ("words", "turns", "lines", "speakers", "review", "interview_review", "applied", "conflicts", "base_matches"):
            if got[key] != want[key]:
                failures.append(f"{case['name']}: {key}\n  js:     {got[key]}\n  python: {want[key]}")
    assert not failures, "\n".join(failures)
    assert len(CASES) >= 20


def test_port_builds_the_same_base_model_as_python(page):
    got = json.loads(page.evaluate("raw => window.MaresEditor.base(raw)", PLAYER_RAW))
    model = curation.model_from_player(PLAYER_RAW)
    assert got["words"] == [[*w, None] for w in model_words(model)]
    assert got["speakers"] == model["speakers"]
    assert [[t["speaker"], t["word_ids"], t["continues"]] for t in curation.turns(model)] == got["turns"]
    assert got["lines"] == [list(x) for x in curation.labels_of_lines(model)]


def _mutations() -> list[tuple[str, dict]]:
    """Valid and malformed corrections files built from one shared case; Python's validate is the judge."""
    base = copy.deepcopy(BY_NAME["speaker_rename_confirm_add"]["corrections"])
    insert = copy.deepcopy(BY_NAME["insert_with_span"]["corrections"])
    text = copy.deepcopy(BY_NAME["edit_text"]["corrections"])
    split = copy.deepcopy(BY_NAME["split_word"]["corrections"])
    out: list[tuple[str, dict]] = [("valid", base), ("valid insert", insert), ("valid text", text)]

    def mutate(name, doc, fn):
        copied = copy.deepcopy(doc)
        fn(copied)
        out.append((name, copied))

    mutate("schema", base, lambda d: d.update(schema="x/v1"))
    mutate("interview id", base, lambda d: d.update(interview_id="bad id"))
    mutate("digest", base, lambda d: d.update(base={"digest": "ABC"}))
    mutate("digest upper", base, lambda d: d.update(base={"digest": "A" * 64}))
    mutate("ops not list", base, lambda d: d.update(operations={}))
    mutate("op not object", base, lambda d: d["operations"].append(5))
    mutate("repeated id", base, lambda d: d["operations"][1].update(id=d["operations"][0]["id"]))
    mutate("unknown op", base, lambda d: d["operations"][0].update(op="explode"))
    mutate("no by", base, lambda d: d["operations"][0].pop("by"))
    mutate("by too long", base, lambda d: d["operations"][0].update(by="x" * 41))
    mutate("label chars", base, lambda d: d["operations"][0].update(label="a<b>"))
    mutate("label long", base, lambda d: d["operations"][0].update(label="x" * 33))
    mutate("set_speaker words", base, lambda d: d["operations"][3].update(words=[]))
    mutate("set_speaker prev len", base, lambda d: d["operations"][3].update(prev=[]))
    mutate("set_speaker dup words", base, lambda d: d["operations"][3].update(words=["w000017", "w000017"], prev=[None, None]))
    mutate("set_speaker bad speaker", base, lambda d: d["operations"][3].update(speaker=5))
    mutate("text lead space", text, lambda d: d["operations"][0].update(text=" río."))
    mutate("text newline", text, lambda d: d["operations"][0].update(text="rí\no"))
    mutate("text tab", text, lambda d: d["operations"][0].update(text="rí\to"))
    mutate("text empty", text, lambda d: d["operations"][0].update(text=""))
    mutate("text nbsp edge", text, lambda d: d["operations"][0].update(text="río. "))
    mutate("text inner space ok", text, lambda d: d["operations"][0].update(text="rí o"))
    mutate("text long", text, lambda d: d["operations"][0].update(text="x" * 201))
    mutate("text 200 ok", text, lambda d: d["operations"][0].update(text="x" * 200))
    mutate("text emoji 200 ok", text, lambda d: d["operations"][0].update(text="\U0001f600" * 200))
    mutate("prev not str", text, lambda d: d["operations"][0].update(prev=3))
    mutate("split one part", split, lambda d: d["operations"][0].update(texts=["solo"]))
    mutate("split eleven", split, lambda d: d["operations"][0].update(texts=["a"] * 11))
    mutate("split ten ok", split, lambda d: d["operations"][0].update(texts=["a"] * 10))
    mutate("insert bad id", insert, lambda d: d["operations"][0].update(new=[{"id": "x1", "text": "a"}]))
    mutate("insert short id", insert, lambda d: d["operations"][0].update(new=[{"id": "m", "text": "a"}]))
    mutate("insert no words", insert, lambda d: d["operations"][0].update(new=[]))
    mutate("insert span reversed", insert, lambda d: d["operations"][0].update(span=[3, 1]))
    mutate("insert span negative", insert, lambda d: d["operations"][0].update(span=[-1, 1]))
    mutate("insert span three", insert, lambda d: d["operations"][0].update(span=[1, 2, 3]))
    mutate("insert span null ok", insert, lambda d: d["operations"][0].update(span=None))
    mutate("insert after null ok", insert, lambda d: d["operations"][0].update(after=None))
    mutate("insert after bad", insert, lambda d: d["operations"][0].update(after="no way"))
    mutate("break kind", base, lambda d: d["operations"].append({"id": "z1", "op": "break", "by": "XX", "before": "w000003", "kind": "auto"}))
    mutate("break ok", base, lambda d: d["operations"].append({"id": "z1", "op": "break", "by": "XX", "before": "w000003", "kind": "turn"}))
    mutate("review status", base, lambda d: d["operations"].append({"id": "z1", "op": "review", "by": "XX", "target": "gap@7.0", "status": "done"}))
    mutate("interview status", base, lambda d: d["operations"].append({"id": "z1", "op": "interview_review", "by": "XX", "status": "finished"}))
    mutate("confirm speaker int", base, lambda d: d["operations"].append({"id": "z1", "op": "speaker_confirm", "by": "XX", "speaker": 3}))
    return out


@pytest.mark.parametrize(("name", "doc"), _mutations(), ids=[m[0] for m in _mutations()])
def test_validation_agrees_with_python(page, name, doc):
    try:
        curation.validate(doc)
        valid = True
    except curation.CurationError:
        valid = False
    problems = page.evaluate("d => window.MaresEditor.validate(d)", doc)
    assert (not problems) == valid, f"{name}: python valid={valid}, js problems={problems}"


# -- editing in the page ------------------------------------------------------------------------------


@needs_audio
def test_reading_mode_is_the_default_and_editor_toggles(page, tmp_path):
    pick_folder(page, synth_package(tmp_path))
    wait_player(page)
    assert page.get_attribute("#mode", "aria-pressed") == "false"
    assert page.is_hidden("#edbar") and page.is_hidden("#dock")
    before = lines(page)
    select_word(page, "w000005")
    assert page.locator(".w.sel").count() == 0                      # reading mode: a click only seeks
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 3.5) < 0.05
    page.click("#mode")
    assert page.get_attribute("#mode", "aria-pressed") == "true" and page.is_visible("#edbar")
    select_word(page, "w000005")
    assert page.locator(".w.sel").count() == 1 and page.is_visible("#dock")
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 3.5) < 0.05   # click = select + seek
    page.keyboard.press("Space")                                    # playback keys keep working
    page.wait_for_function("!document.getElementById('audio').paused", timeout=10000)
    page.keyboard.press("Space")
    page.click("#mode")
    assert page.is_hidden("#edbar") and page.is_hidden("#dock") and page.locator(".w.sel").count() == 0
    assert lines(page) == before


@needs_audio
def test_assign_speaker_to_a_selected_group_across_turns(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    before = lines(page)
    word(page, "w000004").click()
    word(page, "w000006").click(modifiers=["Shift"])
    assert page.locator(".w.sel").count() == 3
    t = page.evaluate("document.getElementById('audio').currentTime")
    page.keyboard.press("2")                                         # speaker button 2 = INT (SPEAKER_01)
    answer_initials(page)
    assert lines(page) == BY_NAME["word_group_across_turns"]["expected"]["lines"]
    assert "3 palabras asignadas a INT" in page.inner_text("#edmsg")
    assert page.inner_text("#dirty") == "Cambios sin guardar"
    assert page.locator(".w.sel").count() == 3                       # selection survives the re-render
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - t) < 0.01
    page.keyboard.press("Control+z")
    assert lines(page) == before
    assert page.is_disabled("#undo") and page.is_enabled("#redo")
    page.keyboard.press("Control+Shift+Z")
    assert lines(page) == BY_NAME["word_group_across_turns"]["expected"]["lines"]
    page.keyboard.press("Control+z")
    page.keyboard.press("Control+y")
    assert lines(page) == BY_NAME["word_group_across_turns"]["expected"]["lines"]


@needs_audio
def test_drag_selects_a_range_across_turns_without_seeking(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    page.evaluate("document.getElementById('audio').currentTime = 11")
    word(page, "w000003").drag_to(word(page, "w000008"))
    assert page.locator(".w.sel").count() == 6                       # w3..w8, over turn boundaries
    assert page.evaluate("document.getElementById('audio').currentTime") == 11
    page.keyboard.press("Shift+ArrowRight")                          # extend by one word
    assert page.locator(".w.sel").count() == 7
    page.keyboard.press("Shift+ArrowLeft")
    page.keyboard.press("Shift+ArrowLeft")
    assert page.locator(".w.sel").count() == 5
    page.keyboard.press("Escape")
    assert page.locator(".w.sel").count() == 0 and page.is_hidden("#dock")


@needs_audio
def test_turn_label_menu_sets_speaker_and_joins(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    page.locator(".turn .who").nth(2).click()                        # the third turn: INT "Cuéntame"
    assert page.is_visible("#menu")
    items = page.locator("#menu button").all_inner_texts()
    assert any("SYNTH_0000" in i for i in items) and any("UNK" in i for i in items) and any("Nuevo hablante" in i for i in items)
    assert sum("Unir con el anterior" in i for i in items) == 2       # speakers differ: join + assign, in either direction
    page.locator("#menu button", has_text="SYNTH_0000").first.click()
    answer_initials(page)
    assert lines(page)[1][1] == "Hola, buenos días. Cuéntame de"     # same speaker now: one turn, no break needed
    # unir y asignar: the turn "tu barrio." (INT) takes the speaker of the turn before it
    page.locator(".turn .who").nth(2).click()
    page.locator("#menu button", has_text="hablante «SYNTH_0000»").click()
    # (the next turn is the same speaker's too, and a speaker boundary that is gone leaves no turn boundary)
    assert lines(page)[1] == ["SYNTH_0000", "Hola, buenos días. Cuéntame de tu barrio. Vivo cerca del rio."]
    page.locator(".turn .who").nth(2).click()
    page.keyboard.press("Escape")
    assert page.is_hidden("#menu")


@needs_audio
def test_new_speaker_from_the_menu_and_the_unk_word(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    page.locator(".turn .who", has_text="UNK").click()
    page.locator("#menu button", has_text="Nuevo hablante").click()
    page.wait_for_selector("#dlg", state="visible")
    page.fill("#dlg-input", "a<b>")
    page.click("#dlg-actions .btn.primary")
    assert page.is_visible("#dlg-err") and page.is_visible("#dlg")           # invalid label refused, dialog stays
    page.fill("#dlg-input", "SPK_03")
    page.click("#dlg-actions .btn.primary")
    answer_initials(page)
    assert lines(page)[7] == ["SPK_03", "mhm"]
    assert page.locator(".turn.k-third .who").inner_text().startswith("SPK_03")
    name, text = download_text(page, "#save-dl")
    ops = json.loads(text)["operations"]
    assert [o["op"] for o in ops] == ["speaker_add", "set_speaker"] and ops[0]["speaker"] == "M1" and ops[1]["speaker"] == "M1"
    assert ops[1]["prev"] == [None] and name == "transcript.corrections.json"


@needs_audio
def test_split_join_and_paragraph(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    edit_with_key(page, "w000011", "p")                              # paragraph before "del"
    assert lines(page) == BY_NAME["split_paragraph"]["expected"]["lines"]
    assert page.locator(".turn.cont").count() == 2
    select_word(page, "w000013")                                     # join: the automatic split before "Allí"
    page.locator(".turn.cont .who", has_text="SYNTH_0000").last.click()
    page.locator("#menu button", has_text="Unir con el turno anterior").click()
    assert page.locator(".turn.cont").count() == 1
    select_word(page, "w000009")
    page.keyboard.press("t")                                         # split before "Vivo" (already a turn start)
    assert "ya empieza un turno" in page.inner_text("#edmsg")
    select_word(page, "w000012")
    page.keyboard.press("Shift+t")                                   # after "rio." -> before "Allí"
    assert page.locator(".turn.cont").count() == 2


@needs_audio
def test_text_edit_delete_insert_split_and_merge_words(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    select_word(page, "w000012")
    page.keyboard.press("e")
    page.fill("#ed-text", "río.")
    page.click("#dlg-actions .btn.primary")
    answer_initials(page)
    assert word(page, "w000012").inner_text() == "río."
    assert "ed" in (word(page, "w000012").get_attribute("class") or "").split()
    select_word(page, "w000017")
    page.keyboard.press("Delete")
    assert word(page, "w000017").count() == 0 and page.locator(".turn.k-unk").count() == 0
    select_word(page, "w000016")                                     # insert after "un"
    page.keyboard.press("i")
    page.fill("#in-text", "gran")
    page.click("#dlg-actions .btn.primary")
    inserted = page.locator(".w.mw")
    assert inserted.count() == 1 and inserted.inner_text() == "gran"
    assert inserted.get_attribute("data-k") is None and "nt" in inserted.get_attribute("class").split()
    select_word(page, "w000019")                                     # split "sábados"
    page.keyboard.press("e")
    page.fill("#ed-text", "sába dos")
    assert "dividirá en 2" in page.inner_text("#dlg-body")
    page.click("#dlg-actions .btn.primary")
    assert word(page, "w000019.1").inner_text() == "sába" and word(page, "w000019.2").inner_text() == "dos"
    word(page, "w000010").click()                                    # merge "cerca del"
    word(page, "w000011").click(modifiers=["Shift"])
    page.keyboard.press("m")
    assert page.input_value("#mg-text") == "cercadel"
    page.fill("#mg-text", "cerca-del")
    page.click("#dlg-actions .btn.primary")
    assert word(page, "w000010").inner_text() == "cerca-del" and word(page, "w000011").count() == 0
    _, text = download_text(page, "#save-dl")
    got = json.loads(text)
    assert [o["op"] for o in got["operations"]] == ["text", "delete", "insert", "split_word", "merge_words"]
    assert got["editor"] == "XX" and got["interview_id"] == "synth_0000" and got["base"]["digest"] == PLAYER_RAW["base"]
    assert got["operations"][2]["new"][0]["id"] == "m0001" and "span" in got["operations"][2]
    curation.validate(got)
    model = curation.model_from_player(PLAYER_RAW)
    curated, result = curation.apply(model, got)
    assert result["conflicts"] == [] and len(result["applied"]) == 5
    assert [[label, text] for label, text in curation.labels_of_lines(curated)] == lines(page)


@needs_audio
def test_initials_are_asked_once_per_session_and_kept_in_memory_only(page, tmp_path):
    folder = synth_package(tmp_path)
    open_editor(page, folder)
    edit_with_key(page, "w000005", "1")
    edit_with_key(page, "w000006", "2")
    assert not page.is_visible("#dlg")                               # not asked again
    _, text = download_text(page, "#save-dl")
    assert {o["by"] for o in json.loads(text)["operations"]} == {"XX"}
    storage = page.evaluate("[document.cookie, window.name, Object.keys(window).filter(k => /storage|indexedDB/i.test(k)).length > 0]")
    assert storage[0] == "" and storage[1] == ""
    # a new session asks again
    page.reload()
    open_editor(page, folder)
    select_word(page, "w000005")
    page.keyboard.press("1")
    page.wait_for_selector("#dlg", state="visible")
    assert asks_initials(page)


@needs_audio
def test_untimed_words_are_visible_but_never_highlighted(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    select_word(page, "w000021")                                     # the last timed word "todos."
    page.keyboard.press("i")
    page.wait_for_selector("#dlg", state="visible")
    page.fill("#in-text", "juntos siempre")
    assert page.is_checked("#in-span")                               # the interval defaults to the gap
    page.fill("#in-s0", "10.5")
    page.fill("#in-s1", "11.6")
    page.click("#dlg-actions .btn.primary")
    answer_initials(page)
    added = page.locator(".w.mw")
    assert added.all_inner_texts() == ["juntos", "siempre"]
    assert all("intervalo aproximado" in (t or "") for t in added.evaluate_all("els => els.map(e => e.title)"))
    for t in (10.1, 10.6, 11.0, 11.5):                               # inside the approximate interval and after it
        page.evaluate(f"document.getElementById('audio').currentTime = {t}")
        page.wait_for_timeout(150)
        cur = page.locator(".w.cur")
        assert cur.count() <= 1
        if cur.count():
            assert cur.get_attribute("data-k") is not None and "mw" not in cur.get_attribute("class").split()
    # the rest of the sync still works after the edit
    word(page, "w000018").click()
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 9.0) < 0.05
    assert page.locator(".w.cur").get_attribute("data-id") == "w000018"
    # the span is part of the saved operation, never a word time
    _, text = download_text(page, "#save-dl")
    op = json.loads(text)["operations"][0]
    assert op["span"] == [10.5, 11.6]
    _, curated = download_text(page, "#export-cur")
    words = [w for t in json.loads(curated)["turns"] for w in t["w"] if w[4].startswith("m")]
    assert [w[1:3] for w in words] == [[None, None], [None, None]] and all(w[3] & 8 for w in words)


@needs_audio
def test_review_panel_and_interview_status(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    open_panel(page, "review")
    assert page.is_visible("#drawer") and page.is_visible("#pane-review")
    items = page.locator("#rv-list li")
    texts = items.all_inner_texts()
    assert any("Hueco de transcripción reparado" in t for t in texts)         # data.review item gap@7.0
    assert any("Palabras sin hablante (UNK)" in t and "mhm" in t for t in texts)
    assert any("Hablante reconstruido" in t for t in texts)                   # flag 1 on "de"
    assert any("Reparación automática" in t for t in texts)                   # flag 16 on "hay un"
    page.select_option("#rv-filter", "unk")
    assert page.locator("#rv-list li").count() == 1
    page.locator("#rv-list .go").click()                                       # jump: selects the run and seeks
    assert page.locator(".w.sel").inner_text() == "mhm"
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 8.4) < 0.05
    page.locator("#rv-list select").select_option("checked")
    answer_initials(page)
    page.check("#rv-hide")
    assert page.locator("#rv-list li").count() == 0                            # reviewed items can be hidden
    page.select_option("#rv-filter", "asr_repaired")
    page.uncheck("#rv-hide")
    page.locator("#rv-list .go").click()
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 7.3) < 0.05
    page.locator("#rv-list select").select_option("accepted")
    # the whole-interview status is a separate decision, explained before it is applied
    page.click("#iv-change")
    assert "No equivale" in page.inner_text("#dlg-body")
    page.select_option("#iv-select", "in_review")
    page.click("#dlg-actions .btn.primary")
    assert "en revisión" in page.inner_text("#sub") and "correcciones humanas" in page.inner_text("#sub")
    _, text = download_text(page, "#save-dl")
    ops = {(o["op"], o.get("target", o.get("status"))): o["status"] for o in json.loads(text)["operations"]}
    assert ops[("review", "word:w000017")] == "checked" and ops[("review", "gap@7.0")] == "accepted"
    assert ops[("interview_review", "in_review")] == "in_review"


@needs_audio
def test_speaker_panel_rename_and_confirm(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    open_panel(page, "speakers")
    assert "no confirma cada asignación" in page.inner_text("#pane-speakers")
    box = page.locator("#sp-list .spk", has_text="SPEAKER_01")
    box.get_by_role("button", name="Renombrar").click()
    page.fill("#dlg-input", "ENTREVISTADORA")
    page.click("#dlg-actions .btn.primary")
    answer_initials(page)
    assert lines(page)[0][0] == "ENTREVISTADORA"
    page.locator("#sp-list .spk", has_text="SPEAKER_00").get_by_role("button", name="Confirmar el papel").click()
    assert page.locator("#sp-list .spk", has_text="SPEAKER_00").get_by_role("button", name="Confirmar el papel").count() == 0
    assert "papel confirmado" in page.locator("#sp-list .spk", has_text="SPEAKER_00").inner_text()
    assert BY_NAME["speaker_rename_confirm_add"]["expected"]["speakers"]["SPEAKER_00"]["status"] == "confirmed"


# -- saving, loading and exporting ---------------------------------------------------------------------


@needs_audio
def test_roundtrip_download_reload_and_load_gives_identical_lines(page, tmp_path):
    folder = synth_package(tmp_path)
    open_editor(page, folder)
    edit_with_key(page, "w000005", "1")
    select_word(page, "w000012")
    page.keyboard.press("e")
    page.fill("#ed-text", "río.")
    page.click("#dlg-actions .btn.primary")
    page.keyboard.press("Control+z")
    page.keyboard.press("Control+y")
    shown = lines(page)
    name, text = download_text(page, "#save-dl")
    assert name == "transcript.corrections.json"
    assert page.inner_text("#dirty").startswith("Descarga iniciada")
    saved = tmp_path / "saved.json"
    saved.write_text(text, encoding="utf-8")
    data = json.loads(text)
    assert set(data) == {"schema", "interview_id", "base", "editor", "saved_at", "operations"}
    assert data["schema"] == "mares-transcript-corrections/v1" and re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:]+Z", data["saved_at"])
    curation.validate(data)

    page.reload()
    open_editor(page, folder)
    assert lines(page) != shown
    page.set_input_files("#pick-corr", str(saved))
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    assert lines(page) == shown
    assert "2 aplicadas, 0 en conflicto" in page.inner_text("#edmsg")
    assert page.is_hidden("#dirty") or "Cargadas" in page.inner_text("#dirty")
    # the file just loaded is the saved state: saving it again writes the same operations
    _, again = download_text(page, "#save-dl")
    assert json.loads(again)["operations"] == data["operations"]


@needs_audio
def test_loading_checks_the_file_strictly(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    good = copy.deepcopy(BY_NAME["edit_text"]["corrections"])

    def refuse(content: str | dict, expected: str, name="c.json"):
        target = tmp_path / name
        target.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        page.set_input_files("#pick-corr", str(target))
        page.wait_for_function("document.getElementById('edmsg').textContent !== ''")
        assert expected in page.inner_text("#edmsg"), page.inner_text("#edmsg")
        assert lines(page)[5][1] == "Vivo cerca del rio."            # nothing was applied
        page.evaluate("document.getElementById('edmsg').textContent = ''")

    refuse("{nope", "no es un JSON válido")
    refuse({**good, "interview_id": "other_1"}, "es de otra entrevista")
    refuse({**good, "schema": "x"}, "no es un archivo de correcciones válido")
    refuse({**good, "operations": [{**good["operations"][0], "text": " río."}]}, "no es un archivo de correcciones válido")
    big = tmp_path / "big.json"
    big.write_text(" " * (5 * 1024 * 1024 + 10), encoding="utf-8")
    page.set_input_files("#pick-corr", str(big))
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('demasiado grande') >= 0")


@needs_audio
def test_conflicts_are_reported_and_can_be_dropped_explicitly(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    case = BY_NAME["stale_prev_conflicts"]
    load_corrections(page, tmp_path, case["corrections"])
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    assert "1 aplicadas, 2 en conflicto" in page.inner_text("#edmsg")
    assert page.is_visible("#pane-file")                                # the conflict list opens by itself
    assert lines(page) == case["expected"]["lines"]
    rows = page.locator("#file-conf li")
    assert rows.count() == 2 and "c0001" in rows.first.inner_text() and "ya no existe" in rows.nth(1).inner_text()
    rows.first.get_by_role("button", name="Quitar").click()
    page.wait_for_selector("#dlg", state="visible")
    assert "c0001" in page.inner_text("#dlg-body")
    page.click("#dlg-actions .btn.primary")
    assert page.locator("#file-conf li").count() == 1
    assert page.inner_text("#dirty") == "Cambios sin guardar"
    page.keyboard.press("Control+z")                                     # dropping is undoable
    assert page.locator("#file-conf li").count() == 2
    assert page.is_hidden("#dirty") or "Cargadas" in page.inner_text("#dirty")
    # conflicting operations stay in the file unless dropped
    page.click("#save-dl")                                               # saving asks for the initials first
    answer_initials(page)
    page.wait_for_function("document.getElementById('dirty').textContent.indexOf('Descarga') === 0")


@needs_audio
def test_a_file_made_on_another_base_is_applied_with_a_warning(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    other = copy.deepcopy(BY_NAME["edit_text"]["corrections"])
    other["base"]["digest"] = "0" * 64
    load_corrections(page, tmp_path, other)
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    assert "otra versión" in page.inner_text("#edmsg") and word(page, "w000012").inner_text() == "río."
    assert page.is_visible("#pane-file") and "otra versión" in page.inner_text("#file-info")


@needs_audio
@pytest.mark.parametrize("case_name", [c["name"] for c in CASES])
def test_curated_export_equals_the_python_result(page, tmp_path, case_name):
    """Every shared case: load it in the player, export the curated transcript, compare with Python."""
    open_editor(page, synth_package(tmp_path))
    case = BY_NAME[case_name]
    load_corrections(page, tmp_path, case["corrections"])
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    assert lines(page) == case["expected"]["lines"]
    name, text = download_text(page, "#export-cur")
    assert name == "transcript.curated.player.json"
    got = json.loads(text)

    auto, model, curated, result = python_result(case_name)
    # words, speakers and turns, exactly (the player keeps the marks, so flags are compared with the model)
    exported = curation.model_from_player(got)
    assert model_words(exported) == model_words(curated)
    assert exported["speakers"] == curated["speakers"]
    assert [[t["speaker"], t["word_ids"], t["continues"]] for t in curation.turns(exported)] == case["expected"]["turns"]
    # and the whole reader data: what Python builds from its curated transcript
    corrections_sha = "0" * 64
    canonical = curation.to_transcript(auto, curated, case["corrections"], result, corrections_sha)
    review = [{"id": "gap@7.0", "kind": "asr_repaired", "s": 7.3, "e": 7.6}]
    want = player.build_player_data(canonical, txt=export.to_txt(canonical), base=curation.digest(model), review=review)
    assert got["schema"] == "mares-player-transcript/v2" == want["schema"]
    for key in ("id", "title", "duration", "status", "statusText", "footer", "base", "speakers", "review", "audio", "txt"):
        assert got[key] == want[key], f"{case_name}: {key}\n js: {got[key]!r}\n py: {want[key]!r}"
    assert got["status"]["processing"] == "curated" and got["base"] == PLAYER_RAW["base"]
    assert [{k: v for k, v in t.items() if k != "w"} for t in got["turns"]] == [{k: v for k, v in t.items() if k != "w"} for t in want["turns"]]
    # words, times, ids and all flags exactly (the curated transcript keeps the marks of the edit model)
    assert [t["w"] for t in got["turns"]] == [t["w"] for t in want["turns"]]


@needs_audio
def test_curated_export_opens_again_in_the_player_for_reading(page, tmp_path):
    folder = synth_package(tmp_path)
    open_editor(page, folder)
    load_corrections(page, tmp_path, BY_NAME["speaker_rename_confirm_add"]["corrections"])
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    shown = lines(page)
    _, text = download_text(page, "#export-cur")
    curated_folder = tmp_path / "curated" / "synth_0000"
    curated_folder.mkdir(parents=True)
    (curated_folder / "transcript.player.json").write_text(text, encoding="utf-8")
    write_audio(curated_folder / "audio_playback.mp3", 12.0)
    page.click("#back-sel")                                              # loaded corrections are saved: no warning
    page.wait_for_selector("#v-start", state="visible")
    pick_folder(page, curated_folder)
    wait_player(page)
    assert lines(page) == shown
    assert "correcciones humanas" in page.inner_text("#sub")
    page.click("#mode")                                                  # a curated transcript is read-only here
    assert page.get_attribute("#mode", "aria-pressed") == "false" and "ya incluye correcciones" in page.inner_text("#edmsg")
    assert page.is_hidden("#edbar")


@needs_audio
def test_save_picker_is_offered_in_addition_when_the_browser_has_it(page, tmp_path):
    page.add_init_script(
        """window.__saved = [];
           window.showSaveFilePicker = async (opts) => ({ name: opts.suggestedName,
             createWritable: async () => ({ write: async (t) => { window.__saved.push(t); }, close: async () => {} }) });"""
    )
    page.reload()
    open_editor(page, synth_package(tmp_path))
    assert page.is_visible("#save-as") and page.is_visible("#save-dl")
    edit_with_key(page, "w000005", "1")
    assert page.inner_text("#dirty") == "Cambios sin guardar"
    page.click("#save-as")
    page.wait_for_function("document.getElementById('dirty').textContent.indexOf('Guardado en') === 0")
    saved = json.loads(page.evaluate("window.__saved[0]"))
    assert saved["operations"][0]["op"] == "set_speaker" and saved["editor"] == "XX"


@needs_audio
def test_dirty_state_warns_on_switching_interviews_and_unloading(page, tmp_path):
    serie = tmp_path / "serie"
    folder = synth_package(serie, "synth_0000")
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    page.click("#back-sel")                                              # nothing edited: leaves at once
    page.wait_for_selector("#v-start", state="visible")
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    edit_with_key(page, "w000005", "1")
    page.click("#back-sel")
    page.wait_for_selector("#dlg", state="visible")
    assert "correcciones sin guardar" in page.inner_text("#dlg-body")
    page.get_by_role("button", name="Volver", exact=True).click()
    assert page.is_visible("#v-player") and page.is_hidden("#dlg")
    assert page.inner_text("#dirty") == "Cambios sin guardar"
    # reading mode shows the corrected text and keeps the unsaved marker
    page.click("#mode")
    assert lines(page)[1][1].startswith("Hola, buenos días. Cuéntame de") and page.is_visible("#dirty")
    page.click("#mode")
    # the browser's own warning when the page is closed
    prevented = page.evaluate(
        "(() => { const e = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(e); return e.defaultPrevented; })()"
    )
    assert prevented
    # downloading the corrections clears the state: leaving is then free
    page.click("#save-dl")
    page.wait_for_function("document.getElementById('dirty').textContent.indexOf('Descarga iniciada') === 0")
    assert not page.evaluate(
        "(() => { const e = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(e); return e.defaultPrevented; })()"
    )
    page.click("#back-sel")
    page.wait_for_selector("#v-start", state="visible")
    # leaving without saving: confirm
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    edit_with_key(page, "w000005", "1")
    page.click("#back-sel")
    page.get_by_role("button", name="Salir sin guardar").click()
    page.wait_for_selector("#v-start", state="visible")


@needs_audio
def test_older_player_data_stays_readable_and_is_not_editable(page, tmp_path):
    data = copy.deepcopy(PLAYER_RAW)
    data["schema"] = "mares-player-transcript/v1"
    by_label = {}
    for turn in data["turns"]:
        turn["w"] = [w[:3] + ([1] if w[3] & 1 else []) for w in turn["w"]]
        turn.pop("k")
    for key, sp in data["speakers"].items():
        by_label[sp["name"]] = {"kind": sp["kind"], "name": sp["name"]}
    data["speakers"] = by_label
    for k in ("base", "review"):
        data.pop(k)
    folder = tmp_path / "old"
    folder.mkdir()
    (folder / "transcript.player.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_audio(folder / "audio_playback.mp3", 12.0)
    pick_folder(page, folder)
    wait_player(page)
    assert [l[1] for l in lines(page)][1].startswith("Hola, buenos días.")
    assert page.locator(".w.rc").count() == 1
    page.click("#mode")
    assert page.get_attribute("#mode", "aria-pressed") == "false" and "formato anterior (v1)" in page.inner_text("#edmsg")
    assert page.is_hidden("#edbar")


@needs_audio
def test_texts_are_inserted_as_text_only(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    select_word(page, "w000016")
    page.keyboard.press("e")
    page.fill("#ed-text", "<img/src=x/onerror=window.__pwned=1>")
    page.click("#dlg-actions .btn.primary")
    answer_initials(page)
    assert page.evaluate("window.__pwned") is None
    assert page.locator("#transcript img").count() == 0
    assert word(page, "w000016").inner_text() == "<img/src=x/onerror=window.__pwned=1>"
    # a malicious label from a loaded file is shown as text, too
    folder = synth_package(tmp_path, "evil")
    doc = json.loads((folder / "transcript.player.json").read_text(encoding="utf-8"))
    doc["speakers"][A]["name"] = "<b>X</b>"
    doc["turns"] = [{**t, "sp": "<b>X</b>"} if t["k"] == A else t for t in doc["turns"]]
    (folder / "transcript.player.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    page.reload()
    pick_folder(page, folder)
    wait_player(page)
    assert page.locator("#transcript b").count() == 0 and "<b>X</b>" in page.eval_on_selector_all(".who", "els => els.map(e => e.textContent)")
    assert page.evaluate("window.__pwned") is None


# -- performance ---------------------------------------------------------------------------------------


@needs_audio
def test_an_edit_in_a_long_interview_stays_fast(page, tmp_path):
    doc = make_doc("test_001", n_turns=280, words_per_turn=25, step=0.05)            # 7 000 words
    folder = write_package(tmp_path / "long", doc, kind="player", audio_duration=30)
    pick_folder(page, folder)
    page.wait_for_selector("#gate", state="visible", timeout=30000)
    page.click("#gate-ok")
    page.wait_for_function("document.querySelectorAll('#transcript .w').length === 7000", timeout=30000)
    page.click("#mode")
    open_panel(page, "review")                                       # the panel is refreshed after every edit, too
    page.evaluate("document.getElementById('follow').checked = false")
    # initials first (an ordinary first edit), then measure
    page.locator('.w[data-k="3000"]').scroll_into_view_if_needed()
    page.locator('.w[data-k="3000"]').click()
    page.keyboard.press("1")
    answer_initials(page)
    # (the first edit switches from the turns of the file to the derived turns; make_doc's "continues" marks
    # are not consistent with its speakers, so that first edit may re-render more; mark a node afterwards)
    page.evaluate("window.__far = document.querySelectorAll('#transcript .turn')[250]; window.__farWord = window.__far.querySelector('.w')")

    measure = """async (steps) => {
      const out = [];
      const press = (key, init) => document.dispatchEvent(new KeyboardEvent('keydown', Object.assign({ key, bubbles: true }, init || {})));
      const frame = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      for (const s of steps) {
        if (s.select) {
          const el = document.querySelector('.w[data-k="' + s.select + '"]');
          el.dispatchEvent(new MouseEvent('click', { bubbles: true }));
        }
        const t0 = performance.now();
        if (s.key) press(s.key, s.init);
        if (s.click) document.querySelector(s.click).click();
        const t1 = performance.now();
        await frame();
        out.push([s.name, Math.round((t1 - t0) * 10) / 10, Math.round((performance.now() - t0) * 10) / 10]);
      }
      return out;
    }"""
    steps = [
        {"name": "assign", "select": 3001, "key": "2"},
        {"name": "assign back", "select": 3002, "key": "1"},
        {"name": "delete", "select": 3003, "key": "Delete"},
        {"name": "split turn", "select": 3100, "key": "t"},
        {"name": "undo", "key": "z", "init": {"ctrlKey": True}},
        {"name": "redo", "key": "y", "init": {"ctrlKey": True}},
    ]
    times = page.evaluate(measure, steps)
    sync_ms = {n: s for n, s, _ in times}
    frame_ms = {n: f for n, _, f in times}
    print("\n[edit latency, 7000 words] sync ms:", sync_ms, "to next frame ms:", frame_ms)
    assert all(v < 150 for v in sync_ms.values()), sync_ms
    # small edits re-render only the turns they touch: a distant turn keeps its DOM nodes
    assert page.evaluate("document.contains(window.__far) && window.__far.contains(window.__farWord)")
    # a text edit through the dialog, and a long run of operations (checkpoints) with undo
    page.evaluate("document.querySelector('.w[data-k=\"4000\"]').dispatchEvent(new MouseEvent('click', {bubbles: true}))")
    page.keyboard.press("e")
    page.fill("#ed-text", "cambiada")
    t = page.evaluate("""() => { const t0 = performance.now(); document.querySelector('#dlg-actions .btn.primary').click(); return performance.now() - t0; }""")
    print("[edit latency] text edit ms:", round(t, 1))
    assert t < 150
    many = page.evaluate(
        """async () => {
          const out = [];
          for (let i = 0; i < 120; i++) {
            document.querySelector('.w[data-k="' + (100 + i) + '"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
            const t0 = performance.now();
            document.dispatchEvent(new KeyboardEvent('keydown', { key: i % 2 ? '1' : '2', bubbles: true }));
            out.push(performance.now() - t0);
          }
          const t1 = performance.now();
          for (let i = 0; i < 5; i++) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', ctrlKey: true, bubbles: true }));
          return [Math.max(...out), (performance.now() - t1) / 5];
        }"""
    )
    print("[edit latency] worst of 120 further edits ms:", round(many[0], 1), "undo with checkpoints ms:", round(many[1], 1))
    assert many[0] < 150 and many[1] < 150
    assert page.locator("#transcript .w").count() <= 7000 + 1


@needs_audio
def test_text_download_and_search_follow_the_corrected_view(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    page.fill("#q", "buenos")
    page.wait_for_function("document.getElementById('qcount').textContent.indexOf(' / ') > 0")
    assert page.locator(".w.hit").count() == 2
    select_word(page, "w000003")                                          # delete the second "buenos"
    page.keyboard.press("Delete")
    answer_initials(page)
    page.wait_for_function("document.querySelectorAll('.w.hit').length === 1")
    assert page.inner_text("#qcount") == "1 / 1"
    edit_with_key(page, "w000005", "1")
    name, txt = download_text(page, "#dl")                                # the reader's text download has the corrections
    assert name == "synth_0000_transcript.txt"
    assert "Estado: transcripción automática no revisada" in txt and "Hola, días." in txt and "Hablantes: asignación automática provisional" in txt
    auto = curation_fixtures.base_transcript()
    model = curation.model_from_transcript(auto)
    corrections = {**BY_NAME["edit_text"]["corrections"], "operations": [
        {"id": "c0001", "op": "delete", "by": "XX", "words": ["w000003"], "prev": ["buenos"]},
        {"id": "c0002", "op": "set_speaker", "by": "XX", "words": ["w000005"], "prev": [B], "speaker": A}]}
    curated, result = curation.apply(model, corrections)
    canonical = curation.to_transcript(auto, curated, corrections, result, "0" * 64)
    assert txt == export.to_txt(canonical)


# -- a curated folder can be edited further (transcript.auto.player.json is the edit base) --------


def curated_package(tmp_path: Path, name: str = "synth_0000", *, case_name: str = "undo_redo_sequence",
                    auto: bool = True, corrections: bool = True) -> Path:
    """A folder as `curate import` + `render` leave it: curated player data, the automatic data, the corrections."""
    folder = tmp_path / name
    folder.mkdir(parents=True)
    case = BY_NAME[case_name]
    source, model, curated, result = python_result(case_name)
    canonical = curation.to_transcript(source, curated, case["corrections"], result, "0" * 64)
    data = player.build_player_data(canonical, txt=export.to_txt(canonical), base=curation.digest(model), review=PLAYER_RAW["review"])
    assert data["status"]["processing"] == "curated" and data["base"] == PLAYER_RAW["base"]
    (folder / "transcript.player.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if auto:
        shutil.copy(CURATION / "transcript.player.json", folder / "transcript.auto.player.json")
    if corrections:
        (folder / "transcript.corrections.json").write_text(json.dumps(case["corrections"], ensure_ascii=False), encoding="utf-8")
    write_audio(folder / "audio_playback.mp3", 12.0)
    return folder


@needs_audio
def test_curated_folder_with_its_automatic_base_continues_where_the_corrections_left_off(page, tmp_path):
    case = BY_NAME["undo_redo_sequence"]
    folder = curated_package(tmp_path)
    pick_folder(page, folder)
    wait_player(page)
    assert lines(page) == case["expected"]["lines"]                      # reading: the curated file
    assert "correcciones humanas" in page.inner_text("#sub")
    assert page.get_attribute("#mode", "aria-pressed") == "false" and "na" not in (page.get_attribute("#mode", "class") or "").split()
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    assert page.get_attribute("#mode", "aria-pressed") == "true"
    assert lines(page) == case["expected"]["lines"]                      # editing: the corrections applied to the automatic base
    assert "3 aplicadas, 0 en conflicto" in page.inner_text("#edmsg")
    assert page.is_disabled("#undo") and page.is_disabled("#redo")       # nothing to undo: the stored corrections are the start
    assert page.inner_text("#dirty") != "Cambios sin guardar"
    # nothing to save yet: leaving is free
    assert not page.evaluate("(() => { const e = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(e); return e.defaultPrevented; })()")
    # one more correction, then save: the old operations and the new one
    select_word(page, "w000021")
    page.keyboard.press("Delete")
    answer_initials(page, "YY")
    assert page.inner_text("#dirty") == "Cambios sin guardar" and not page.is_disabled("#undo")
    _, text = download_text(page, "#save-dl")
    data = json.loads(text)
    curation.validate(data)
    assert data["operations"][:3] == case["corrections"]["operations"]
    assert len(data["operations"]) == 4 and data["operations"][3]["op"] == "delete" and data["operations"][3]["by"] == "YY"
    assert data["operations"][3]["id"] not in {o["id"] for o in case["corrections"]["operations"]}
    assert data["interview_id"] == "synth_0000" and data["base"]["digest"] == PLAYER_RAW["base"]
    # undoing the new correction returns exactly to the stored ones
    page.keyboard.press("Control+z")
    assert lines(page) == case["expected"]["lines"] and page.is_disabled("#undo")


@needs_audio
def test_curated_folder_exports_the_same_flags_as_python(page, tmp_path):
    folder = curated_package(tmp_path, case_name="speaker_rename_confirm_add")
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    _, text = download_text(page, "#export-cur")
    got = json.loads(text)
    want = json.loads((folder / "transcript.player.json").read_text(encoding="utf-8"))
    assert [t["w"] for t in got["turns"]] == [t["w"] for t in want["turns"]]
    assert got["speakers"] == want["speakers"] and got["status"] == want["status"]


@needs_audio
def test_curated_folder_without_the_automatic_base_stays_read_only(page, tmp_path):
    case = BY_NAME["undo_redo_sequence"]
    pick_folder(page, curated_package(tmp_path, auto=False))
    wait_player(page)
    assert lines(page) == case["expected"]["lines"]
    page.click("#mode")
    assert page.get_attribute("#mode", "aria-pressed") == "false" and page.is_hidden("#edbar")
    message = page.inner_text("#edmsg")
    assert "ya incluye correcciones" in message and "transcript.auto.player.json" in message and "render" in message


@needs_audio
@pytest.mark.parametrize("damage", ["other_base", "other_interview", "not_automatic"])
def test_a_wrong_automatic_file_is_refused_not_used(page, tmp_path, damage):
    folder = curated_package(tmp_path)
    data = json.loads((folder / "transcript.auto.player.json").read_text(encoding="utf-8"))
    if damage == "other_base":
        data["base"] = "0" * 64
    elif damage == "other_interview":
        data["id"] = "synth_0001"
    else:
        data["status"]["processing"] = "curated"
    (folder / "transcript.auto.player.json").write_text(json.dumps(data), encoding="utf-8")
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    assert page.get_attribute("#mode", "aria-pressed") == "false" and page.is_hidden("#edbar")
    assert "transcript.auto.player.json" in page.inner_text("#edmsg")


@needs_audio
@pytest.mark.parametrize("problem", ["missing", "broken", "other_interview"])
def test_corrections_that_cannot_be_preloaded_are_reported_and_the_base_is_still_editable(page, tmp_path, problem):
    folder = curated_package(tmp_path, corrections=problem != "missing")
    if problem == "broken":
        (folder / "transcript.corrections.json").write_text("{not json", encoding="utf-8")
    elif problem == "other_interview":
        doc = {**BY_NAME["undo_redo_sequence"]["corrections"], "interview_id": "synth_0001"}
        (folder / "transcript.corrections.json").write_text(json.dumps(doc), encoding="utf-8")
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    assert page.is_disabled("#undo") and page.inner_text("#dirty") != "Cambios sin guardar"
    assert page.is_visible("#edmsg") and page.get_attribute("#edmsg", "class") and "err" in page.get_attribute("#edmsg", "class").split()
    # the editing base is the automatic transcript: none of the stored corrections is applied
    _, model, _, _ = python_result("undo_redo_sequence")
    assert lines(page) == [[label, text] for label, text in curation.labels_of_lines(model)] != BY_NAME["undo_redo_sequence"]["expected"]["lines"]
    edit_with_key(page, "w000005", "1")
    assert page.inner_text("#dirty") == "Cambios sin guardar"


@needs_audio
def test_the_series_scan_never_lists_the_automatic_file_as_an_interview(page, tmp_path):
    serie = tmp_path / "serie"
    curated_package(serie, "a_curated")
    synth_package(serie, "b_plain")
    only_auto = serie / "c_only_auto"                                  # no transcript.player.json: not an interview
    only_auto.mkdir()
    shutil.copy(CURATION / "transcript.player.json", only_auto / "transcript.auto.player.json")
    write_audio(only_auto / "audio_playback.mp3", 12.0)
    pick_folder(page, serie)
    page.wait_for_selector("#v-list", state="visible")
    assert page.locator(".pitem").count() == 2
    page.wait_for_function("Array.from(document.querySelectorAll('.pmeta')).every(e => e.textContent !== '…')")
    # the curated interview of the series opens editable, from the list
    page.locator(".pitem").first.click()
    wait_player(page)
    assert lines(page) == BY_NAME["undo_redo_sequence"]["expected"]["lines"]
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    assert "3 aplicadas, 0 en conflicto" in page.inner_text("#edmsg") and page.is_disabled("#undo")
    page.click("#back-sel")                                            # nothing unsaved
    page.wait_for_selector("#v-list", state="visible")
