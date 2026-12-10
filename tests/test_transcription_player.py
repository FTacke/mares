"""The standalone HTML player: data reduction, safe embedding, no external references.

Synthetic data only (interview ``test_001``); no research data, no browser.
"""

from __future__ import annotations

import json
import re

import pytest

from mares.transcription import player
from mares.transcription.transcript import validate

BS = chr(92)
MALICIOUS = '</script><script>alert(1)</script>'
SECRET_NAME = "SYNTHETIC-SECRET-asset-name.wav"
SECRET_HASH = "deadbeef" * 8
SECRET_MODEL = "synthetic-model-large-v9"


def make_word(index: int, text: str, start, end, speaker, *, timed: bool = True, attribution: str = "assigned") -> dict:
    return {
        "id": f"w{index:06d}",
        "text": text,
        "start": start if timed else None,
        "end": end if timed else None,
        "probability": 0.5,
        "speaker": speaker,
        "attribution": attribution,
        "overlap": False,
        "timed": timed,
        "origin": "asr" if timed else "correction",
        "asr_index": index if timed else None,
    }


def make_turn(index: int, speaker, words: list[dict], *, continues=False, overlap=False, uncertain=False) -> dict:
    timed = [w for w in words if w["timed"]]
    return {
        "id": f"t{index:04d}",
        "speaker": speaker,
        "start": timed[0]["start"] if timed else None,
        "end": timed[-1]["end"] if timed else None,
        "text": " ".join(w["text"] for w in words),
        "word_ids": [w["id"] for w in words],
        "continues": continues,
        "overlap": overlap,
        "uncertain": uncertain,
    }


