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

from mares.transcription import curation, export, player, revisions  # noqa: E402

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
    assert ops[1]["prev"] == [None] and re.fullmatch(r"0001_XX_[0-9a-f]{8}\.json", name)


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
    select_word(page, "w000019")                                     # 1 -> 2: "sábados" becomes two untimed words
    page.keyboard.press("e")
    page.fill("#ed-text", "sába dos")
    assert "no tendrán marca temporal propia" in page.inner_text("#dlg-body")
    page.click("#dlg-actions .btn.primary")
    assert word(page, "w000019").count() == 0
    assert page.locator(".w.mw").evaluate_all("els => els.map(e => e.textContent)") == ["gran", "sába", "dos"]
    word(page, "w000010").click()                                    # 2 -> 1: "cerca del" becomes one word with the outer times
    word(page, "w000011").click(modifiers=["Shift"])
    page.keyboard.press("m")
    assert page.input_value("#ed-text") == "cercadel"
    page.fill("#ed-text", "cerca-del")
    assert "una sola" in page.inner_text("#dlg-body")
    page.click("#dlg-actions .btn.primary")
    assert word(page, "w000010").inner_text() == "cerca-del" and word(page, "w000011").count() == 0
    name, text = download_text(page, "#save-dl")
    got = json.loads(text)
    assert got["schema"] == revisions.SCHEMA and name == got["revision"] + ".json"
    assert [o["op"] for o in got["operations"]] == ["replace", "delete", "insert", "replace", "replace"]
    assert got["by"] == "XX" and got["interview_id"] == "synth_0000" and got["base"]["digest"] == PLAYER_RAW["base"]
    assert got["operations"][2]["new"][0]["id"] == "m0001" and "span" in got["operations"][2]
    assert revisions.check(got, interview_id="synth_0000") == []
    model = curation.model_from_player(PLAYER_RAW)
    curated, result = curation.apply(model, revisions.as_corrections(got))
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
    """Read-only path (no write access): Guardar downloads a revision file; put into curation/revisions/ it is the head."""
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
    assert re.fullmatch(r"0001_XX_[0-9a-f]{8}\.json", name)
    assert "curation/revisions" in page.inner_text("#edmsg") and page.inner_text("#dirty") == "Cambios sin guardar"
    data = json.loads(text)
    assert data["schema"] == revisions.SCHEMA and data["parent"] is None and data["kind"] == "edit" and data["by"] == "XX"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:]+Z", data["saved_at"]) and data["revision"] == name[:-5]
    assert revisions.check(data, interview_id="synth_0000") == []
    # the user puts the file where the message says; the next opening continues with it
    (folder / "curation" / "revisions").mkdir(parents=True)
    (folder / "curation" / "revisions" / name).write_text(text, encoding="utf-8")
    page.evaluate("window.onbeforeunload = null")
    page.reload()
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    assert lines(page) == shown
    assert page.inner_text("#dirty") == "Sin cambios"
    # saving again without a change is not offered a new revision: the same head stays the head
    assert page.is_disabled("#undo")


@needs_audio
def test_an_old_corrections_file_opened_by_hand_is_a_working_state(page, tmp_path):
    folder = synth_package(tmp_path)
    open_editor(page, folder)
    load_corrections(page, tmp_path, BY_NAME["edit_text"]["corrections"])
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    assert word(page, "w000012").inner_text() == "río."
    assert page.inner_text("#dirty") == "Cambios sin guardar"            # not in the store yet
    _, again = download_text(page, "#save-dl")
    assert json.loads(again)["operations"] == BY_NAME["edit_text"]["corrections"]["operations"]


