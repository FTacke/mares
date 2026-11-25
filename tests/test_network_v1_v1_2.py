"""Instrument v1.2 of network_v1: belonging 1-3, intermediate contact frequencies, function 1 with care, module D
(local encounter spaces) and its figure G6 -- on synthetic variants of case 002 (year 0000)."""

from __future__ import annotations

import json

import pytest
from matplotlib.text import Text

from mares.core.refs import StorageRef
from mares.network_v0.figures.style import rc
from mares.network_v1 import codes
from mares.network_v1.case import read_case
from mares.network_v1.figures import FIGURES, expected_files, render
from mares.network_v1.figures.base import V1, V1_2, Context, scheme_for
from mares.network_v1.figures.local_contexts import g6, size_class
from mares.network_v1.run import process_case
from mares.network_v1.testcases import SYNTHETIC_CODE
from mares.network_v1.validate import FAILED, validate
from network_v1_fixtures import codes_of, copy_002, edit, machine, read_rows, roots_for, set_metadata, write_rows

D_HEADER = ["context_id", "activity", "participants_approx", "origins_reported", "languages_reported", "interaction_reported",
            "contact_ids", "group_refs", "comment"]
SPACES = [
    {"context_id": "D01", "activity": "Chor (synthetisch)", "participants_approx": "ca. 60", "origins_reported": "Land A, Land B",
     "languages_reported": "Sprache A", "interaction_reported": "alle gemeinsam", "contact_ids": "A05, A06", "group_refs": "", "comment": ""},
    {"context_id": "D02", "activity": "Sprachkurs (synthetisch)", "participants_approx": "12", "origins_reported": "Land C",
     "languages_reported": "Sprache B, Sprache C", "interaction_reported": "in kleinen Gruppen", "contact_ids": "A06, A10",
     "group_refs": "C02:partial", "comment": ""},
    {"context_id": "D03", "activity": "Laufgruppe (synthetisch)", "participants_approx": "", "origins_reported": "", "languages_reported": "",
     "interaction_reported": "", "contact_ids": "", "group_refs": "", "comment": ""},
]


def make_v12(base, *, spaces=SPACES, status="reported", name=SYNTHETIC_CODE):
    case = copy_002(base, name=name)
    meta = json.loads((case / "data" / "metadata.json").read_text(encoding="utf-8"))
    set_metadata(case, survey={**meta["survey"], "instrument_version": codes.INSTRUMENT_V1_2}, module_d_status=status)
    groups = read_rows(case, "groups.csv")
    for i, row in enumerate(groups):  # the v1 values of case 002 are not v1.2 values: set new ones
        row["belonging"] = str(i % 3 + 1)
    write_rows(case, "groups.csv", groups)
    write_rows(case, "local_contexts.csv", spaces, D_HEADER)
    return case


def ctx_of(case):
    c = read_case(case)
    v = validate(c)
    assert v.status != FAILED, [f.message for f in v.errors]
    return Context(c, v.derived, None, scheme_for(c))


def test_the_instrument_version_selects_the_code_lists(tmp_path):
    v1 = read_case(copy_002(tmp_path / "a"))
    v12 = read_case(make_v12(tmp_path / "b"))
    assert v1.instrument is codes.V1 and v12.instrument is codes.V1_2
    assert scheme_for(v1) is V1 and scheme_for(v12) is V1_2
    assert codes.V1_2.belonging_levels == 3 and codes.V1.belonging_levels == 5
    assert codes.FUNCTIONS_V1_2["1"] == "Persönlicher Rückhalt / Fürsorge" and codes.FUNCTIONS["1"] == "Persönlicher Rückhalt / Rat"


def test_belonging_4_is_valid_in_v1_and_an_error_in_v1_2(tmp_path):
    v12 = make_v12(tmp_path / "b")
    edit(v12, "groups.csv", "C01", "belonging", "4", key="group_id")
    assert "invalid_belonging" in codes_of(validate(read_case(v12)), "error")
    v1 = copy_002(tmp_path / "a")
    edit(v1, "groups.csv", "C01", "belonging", "4", key="group_id")
    assert "invalid_belonging" not in codes_of(validate(read_case(v1)))


