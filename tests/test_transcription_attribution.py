"""WSA1 word speaker attribution (port of CORAPAN's rule): synthetic cases.

The first five cases mirror CORAPAN's ``tests/test_dz2v2_word_attribution_and_replay.py``, with
the millisecond values written as seconds."""

from __future__ import annotations

from mares.transcription import attribution as WA


def words(n, step=0.4, dur=0.3):
    return [(i * step, i * step + dur) for i in range(n)]


def test_params_id_is_the_frozen_corapan_id():
    assert WA.Params().id() == "wsa1:95f18969247f78ed" == WA.FROZEN_PARAMS_ID
    assert WA.Params(island_a_cover=0.6).id() != WA.FROZEN_PARAMS_ID


def test_island_absorbed_when_main_speaker_keeps_talking():
    w = words(9)
    exclusive = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]  # words 4-5 labelled B
    regular = [(0, 3.6, "A"), (1.65, 2.35, "B")]  # A acoustically continues over the island
    rows = WA.attribute(w, regular, exclusive)
    assert [r["acoustic_speaker"] for r in rows[4:6]] == ["B", "B"]
    assert [r["lexical_speaker"] for r in rows[4:6]] == ["A", "A"]
    assert [r["continuity_speaker"] for r in rows[4:6]] == ["A", "A"]
    assert all(r["decision"] == "ISLAND_ABSORBED" for r in rows[4:6])
    assert rows[3]["decision"] == "ACOUSTIC"


def test_real_interjection_kept_when_main_speaker_is_silent():
    w = words(9)
    exclusive = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]
    regular = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]  # A pauses: B really speaks
    rows = WA.attribute(w, regular, exclusive)
    assert [r["lexical_speaker"] for r in rows[4:6]] == ["B", "B"]
    assert all(r["decision"] == "ACOUSTIC" for r in rows[4:6])


def test_long_runs_and_no_return_are_not_absorbed():
    w = words(12)
    exclusive = [(0, 1.6, "A"), (1.6, 2.8, "B"), (2.8, 4.8, "A")]  # 3-word run of B
    regular = [(0, 4.8, "A"), (1.6, 2.8, "B")]
    assert all(r["decision"] != "ISLAND_ABSORBED" for r in WA.attribute(w, regular, exclusive))
    exclusive2 = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 4.8, "C")]  # A does not resume
    assert all(r["decision"] != "ISLAND_ABSORBED" for r in WA.attribute(w, regular, exclusive2))


def test_unassigned_never_filled_and_overlap_flagged():
    w = words(6)
    exclusive = [(0, 0.8, "A"), (1.6, 2.4, "A")]  # words 2-3 have no exclusive label
    regular = [(0, 2.4, "A"), (0.3, 0.7, "B")]
    rows = WA.attribute(w, regular, exclusive)
    assert rows[2]["decision"] == "UNASSIGNED" and rows[2]["lexical_speaker"] is None
    assert rows[0]["decision"] == "ACOUSTIC"
    assert rows[1]["decision"] == "OVERLAP_SECONDARY" and rows[1]["active_speakers"] == ["A", "B"]


def test_rule_is_provider_neutral_label_names_do_not_matter():
    w = words(9)
    ex = [(0, 1.6, "SPK_01"), (1.6, 2.4, "SPEAKER_7"), (2.4, 3.6, "SPK_01")]
    rg = [(0, 3.6, "SPK_01"), (1.65, 2.35, "SPEAKER_7")]
    assert [r["lexical_speaker"] for r in WA.attribute(w, rg, ex)[4:6]] == ["SPK_01", "SPK_01"]


# --- MARES interface: untimed words, ms identity, derived exclusive view -------------------------


def test_untimed_words_are_unassigned_and_do_not_break_an_island():
    w = words(9)
    exclusive = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]
    regular = [(0, 3.6, "A"), (1.65, 2.35, "B")]
    reference = WA.attribute(w, regular, exclusive)
    with_gaps = w[:5] + [None, (2.0, 2.0)] + w[5:]  # an untimed word and an empty span inside the island
    rows = WA.attribute(with_gaps, regular, exclusive)
    assert len(rows) == len(with_gaps)
    for row in rows[5:7]:
        assert row == {"acoustic_speaker": None, "active_speakers": [], "lexical_speaker": None,
                       "continuity_speaker": None, "decision": "UNASSIGNED"}
    assert rows[:5] + rows[7:] == reference


def test_times_are_compared_in_integer_milliseconds():
    # 0.0004 s rounds to 0 ms: the word [0.8004, 1.0] has its midpoint at 900 ms, and the boundary
    # 0.8004 equals 0.8 after rounding, so B starts exactly where A ends (half-open rows).
    rows = WA.attribute([(0.7, 0.8004), (0.8004, 1.0)], [(0, 0.8004, "A"), (0.8, 1.0, "B")],
                        [(0, 0.8, "A"), (0.8004, 1.0, "B")])
    assert [r["acoustic_speaker"] for r in rows] == ["A", "B"]
    assert [r["decision"] for r in rows] == ["ACOUSTIC", "ACOUSTIC"]
    assert WA.seconds_to_ms(0.0025) == 2 and WA.seconds_to_ms(0.0035) == 4  # half-to-even after float scaling


def test_absorb_islands_off_keeps_acoustic_labels():
    w = words(9)
    exclusive = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]
    regular = [(0, 3.6, "A"), (1.65, 2.35, "B")]
    rows = WA.attribute(w, regular, exclusive, WA.Params(absorb_islands=False))
    assert [r["lexical_speaker"] for r in rows[4:6]] == ["B", "B"]
    assert [r["decision"] for r in rows[4:6]] == ["OVERLAP_SECONDARY", "OVERLAP_SECONDARY"]


def test_island_absorbed_exclusive_relabels_and_merges():
    w = words(9)
    exclusive = [(0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]
    regular = [(0, 3.6, "A"), (1.65, 2.35, "B")]
    rows = WA.attribute(w, regular, exclusive)
    merged, changed = WA.island_absorbed_exclusive(exclusive, w, rows)
    assert changed == 1
    assert merged == [(0.0, 3.6, "A")]
    assert WA.summary(rows) == {"ACOUSTIC": 7, "ISLAND_ABSORBED": 2}
    kept, none = WA.island_absorbed_exclusive(exclusive, w, WA.attribute(w, exclusive, exclusive))
    assert none == 0 and kept == [(0.0, 1.6, "A"), (1.6, 2.4, "B"), (2.4, 3.6, "A")]
