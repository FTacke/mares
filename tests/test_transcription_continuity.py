"""Speaker continuity ``mares-sc1``: persons from clusters, reconstruction of words, turns, provenance.

Synthetic data only: words are built like :func:`structure.asr_words` returns them, diarization
rows are written by hand, embeddings are generated vectors. No research data, no model.
"""

from __future__ import annotations

import copy

import numpy as np
import pytest

from mares.transcription import continuity, export, structure
from mares.transcription.transcript import TranscriptError, validate

P = continuity.PARAMS


def W(text: str, start: float, end: float) -> tuple[str, float, float]:
    return (text, start, end)


def words_of(*items: tuple[str, float, float]) -> list[dict]:
    asr = {"segments": [{"start": items[0][1], "end": items[-1][2], "text": "", "compression_ratio": 1.0,
                         "words": [{"word": " " + t, "start": s, "end": e, "probability": 0.9} for t, s, e in items]}]}
    return structure.asr_words(asr)


def diar(exclusive, regular=None, speakers=None, duration=60.0) -> dict:
    speakers = speakers or sorted({r[2] for r in exclusive})
    return {"speakers": list(speakers), "exclusive": exclusive, "regular": regular if regular is not None else exclusive,
            "audio": {"duration": duration}}


def run(words, d, expected=2, segments=None, evidence=None, manual=None):
    persons = continuity.consolidate(d, evidence, expected, manual)
    rules = continuity.reconstruct(words, d, persons, expected, segments)
    return persons, rules


def speakers_of(words):
    return [w["speaker"] for w in words]


def sentence(prefix: str, start: float, n: int, step: float = 0.3) -> list[tuple[str, float, float]]:
    return [W(f"{prefix}{k}", round(start + k * step, 3), round(start + k * step + step * 0.8, 3)) for k in range(n)]


# A speaks 0-3 s and 3.6-6 s, B speaks 10-14 s and 30-40 s: B is the larger person.
BASE = [(0.0, 3.0, "S_A"), (3.6, 6.0, "S_A"), (10.0, 14.0, "S_B"), (30.0, 40.0, "S_B")]


# -- 1. persons --------------------------------------------------------------------------------

def test_known_two_speakers_makes_the_two_largest_clusters_persons_and_never_merges_by_share():
    d = diar(BASE + [(20.0, 20.5, "S_C")])
    persons = continuity.consolidate(d, None, 2)
    assert {c: v["role"] for c, v in persons.items()} == {"S_A": "main", "S_B": "main", "S_C": "minor"}
    assert persons["S_C"]["person"] is None and "no embedding evidence" in persons["S_C"]["basis"]


def test_known_three_speakers_keeps_a_small_third_voice_as_a_person():
    d = diar(BASE + [(20.0, 20.5, "S_C")])
    persons = continuity.consolidate(d, None, 3)
    assert persons["S_C"]["role"] == "main"


def test_unknown_number_of_speakers_uses_the_share_threshold():
    d = diar(BASE + [(20.0, 20.5, "S_C"), (21.0, 23.0, "S_D")])
    persons = continuity.consolidate(d, None, None)
    total = 3.0 + 2.4 + 4.0 + 10.0 + 0.5 + 2.0
    assert persons["S_D"]["role"] == ("main" if 2.0 / total >= P["main_share"] else "minor")
    assert persons["S_C"]["role"] == "minor"
    assert persons["S_B"]["role"] == "main"


def _evidence(d: dict, vectors: dict[str, np.ndarray], chunk: float = 2.0) -> dict[str, np.ndarray]:
    """One chunk per ``chunk`` seconds, one local speaker per chunk, active where the exclusive rows say."""
    duration = d["audio"]["duration"]
    n_chunks, n_frames = int(duration / chunk), 100
    seg = np.zeros((n_chunks, n_frames, 1), dtype=np.float32)
    emb = np.full((n_chunks, 1, len(next(iter(vectors.values())))), np.nan, dtype=np.float32)
    frame = chunk / n_frames
    for c in range(n_chunks):
        for s, e, k in d["exclusive"]:
            a, b = max(0, int((s - c * chunk) / frame)), min(n_frames, int((e - c * chunk) / frame))
            if b > a:
                seg[c, a:b, 0] = 1.0
                emb[c, 0] = vectors[k]
    return {"segmentations": seg, "embeddings": emb, "window_chunk": np.array([0.0, chunk, chunk])}