@needs_audio
def test_loading_checks_the_file_strictly(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    good = copy.deepcopy(BY_NAME["edit_text"]["corrections"])

    def refuse(content: str | dict, expected: str, name="c.json"):
        target = tmp_path / name
        target.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        page.set_input_files("#pick-corr", str(target))
        page.wait_for_function("e => document.getElementById('edmsg').textContent.indexOf(e) >= 0", arg=expected)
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
    # saving with conflicts is refused: the operations must apply (drop them first)
    page.click("#save-dl")                                               # saving asks for the initials first
    answer_initials(page)
    page.wait_for_function("document.getElementById('edmsg').textContent !== ''")
    assert "conflicto" in page.inner_text("#edmsg") and "err" in page.get_attribute("#edmsg", "class").split()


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
    page.click("#back-sel")                                              # the loaded corrections are not in a revision yet: asks
    page.get_by_role("button", name="Salir sin guardar").click()
    page.wait_for_selector("#v-start", state="visible")
    pick_folder(page, curated_folder)
    wait_player(page)
    assert lines(page) == shown
    assert "correcciones humanas" in page.inner_text("#sub")
    page.click("#mode")                                                  # a curated transcript is read-only here
    assert page.get_attribute("#mode", "aria-pressed") == "false" and "ya incluye correcciones" in page.inner_text("#edmsg")
    assert page.is_hidden("#edbar")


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
    assert "no están guardados en una revisión" in page.inner_text("#dlg-body")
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
    # without write access the download is not a saved revision: the state stays dirty and the warning stays
    with page.expect_download():
        page.click("#save-dl")
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Se inició la descarga') === 0")
    assert page.inner_text("#dirty") == "Cambios sin guardar"
    assert page.evaluate(
        "(() => { const e = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(e); return e.defaultPrevented; })()"
    )
    page.click("#back-sel")
    page.get_by_role("button", name="Salir sin guardar").click()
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
def test_curated_folder_with_a_v12_corrections_file_continues_where_it_left_off(page, tmp_path):
    """Read-only path: the v1.2 file is the working state (not yet in a revision); Guardar downloads the edit revision."""
    case = BY_NAME["undo_redo_sequence"]
    folder = curated_package(tmp_path)
    pick_folder(page, folder)
    wait_player(page)
    assert lines(page) == case["expected"]["lines"]                      # reading: the curated file
    assert "correcciones humanas" in page.inner_text("#sub")
    assert page.get_attribute("#mode", "aria-pressed") == "false"
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    assert page.get_attribute("#mode", "aria-pressed") == "true"
    assert lines(page) == case["expected"]["lines"]                      # editing: the corrections applied to the automatic base
    assert "Correcciones de v1.2 encontradas" in page.inner_text("#edmsg")
    assert page.is_disabled("#undo") and page.is_disabled("#redo")       # nothing to undo: the stored corrections are the start
    assert page.inner_text("#dirty") == "Cambios sin guardar"            # the store has no revision of them yet
    select_word(page, "w000021")
    page.keyboard.press("Delete")
    answer_initials(page, "YY")
    assert not page.is_disabled("#undo")
    _, text = download_text(page, "#save-dl")
    data = json.loads(text)
    assert data["schema"] == revisions.SCHEMA and revisions.check(data, interview_id="synth_0000") == []
    assert data["operations"][:3] == case["corrections"]["operations"]
    assert len(data["operations"]) == 4 and data["operations"][3]["op"] == "delete" and data["operations"][3]["by"] == "YY"
    assert data["operations"][3]["id"] not in {o["id"] for o in case["corrections"]["operations"]}
    assert data["interview_id"] == "synth_0000" and data["base"]["digest"] == PLAYER_RAW["base"]
    assert "curate import" in page.inner_text("#edmsg")                   # the v1.2 file is not migrated from here
    page.keyboard.press("Control+z")
    assert lines(page) == case["expected"]["lines"] and page.is_disabled("#undo")


@needs_audio
def test_curated_folder_exports_the_same_flags_as_python(page, tmp_path):
    folder = curated_package(tmp_path, case_name="speaker_rename_confirm_add")
    pick_folder(page, folder)
    wait_player(page)
    page.click("#mode")
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones de v1.2') === 0")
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
    assert "transcripción automática cambió" in message and "render" in message     # JavaScript never rebases


@needs_audio
def test_curated_folder_with_neither_base_nor_corrections_says_what_is_needed(page, tmp_path):
    pick_folder(page, curated_package(tmp_path, auto=False, corrections=False))
    wait_player(page)
    page.click("#mode")
    assert page.get_attribute("#mode", "aria-pressed") == "false" and page.is_hidden("#edbar")
    message = page.inner_text("#edmsg")
    assert "ya incluye correcciones" in message and "transcript.auto.player.json" in message and "curation/bases/" in message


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
    assert "render" in page.inner_text("#edmsg")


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
    assert page.is_disabled("#undo") and page.inner_text("#dirty") == "Sin cambios"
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
    assert "Correcciones de v1.2 encontradas" in page.inner_text("#edmsg") and page.is_disabled("#undo")
    page.click("#back-sel")                                            # the v1.2 state is not in a revision: asks first
    page.get_by_role("button", name="Salir sin guardar").click()
    page.wait_for_selector("#v-list", state="visible")


# =====================================================================================================
# v1.3: the revision store (ADR-0038), autosave, Corregir/Anotar, the reading view
#
# FILE ACCESS IS SIMULATED in this part. `showDirectoryPicker` is replaced by a stub that returns an in-page mock of
# FileSystemDirectoryHandle / FileSystemFileHandle / FileSystemWritableFileStream (OPFS and the real pickers are not
# usable from file://). The mock follows the API's rules the player relies on (getFileHandle without `create` raises
# NotFoundError, a writable commits on close, nothing is visible before) and can be told to fail: a write that throws
# midway or at close, a close that stores a truncated file, a revoked permission, a file that appears between the scan
# and the save. After a scenario the whole mock tree is dumped to a temporary folder and Python (`revisions.Store`,
# `revisions.check`, `curation.apply`) is the judge of what the page wrote. What this does NOT cover: the browser's own
# permission prompt, real swap files of `createWritable`, real disk errors, and Firefox's directory picker (Firefox has
# none; its read-only path is tested with the plain directory input).
# =====================================================================================================

import base64  # noqa: E402

MOCK_FS = r"""
(() => {
  const enc = new TextEncoder();
  const fromB64 = (s) => Uint8Array.from(atob(s), c => c.charCodeAt(0));
  const toB64 = (u8) => { let s = ''; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000)); return btoa(s); };
  const cfg = window.__fsCfg = { perm: 'granted', grant: true, fail: null, appear: null, noRemove: null, log: [] };
  const err = (name, msg) => { const e = new Error(msg || name); e.name = name; return e; };
  const matches = (rx, name) => !!rx && new RegExp(rx).test(name);
  const needWrite = () => { if (cfg.perm !== 'granted') throw err('NotAllowedError', 'permission'); };
  class Dir { constructor(name) { this.kind = 'directory'; this.name = name; this.kids = new Map(); } }
  class Fil { constructor(name, bytes) { this.kind = 'file'; this.name = name; this.bytes = bytes; this.mtime = Date.now(); } }
  const wrap = (n) => n.kind === 'directory' ? new DirHandle(n) : new FileHandle(n);
  class FileHandle {
    constructor(n) { this._n = n; this.kind = 'file'; this.name = n.name; }
    async getFile() { return new File([this._n.bytes], this._n.name, { lastModified: this._n.mtime }); }
    async createWritable() {
      needWrite();
      const node = this._n, f = cfg.fail, hit = f && matches(f.match, node.name) && f.left !== 0;
      const chunks = [];
      return {
        async write(data) {
          cfg.log.push(['write', node.name]);
          if (hit && f.at === 'write') { if (f.left > 0) f.left--; throw err('QuotaExceededError', 'disk full'); }
          if (typeof data === 'string') chunks.push(enc.encode(data));
          else if (data instanceof Blob) chunks.push(new Uint8Array(await data.arrayBuffer()));
          else chunks.push(new Uint8Array(data));
        },
        async close() {
          cfg.log.push(['close', node.name]);
          if (hit && f.at === 'close') { if (f.left > 0) f.left--; throw err('InvalidStateError', 'close failed'); }
          let n = 0; chunks.forEach(c => n += c.length);
          const out = new Uint8Array(n); let o = 0; chunks.forEach(c => { out.set(c, o); o += c.length; });
          if (hit && f.at === 'corrupt') { if (f.left > 0) f.left--; node.bytes = out.subarray(0, Math.floor(out.length / 2)); }
          else node.bytes = out;
          node.mtime = Date.now();
        },
        async abort() { cfg.log.push(['abort', node.name]); }
      };
    }
  }
  class DirHandle {
    constructor(n) { this._n = n; this.kind = 'directory'; this.name = n.name; }
    async queryPermission() { return cfg.perm; }
    async requestPermission() { if (cfg.perm === 'prompt' && cfg.grant) cfg.perm = 'granted'; return cfg.perm; }
    async *entries() { for (const [k, n] of Array.from(this._n.kids)) yield [k, wrap(n)]; }
    async getDirectoryHandle(name, o) {
      let n = this._n.kids.get(name);
      if (!n) { if (!(o && o.create)) throw err('NotFoundError', name); needWrite(); n = new Dir(name); this._n.kids.set(name, n); }
      if (n.kind !== 'directory') throw err('TypeMismatchError', name);
      return new DirHandle(n);
    }
    async getFileHandle(name, o) {
      const a = cfg.appear;
      if (a && matches(a.match, name) && !(o && o.create) && !this._n.kids.has(name)) {     /* a file that appears between scan and save */
        this._n.kids.set(name, new Fil(name, enc.encode(a.text))); cfg.appear = null;
      }
      let n = this._n.kids.get(name);
      if (!n) { if (!(o && o.create)) throw err('NotFoundError', name); needWrite(); n = new Fil(name, new Uint8Array(0)); this._n.kids.set(name, n); cfg.log.push(['create', name]); }
      if (n.kind !== 'file') throw err('TypeMismatchError', name);
      return new FileHandle(n);
    }
    async removeEntry(name) {
      needWrite();
      if (matches(cfg.noRemove, name)) throw err('NoModificationAllowedError', 'locked');
      if (!this._n.kids.has(name)) throw err('NotFoundError', name);
      this._n.kids.delete(name); cfg.log.push(['remove', name]);
    }
  }
  function build(rootName, tree) {
    const root = new Dir(rootName);
    for (const rel of Object.keys(tree)) {
      const parts = rel.split('/'); let d = root;
      for (const p of parts.slice(0, -1)) { if (!d.kids.has(p)) d.kids.set(p, new Dir(p)); d = d.kids.get(p); }
      d.kids.set(parts[parts.length - 1], new Fil(parts[parts.length - 1], fromB64(tree[rel])));
    }
    window.__fsRootNode = root;
    window.__fsRoot = new DirHandle(root);
  }
  window.__fsBuild = build;
  window.__fsDump = () => {
    const out = {};
    (function walk(d, pre) { for (const [k, n] of d.kids) { if (n.kind === 'directory') walk(n, pre + k + '/'); else out[pre + k] = toB64(n.bytes); } })(window.__fsRootNode, '');
    return out;
  };
  window.__fsPut = (rel, text) => {          /* a second writer: a file appears in the folder */
    const parts = rel.split('/'); let d = window.__fsRootNode;
    for (const p of parts.slice(0, -1)) { if (!d.kids.has(p)) d.kids.set(p, new Dir(p)); d = d.kids.get(p); }
    d.kids.set(parts[parts.length - 1], new Fil(parts[parts.length - 1], enc.encode(text)));
  };
  window.showDirectoryPicker = async () => { cfg.log.push(['pick']); return window.__fsRoot; };
})();
"""

NO_PICKER = "window.showDirectoryPicker = undefined;"


def tree_of(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): base64.b64encode(p.read_bytes()).decode("ascii")
            for p in sorted(folder.rglob("*")) if p.is_file()}


