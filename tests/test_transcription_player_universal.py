"""The portable player transcript and the universal (data-free) player page.

Synthetic data only (interview ``test_001``); no research data, no browser.
"""

from __future__ import annotations

import json
import re

import pytest
from test_transcription_player import (
    MALICIOUS,
    SECRET_HASH,
    SECRET_MODEL,
    SECRET_NAME,
    make_turn,
    make_word,
)

from mares.transcription import player
from mares.transcription.transcript import validate

BS = chr(92)
TXT = "[00:00:01] INT: ¿Cómo estás?\n"


@pytest.fixture()
def doc() -> dict:
    words = [
        make_word(0, "¿Cómo", 1.0, 1.4, "SPEAKER_01"),
        make_word(1, "estás?", 1.4, 2.0, "SPEAKER_01"),
        make_word(2, "Bien,", 3.0, 3.5, "SPEAKER_00", attribution="reconstructed"),
        make_word(3, "gracias.", 3.5, 4.2, "SPEAKER_00"),
        make_word(4, "añadida", None, None, "SPEAKER_00", timed=False, attribution="reconstructed"),
        make_word(5, MALICIOUS, 5.0, 5.5, None, attribution="unassigned"),
    ]
    turns = [
        make_turn(1, "SPEAKER_01", words[0:2]),
        make_turn(2, "SPEAKER_00", words[2:5]),
        make_turn(3, None, words[5:6], uncertain=True),
    ]
    return {
        "schema": "mares-narrative-transcript/v2",
        "interview_id": "test_001",
        "case_id": None,
        "language": "es",
        "audio": {"asset_sha256": SECRET_HASH, "duration": 12.5, "time_base": {"source": SECRET_NAME}},
        "status": {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"},
        "speakers": {
            "SPEAKER_00": {"label": "TEST_001", "status": "provisional", "basis": SECRET_NAME},
            "SPEAKER_01": {"label": "INT", "status": "provisional", "basis": "x"},
        },
        "turns": turns,
        "words": words,
        "corrections": [],
        "provenance": {"model": SECRET_MODEL, "source_file": SECRET_NAME, "sha256": SECRET_HASH},
    }


def test_player_json_shape_and_schema(doc):
    data = player.build_player_data(doc, txt=TXT, audio_name="audio_playback.mp3")
    assert data["schema"] == player.PLAYER_SCHEMA == "mares-player-transcript/v2"
    assert list(data) == ["schema", "id", "title", "duration", "status", "statusText", "footer", "base", "speakers", "turns", "review", "txt", "audio"]
    assert data["id"] == "test_001"
    assert data["status"] == {"processing": "automatic", "review": "unreviewed", "speakers": "provisional"}
    assert data["txt"] == TXT
    assert data["audio"] == "audio_playback.mp3"
    assert set(data["turns"][0]) == {"s", "e", "sp", "k", "c", "o", "u", "w"}


def test_words_carry_flags_and_ids(doc):
    """A word is [text, start, end, flags, id]; flags bit 1 = speaker reconstructed from context."""
    turns = player.build_player_data(doc, txt=TXT)["turns"]
    assert turns[0]["w"] == [["¿Cómo", 1.0, 1.4, 0, "w000000"], ["estás?", 1.4, 2.0, 0, "w000001"]]
    # the untimed word: reconstructed (1) and, by make_word, a non-ASR origin (16)
    assert turns[1]["w"] == [["Bien,", 3.0, 3.5, 1, "w000002"], ["gracias.", 3.5, 4.2, 0, "w000003"], ["añadida", None, None, 17, "w000004"]]
    assert turns[2]["w"] == [[MALICIOUS, 5.0, 5.5, 0, "w000005"]]
    assert [w[3] & 1 for turn in turns for w in turn["w"]] == [0, 0, 1, 0, 1, 0]


def test_player_json_carries_no_foreign_content(doc):
    text = player.player_json(player.build_player_data(doc, txt=TXT))
    for secret in (SECRET_NAME, SECRET_HASH, SECRET_MODEL, "provenance", "asset_sha256", "probability",
                   "asr_index", "attribution", "reconstructed", "case_id", "basis", "word_ids", "t0001",
                   "acoustic_speaker", "wsa1", "origin"):
        assert secret not in text, secret
    assert "SPEAKER_00" in text and "w000001" in text  # keys and word ids belong to v2
    assert re.search(r"[A-Za-z]:[\\/]|/home/|/Users/", text) is None  # path-literal-ok: the pattern itself


def test_write_player_json_is_deterministic_utf8_and_compact(tmp_path, doc):
    first = player.write_player_json(tmp_path / "a.json", doc, TXT)
    second = player.write_player_json(tmp_path / "b.json", doc, TXT, audio_name="audio_playback.mp3")
    raw = first.read_bytes()
    assert raw == second.read_bytes()
    text = raw.decode("utf-8")
    assert "¿Cómo" in text and BS + "u00" not in text  # ensure_ascii=False
    assert "\n" not in text  # compact: no indentation, no trailing newline
    assert json.loads(text) == player.build_player_data(doc, txt=TXT)


def test_player_json_accepts_a_v1_document_without_reconstructed_words(doc):
    doc["schema"] = "mares-narrative-transcript/v1"
    for word in doc["words"]:
        if word["attribution"] == "reconstructed":
            word["attribution"] = "assigned"
    validate(doc)
    words = [w for turn in player.build_player_data(doc, txt=TXT)["turns"] for w in turn["w"]]
    assert all(len(w) == 5 and not w[3] & 1 for w in words)  # nothing reconstructed, but still v2 words


# -- the universal page ------------------------------------------------------------------------------


def test_universal_player_is_deterministic_and_data_free():
    page = player.render_universal_player()
    assert page == player.render_universal_player()
    assert page.startswith("<!DOCTYPE html>")
    assert "__MARES_" not in page
    assert "mares-data" not in page
    assert page.count("<script") == 1 and page.lower().count("</script>") == 1
    for word in ("test_001", "pilot_", "SPEAKER_", MALICIOUS):
        assert word not in page


def test_universal_player_has_no_external_references():
    lowered = player.render_universal_player().lower()
    for needle in ("http://", "https://", "//cdn", "@import", "fetch(", "xmlhttprequest", "websocket", "sendbeacon",
                   "<link", "<script src", "<img", "<iframe", "<embed", "<object", "importscripts", "import(",
                   "localstorage", "sessionstorage", "indexeddb", "navigator.", "gtag", "analytics", "serviceworker"):
        assert needle not in lowered, needle
    assert not re.search(r"(?<![a-z])url\(", lowered)


def test_universal_player_never_turns_data_into_markup_or_code():
    lowered = player.render_universal_player().lower()
    for needle in ("innerhtml", "outerhtml", "insertadjacenthtml", "document.write", "eval(", "new function", "function(\"",
                   "settimeout(\"", "settimeout('", "setinterval(\"", "setinterval('", "createcontextualfragment", "srcdoc"):
        assert needle not in lowered, needle
    # the only dynamic URLs are object URLs: the audio file and the one helper behind every download
    assert lowered.count("createobjecturl") == 2
    assert "filereader" not in lowered and "arraybuffer" not in lowered


def test_universal_player_has_no_machine_paths():
    from test_repository_contract import MACHINE_PATH  # noqa: PLC0415

    assert not MACHINE_PATH.search(player.render_universal_player())


def test_universal_player_contract_names():
    page = player.render_universal_player()
    for name in ("transcript.player.json", "transcript.json", "audio_playback.mp3", "mares-player-transcript/v1",
                 "mares-player-transcript/v2", "mares-transcript-corrections/v1", "transcript.corrections.json",
                 "mares-narrative-transcript/v1", "mares-narrative-transcript/v2", "webkitdirectory", "Abrir entrevista",
                 "Volver a la selección", "Abrir de todos modos", "revokeObjectURL"):
        assert name in page, name


def test_write_universal_player(tmp_path):
    target = player.write_universal_player(tmp_path / "MARES_Player.html")
    assert target.read_text(encoding="utf-8") == player.render_universal_player()
    assert b"\r\n" not in target.read_bytes()


def test_legacy_embedded_player_still_works(tmp_path, doc):
    page = player.write_player(tmp_path / "player.html", doc, TXT).read_text(encoding="utf-8")
    assert 'id="mares-data"' in page and "__MARES_" not in page