def test_minor_cluster_is_merged_only_with_clear_embedding_evidence():
    rng = np.random.default_rng(0)
    a, b = rng.normal(size=16), rng.normal(size=16)
    rows = BASE + [(16.0, 17.0, "S_C"), (22.0, 23.0, "S_C"), (26.0, 27.0, "S_C")]  # 3 s, less than A's 5.4 s
    d = diar(rows)
    near_a = a + 0.05 * rng.normal(size=16)
    persons = continuity.consolidate(d, _evidence(d, {"S_A": a, "S_B": b, "S_C": near_a}), 2)
    assert persons["S_C"]["role"] == "merged" and persons["S_C"]["person"] == "S_A"
    assert persons["S_C"]["embedding"]["n"] >= P["merge_min_embeddings"]
    unclear = (a + b) / 2  # equally similar to both: no margin, no merge
    persons = continuity.consolidate(d, _evidence(d, {"S_A": a, "S_B": b, "S_C": unclear}), 2)
    assert persons["S_C"]["role"] == "minor" and persons["S_C"]["nearest_person"] in ("S_A", "S_B")


def test_hand_decisions_win_over_the_automatic_consolidation():
    rng = np.random.default_rng(1)
    a, b = rng.normal(size=16), rng.normal(size=16)
    d = diar(BASE + [(16.0, 17.0, "S_C"), (22.0, 23.0, "S_C"), (26.0, 27.0, "S_C")])
    ev = _evidence(d, {"S_A": a, "S_B": b, "S_C": a})
    assert continuity.consolidate(d, ev, 2, {"S_C": {"separate": True}})["S_C"]["role"] == "minor"
    persons = continuity.consolidate(d, None, 2, {"S_C": {"merged_into": "S_B"}})
    assert persons["S_C"] == {**persons["S_C"], "role": "merged", "person": "S_B"}


def test_several_clusters_of_one_person_form_one_contribution():
    rng = np.random.default_rng(2)
    a, b = rng.normal(size=16), rng.normal(size=16)
    rows = [(0.0, 2.0, "S_A"), (2.0, 4.0, "S_A2"), (4.0, 6.0, "S_A"), (10.0, 20.0, "S_B"), (22.0, 30.0, "S_A"), (34.0, 36.0, "S_A2"),
            (38.0, 40.0, "S_A2"), (42.0, 58.0, "S_B")]
    d = diar(rows)
    words = words_of(*sentence("a", 0.1, 19))
    persons, rules = run(words, d, evidence=_evidence(d, {"S_A": a, "S_A2": a + 0.01, "S_B": b}))
    assert persons["S_A2"]["role"] == "merged"
    assert set(speakers_of(words)) == {"S_A"} and rules.get("cluster_merge", 0) > 0
    assert len(structure.build_turns(words)) == 1
    assert all(w["attribution"] == "assigned" for w in words)  # a merge is acoustic evidence, not a reconstruction


# -- 2.-6. words ---------------------------------------------------------------------------------

def test_word_whose_midpoint_misses_the_segment_goes_to_the_one_covering_person():
    # A's segments 0-3 and 3.6-6; the word 2.9-3.5 has its midpoint (3.2) in the gap, A covers 0.1 s of it
    items = sentence("a", 0.5, 8) + [W("y", 2.9, 3.5)] + sentence("b", 3.7, 6)
    words = words_of(*items)
    run(words, diar(BASE))
    w = words[8]
    assert (w["speaker"], w["attribution"], w["rule"], w["wsa1"], w["wsa1_speaker"]) == ("S_A", "reconstructed", "partial_coverage", "UNASSIGNED", None)
    assert len(structure.build_turns(words)) == 1