def use_mock_fs(page, folder: Path, *, reload: bool = True) -> None:
    """Install the mock (once per page) and fill it with a copy of `folder`; the picker returns it."""
    if reload:
        page.add_init_script(MOCK_FS)
        page.reload()
    page.evaluate("([name, tree]) => window.__fsBuild(name, tree)", [folder.name, tree_of(folder)])


def refill(page, folder: Path) -> None:
    page.evaluate("([name, tree]) => window.__fsBuild(name, tree)", [folder.name, tree_of(folder)])


def dump_fs(page, dest: Path) -> Path:
    """The whole mock tree as real files (what Python judges)."""
    dest.mkdir(parents=True, exist_ok=True)
    for rel, b64 in page.evaluate("window.__fsDump()").items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(b64))
    return dest


def scan_dump(page, tmp_path: Path, name: str = "dump") -> tuple[Path, "revisions.State"]:
    dest = dump_fs(page, tmp_path / name)
    return dest, revisions.Store(dest, "synth_0000").scan()


def open_via_picker(page, *, edit: bool = True) -> None:
    page.click("#open-dir")
    wait_player(page)
    if edit:
        page.click("#mode")
        page.wait_for_selector("#edbar", state="visible")


def back_to_start(page) -> None:
    page.click("#back-sel")
    if page.is_visible("#dlg"):
        page.get_by_role("button", name="Salir sin guardar").click()
    page.wait_for_selector("#v-start", state="visible")


def chip(page) -> str:
    return page.inner_text("#dirty")


def wait_chip(page, prefix: str, timeout: int = 15000) -> None:
    page.wait_for_function("p => document.getElementById('dirty').textContent.indexOf(p) === 0", arg=prefix, timeout=timeout)


def set_initials(page, text: str = "XX") -> None:
    """Answer the initials dialog if it is up (first save of a session)."""
    if asks_initials(page):
        answer_initials(page, text)


def save(page, initials: str = "XX") -> None:
    page.click("#save-dl")
    set_initials(page, initials)


def preload(page_or_folder_fn):  # pragma: no cover - documentation helper
    raise NotImplementedError