@pytest.fixture()
def doc() -> dict:
    words = [
        make_word(0, "¿Cómo", 1.0, 1.4, "SPEAKER_01"),
        make_word(1, "estás?", 1.4, 2.0, "SPEAKER_01"),
        make_word(2, "Bien,", 3.0, 3.5, "SPEAKER_00"),
        make_word(3, "gracias.", 3.5, 4.2, "SPEAKER_00"),
        make_word(4, "añadida", None, None, "SPEAKER_00", timed=False),
        make_word(5, "Luego", 5.0, 5.3, "SPEAKER_00"),
        make_word(6, "dijo", 5.3, 5.6, "SPEAKER_02", attribution="overlap"),
        make_word(7, "hola", 6.0, 6.4, None, attribution="unassigned"),
        make_word(8, MALICIOUS, 7.0, 7.5, "SPEAKER_00"),
    ]
    turns = [
        make_turn(1, "SPEAKER_01", words[0:2]),
        make_turn(2, "SPEAKER_00", words[2:5]),
        make_turn(3, "SPEAKER_00", words[5:6], continues=True),
        make_turn(4, "SPEAKER_02", words[6:7], overlap=True, uncertain=True),
        make_turn(5, None, words[7:8], uncertain=True),
        make_turn(6, "SPEAKER_00", words[8:9]),
    ]
    document = {
        "schema": "mares-narrative-transcript/v1",
        "interview_id": "test_001",
        "case_id": None,
        "language": "es",
        "audio": {"asset_sha256": SECRET_HASH, "duration": 12.5, "time_base": {"source": SECRET_NAME}},
        "status": {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"},
        "speakers": {
            "SPEAKER_00": {"label": "TEST_001", "status": "provisional", "basis": SECRET_NAME},
            "SPEAKER_01": {"label": "INT", "status": "provisional", "basis": "x"},
            "SPEAKER_02": {"label": "SPK_03", "status": "provisional", "basis": "x"},
        },
        "turns": turns,
        "words": words,
        "corrections": [],
        "provenance": {"model": SECRET_MODEL, "source_file": SECRET_NAME, "sha256": SECRET_HASH},
    }
    validate(document)
    return document


TXT = "[00:00:01] INT: ¿Cómo estás?\n[00:00:03] TEST_001: Bien, gracias.\n"


def build(doc: dict, **kwargs) -> dict:
    return player.build_player_data(doc, txt=TXT, **kwargs)


def embedded_json(page: str) -> str:
    match = re.search(r'<script type="application/json" id="mares-data">(.*?)</script>', page, re.DOTALL)
    assert match, "data block missing"
    return match.group(1)


def test_top_level_data_shape(doc):
    data = build(doc)
    assert data["schema"] == player.PLAYER_SCHEMA == "mares-player-transcript/v2"
    assert data["id"] == "test_001"
    assert data["title"] == "MARES – Entrevista TEST_001"
    assert data["duration"] == 12.5
    assert data["statusText"] == "Transcripción automática no revisada · Hablantes provisionales"
    assert data["audio"] == "audio_playback.mp3"
    assert data["txt"] == TXT
    assert data["status"] == {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"}
    assert set(data) == {"schema", "id", "title", "duration", "status", "statusText", "footer", "base", "speakers", "turns", "review", "txt", "audio"}
    assert re.fullmatch(r"[0-9a-f]{64}", data["base"]) and data["review"] == []


def test_speaker_labels_and_kinds(doc):
    data = build(doc)
    # speakers are keyed by the technical person id (v2); the turn carries the label (sp) and the key (k)
    assert data["speakers"] == {
        "SPEAKER_00": {"kind": "main", "name": "TEST_001", "confirmed": False},
        "SPEAKER_01": {"kind": "int", "name": "INT", "confirmed": False},
        "SPEAKER_02": {"kind": "third", "name": "SPK_03", "confirmed": False},
        "UNK": {"kind": "unk", "name": "UNK", "confirmed": False},
    }
    assert [turn["sp"] for turn in data["turns"]] == ["INT", "TEST_001", "TEST_001", "SPK_03", "UNK", "TEST_001"]
    assert [turn["k"] for turn in data["turns"]] == ["SPEAKER_01", "SPEAKER_00", "SPEAKER_00", "SPEAKER_02", None, "SPEAKER_00"]
    for turn in data["turns"]:
        key = "UNK" if turn["k"] is None else turn["k"]
        assert data["speakers"][key]["name"] == turn["sp"]


def test_turn_flags_and_times(doc):
    turns = build(doc)["turns"]
    assert set(turns[0]) == {"s", "e", "sp", "k", "c", "o", "u", "w"}
    assert (turns[0]["s"], turns[0]["e"]) == (1.0, 2.0)
    assert [turn["c"] for turn in turns] == [False, False, True, False, False, False]
    assert turns[3]["o"] is True and turns[3]["u"] is True
    assert turns[4]["u"] is True and turns[4]["o"] is False


def test_untimed_word_has_null_times(doc):
    words = build(doc)["turns"][1]["w"]
    # [text, start, end, flags, id]; make_word marks an untimed word with a non-ASR origin (flag 16)
    assert words == [["Bien,", 3.0, 3.5, 0, "w000002"], ["gracias.", 3.5, 4.2, 0, "w000003"], ["añadida", None, None, 16, "w000004"]]


def test_interviewee_label_is_the_upper_cased_interview_id(doc):
    doc["interview_id"] = "test_002"
    data = build(doc)
    assert data["title"].endswith("TEST_002")
    assert data["speakers"]["SPEAKER_00"]["kind"] == "third"


@pytest.mark.parametrize(
    ("status", "text", "footer_part"),
    [
        ({"processing": "automatic", "review": "unreviewed", "speakers": "provisional"},
         "Transcripción automática no revisada · Hablantes provisionales", "sin revisión humana"),
        ({"processing": "automatic", "review": "in_review", "speakers": "provisional"},
         "Transcripción automática en revisión · Hablantes provisionales", "revisión humana en curso"),
        ({"processing": "automatic", "review": "reviewed", "speakers": "confirmed"},
         "Transcripción automática revisada · Hablantes confirmados", "transcripción revisada"),
    ],
)
def test_status_text_and_footer(doc, status, text, footer_part):
    doc["status"] = status
    data = build(doc)
    assert data["statusText"] == text
    assert footer_part in data["footer"]


def test_custom_audio_name_and_rejection_of_paths(doc):
    assert build(doc, audio_name="entrevista.mp3")["audio"] == "entrevista.mp3"
    for bad in ("", "../audio.mp3", "sub/audio.mp3", "sub\\audio.mp3", "x:audio.mp3"):
        with pytest.raises(ValueError):
            build(doc, audio_name=bad)


def test_no_foreign_content_reaches_the_html(doc):
    page = player.render_player(build(doc))
    for secret in (SECRET_NAME, SECRET_HASH, SECRET_MODEL, "provenance", "asset_sha256", "probability",
                   "asr_index", "attribution", "case_id", "basis", "word_ids", "t0001"):
        assert secret not in page, secret
    # speaker keys and word ids are part of the data now (v2: the editor binds corrections to them)
    assert "SPEAKER_00" in page and "w000001" in page


def test_malicious_text_cannot_leave_the_json_block(doc):
    page = player.render_player(build(doc))
    block = embedded_json(page)
    assert "</script" not in block.lower()
    assert "<" not in block and ">" not in block and "&" not in block
    assert f"{BS}u003c/script{BS}u003e{BS}u003cscript{BS}u003ealert(1){BS}u003c/script{BS}u003e" in block
    assert page.lower().count("</script>") == 2  # the data block and the code block, nothing more
    assert page.count("<script") == 2
    assert json.loads(block)["turns"][-1]["w"][0][0] == MALICIOUS


def test_json_round_trips_and_escapes_line_separators(doc):
    doc["words"][0]["text"] = "a\u2028b\u2029c&d"
    doc["turns"][0]["text"] = "a\u2028b\u2029c&d " + doc["words"][1]["text"]
    page = player.render_player(build(doc))
    block = embedded_json(page)
    assert "\u2028" not in block and "\u2029" not in block
    assert f"{BS}u2028" in block and f"{BS}u2029" in block and f"{BS}u0026" in block
    assert json.loads(block)["turns"][0]["w"][0][0] == "a\u2028b\u2029c&d"


def test_txt_is_embedded_unchanged(doc):
    txt = "línea 1\r\nlínea 2 </script> & <b>\n\n"
    data = player.build_player_data(doc, txt=txt)
    assert json.loads(embedded_json(player.render_player(data)))["txt"] == txt


def test_title_is_html_escaped_in_the_title_element(doc):
    data = build(doc)
    data["title"] = 'a<b>&"c'
    page = player.render_player(data)
    assert "<title>a&lt;b&gt;&amp;&quot;c</title>" in page


def test_tokens_inside_data_are_not_substituted(doc):
    doc["words"][0]["text"] = "__MARES_TITLE__"
    page = player.render_player(build(doc))
    assert json.loads(embedded_json(page))["turns"][0]["w"][0][0] == "__MARES_TITLE__"


def test_render_is_deterministic(doc):
    assert player.render_player(build(doc)) == player.render_player(build(doc))


def test_page_structure(doc):
    page = player.render_player(build(doc))
    assert page.startswith("<!DOCTYPE html>")
    assert "<title>MARES – Entrevista TEST_001</title>" in page
    assert "__MARES_" not in page
    assert 'id="mares-data"' in page


def test_template_has_no_external_references():
    template = player.load_template()
    lowered = template.lower()
    for needle in ("http://", "https://", "//cdn", "@import", "fetch(", "xmlhttprequest", "websocket", "sendbeacon",
                   "<link", "<script src", "<img", "<iframe", "innerhtml", "outerhtml", "insertadjacenthtml",
                   "document.write", "eval(", "localstorage", "indexeddb", "navigator.", "gtag", "analytics"):
        assert needle not in lowered, needle
    assert not re.search(r"(?<![a-z])url\(", lowered)
    assert template.count("<script") == 2


def test_template_has_no_machine_paths():
    from test_repository_contract import MACHINE_PATH  # noqa: PLC0415

    assert not MACHINE_PATH.search(player.load_template())


def test_write_player(tmp_path, doc):
    target = player.write_player(tmp_path / "player.html", doc, TXT)
    page = target.read_text(encoding="utf-8")
    assert page == player.render_player(build(doc))
    assert b"\r\n" not in target.read_bytes()