def test_single_and_multiple_unassigned_words_inside_one_contribution_are_closed():
    rows = [(0.0, 3.0, "S_A"), (4.0, 7.0, "S_A"), (10.0, 20.0, "S_B")]
    one = words_of(*sentence("a", 0.5, 8), W("que", 3.2, 3.6), *sentence("b", 4.1, 8))
    run(one, diar(rows))
    assert one[8]["rule"] == "gap_closure" and one[8]["speaker"] == "S_A"
    three = words_of(*sentence("a", 0.5, 8), W("de", 3.1, 3.3), W("la", 3.35, 3.55), W("casa", 3.6, 3.9), *sentence("b", 4.1, 8))
    run(three, diar(rows))
    assert [w["rule"] for w in three[8:11]] == ["gap_closure"] * 3 and len(structure.build_turns(three)) == 1


def test_a_long_unassigned_stretch_or_a_long_pause_stays_unresolved():
    rows = [(0.0, 3.0, "S_A"), (9.0, 12.0, "S_A"), (20.0, 30.0, "S_B")]
    many = words_of(*sentence("a", 0.5, 8), *sentence("x", 3.2, 6, step=0.4), *sentence("b", 9.1, 8))
    run(many, diar(rows))
    assert all(w["speaker"] is None and w["attribution"] == "unassigned" for w in many[8:14])
    lonely = words_of(*sentence("a", 0.5, 8), W("pues", 5.0, 5.4), *sentence("b", 9.1, 8))
    run(lonely, diar(rows))
    assert lonely[8]["speaker"] is None  # pauses of 2.3 s and 3.7 s: no evidence of a continuing contribution


