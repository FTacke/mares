"""Normalisation (mares-normalize/v1), revision integrity and the v1.3 operations (ADR-0038). Synthetic only."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from mares.transcription import curation, export, normalize, revisions
from mares.transcription.transcript import display, validate

sys.path.insert(0, str(Path(__file__).parent))
import curation_fixtures as F  # noqa: E402


def _w(i, text, s, e, sp="A"):
    return {"id": f"w{i:06d}", "text": text, "start": s, "end": e, "speaker": sp, "timed": s is not None}


@pytest.mark.parametrize("texts, expected", [
    (["Uh-huh."], ["Mhm."]),
    (["uh-huh,"], ["mhm,"]),
    (["Mm-hmm"], ["Mhm"]),
    (["mm-hm"], ["mhm"]),
    (["Uh", "-huh,"], ["Mhm,"]),
    (["uh-", "huh"], ["mhm"]),
    (["Mm", "-hmm"], ["Mhm"]),
])
def test_confirmed_spellings_become_mhm(texts, expected):
    words = [_w(0, "Bueno,", 0.0, 0.4)] + [_w(i + 1, t, 1.0 + i * 0.3, 1.2 + i * 0.3) for i, t in enumerate(texts)] + [_w(9, "claro.", 3.0, 3.4)]
    groups, skipped = normalize.candidates(words)
    assert [g["text"] for g in groups] == expected and not skipped
    assert groups[0]["ids"] == [w["id"] for w in words[1:1 + len(texts)]]


@pytest.mark.parametrize("texts, reason", [
    (["Uh-uh"], "negation"),
    (["Uh", "-huh"], "pause"),            # 0.8 s apart (see below)
    (["Uh,", "-huh"], "punctuation"),
])
def test_doubtful_candidates_are_skipped_with_a_reason(texts, reason):
    words = [_w(1, texts[0], 1.0, 1.2)] + ([_w(2, texts[1], 2.0, 2.2)] if len(texts) > 1 else [])
    if reason == "punctuation":
        words[1]["start"], words[1]["end"] = 1.2, 1.4
    groups, skipped = normalize.candidates(words)
    assert not groups and reason in skipped[0]["reason"]


def test_lone_fillers_interjections_and_other_speakers_are_left_alone():
    words = [_w(1, "uh", 1.0, 1.2), _w(2, "Ah,", 1.5, 1.7), _w(3, "eh", 2.0, 2.1), _w(4, "Uh", 3.0, 3.2, "A"), _w(5, "-huh", 3.2, 3.4, "B"),
             _w(6, "ajá", 4.0, 4.3)]
    groups, skipped = normalize.candidates(words)
    assert not groups and skipped == [{"id": "w000004", "reason": "the two parts belong to different speakers"}]


def test_english_context_is_never_normalised():
    words = [_w(1, "You", 1.0, 1.2), _w(2, "know,", 1.2, 1.5), _w(3, "uh-huh,", 1.6, 1.9), _w(4, "right.", 2.0, 2.3)]
    groups, skipped = normalize.candidates(words)
    assert not groups and skipped[0]["reason"] == "English context"


def test_transcript_normalisation_keeps_ids_times_and_provenance():
    doc = F.base_transcript()
    doc["words"][13]["text"], doc["words"][14]["text"] = "Uh", "-huh"
    for t in doc["turns"]:
        t["text"] = " ".join(next(w["text"] for w in doc["words"] if w["id"] == i) for i in t["word_ids"])
    before = copy.deepcopy(doc)
    entry = normalize.apply_to_transcript(doc)
    validate(doc)
    kept = next(w for w in doc["words"] if w["id"] == before["words"][13]["id"])
    assert kept["text"] == "Mhm" and kept["norm"] == normalize.RULE and kept["asr_text"] == "Uh -huh"
    assert kept["start"] == before["words"][13]["start"] and kept["end"] == before["words"][14]["end"]
    assert before["words"][14]["id"] not in {w["id"] for w in doc["words"]} and kept["absorbed"] == [before["words"][14]["id"]]
    assert entry["applied"] == [{"id": kept["id"], "absorbed": [before["words"][14]["id"]], "rule": normalize.RULE}]
    assert len(doc["words"]) == len(before["words"]) - 1
    model = curation.model_from_transcript(doc)
    assert next(w for w in model["words"] if w["id"] == kept["id"])["flags"] & curation.FLAGS["normalized"]
    # proof used for carrying revisions over: the old model, transformed, gives the new base exactly
    derived = normalize.transform_model(curation.model_from_transcript(before), entry["applied"], curation.FLAGS["normalized"])
    assert curation.digest(derived) == curation.digest(model)


def test_shared_revision_fixtures_verify_and_tampering_is_detected():
    for case in json.loads((F.ROOT / "revisions.json").read_text(encoding="utf-8")):
        problems = revisions.check(case["doc"], interview_id="synth_0000", draft=case.get("draft", False))
        assert (not problems) == case["valid"], (case["name"], problems)


def test_canonical_json_matches_the_javascript_form():
    assert revisions.canonical({"b": [1.0, 2.5, "ñ"], "a": {"y": None, "x": True}}) == '{"a":{"x":true,"y":null},"b":[1,2.5,"ñ"]}'.encode()


def test_revision_ids_never_collide_and_carry_the_hash():
    digest = "a" * 64
    a = revisions.make_revision("synth_0000", seq=2, parent=None, base_digest=digest, by="X Y", kind="edit", operations=[], saved_at="0000-01-01T00:00:00Z")
    b = revisions.make_revision("synth_0000", seq=2, parent=None, base_digest=digest, by="X Y", kind="edit", operations=[], saved_at="0000-01-01T00:00:01Z")
    assert a["revision"].startswith("0002_XY_") and a["revision"] != b["revision"]
    assert a["revision"][-8:] == a["integrity"]["payload_sha256"][:8]


def test_uncertain_and_annotations_in_exports_and_word_counts():
    doc = F.base_transcript()
    model = curation.model_from_transcript(doc)
    corr = {"schema": curation.SCHEMA, "interview_id": "synth_0000", "base": {"digest": curation.digest(model)}, "operations": [
        {"id": "c0001", "op": "mark", "by": "XX", "words": ["w000012"], "prev": [False], "mark": "uncertain", "value": True},
        {"id": "c0002", "op": "insert", "by": "XX", "after": "w000016", "new": [{"id": "m0001", "text": "[risas]", "kind": "annotation"}]}]}
    m, result = curation.apply(model, corr)
    curated = curation.to_transcript(doc, m, corr, result, "f" * 64)
    validate(curated)
    txt = export.to_txt(curated)
    assert "[¿rio?]." in txt and "mercado. [risas]" in txt
    ann = next(w for w in curated["words"] if w["id"] == "m0001")
    assert ann["kind"] == "annotation" and ann["timed"] is False
    assert sum(1 for w in curated["words"] if w.get("kind") != "annotation") == len(doc["words"])
    assert display({"text": "trabajo,", "uncertain": True}) == "[¿trabajo?],"


@pytest.mark.parametrize("token, ok", [("[risas]", True), ("[inaudible]", True), ("risas", True), ("[a]b", False), ("[[x]]", False), ("[" + "x" * 41 + "]", False)])
def test_annotation_tokens_are_kept_apart_from_words(token, ok):
    as_annotation = curation._token_ok({"text": token, "kind": "annotation"})
    as_word = curation._token_ok({"text": token})
    if token.startswith("[") and ok:
        assert as_annotation and not as_word  # a bracketed text is never a spoken word
    elif ok:
        assert as_word and not as_annotation
    else:
        assert not as_annotation


def test_a_base_is_kept_once_per_digest_and_parts_outside_the_model_may_differ(tmp_path):
    from mares.transcription import player

    doc = F.base_transcript()
    digest = curation.digest(curation.model_from_transcript(doc))
    data = player.build_player_data(doc, txt=export.to_txt(doc), base=digest, review=[])
    store = revisions.Store(tmp_path, doc["interview_id"])
    assert store.write_base(transcript=doc, player_data=data) == digest
    stored = (tmp_path / revisions.DIR / revisions.BASES / f"{digest}.player.json").read_bytes()
    later = player.build_player_data(doc, txt=export.to_txt(doc), base=digest,
                                     review=[{"id": "norm:w0001", "kind": "norm_skipped", "s": 0.0, "e": 0.5}])
    assert store.write_base(transcript=doc, player_data=later) == digest  # same model: the first file stays
    assert (tmp_path / revisions.DIR / revisions.BASES / f"{digest}.player.json").read_bytes() == stored
    other = copy.deepcopy(data)
    other["turns"][0]["w"][0][0] = "otra"
    (tmp_path / revisions.DIR / revisions.BASES / f"{digest}.player.json").write_text(json.dumps(other), encoding="utf-8")
    with pytest.raises(revisions.RevisionError):
        store.write_base(player_data=data)