def test_intermediate_frequencies_only_in_v1_2_raw_text_kept(tmp_path):
    v12 = make_v12(tmp_path / "b")
    edit(v12, "contacts.csv", "A01", "contact_frequency", "2,5")
    edit(v12, "contacts.csv", "A02", "contact_frequency", "4.5")
    case = read_case(v12)
    assert case.contact("A01").contact_frequency.values == ("2.5",) and case.contact("A01").contact_frequency.raw == "2,5"
    assert case.contact("A02").contact_frequency.value == "4.5"
    assert validate(case).status != FAILED
    edit(v12, "contacts.csv", "A03", "contact_frequency", "5.5")
    assert "invalid_contact_frequency" in codes_of(validate(read_case(v12)), "error")
    v1 = copy_002(tmp_path / "a")
    edit(v1, "contacts.csv", "A01", "contact_frequency", "2,5")
    assert "invalid_contact_frequency" in codes_of(validate(read_case(v1)), "error")


def test_module_d_belongs_to_v1_2(tmp_path):
    v1 = copy_002(tmp_path / "a")
    write_rows(v1, "local_contexts.csv", SPACES, D_HEADER)
    assert "module_d_version" in codes_of(validate(read_case(v1)), "error")


@pytest.mark.parametrize("status, spaces, code", [
    ("reported", [], "module_d_status"),
    ("no_contexts_could_be_named", SPACES, "module_d_status"),
    ("vielleicht", SPACES, "module_d_status"),
])
def test_the_module_d_status_must_match_the_table(tmp_path, status, spaces, code):
    assert code in codes_of(validate(read_case(make_v12(tmp_path, spaces=spaces, status=status))), "error")


def test_no_contexts_named_is_valid_and_not_lost_data(tmp_path):
    v = validate(read_case(make_v12(tmp_path, spaces=[], status="no_contexts_could_be_named")))
    assert v.status != FAILED and not {c for c in codes_of(v) if c.startswith("module_d")}


@pytest.mark.parametrize("column, value, code", [
    ("contact_ids", "A05, A99", "unknown_contact"),
    ("group_refs", "C09", "unknown_group"),
    ("group_refs", "C02:alle", "invalid_group_refs"),
    ("participants_approx", "viele", "invalid_participants_approx"),
    ("context_id", "X1", "local_context_id"),
])
def test_invalid_entries_of_table_d_are_errors(tmp_path, column, value, code):
    rows = [dict(SPACES[0], **{column: value})]
    assert code in codes_of(validate(read_case(make_v12(tmp_path, spaces=rows))), "error")


def test_counts_stay_approximate_and_groups_keep_their_extent(tmp_path):
    case = read_case(make_v12(tmp_path))
    d1, d2, d3 = case.local_contexts
    assert d1.participants.value == "60" and d1.participants.raw == "ca. 60" and d2.participants.value == "12"
    assert not d3.participants.recorded and d2.group_refs.values == ("C02:partial",)
    assert codes.read_group_refs("C01").values == ("C01:unknown",)  # a bare reference: extent unknown, never all members
    assert [size_class(d) for d in case.local_contexts] == [2, 1, 1]  # > 30 large, 11-30 middle, unknown: neutral middle
    assert "local_context_count_missing" in codes_of(validate(case), "note")


def test_g6_shows_every_space_each_contact_once_and_no_ties(tmp_path):
    ctx = ctx_of(make_v12(tmp_path))
    with rc():
        figure = g6(ctx)
    texts = [t.get_text() for t in figure.findobj(Text)]
    joined = " ".join(texts)
    for d in ("Chor (synthetisch)", "Sprachkurs (synthetisch)", "Laufgruppe (synthetisch)"):
        assert d in joined
    assert "ca. 60 Teilnehmende" in joined and "ca. 12 Teilnehmende" in joined and "Teilnehmendenzahl: keine Angabe" in joined
    assert "Gruppenbezug: C02 (teilweise)" in joined and "keine Kontakte aus Tabelle A genannt" in joined
    assert sum(1 for t in texts if t == "A06") == 1  # in two spaces, drawn once
    assert sorted(t for t in texts if t in {"A05", "A06", "A10"}) == ["A05", "A06", "A10"]
    gids = {a.get_gid() for a in figure.axes[0].get_children() if a.get_gid()}
    assert {"assign-A06-D01", "assign-A06-D02"} <= gids and not any(g.startswith("assign-A05") for g in gids)
    assert {"space-D01", "space-D02", "space-D03"} <= gids
    c02_members = set(ctx.case.members("C02")) - {"A06", "A10"}
    assert not c02_members & set(texts)  # the group reference is not expanded to its members
    assert "Begegnungsraum (schematisch; Form und Größe nicht maßstäblich)" in joined
    assert "Lokale Begegnungsräume und persönliches Netzwerk" in joined and "MARES · network_v1 · 32 Kontakte" in joined