def store_folder(tmp_path: Path, revs: list[str] | None = None, *, name: str = "synth_0000", draft: str | None = None,
                 bases: bool = True, auto_player: bool = True) -> Path:
    """A synthetic interview folder with a curation/ store made from the shared revision fixtures (by name)."""
    folder = synth_package(tmp_path, name)
    fixtures = {c["name"]: c for c in json.loads((CURATION / "revisions.json").read_text(encoding="utf-8"))}
    cur = folder / "curation"
    if revs or draft or bases:
        (cur / "revisions").mkdir(parents=True)
    for key in revs or []:
        doc = fixtures[key]["doc"]
        (cur / "revisions" / (doc["revision"] + ".json")).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if draft:
        (cur / "draft.json").write_text(json.dumps(fixtures[draft]["doc"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if bases and (revs or draft):
        (cur / "bases").mkdir()
        shutil.copy(CURATION / "transcript.player.json", cur / "bases" / (PLAYER_RAW["base"] + ".player.json"))
    return folder


# -- the port equals Python for the new operations, and the revision contract is the same ---------------


def test_port_matches_python_for_replace_mark_annotations_and_hiding(page):
    """Every shared case (now with `replace`, `mark`, annotation tokens, hiding): words, flags, spans, replaces, hidden."""
    failures = []
    for case in CASES:
        got = json.loads(page.evaluate("([raw, corr]) => window.MaresEditor.run(raw, corr)", [PLAYER_RAW, case["corrections"]]))
        for key in ("words", "turns", "lines", "hidden", "replaces"):
            if got[key] != case["expected"][key]:
                failures.append(f"{case['name']}: {key}\n  js:     {got[key]}\n  python: {case['expected'][key]}")
    assert not failures, "\n".join(failures)
    ops = {o["op"] for c in CASES for o in c["corrections"]["operations"]}
    assert {"replace", "mark"} <= ops and any(c["expected"]["hidden"] for c in CASES) and any(c["expected"]["replaces"] for c in CASES)


@pytest.mark.parametrize("fixture", json.loads((CURATION / "revisions.json").read_text(encoding="utf-8")), ids=lambda f: f["name"])
def test_revision_hash_id_and_validity_agree_with_python(page, fixture):
    doc = fixture["doc"]
    problems = page.evaluate("([d, dr]) => window.MaresEditor.checkRevision(d, 'synth_0000', dr)", [doc, bool(fixture.get("draft"))])
    assert (problems == []) == fixture["valid"], problems
    want = revisions.payload_sha256(doc)
    got = page.evaluate("d => window.MaresEditor.sha256(window.MaresEditor.canonical(d))", {k: v for k, v in doc.items() if k not in ("revision", "integrity")})
    assert got == want
    # the pure-JavaScript fallback gives the same digest (used where crypto.subtle is missing)
    assert page.evaluate("d => window.MaresEditor.sha256js(window.MaresEditor.canonical(d))", {k: v for k, v in doc.items() if k not in ("revision", "integrity")}) == want
    if not fixture.get("draft"):
        parent = None
        if doc["parent"]:
            parent = next(f["doc"] for f in json.loads((CURATION / "revisions.json").read_text(encoding="utf-8"))
                          if f["doc"].get("revision") == doc["parent"]["revision"])
        made = page.evaluate("d => window.MaresEditor.makeRevision(d)", {
            "interview_id": doc["interview_id"], "seq": doc["seq"], "parent": parent, "base_digest": doc["base"]["digest"], "by": doc["by"],
            "kind": doc["kind"], "operations": doc["operations"], "saved_at": doc["saved_at"], "note": doc.get("note"), "source": doc.get("source")})
        if fixture["valid"]:
            assert made == doc


@pytest.mark.parametrize("text", ["", "a", "ñandú — 2.0 s «x»", "\U0001f600" * 5, "\x00\x1f", "a" * 70000])
def test_sha256_fallback_equals_the_browser_digest(page, text):
    import hashlib
    want = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert page.evaluate("t => window.MaresEditor.sha256js(t)", text) == want
    assert page.evaluate("t => window.MaresEditor.sha256(t)", text) == want


def test_validation_agrees_with_python_for_the_new_operations(page):
    base = copy.deepcopy(BY_NAME["edit_text"]["corrections"])
    replace_case = next(c for c in CASES if any(o["op"] == "replace" for o in c["corrections"]["operations"]))
    mark_case = next(c for c in CASES if any(o["op"] == "mark" for o in c["corrections"]["operations"]))
    docs: list[tuple[str, dict]] = [("replace case", replace_case["corrections"]), ("mark case", mark_case["corrections"])]
    r = next(o for o in replace_case["corrections"]["operations"] if o["op"] == "replace")
    m = next(o for o in mark_case["corrections"]["operations"] if o["op"] == "mark")

    def variant(name, doc, op, **changes):
        d = copy.deepcopy(doc)
        d["operations"] = [{**copy.deepcopy(op), **changes}]
        docs.append((name, d))

    variant("replace ok", base, r)
    variant("replace no new", base, r, new=[])
    variant("replace bad annotation", base, r, new=[{"id": r["new"][0]["id"], "text": "[]", "kind": "annotation"}])
    variant("replace annotation not bracketed", base, r, new=[{"id": r["new"][0]["id"], "text": "pausa", "kind": "annotation"}])
    variant("replace annotation 41", base, r, new=[{"id": r["new"][0]["id"], "text": "[" + "x" * 41 + "]", "kind": "annotation"}])
    variant("replace annotation 40", base, r, new=[{"id": r["new"][0]["id"], "text": "[" + "x" * 40 + "]", "kind": "annotation"}])
    variant("replace kind other", base, r, new=[{"id": r["new"][0]["id"], "text": "a", "kind": "word"}])
    variant("replace prev len", base, r, prev=r["prev"] + ["x"])
    variant("mark ok", base, m)
    variant("mark unknown", base, m, mark="loud")
    variant("mark value not bool", base, m, value="yes")
    variant("mark prev len", base, m, prev=[])
    variant("mark no words", base, m, words=[], prev=[])
    bad = []
    for name, doc in docs:
        try:
            curation.validate(doc)
            valid = True
        except curation.CurationError:
            valid = False
        problems = page.evaluate("d => window.MaresEditor.validate(d)", doc)
        if (not problems) != valid:
            bad.append(f"{name}: python valid={valid}, js={problems}")
    assert not bad, "\n".join(bad)


# -- the reading view, the review kind, annotations ---------------------------------------------------


def hidden_case() -> dict:
    return next(c for c in CASES if c["expected"]["hidden"])


@needs_audio
def test_reading_view_hides_only_reception_turns_is_reversible_and_editing_forces_full(page, tmp_path):
    case = hidden_case()
    folder = synth_package(tmp_path)
    open_editor(page, folder)
    load_corrections(page, tmp_path, case["corrections"])
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    page.click("#mode")                                                  # back to reading
    assert page.get_attribute("#mode", "aria-pressed") == "false"
    full = lines(page)
    hidden = case["expected"]["hidden"]
    page.click("#v-read")
    assert page.get_attribute("#v-read", "aria-pressed") == "true"
    n_hidden = sum(hidden)
    visible = page.evaluate("Array.from(document.querySelectorAll('#transcript .turn')).filter(t => t.offsetParent !== null).length")
    assert visible == len(full) - n_hidden
    assert str(n_hidden) in page.inner_text("#hid-count")
    assert page.locator("#transcript .turn.rh").count() == n_hidden
    page.click("#v-full")                                                # reversible, nothing lost
    assert page.evaluate("Array.from(document.querySelectorAll('#transcript .turn')).filter(t => t.offsetParent !== null).length") == len(full)
    assert lines(page) == full
    page.click("#v-read")
    page.click("#mode")                                                  # editing always shows everything
    assert page.evaluate("Array.from(document.querySelectorAll('#transcript .turn')).filter(t => t.offsetParent !== null).length") == len(full)
    assert page.is_disabled("#v-read")
    page.click("#mode")
    page.click("#v-read")                                                # and the choice is available again afterwards
    assert page.evaluate("document.querySelectorAll('#transcript .turn.rh').length") == n_hidden


@needs_audio
def test_annotations_are_styled_never_highlighted_and_not_counted_as_words(page, tmp_path):
    case = next(c for c in CASES if any(o["op"] == "insert" and any(n.get("kind") == "annotation" for n in o["new"]) for o in c["corrections"]["operations"]))
    open_editor(page, synth_package(tmp_path))
    load_corrections(page, tmp_path, case["corrections"])
    page.wait_for_function("document.getElementById('edmsg').textContent.indexOf('Correcciones cargadas') === 0")
    notes = page.locator("#transcript .w.an")
    assert notes.count() >= 1 and notes.first.inner_text().startswith("[")
    page.evaluate("document.getElementById('audio').currentTime = 0")
    # annotations never carry the highlight class and are not counted among the speakers' words
    assert page.locator("#transcript .w.an.on").count() == 0
    open_panel(page, "speakers")
    want: dict[str, int] = {}
    for w in case["expected"]["words"]:
        if not (w[6] & 64):
            label = case["expected"]["speakers"][w[5]]["label"] if w[5] is not None else "UNK"
            want[label] = want.get(label, 0) + 1
    assert any(w[6] & 64 for w in case["expected"]["words"])
    shown = page.evaluate("""() => Object.fromEntries(Array.from(document.querySelectorAll('#sp-list .spk')).map(
        e => [e.querySelector('b').textContent, parseInt(e.querySelector('.time').textContent, 10)]))""")
    assert {k: v for k, v in shown.items() if k != "UNK"} == {k: v for k, v in want.items() if k != "UNK"}


@needs_audio
def test_the_review_kind_norm_skipped_has_its_label_filter_jump_and_status(page, tmp_path):
    data = copy.deepcopy(PLAYER_RAW)
    data["review"] = [*data["review"], {"id": "norm:w000012", "kind": "norm_skipped", "s": 4.9, "e": 5.2}]
    folder = tmp_path / "synth_0000"
    folder.mkdir()
    (folder / "transcript.player.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_audio(folder / "audio_playback.mp3", 12.0)
    open_editor(page, folder)
    open_panel(page, "review")
    assert page.locator("#rv-filter option[value='norm_skipped']").count() == 1
    assert any("Normalización pendiente (mhm)" in t for t in page.locator("#rv-list li").all_inner_texts())
    page.select_option("#rv-filter", "norm_skipped")
    assert page.locator("#rv-list li").count() == 1
    page.locator("#rv-list .go").click()                                         # jump: seeks to the item
    assert abs(page.evaluate("document.getElementById('audio').currentTime") - 4.9) < 0.05
    page.locator("#rv-list select").select_option("checked")                     # the same status handling as the other kinds
    answer_initials(page)
    _, text = download_text(page, "#save-dl")
    ops = [(o["op"], o.get("target"), o.get("status")) for o in json.loads(text)["operations"]]
    assert ("review", "norm:w000012", "checked") in ops
    curation.validate(revisions.as_corrections(json.loads(text)))


# -- the revision store through the (simulated) directory handle ------------------------------------------


def lines_by_python(ops_doc: dict) -> list[list[str]]:
    model = curation.model_from_player(PLAYER_RAW)
    curated, result = curation.apply(model, revisions.as_corrections(ops_doc))
    assert result["conflicts"] == []
    return [list(x) for x in curation.labels_of_lines(curated)]


def fixture_doc(name: str) -> dict:
    return next(f["doc"] for f in json.loads((CURATION / "revisions.json").read_text(encoding="utf-8")) if f["name"] == name)


@needs_audio
def test_simulated_open_loads_the_head_and_applies_its_operations(page, tmp_path):
    """File access simulated: a store with two revisions; the head (the second) is applied automatically."""
    folder = store_folder(tmp_path, ["first", "second"])
    use_mock_fs(page, folder)
    open_via_picker(page)
    assert lines(page) == lines_by_python(fixture_doc("second"))
    assert chip(page) == "Sin cambios" and page.is_disabled("#undo")
    open_panel(page, "versions")
    rows = page.locator("#ver-list li")
    assert rows.count() == 2 and "actual" in rows.first.inner_text() and "0002" in rows.first.inner_text()
    assert "Restaurar" in rows.nth(1).inner_text() and "Restaurar" not in rows.first.inner_text()
    assert page.evaluate("window.__fsCfg.log.filter(e => e[0] === 'write' || e[0] === 'create').length") == 0     # opening writes nothing


@needs_audio
def test_simulated_autosave_writes_a_valid_draft_and_the_chip_follows_the_verified_file(page, tmp_path):
    use_mock_fs(page, synth_package(tmp_path / "in"))
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    assert chip(page) == "Cambios sin guardar"                          # at once: nothing is on disk yet
    wait_chip(page, "Guardado automático ")
    assert re.fullmatch(r"Guardado automático [0-9]{2}[:][0-9]{2}[:][0-9]{2}", chip(page))
    dest, state = scan_dump(page, tmp_path)
    draft = json.loads((dest / "curation" / "draft.json").read_text(encoding="utf-8"))
    assert revisions.check(draft, interview_id="synth_0000", draft=True) == [] and state.draft is not None
    assert draft["parent"] is None and draft["by"] == "XX" and [o["op"] for o in draft["operations"]] == ["set_speaker"]
    assert state.revisions == {} and state.damaged == []                # no revision, and nothing else was written
    assert not (dest / "curation" / "revisions").exists()
    # the chip says "guardado" only after close() resolved: a failing close shows an error instead
    page.evaluate("window.__fsCfg.fail = {match: '^draft', at: 'close', left: -1}")
    edit_with_key(page, "w000006", "2")
    page.wait_for_function("document.getElementById('dirty').textContent.indexOf('Error') === 0")
    assert "borrador" in page.inner_text("#edmsg")
    assert chip(page) != "Cambios sin guardar" and "Guardado automático" not in chip(page)
    draft_after = json.loads((dump_fs(page, tmp_path / "again") / "curation" / "draft.json").read_text(encoding="utf-8"))
    assert [o["op"] for o in draft_after["operations"]] == ["set_speaker"]   # the older, intact draft is still there


@needs_audio
def test_simulated_save_is_verified_by_python_and_reopening_continues(page, tmp_path):
    folder = synth_package(tmp_path / "in")
    use_mock_fs(page, folder)
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    shown = lines(page)
    page.keyboard.press("Control+s")
    wait_chip(page, "Revisión 0001 guardada")
    assert "Revisión 0001 guardada" in page.inner_text("#edmsg")
    dest, state = scan_dump(page, tmp_path)
    assert state.damaged == [] and state.problems == [] and len(state.revisions) == 1 and state.draft is not None
    rev = state.head
    assert rev["kind"] == "edit" and rev["seq"] == 1 and rev["parent"] is None and rev["by"] == "XX" and rev["interview_id"] == "synth_0000"
    assert revisions.check(rev, interview_id="synth_0000") == [] and re.fullmatch(r"\d{4}-\d\d-\d\dT[\d:]+Z", rev["saved_at"])
    assert (dest / "curation" / "revisions" / (rev["revision"] + ".json")).is_file()
    assert lines_by_python(rev) == shown
    assert state.draft["parent"] == {"revision": rev["revision"], "sha256": rev["integrity"]["payload_sha256"]}      # draft = head
    base_file = dest / "curation" / "bases" / (PLAYER_RAW["base"] + ".player.json")
    assert base_file.read_bytes() == (folder / "transcript.player.json").read_bytes()
    assert revisions.Store(dest, "synth_0000").base_model(PLAYER_RAW["base"]) is not None
    # reopen: the head is loaded, nothing is dirty; a second save chains to it
    back_to_start(page)
    open_via_picker(page)
    assert lines(page) == shown and chip(page) == "Sin cambios"
    edit_with_key(page, "w000006", "2")
    page.keyboard.press("Control+s")
    wait_chip(page, "Revisión 0002 guardada")
    _, state2 = scan_dump(page, tmp_path, "dump2")
    assert len(state2.revisions) == 2 and state2.heads == [state2.head["revision"]] and state2.head["seq"] == 2
    assert state2.head["parent"]["revision"] == rev["revision"] and state2.head["parent"]["sha256"] == rev["integrity"]["payload_sha256"]
    assert state2.chain(state2.head["revision"]) == [state2.head["revision"], rev["revision"]]
    first_name = rev["revision"] + ".json"          # the first revision file was not touched
    assert (dest / "curation" / "revisions" / first_name).read_bytes() == (tmp_path / "dump2" / "curation" / "revisions" / first_name).read_bytes()


@needs_audio
def test_simulated_crash_after_the_draft_before_the_revision_recovers_the_draft(page, tmp_path):
    use_mock_fs(page, synth_package(tmp_path / "in"))
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    shown = lines(page)
    wait_chip(page, "Guardado automático ")
    crashed = dump_fs(page, tmp_path / "crashed" / "synth_0000")          # the browser dies here: what is on disk is all there is
    back_to_start(page)
    refill(page, crashed)
    open_via_picker(page)
    assert "Borrador recuperado" in page.inner_text("#edmsg")
    assert lines(page) == shown and chip(page) == "Cambios sin guardar"
    page.keyboard.press("Control+s")
    set_initials(page)
    wait_chip(page, "Revisión 0001 guardada")
    _, state = scan_dump(page, tmp_path, "after")
    assert state.head["operations"] == state.draft["operations"] and lines_by_python(state.head) == shown


@needs_audio
@pytest.mark.parametrize("mode", ["write", "close", "close_keeps_empty_file", "corrupt"])
def test_simulated_failed_revision_write_reports_no_success_and_keeps_older_revisions(page, tmp_path, mode):
    folder = store_folder(tmp_path / "in", ["first"])
    use_mock_fs(page, folder)
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    at = {"write": "write", "close": "close", "close_keeps_empty_file": "close", "corrupt": "corrupt"}[mode]
    page.evaluate("([at, keep]) => { window.__fsCfg.fail = {match: '^0002_', left: -1, at}; if (keep) window.__fsCfg.noRemove = '^0002_'; }",
                  [at, mode == "close_keeps_empty_file"])
    first_name = fixture_doc("first")["revision"] + ".json"
    first_before = (folder / "curation" / "revisions" / first_name).read_bytes()
    page.keyboard.press("Control+s")
    set_initials(page)
    page.wait_for_function("document.getElementById('edmsg').classList.contains('err')")
    assert "No se guardó la revisión" in page.inner_text("#edmsg") and "Revisión 0002 guardada" not in page.inner_text("#edmsg")
    assert chip(page) == "Error al guardar"
    dest, state = scan_dump(page, tmp_path)
    assert list(state.revisions) == [fixture_doc("first")["revision"]] and state.heads == list(state.revisions)
    assert (dest / "curation" / "revisions" / first_name).read_bytes() == first_before
    leftovers = sorted(p.name for p in (dest / "curation" / "revisions").iterdir() if p.name.startswith("0002_"))
    if mode in ("write", "close"):
        assert leftovers == []                                         # a file this call created and left empty is removed again
    else:
        assert len(leftovers) == 1 and len(state.damaged) == 1 and state.damaged[0]["file"] == leftovers[0]     # listed as damaged, never used
    # the changes are still in the page; once the fault is gone, saving works and a damaged file is still not deleted
    page.evaluate("window.__fsCfg.fail = null; window.__fsCfg.noRemove = null")
    page.wait_for_timeout(1100)          # revision names carry the content hash, and saved_at has a resolution of one second
    page.keyboard.press("Control+s")
    wait_chip(page, "Revisión 0002 guardada")
    dest2, state2 = scan_dump(page, tmp_path, "retry")
    assert state2.head["seq"] == 2 and state2.head["parent"]["revision"] == fixture_doc("first")["revision"]
    names = sorted(p.name for p in (dest2 / "curation" / "revisions").iterdir() if p.name.startswith("0002_"))
    assert names == sorted([*leftovers, state2.head["revision"] + ".json"])


@needs_audio
def test_simulated_a_file_that_appears_between_scan_and_save_is_never_overwritten(page, tmp_path):
    folder = store_folder(tmp_path / "in", ["first"])
    use_mock_fs(page, folder)
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    page.evaluate("window.__fsCfg.appear = {match: '^0002_', text: 'someone else wrote this'}")
    page.keyboard.press("Control+s")
    set_initials(page)
    page.wait_for_function("document.getElementById('edmsg').classList.contains('err')")
    assert "ya existe" in page.inner_text("#edmsg") and chip(page) == "Error al guardar"
    dest, state = scan_dump(page, tmp_path)
    other = [p for p in (dest / "curation" / "revisions").iterdir() if p.name.startswith("0002_")]
    assert len(other) == 1 and other[0].read_text(encoding="utf-8") == "someone else wrote this"
    assert len(state.damaged) == 1 and list(state.revisions) == [fixture_doc("first")["revision"]]


@needs_audio
def test_simulated_stale_head_saves_a_branch_and_tells_the_user(page, tmp_path):
    folder = store_folder(tmp_path / "in", ["first"])
    use_mock_fs(page, folder)
    open_via_picker(page)
    second = fixture_doc("second")                                       # somebody else saves on top of "first" meanwhile
    text = json.dumps(second, ensure_ascii=False, indent=1) + "\n"
    page.evaluate("([rel, t]) => window.__fsPut(rel, t)", [f"curation/revisions/{second['revision']}.json", text])
    edit_with_key(page, "w000005", "1")
    page.keyboard.press("Control+s")
    wait_chip(page, "Revisión 0002 guardada")
    assert "dos versiones" in page.inner_text("#edmsg") and page.is_visible("#pane-versions")
    dest, state = scan_dump(page, tmp_path)
    assert len(state.revisions) == 3 and len(state.heads) == 2 and state.damaged == []
    mine = next(r for r in state.revisions.values() if r["revision"] != second["revision"] and r["seq"] == 2)
    assert mine["parent"]["revision"] == fixture_doc("first")["revision"]       # the loaded head, not the newer one
    assert (dest / "curation" / "revisions" / (second["revision"] + ".json")).read_text(encoding="utf-8") == text


def competing_store(tmp_path: Path) -> tuple[Path, dict, dict]:
    folder = store_folder(tmp_path, ["first", "second"])
    first, second = fixture_doc("first"), fixture_doc("second")
    other = revisions.make_revision("synth_0000", seq=2, parent=first, base_digest=PLAYER_RAW["base"], by="YY", kind="edit",
                                    operations=[{"id": "c0001", "op": "text", "by": "YY", "at": "0000-01-01T11:00:00Z", "word": "w000012", "prev": "rio.", "text": "río"}],
                                    saved_at="0000-01-01T11:00:00Z")
    (folder / "curation" / "revisions" / (other["revision"] + ".json")).write_text(json.dumps(other, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return folder, second, other


@needs_audio
def test_simulated_competing_heads_open_read_only_until_one_is_chosen(page, tmp_path):
    folder, second, other = competing_store(tmp_path / "in")
    use_mock_fs(page, folder)
    open_via_picker(page)
    assert chip(page).startswith("Solo lectura") and "versiones en competencia" in page.inner_text("#edmsg")
    assert page.is_visible("#pane-versions")
    before = lines(page)
    select_word(page, "w000005")
    page.keyboard.press("1")
    assert lines(page) == before and not asks_initials(page)           # read-only: nothing changes
    choose = page.locator("#ver-list li", has_text="YY").get_by_role("button", name="Continuar con esta versión")
    choose.click()
    if asks_initials(page):
        answer_initials(page)
    wait_chip(page, "Revisión 0003 guardada")
    dest, state = scan_dump(page, tmp_path)
    assert state.heads == [state.head["revision"]] and state.head["kind"] == "resolve"
    assert state.head["parent"]["revision"] == other["revision"] and state.head["resolves"] == [second["revision"]]
    assert state.head["operations"] == other["operations"] and state.head["seq"] == 3
    assert (dest / "curation" / "revisions" / (second["revision"] + ".json")).is_file()      # nothing deleted
    edit_with_key(page, "w000005", "1")                                  # editing works again
    assert chip(page) == "Cambios sin guardar"


@needs_audio
def test_simulated_restore_writes_a_restore_revision_with_the_old_operations(page, tmp_path):
    folder = store_folder(tmp_path / "in", ["first", "second"])
    use_mock_fs(page, folder)
    open_via_picker(page)
    open_panel(page, "versions")
    page.locator("#ver-list li", has_text="0001").get_by_role("button", name="Restaurar").click()
    if page.is_visible("#dlg"):
        page.locator("#dlg-actions .btn.primary").click()
    if asks_initials(page):
        answer_initials(page)
    wait_chip(page, "Revisión 0003 guardada")
    first, second = fixture_doc("first"), fixture_doc("second")
    _, state = scan_dump(page, tmp_path)
    head = state.head
    assert head["kind"] == "restore" and head["parent"]["revision"] == second["revision"] and head["operations"] == first["operations"]
    assert head["source"] == {"revision": first["revision"]} and head["seq"] == 3 and len(state.revisions) == 3
    assert lines(page) == lines_by_python(first)


@needs_audio
def test_simulated_a_draft_on_another_version_is_shown_never_loaded_silently(page, tmp_path):
    folder = store_folder(tmp_path / "in", ["first", "second"])
    first = fixture_doc("first")
    stale = {"schema": revisions.DRAFT_SCHEMA, "interview_id": "synth_0000", "base": {"digest": PLAYER_RAW["base"]}, "by": "ZZ", "saved_at": "0000-01-01T10:30:00Z",
             "parent": {"revision": first["revision"], "sha256": first["integrity"]["payload_sha256"]},
             "operations": [{**first["operations"][0], "text": "rio"}]}
    stale["integrity"] = {"payload_sha256": revisions.payload_sha256(stale)}
    assert revisions.check(stale, interview_id="synth_0000", draft=True) == []
    (folder / "curation" / "draft.json").write_text(json.dumps(stale, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    use_mock_fs(page, folder)
    open_via_picker(page)
    assert lines(page) == lines_by_python(fixture_doc("second")) and chip(page) == "Sin cambios"
    assert "borrador sobre otra versión" in page.inner_text("#edmsg") and page.is_visible("#draft-view")
    page.click("#draft-view")
    assert page.locator("#ver-extra ul li").count() == 1
    page.click("#draft-load")
    assert chip(page) == "Cambios sin guardar" and "versión aparte" in page.inner_text("#edmsg")
    page.keyboard.press("Control+s")
    set_initials(page)
    wait_chip(page, "Revisión 0002 guardada")
    dest, state = scan_dump(page, tmp_path)
    assert len(state.heads) == 2 and state.head is None                  # saving the old draft made a branch of "first"
    assert len(list((dest / "curation" / "received").glob("*_draft.json"))) == 1     # the foreign draft was kept before the autosave replaced it


@needs_audio
def test_simulated_damaged_revision_files_are_listed_and_never_used_or_deleted(page, tmp_path):
    folder = store_folder(tmp_path / "in", ["first", "tampered"])
    (folder / "curation" / "revisions" / "0009_QQ_deadbeef.json").write_text("{not json", encoding="utf-8")
    use_mock_fs(page, folder)
    open_via_picker(page)
    assert "dañados" in page.inner_text("#edmsg")
    assert lines(page) == lines_by_python(fixture_doc("first"))          # the head is "first": the tampered file is not used
    open_panel(page, "versions")
    extra = page.inner_text("#ver-extra")
    assert "0009_QQ_deadbeef.json" in extra and fixture_doc("tampered")["revision"] + ".json" in extra
    dest, state = scan_dump(page, tmp_path)
    assert len(state.damaged) == 2 and (dest / "curation" / "revisions" / "0009_QQ_deadbeef.json").is_file()


# -- v1.2 migration, no write access, no picker --------------------------------------------------------------


def legacy_file(folder: Path, case_name: str = "undo_redo_sequence", editor: str = "AB") -> tuple[Path, dict]:
    doc = copy.deepcopy(BY_NAME[case_name]["corrections"])
    doc["editor"] = editor
    doc["saved_at"] = "0000-02-03T04:05:06Z"
    path = folder / "transcript.corrections.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path, doc


@needs_audio
def test_simulated_legacy_corrections_are_migrated_on_the_first_save_and_kept_unchanged(page, tmp_path):
    import hashlib
    folder = synth_package(tmp_path / "in")
    path, doc = legacy_file(folder)
    original = path.read_bytes()
    use_mock_fs(page, folder)
    open_via_picker(page)
    assert "Correcciones de v1.2 encontradas" in page.inner_text("#edmsg")
    assert lines(page) == BY_NAME["undo_redo_sequence"]["expected"]["lines"] and chip(page) == "Cambios sin guardar"
    edit_with_key(page, "w000021", "Delete")
    page.keyboard.press("Control+s")
    wait_chip(page, "Revisión 0002 guardada")
    dest, state = scan_dump(page, tmp_path)
    assert state.damaged == [] and state.problems == [] and len(state.revisions) == 2
    migration = next(r for r in state.revisions.values() if r["kind"] == "migration")
    edit = state.head
    assert edit["kind"] == "edit" and edit["seq"] == 2 and edit["parent"]["revision"] == migration["revision"] and edit["by"] == "XX"
    assert migration["seq"] == 1 and migration["parent"] is None and migration["by"] == "AB" and migration["saved_at"] == doc["saved_at"]
    assert migration["operations"] == doc["operations"] and edit["operations"][:3] == doc["operations"] and len(edit["operations"]) == 4
    sha = hashlib.sha256(original).hexdigest()
    src = migration["source"]
    assert src["file"] == "transcript.corrections.json" and src["sha256"] == sha and src["schema"] == doc["schema"] and src["editor"] == "AB"
    assert src["saved_at"] == doc["saved_at"] and src["migrated_by"] == "XX" and src["received"].endswith(f"_{sha[:12]}_transcript.corrections.json")
    received = dest / "curation" / "received" / src["received"]
    assert received.read_bytes() == original                              # byte-identical
    assert (dest / "curation" / "received" / (src["received"] + ".sha256")).read_text(encoding="utf-8").split()[0] == sha
    assert (dest / "transcript.corrections.json").read_bytes() == original   # the old file itself is untouched
    assert lines_by_python(edit) == lines(page)
    # the same file, taken over by Python's migration, gives the same revision content (apart from who/when migrated)
    copy_folder = tmp_path / "pyfolder"
    shutil.copytree(folder, copy_folder)
    store = revisions.Store(copy_folder, "synth_0000")
    py = revisions.migrate_legacy(store, copy_folder / "transcript.corrections.json", base_transcript=curation_fixtures.base_transcript(), base_player=PLAYER_RAW,
                                  by="XX", at="0000-03-03T00:00:00Z")
    py_rev = store.scan().revisions[py["revision"]]
    for key in ("kind", "by", "saved_at", "operations", "base", "parent", "seq"):
        assert py_rev[key] == migration[key], key
    assert {k: v for k, v in py_rev["source"].items() if k not in ("migrated_at", "received")} == {k: v for k, v in src.items() if k not in ("migrated_at", "received")}


@needs_audio
def test_simulated_legacy_file_alone_is_migrated_without_an_edit_revision(page, tmp_path):
    folder = synth_package(tmp_path / "in")
    legacy_file(folder)
    use_mock_fs(page, folder)
    open_via_picker(page)
    page.keyboard.press("Control+s")
    set_initials(page)
    wait_chip(page, "Revisión 0001 guardada")
    _, state = scan_dump(page, tmp_path)
    assert len(state.revisions) == 1 and state.head["kind"] == "migration"


@needs_audio
def test_simulated_legacy_file_with_existing_revisions_is_only_a_warning(page, tmp_path):
    folder = store_folder(tmp_path / "in", ["first"])
    legacy_file(folder)
    use_mock_fs(page, folder)
    open_via_picker(page)
    assert "curate import" in page.inner_text("#edmsg") and chip(page) == "Sin cambios"
    assert lines(page) == lines_by_python(fixture_doc("first"))


@needs_audio
@pytest.mark.parametrize("how", ["denied_at_open", "revoked_before_save"])
def test_simulated_without_write_access_guardar_downloads_the_revision(page, tmp_path, how):
    folder = store_folder(tmp_path / "in", ["first"])
    use_mock_fs(page, folder)
    if how == "denied_at_open":
        page.evaluate("window.__fsCfg.perm = 'denied'")
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    if how == "revoked_before_save":
        page.evaluate("window.__fsCfg.perm = 'denied'")
    name, text = download_text(page, "#save-dl")
    doc = json.loads(text)
    assert name == doc["revision"] + ".json" and revisions.check(doc, interview_id="synth_0000") == []
    assert doc["seq"] == 2 and doc["parent"]["revision"] == fixture_doc("first")["revision"]
    assert "curation/revisions" in page.inner_text("#edmsg") and chip(page) == "Cambios sin guardar"
    assert page.evaluate("(() => { const e = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(e); return e.defaultPrevented; })()")
    _, state = scan_dump(page, tmp_path)
    assert list(state.revisions) == [fixture_doc("first")["revision"]] and state.draft is None      # nothing was written into the folder


@needs_audio
def test_simulated_picker_cancel_and_denial(page, tmp_path):
    use_mock_fs(page, synth_package(tmp_path / "in"))
    page.evaluate("() => { window.showDirectoryPicker = async () => { const e = new Error('x'); e.name = 'AbortError'; throw e; }; }")
    page.click("#open-dir")
    page.wait_for_timeout(300)
    assert page.is_visible("#v-start") and page.inner_text("#start-msg") == ""        # cancelled: nothing happens
    page.evaluate("() => { window.showDirectoryPicker = async () => { const e = new Error('x'); e.name = 'NotAllowedError'; throw e; }; }")
    page.click("#open-dir")
    page.wait_for_function("document.getElementById('start-msg').textContent !== ''")
    assert "solo para lectura" in page.inner_text("#start-msg") and page.is_visible("#open-dir-ro")


@needs_audio
def test_without_a_directory_picker_the_read_only_input_is_the_way(page, tmp_path):
    """Firefox has no showDirectoryPicker; in Edge the page is told to behave as if it had none."""
    page.add_init_script(NO_PICKER)
    page.reload()
    folder = store_folder(tmp_path, ["first"])
    assert page.is_hidden("#open-dir-ro")
    with page.expect_file_chooser() as chooser:
        page.click("#open-dir")
    chooser.value.set_files(str(folder))
    wait_player(page)
    page.click("#mode")
    page.wait_for_selector("#edbar", state="visible")
    assert lines(page) == lines_by_python(fixture_doc("first"))
    assert "sin permiso de escritura" in page.inner_text("#edmsg")
    edit_with_key(page, "w000005", "1")
    name, text = download_text(page, "#save-dl")
    assert name == json.loads(text)["revision"] + ".json" and json.loads(text)["parent"]["revision"] == fixture_doc("first")["revision"]


# -- Corregir, Anotar, Dudosa ----------------------------------------------------------------------------


def downloaded_ops(page) -> tuple[list[dict], dict]:
    _, text = download_text(page, "#save-dl")
    doc = json.loads(text)
    assert revisions.check(doc, interview_id="synth_0000") == []
    return doc["operations"], doc


def select_range(page, ids: list[str]) -> None:
    select_word(page, ids[0])
    if len(ids) > 1:
        word(page, ids[-1]).click(modifiers=["Shift"])


@needs_audio
@pytest.mark.parametrize(("ids", "text", "case", "count"), [
    (["w000010", "w000011"], "cerca del.", "each", 2),
    (["w000010", "w000011"], "cercadel", "one", 1),
    (["w000010"], "cerca de", "span", 2),
    (["w000010", "w000011"], "por allí cerca", "span", 3),
])
def test_corregir_cases_keep_ids_and_times_like_python(page, tmp_path, ids, text, case, count):
    """Corregir N->N keeps ids and times; N->1 keeps the first id and the outer times; anything else: untimed tokens with a span."""
    open_editor(page, synth_package(tmp_path))
    select_range(page, ids)
    page.keyboard.press("e")
    page.fill("#ed-text", text)
    hint = page.inner_text("#dlg-body")
    assert ("no tendrán marca temporal propia" in hint) == (case == "span")
    page.click("#dlg-actions .btn.primary")
    set_initials(page)
    ops, doc = downloaded_ops(page)
    op = ops[-1]
    assert op["op"] == "replace" and op["words"] == ids and len(op["new"]) == count
    model = curation.model_from_player(PLAYER_RAW)
    curated, result = curation.apply(model, revisions.as_corrections(doc))
    assert result["conflicts"] == []
    new_ids = [n["id"] for n in op["new"]]
    by_id = {w["id"]: w for w in curated["words"]}
    old = {w["id"]: w for w in model["words"]}
    if case == "each":
        assert new_ids == ids and all((by_id[i]["start"], by_id[i]["end"]) == (old[i]["start"], old[i]["end"]) for i in ids)
    elif case == "one":
        assert new_ids == ids[:1] and (by_id[ids[0]]["start"], by_id[ids[0]]["end"]) == (old[ids[0]]["start"], old[ids[-1]]["end"])
    else:
        assert all(i.startswith("m") and not by_id[i]["timed"] and by_id[i]["span"] for i in new_ids)
        assert by_id[new_ids[0]].get("replaces") == ids
    assert [list(x) for x in curation.labels_of_lines(curated)] == lines(page)


@needs_audio
def test_corregir_across_speakers_is_refused_with_an_explanation(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    page.evaluate("window.__initials = 'XX'")
    select_range(page, ["w000003", "w000005"])                           # SYNTH_0000 ... INT
    before = lines(page)
    page.keyboard.press("e")
    assert not page.is_visible("#dlg") and "hablantes distintos" in page.inner_text("#edmsg")
    assert "err" in page.get_attribute("#edmsg", "class").split() and lines(page) == before and chip(page) == "Sin cambios"


@needs_audio
def test_anotar_inserts_annotation_tokens_styled_not_highlighted_and_dudosa_marks(page, tmp_path):
    open_editor(page, synth_package(tmp_path))
    select_word(page, "w000012")
    page.keyboard.press("a")
    page.locator("#menu button", has_text="[risas]").click()
    set_initials(page)
    note = page.locator("#transcript .w.an")
    assert note.count() == 1 and note.inner_text() == "[risas]"
    select_word(page, "w000013")                                          # a custom annotation through "otra…"
    page.keyboard.press("a")
    page.locator("#menu button", has_text="otra…").click()
    page.fill("#dlg-input", "[música]")
    page.click("#dlg-actions .btn.primary")
    assert page.locator("#transcript .w.an").evaluate_all("e => e.map(x => x.textContent)") == ["[risas]", "[música]"]
    select_word(page, "w000013")
    page.keyboard.press("a")
    page.locator("#menu button", has_text="otra…").click()
    page.fill("#dlg-input", "sin corchetes")
    page.click("#dlg-actions .btn.primary")
    assert page.is_visible("#dlg-err")                                    # only a validated [...]
    page.click("#dlg-actions .btn:not(.primary)")
    select_word(page, "w000010")                                          # doubt: [¿palabra?] with the punctuation outside
    page.keyboard.press("d")
    assert word(page, "w000010").inner_text() == "[¿cerca?]" and "uc" in word(page, "w000010").get_attribute("class").split()
    select_word(page, "w000009")
    page.keyboard.press("d")
    select_word(page, "w000009")
    page.keyboard.press("d")                                              # toggled off again
    assert word(page, "w000009").inner_text() == "Vivo"
    ops, doc = downloaded_ops(page)
    assert [o["op"] for o in ops] == ["insert", "insert", "mark", "mark", "mark"] and ops[0]["new"][0]["kind"] == "annotation"
    model = curation.model_from_player(PLAYER_RAW)
    curated, result = curation.apply(model, revisions.as_corrections(doc))
    assert result["conflicts"] == [] and [list(x) for x in curation.labels_of_lines(curated)] == lines(page)
    page.evaluate("document.getElementById('audio').currentTime = 5.8")   # never highlighted while playing
    assert page.locator("#transcript .w.an.on").count() == 0


@needs_audio
def test_turn_menu_reading_marks_and_the_normalised_flag_tooltip(page, tmp_path):
    data = copy.deepcopy(PLAYER_RAW)
    for turn in data["turns"]:
        for w in turn["w"]:
            if w[4] == "w000017":
                w[3] = w[3] | 128                                         # a normalised word
    folder = tmp_path / "synth_0000"
    folder.mkdir()
    (folder / "transcript.player.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    write_audio(folder / "audio_playback.mp3", 12.0)
    open_editor(page, folder)
    assert "nm" in (word(page, "w000017").get_attribute("class") or "").split()
    assert word(page, "w000017").get_attribute("title") == "Normalizado según la convención MARES (mhm)"
    page.locator(".turn .who", has_text="SYNTH_0000").nth(1).click()
    page.locator("#menu button", has_text="señal de escucha").click()
    if asks_initials(page):
        answer_initials(page)
    ops, _ = downloaded_ops(page)
    assert ops[-1]["op"] == "mark" and ops[-1]["mark"] == "reception" and ops[-1]["value"] is True


@needs_audio
def test_the_player_makes_no_network_request_while_opening_editing_and_saving(page, tmp_path):
    seen = []
    page.on("request", lambda r: seen.append(r.url) if not r.url.startswith(("file:", "blob:", "data:")) else None)
    use_mock_fs(page, synth_package(tmp_path / "in"))
    open_via_picker(page)
    edit_with_key(page, "w000005", "1")
    page.keyboard.press("Control+s")
    wait_chip(page, "Revisión 0001 guardada")
    open_panel(page, "versions")
    assert seen == []


@needs_audio
def test_long_interview_edit_stays_fast_with_the_store_open_and_autosave_running(page, tmp_path):
    """7000 words opened through the simulated handle: edits stay fast while the draft is written; the draft is valid."""
    doc = make_doc("test_001", n_turns=280, words_per_turn=25, step=0.05)
    folder = write_package(tmp_path / "in" / "test_001", doc, kind="player", audio_duration=30)
    use_mock_fs(page, folder)
    page.click("#open-dir")
    page.wait_for_selector("#gate", state="visible", timeout=30000)
    page.click("#gate-ok")
    page.wait_for_function("document.querySelectorAll('#transcript .w').length === 7000", timeout=30000)
    page.click("#mode")
    page.evaluate("document.getElementById('follow').checked = false")
    page.locator('.w[data-k="3000"]').scroll_into_view_if_needed()
    page.locator('.w[data-k="3000"]').click()
    page.keyboard.press("1")
    answer_initials(page)
    times = page.evaluate("""async () => {
      const out = [];
      for (let i = 0; i < 30; i++) {
        document.querySelector('.w[data-k="' + (100 + i) + '"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
        const t0 = performance.now();
        document.dispatchEvent(new KeyboardEvent('keydown', { key: i % 2 ? '1' : '2', bubbles: true }));
        out.push(performance.now() - t0);
      }
      return out;
    }""")
    print("\n[edit latency, 7000 words, store open] worst sync ms:", round(max(times), 1))
    assert max(times) < 150
    wait_chip(page, "Guardado automático ", timeout=20000)
    dest = dump_fs(page, tmp_path / "dump")
    state = revisions.Store(dest, "test_001").scan()
    assert state.draft is not None and state.draft_problem is None and len(state.draft["operations"]) >= 30