def test_a_set_off_listener_token_is_not_absorbed_into_the_contribution():
    rows = [(0.0, 3.0, "S_A"), (4.0, 7.0, "S_A"), (10.0, 20.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("claro", 3.25, 3.6), *sentence("b", 4.1, 8))  # 0.51 s pause before it
    run(words, diar(rows))
    assert words[8]["speaker"] is None
    turns = structure.build_turns(words)
    assert [t["speaker"] for t in turns] == ["S_A", None, "S_A"]


def test_a_genuine_short_reply_of_the_other_person_is_kept():
    rows = [(0.0, 3.0, "S_A"), (3.3, 3.7, "S_B"), (4.0, 7.0, "S_A"), (10.0, 30.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("sí", 3.35, 3.65), *sentence("b", 4.1, 8))
    run(words, diar(rows))
    assert words[8]["speaker"] == "S_B" and words[8]["rule"] is None and words[8]["attribution"] == "assigned"
    assert [t["speaker"] for t in structure.build_turns(words)] == ["S_A", "S_B", "S_A"]


def test_a_misattributed_function_word_island_inside_a_contribution_is_corrected():
    rows = [(0.0, 3.0, "S_A"), (3.0, 3.4, "S_B"), (3.4, 7.0, "S_A"), (10.0, 30.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("que", 2.95, 3.3), *sentence("b", 3.4, 8))
    run(words, diar(rows))
    w = words[8]
    assert (w["acoustic_speaker"], w["wsa1_speaker"], w["speaker"], w["rule"]) == ("S_B", "S_B", "S_A", "island_continuation")
    assert len(structure.build_turns(words)) == 1


def test_a_content_word_island_with_a_pause_is_left_as_the_acoustics_say():
    rows = [(0.0, 3.0, "S_A"), (3.5, 4.0, "S_B"), (4.5, 7.0, "S_A"), (10.0, 30.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("Madrid", 3.55, 3.95), *sentence("b", 4.6, 8))
    run(words, diar(rows))
    assert words[8]["speaker"] == "S_B" and words[8]["rule"] is None


def test_unassigned_words_at_a_change_of_speaker_follow_the_clear_pause():
    rows = [(0.0, 3.0, "S_A"), (4.4, 9.0, "S_B"), (20.0, 30.0, "S_B")]
    # the word ends 0.1 s before B starts speaking and begins 1.0 s after A's last word
    words = words_of(*sentence("a", 0.5, 8), W("bueno", 3.7, 4.3), *sentence("b", 4.5, 8))
    run(words, diar(rows))
    assert (words[8]["speaker"], words[8]["rule"]) == ("S_B", "boundary_pause")


def test_change_of_speaker_without_a_clear_pause_uses_the_whisper_segment_or_stays_unresolved():
    rows = [(0.0, 3.0, "S_A"), (3.6, 9.0, "S_B"), (20.0, 30.0, "S_B")]
    items = sentence("a", 0.5, 8) + [W("y", 3.05, 3.55)] + sentence("b", 3.7, 8)  # no segment under it; pauses 0.21 / 0.15: not clear
    words = words_of(*items)
    run(words, diar(rows), segments=None)
    assert words[8]["speaker"] is None
    words = words_of(*items)
    run(words, diar(rows), segments=[0] * 8 + [1] * 9)  # Whisper decoded it with B's words
    assert (words[8]["speaker"], words[8]["rule"]) == ("S_B", "boundary_asr_segment")


def test_overlap_keeps_the_acoustic_speaker_and_is_marked():
    rows = [(0.0, 6.0, "S_A"), (10.0, 30.0, "S_B")]
    regular = rows + [(2.0, 2.6, "S_B")]
    words = words_of(*sentence("a", 0.5, 12))
    run(words, diar(rows, regular=regular))
    flagged = [w for w in words if w["overlap"]]
    assert flagged and all(w["speaker"] == "S_A" and w["attribution"] == "overlap" for w in flagged)


def test_minor_cluster_inside_a_contribution_continues_it():
    rows = [(0.0, 3.0, "S_A"), (3.0, 3.5, "S_M"), (3.5, 7.0, "S_A"), (10.0, 30.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("casa", 3.05, 3.45), *sentence("b", 3.55, 8))
    persons, _ = run(words, diar(rows))
    assert persons["S_M"]["role"] == "minor"
    assert (words[8]["speaker"], words[8]["rule"], words[8]["acoustic_speaker"]) == ("S_A", "minor_cluster_continuation", "S_M")


@pytest.mark.parametrize(("expected", "speaker", "rule"), [
    (2, "S_B", "minor_cluster_reply_two_speakers"),   # only two people speak: a reply that is not A's is B's
    (3, None, "unresolved_minor_cluster"),
    (None, None, "unresolved_minor_cluster"),
])
def test_a_set_off_listener_token_in_a_minor_cluster_depends_on_the_confirmed_speaker_count(expected, speaker, rule):
    rows = [(0.0, 3.0, "S_A"), (3.4, 3.8, "S_M"), (4.4, 7.0, "S_A"), (10.0, 30.0, "S_B"), (40.0, 41.0, "S_C")]
    words = words_of(*sentence("a", 0.5, 8), W("ajá", 3.45, 3.75), *sentence("b", 4.5, 8))
    d = diar(rows)
    persons = continuity.consolidate(d, None, expected)
    if expected == 3:
        assert persons["S_M"]["role"] == "minor" and persons["S_C"]["role"] == "main"
    continuity.reconstruct(words, d, persons, expected)
    assert words[8]["speaker"] == speaker
    assert words[8]["rule"] == rule


def test_every_word_and_timestamp_is_preserved_and_the_evidence_kept():
    rows = [(0.0, 3.0, "S_A"), (3.0, 3.4, "S_B"), (3.4, 7.0, "S_A"), (10.0, 30.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("que", 2.95, 3.3), *sentence("b", 3.4, 8), W("y", 7.2, 7.9), *sentence("c", 10.2, 10))
    before = copy.deepcopy(words)
    run(words, diar(rows))
    keep = ("id", "text", "start", "end", "probability", "timed", "origin", "asr_index")
    assert [{k: w[k] for k in keep} for w in words] == [{k: w[k] for k in keep} for w in before]
    for w in words:
        assert {"acoustic_speaker", "wsa1", "wsa1_speaker", "rule"} <= set(w)
        assert (w["attribution"] == "reconstructed") == (w["rule"] not in (None, "cluster_merge") and (
            w["wsa1_speaker"] != w["speaker"] or w["rule"] == "partial_coverage"))


# -- transcript v2 -------------------------------------------------------------------------------

def _doc(words, persons, d):
    proposal = structure.propose_speakers(d, "TEST_001", persons)
    speakers = structure.merge_speakers(None, proposal)
    return structure.assemble(interview_id="test_001", case_id=None, asset_sha256="0" * 64, duration=60.0,
                              time_base={"unit": "seconds"}, words=words, turns=structure.build_turns(words),
                              speakers=speakers, provenance={"continuity": {"method": continuity.METHOD}})


def test_v2_document_validates_and_exports_consistently():
    rng = np.random.default_rng(3)
    a, b = rng.normal(size=16), rng.normal(size=16)
    rows = [(0.0, 3.0, "S_A"), (3.6, 6.0, "S_A"), (10.0, 14.0, "S_B"), (16.0, 17.0, "S_C"), (22.0, 23.0, "S_C"), (26.0, 27.0, "S_C"),
            (30.0, 40.0, "S_B")]
    d = diar(rows)
    words = words_of(*sentence("a", 0.5, 8), W("y", 2.9, 3.5), *sentence("b", 3.7, 6), *sentence("c", 10.2, 12), *sentence("d", 16.2, 6))
    persons, _ = run(words, d, evidence=_evidence(d, {"S_A": a, "S_B": b, "S_C": b}))
    doc = _doc(words, persons, d)
    validate(doc)
    assert doc["schema"] == "mares-narrative-transcript/v2"
    assert doc["speakers"]["S_C"]["role"] == "merged" and doc["speakers"]["S_C"]["label"] == doc["speakers"]["S_B"]["label"]
    assert doc["speakers"]["S_B"]["label"] == "TEST_001" and doc["speakers"]["S_A"]["label"] == "INT"
    txt, md = export.to_txt(doc), export.to_markdown(doc)
    assert export.consistency(doc, txt, md) == []
    broken = copy.deepcopy(doc)
    broken["words"][0]["speaker"] = "S_C"  # a merged cluster is no speaker of words
    broken["turns"][0]["speaker"] = "S_C"
    with pytest.raises(TranscriptError, match="unknown speaker"):
        validate(broken)
    broken = copy.deepcopy(doc)
    broken["words"][0]["attribution"] = "unassigned"
    with pytest.raises(TranscriptError, match="exactly when"):
        validate(broken)


def test_structure_metrics_count_contributions_and_reconstruction():
    rows = [(0.0, 3.0, "S_A"), (4.0, 7.0, "S_A"), (10.0, 20.0, "S_B")]
    words = words_of(*sentence("a", 0.5, 8), W("que", 3.2, 3.6), *sentence("b", 4.1, 8), *sentence("c", 10.2, 3))
    persons, _ = run(words, diar(rows))
    doc = _doc(words, persons, diar(rows))
    m = continuity.structure_metrics(doc)
    assert m["contributions"] == 2 and m["one_word_contributions"] == 0 and m["unk_contributions"] == 0
    assert m["originally_unassigned_share"] == round(1 / len(words), 4) == m["reconstructed_share"] == m["changed_speaker_share"]
    assert m["unresolved_share"] == 0.0 and m["persons_with_words"] == 2


def test_person_proposal_keeps_hand_labels_and_refreshes_automatic_ones():
    d = diar(BASE + [(20.0, 20.5, "S_C")])
    persons = continuity.consolidate(d, None, 2)
    proposal = structure.propose_speakers(d, "TEST_001", persons)
    existing = {"speakers": {"S_A": {"label": "TEST_001", "status": "confirmed", "basis": "listened"},
                             "S_B": {"label": "UNK", "status": "provisional", "basis": "automatic proposal: old method"}}}
    merged = structure.merge_speakers(existing, proposal)
    assert merged["S_A"]["label"] == "TEST_001" and merged["S_A"]["status"] == "confirmed" and merged["S_A"]["role"] == "main"
    assert merged["S_B"]["label"] == "TEST_001"  # refreshed automatic proposal: B speaks most
    assert merged["S_C"]["label"] == "UNK" and merged["S_C"]["role"] == "minor"


def test_reading_split_without_punctuation_uses_long_pauses():
    items = []
    t = 0.0
    for k in range(150):
        items.append(W(f"w{k}", round(t, 3), round(t + 0.25, 3)))
        t += 0.3 + (1.0 if k == 90 else 0.0)
    words = words_of(*items)
    for w in words:
        w["speaker"] = "S_A"
    turns = structure.build_turns(words)
    assert len(turns) == 2 and turns[1]["continues"] is True and len(turns[0]["word_ids"]) == 91