def test_g6_is_drawn_exactly_for_cases_with_spaces(tmp_path):
    with_d = render(ctx_of(make_v12(tmp_path / "a")), tmp_path / "out_a")
    none = render(ctx_of(make_v12(tmp_path / "b", spaces=[], status="no_contexts_could_be_named")), tmp_path / "out_b")
    v1 = render(ctx_of(copy_002(tmp_path / "c")), tmp_path / "out_c")
    status = {name: next(e for e in entries if e["code"] == "G6") for name, entries in (("d", with_d), ("none", none), ("v1", v1))}
    assert status["d"]["status"] == "rendered" and status["d"]["details"]["local_contexts"] == 3
    assert status["none"]["status"] == "not_applicable" and "no_contexts_could_be_named" in status["none"]["reason"]
    assert status["v1"]["status"] == "not_applicable" and "v1" in status["v1"]["reason"]
    assert not list((tmp_path / "out_b").glob("*_G6_*")) and not list((tmp_path / "out_c").glob("*_G6_*"))


def test_g3_shows_three_belonging_steps_in_v1_2(tmp_path):
    ctx = ctx_of(make_v12(tmp_path))
    spec = next(s for s in FIGURES if s.code == "G3")
    with rc():
        figure = spec.draw(ctx)
    dots = [a for a in figure.axes[0].get_children() if a.get_gid() in ("scale-on", "scale-off")]
    assert len(dots) == 3 * len(ctx.case.groups)
    assert "Zugehörigkeit: 1 stark – 3 gering" in " ".join(t.get_text() for t in figure.findobj(Text))


def test_p2_shows_an_intermediate_row_only_when_it_occurs(tmp_path):
    case = make_v12(tmp_path)
    spec = next(s for s in FIGURES if s.code == "P2")
    with rc():
        before = " ".join(t.get_text() for t in spec.draw(ctx_of(case)).findobj(Text))
    edit(case, "contacts.csv", "A01", "contact_frequency", "2,5")
    with rc():
        after = " ".join(t.get_text() for t in spec.draw(ctx_of(case)).findobj(Text))
    assert "Zwischenwert" not in before and "Zwischenwert 2,5" in after and "Zwischenwert 1,5" not in after


def test_a_case_run_sets_aside_an_outdated_g6(tmp_path):
    folders = machine(tmp_path)
    case = make_v12(folders["intake"], name="001_v12")
    set_metadata(case, case_type="regular", provenance="survey", empirical_analysis_eligible=False)
    (folders["intake"] / "network_v1" / "cases").mkdir(parents=True)
    target = folders["intake"] / "network_v1" / "cases" / "001_v12"
    case.rename(target)
    roots = roots_for(folders)
    ref = StorageRef("INTAKE", "network_v1/cases/001_v12")
    first = process_case(roots, ref)
    g6_file = target / "graphics" / "001_v12_G6_lokale_begegnungsraeume.png"
    assert first.status == "COMPLETED" and g6_file.is_file()
    assert first.record["module_d"] == {"status": "reported", "local_contexts": 3}
    assert {p.name for p in (target / "graphics").iterdir()} == expected_files("001_v12", ("png",))  # eleven + G6
    write_rows(target, "local_contexts.csv", [], D_HEADER)
    set_metadata(target, module_d_status="no_contexts_could_be_named")
    second = process_case(roots, ref)
    entry = next(f for f in second.record["figures"] if f["code"] == "G6")
    assert entry["status"] == "not_applicable" and entry["superseded_files"] == [g6_file.name]
    assert not g6_file.exists()
    assert (folders["workspace"] / "runs" / second.run_id / "superseded_graphics" / g6_file.name).is_file()  # moved, not deleted
