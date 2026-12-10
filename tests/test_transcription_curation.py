"""Human curation (ADR-0037): corrections format, application, conflicts, curated exports. Synthetic only."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from mares.transcription import curation, export, player
from mares.transcription.transcript import validate

sys.path.insert(0, str(Path(__file__).parent))
import curation_fixtures as F  # noqa: E402


@pytest.fixture()
def doc() -> dict:
    return F.base_transcript()


def _corr(doc: dict, ops: list[dict]) -> dict:
    return {"schema": curation.SCHEMA, "interview_id": doc["interview_id"],
            "base": {"digest": curation.digest(curation.model_from_transcript(doc))}, "operations": ops}


def test_shared_fixture_files_are_current():
    for name, text in F.build_all().items():
        assert (F.ROOT / name).read_text(encoding="utf-8") == text, f"regenerate with: python tests/curation_fixtures.py ({name})"


def test_player_data_gives_the_same_edit_model_as_the_transcript(doc):
    data = player.build_player_data(doc, txt=export.to_txt(doc))
    a, b = curation.model_from_transcript(doc), curation.model_from_player(json.loads(player.player_json(data)))
    assert curation.digest(a) == curation.digest(b) == data["base"]
    assert a["words"] == b["words"] and a["breaks"] == b["breaks"]


@pytest.mark.parametrize("case", F.cases("0" * 64), ids=lambda c: c["name"])
def test_every_case_gives_a_valid_curated_transcript_with_consistent_exports(doc, case):
    corrections = _corr(doc, case["corrections"]["operations"])
    model, result = curation.apply(curation.model_from_transcript(doc), corrections)
    curated = curation.to_transcript(doc, model, corrections, result, "f" * 64)
    validate(curated)
    txt, md = export.to_txt(curated), export.to_markdown(curated)
    assert export.consistency(curated, txt, md) == []
    data = player.build_player_data(curated, txt=txt, base=curation.digest(curation.model_from_transcript(doc)))
    assert data["status"]["processing"] == "curated"
    again = curation.model_from_player(json.loads(player.player_json(data)))
    assert [(w["id"], w["text"], w["speaker"], w["flags"]) for w in again["words"]] == \
        [(w["id"], w["text"], w["speaker"], w["flags"]) for w in model["words"]]  # marks round-trip exactly
    # what the reader sees in the curated export equals the curated model
    labels = {k: v["label"] for k, v in model["speakers"].items()}
    assert [(labels.get(t["speaker"], "UNK"), t["text"]) for t in curated["turns"]] == [tuple(x) for x in curation.labels_of_lines(model)]


def test_turn_reassignment_merges_with_the_neighbour_but_not_across_a_manual_break(doc):
    A, B = "SPEAKER_00", "SPEAKER_01"
    ops = [{"id": "c1", "op": "break", "by": "XX", "before": "w000009", "kind": "turn"},
           {"id": "c2", "op": "set_speaker", "by": "XX", "words": ["w000005", "w000006", "w000007", "w000008"], "prev": [B, A, B, B], "speaker": A}]
    model, result = curation.apply(curation.model_from_transcript(doc), _corr(doc, ops))
    turns = curation.turns(model)
    assert result["conflicts"] == []
    first = next(t for t in turns if "w000002" in t["word_ids"])
    assert first["word_ids"][-1] == "w000008"           # Hola … barrio. is one turn now
    second = next(t for t in turns if t["word_ids"][0] == "w000009")
    assert second["continues"] and second["kind"] == "turn"  # the manual boundary stays


def test_inserted_words_carry_no_invented_times(doc):
    ops = [{"id": "c1", "op": "insert", "by": "XX", "after": "w000021", "new": [{"id": "m1", "text": "juntos"}], "span": [10.5, 11.0]}]
    model, _ = curation.apply(curation.model_from_transcript(doc), _corr(doc, ops))
    w = next(w for w in model["words"] if w["id"] == "m1")
    assert (w["start"], w["end"], w["timed"], w["span"]) == (None, None, False, [10.5, 11.0])
    curated = curation.to_transcript(doc, model, _corr(doc, ops), {"applied": ["c1"], "base_matches": True}, "f" * 64)
    cw = next(w for w in curated["words"] if w["id"] == "m1")
    assert cw["timed"] is False and cw["start"] is None and cw["origin"] == "manual" and cw["attribution"] == "assigned"


def test_split_word_keeps_only_a_coarse_interval_and_merge_keeps_the_outer_times(doc):
    ops = [{"id": "c1", "op": "split_word", "by": "XX", "word": "w000019", "prev": "sábados", "texts": ["sába", "dos"]},
           {"id": "c2", "op": "merge_words", "by": "XX", "words": ["w000010", "w000011"], "prev": ["cerca", "del"], "text": "cercadel"}]
    model, result = curation.apply(curation.model_from_transcript(doc), _corr(doc, ops))
    parts = [w for w in model["words"] if w["id"].startswith("w000019.")]
    assert [p["text"] for p in parts] == ["sába", "dos"] and all(not p["timed"] and p["span"] == [9.2, 9.7] for p in parts)
    merged = next(w for w in model["words"] if w["id"] == "w000010")
    assert (merged["start"], merged["end"], merged["text"]) == (5.3, 5.7, "cercadel")
    assert "w000011" not in {w["id"] for w in model["words"]}


def test_changed_base_applies_only_operations_whose_words_are_unchanged(doc):
    ops = [{"id": "c1", "op": "text", "by": "XX", "word": "w000012", "prev": "rio.", "text": "río."},
           {"id": "c2", "op": "set_speaker", "by": "XX", "words": ["w000003"], "prev": ["SPEAKER_00"], "speaker": "SPEAKER_01"}]
    corrections = _corr(doc, ops)
    changed = copy.deepcopy(doc)  # a new automatic transcript: one word now reads differently
    changed["words"][12]["text"] = "rio,"
    for t in changed["turns"]:
        if "w000012" in t["word_ids"]:
            t["text"] = " ".join(next(w["text"] for w in changed["words"] if w["id"] == i) for i in t["word_ids"])
    model, result = curation.apply(curation.model_from_transcript(changed), corrections)
    assert result["base_matches"] is False
    assert result["applied"] == ["c2"] and [c["id"] for c in result["conflicts"]] == ["c1"]
    assert next(w for w in model["words"] if w["id"] == "w000012")["text"] == "rio,"  # never moved or forced


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(schema="other/v1"), "schema"),
    (lambda d: d["base"].update(digest="abc"), "base.digest"),
    (lambda d: d["operations"].append({"id": "c1", "op": "text", "by": "XX", "word": "w000001", "prev": "x", "text": "y"}), "repeated"),
    (lambda d: d["operations"].append({"id": "c9", "op": "eval", "by": "XX"}), "unknown op"),
    (lambda d: d["operations"].append({"id": "c9", "op": "text", "by": "XX", "word": "w000001", "prev": "x", "text": "a\nb"}), "one line"),
    (lambda d: d["operations"].append({"id": "c9", "op": "text", "by": "XX", "word": "w000001", "prev": "x", "text": "x" * 500}), "one line"),
    (lambda d: d["operations"].append({"id": "c9", "op": "set_speaker", "by": "XX", "words": ["w1"], "prev": [], "speaker": "S"}), "prev"),
    (lambda d: d["operations"].append({"id": "c9", "op": "speaker_label", "by": "XX", "speaker": "SPEAKER_00", "label": "<b>x</b>"}), "label"),
    (lambda d: d["operations"].append({"id": "c9", "op": "insert", "by": "XX", "after": None, "new": [{"id": "w000001", "text": "x"}]}), "ids m"),
    (lambda d: d["operations"].append({"id": "../x", "op": "review", "by": "XX", "target": "t", "status": "checked"}), "id"),
    (lambda d: d["operations"].append({"id": "c9\n", "op": "review", "by": "XX", "target": "t", "status": "checked"}), "id"),
    (lambda d: d["operations"].append({"id": "c9", "op": "set_speaker", "by": "XX", "words": ["w000001"], "prev": [None]}), "speaker"),
    (lambda d: d["operations"].append({"id": "c9", "op": "insert", "by": "XX", "new": [{"id": "m1", "text": "x"}]}), "after"),
    (lambda d: d["operations"].append({"id": "c9", "op": "insert", "by": "XX", "after": None,
                                       "new": [{"id": "m1", "text": "x"}, {"id": "m1", "text": "y"}]}), "distinct"),
])
def test_invalid_or_manipulated_files_are_refused(doc, mutate, message):
    corrections = _corr(doc, [{"id": "c1", "op": "text", "by": "XX", "word": "w000001", "prev": "días.", "text": "días"}])
    mutate(corrections)
    with pytest.raises(curation.CurationError, match=message):
        curation.validate(corrections)


def test_application_is_deterministic_and_leaves_the_base_model_untouched(doc):
    model = curation.model_from_transcript(doc)
    before = copy.deepcopy(model)
    case = F.cases(curation.digest(model))[6]
    one = curation.apply(model, case["corrections"])
    two = curation.apply(model, case["corrections"])
    assert one == two and model == before


def test_curated_transcript_keeps_the_marks_edited_and_reconstructed(doc):
    """The player data built from the curated transcript carries the same marks as the editor's model."""
    rec = next(w for w in doc["words"] if w["attribution"] == "reconstructed")
    target = next(k for k in curation.model_from_transcript(doc)["speakers"] if k != rec["speaker"])
    corrections = _corr(doc, [
        {"id": "c1", "op": "text", "by": "XX", "word": doc["words"][0]["id"], "prev": doc["words"][0]["text"], "text": "otro"},
        {"id": "c2", "op": "set_speaker", "by": "XX", "words": [rec["id"]], "prev": [rec["speaker"]], "speaker": target}])
    model, result = curation.apply(curation.model_from_transcript(doc), corrections)
    assert result["applied"] == ["c1", "c2"]
    curated = curation.to_transcript(doc, model, corrections, result, "f" * 64)
    validate(curated)
    again = {w["id"]: w["flags"] for w in curation.model_from_transcript(curated)["words"]}
    assert again == {w["id"]: w["flags"] for w in model["words"]}
