"""Instrument revision v1.3 and the general rules of 2026-11-30: gender and stay perspective (context sheet), shared
meeting places of groups (table C, G3/G5), only categories with data in case figures, the place check of the intake, and
e-mail as communication form 7 -- on synthetic variants of case 002 (year 0000)."""

from __future__ import annotations

import json

import pytest
from matplotlib.text import Text

from mares.network_v0.figures.style import rc
from mares.network_v1 import codes
from mares.network_v1.case import read_case
from mares.network_v1.figures import FIGURES
from mares.network_v1.figures.base import RELATION_COLORS, V1, V1_3, Context, area_columns, scheme_for
from mares.network_v1.figures.birth_country import g5_details, local_context, meeting_local_groups
from mares.network_v1.figures.context_profile import area_rows
from mares.network_v1.figures.matrices import language_rows
from mares.network_v1.gazetteer import place_inventory
from mares.network_v1.places import Area, classify, residence_status
from mares.network_v1.validate import FAILED, validate
from network_v1_fixtures import codes_of, copy_002, edit, read_rows, set_metadata, write_rows

GROUP_HEADER = ["group_id", "label", "connection_status", "belonging", "comment", "meeting_place", "meeting_country_iso3",
                "meeting_setting", "meeting_basis"]


def v13_case(base, *, context=None, form=codes.CONTEXT_FORM_V1_3):
    case = copy_002(base)
    meta = json.loads((case / "data" / "metadata.json").read_text(encoding="utf-8"))
    set_metadata(case, survey={**meta["survey"], "instrument_version": codes.INSTRUMENT_V1_3, "context_form_version": form},
                 module_d_status="no_contexts_could_be_named")
    groups = read_rows(case, "groups.csv")
    for i, row in enumerate(groups):  # v1.2/v1.3 belonging has three steps
        row["belonging"] = str(i % 3 + 1)
    write_rows(case, "groups.csv", groups)
    if context is not None:
        write_rows(case, "context.csv", [{"field": f, "value": v, "comment": c} for f, v, c in context], ["field", "value", "comment"])
    return case


def ctx_of(case):
    c = read_case(case)
    v = validate(c)
    assert v.status != FAILED, [f.message for f in v.errors]
    return Context(c, v.derived, None, scheme_for(c))


def texts(figure):
    return " ".join(t.get_text() for t in figure.findobj(Text))


def draw(code, ctx):
    with rc():
        return next(s for s in FIGURES if s.code == code).draw(ctx)


# ------------------------------------------------------------------------------------------- context sheet ---
BASE_CONTEXT = [("age", "29", ""), ("grew_up_country", "COL", ""), ("residence_place", "Marburg", ""), ("residence_country", "DEU", "")]


def test_gender_and_stay_perspective_as_recorded(tmp_path):
    ctx = ctx_of(v13_case(tmp_path, context=BASE_CONTEXT + [("gender", "other", "nicht-binär"), ("stay_perspective", "undecided", "")]))
    a, b = map(dict, area_rows(ctx))
    assert a["Geschlecht"] == "anders (nicht-binär)" and b["Aufenthaltsperspektive"] == "noch unentschieden"


def test_a_declined_answer_is_not_a_missing_one(tmp_path):
    declined = dict(area_rows(ctx_of(v13_case(tmp_path / "a", context=BASE_CONTEXT + [("gender", "prefer_not_to_say", "")])))[0])
    missing = dict(area_rows(ctx_of(v13_case(tmp_path / "b", context=BASE_CONTEXT)))[0])
    assert declined["Geschlecht"] == "möchte nicht antworten" and missing["Geschlecht"] == "keine Angabe"


def test_earlier_sheets_get_no_empty_gender_or_stay_rows(tmp_path):
    a, b = map(dict, area_rows(ctx_of(v13_case(tmp_path, context=BASE_CONTEXT, form=codes.CONTEXT_FORM_V1))))
    assert "Geschlecht" not in a and "Aufenthaltsperspektive" not in b
    a, b = map(dict, area_rows(ctx_of(copy_002(tmp_path / "old"))))  # provisional fields of earlier cases
    assert "Geschlecht" not in a and "Aufenthaltsperspektive" not in b


def test_stay_perspective_is_never_inferred_from_the_migration_context(tmp_path):
    _a, b = map(dict, area_rows(ctx_of(v13_case(tmp_path, context=BASE_CONTEXT + [("migration_context", "study", "")]))))
    assert b["Aufenthaltsperspektive"] == "keine Angabe"


def test_an_unknown_gender_value_stays_as_recorded_with_a_warning(tmp_path):
    case = v13_case(tmp_path, context=BASE_CONTEXT + [("gender", "Mujer", "")])
    assert "context_gender" in codes_of(validate(read_case(case)), "warning")
    assert dict(area_rows(ctx_of(case))[0])["Geschlecht"] == "Mujer"


# ------------------------------------------------------------------------------------------- e-mail (v1.3) ---
def test_email_is_code_7_of_v1_3_only(tmp_path):
    v13 = v13_case(tmp_path / "a")
    edit(v13, "communication.csv", "A01", "communication_forms", "1, 7")
    assert read_case(v13).communication["A01"].forms.values == ("1", "7")
    old = copy_002(tmp_path / "b")
    edit(old, "communication.csv", "A01", "communication_forms", "1, 7")
    assert "invalid_communication_forms" in codes_of(validate(read_case(old)), "error")  # v1: no code 7, never recoded


def test_p3_shows_email_only_when_recorded(tmp_path):
    case = v13_case(tmp_path)
    assert "E-Mail" not in texts(draw("P3", ctx_of(case)))
    edit(case, "communication.csv", "A01", "communication_forms", "5, 7")
    assert "E-Mail" in texts(draw("P3", ctx_of(case)))
    assert [k for k, _ in dict(V1_3.communication_sections())["Asynchron"]] == ["4", "5", "7"]


# ------------------------------------------------------------------------------------- only used categories ---
def test_unused_languages_and_functions_are_left_out_scales_stay(tmp_path):
    case = copy_002(tmp_path)
    rows = read_rows(case, "communication.csv")
    for row in rows:
        row["languages"] = "1"
        row["other_languages"] = ""
        row["language_use"] = ""
    write_rows(case, "communication.csv", rows)
    ctx = ctx_of(case)
    p4 = [t.get_text() for t in draw("P4", ctx).findobj(Text)]
    assert "Spanisch" in p4 and "Portugiesisch" not in p4 and "Deutsch" not in p4 and "Englisch" not in p4
    assert "Sonstiges" not in texts(draw("P5", ctx)) or any("5" in (c.functions.values or ()) for c in ctx.case.contacts)
    p1 = texts(draw("P1", ctx))
    for step in ("1 · sehr nah", "1,5", "2,5", "3,5", "4 · außerhalb der Kreise"):  # ordinal steps stay, used or not
        assert step in p1


def test_areas_without_contacts_get_no_column_and_colours_stay(tmp_path):
    case = copy_002(tmp_path)
    for row in read_rows(case, "contacts.csv"):
        if row["residence_country_iso3"] not in ("DEU",):
            edit(case, "contacts.csv", row["contact_id"], "residence_country_iso3", "")
    ctx = ctx_of(case)
    present = {ctx.derived.area(c) for c in ctx.resolved()}
    assert Area.EUROPE_OTHER not in present and Area.OUTSIDE_EUROPE not in present
    assert [a for a, _ in area_columns(ctx.scheme, present)] == [Area.MARBURG, Area.MITTELHESSEN, Area.GERMANY_OTHER]
    assert len(area_columns(ctx.scheme)) == 5  # without a case filter: the fixed order of all five
    p1 = texts(draw("P1", ctx))
    assert "Europas" not in p1 and "übriges\nEuropa" not in p1 and "Marburg und Mittelhessen" in p1
    assert ctx.unresolved() and "Wohnort nicht zuordenbar" in p1  # unresolved contacts are named, never dropped
    assert V1.drop_empty and RELATION_COLORS["3"] == "#009E73"  # fixed colours, independent of what occurs


# --------------------------------------------------------------------------------------- shared meeting places ---
def meeting_case(base):
    """C03 (work group) meets in Marburg; A18 (living in Frankfurt) is added to it. C05 has no meeting place."""
    case = copy_002(base)
    rows = read_rows(case, "groups.csv")
    for row in rows:
        row.update({"meeting_place": "", "meeting_country_iso3": "", "meeting_setting": "", "meeting_basis": ""})
        if row["group_id"] == "C03":
            row.update({"label": "Arbeitsgruppe – Universität", "meeting_place": "Marburg", "meeting_country_iso3": "DEU",
                        "meeting_setting": "Universität", "meeting_basis": "Tabelle C, Bezeichnung (synthetisch)"})
    write_rows(case, "groups.csv", rows, GROUP_HEADER)
    members = read_rows(case, "group_memberships.csv")
    write_rows(case, "group_memberships.csv", members + [{"group_id": "C03", "contact_id": "A18"}])
    return case


def test_meeting_place_is_kept_apart_from_residence(tmp_path):
    ctx = ctx_of(meeting_case(tmp_path))
    c03 = next(g for g in ctx.case.groups if g.id == "C03")
    assert c03.label == "Arbeitsgruppe – Universität" and c03.meeting.place == "Marburg"
    assert ctx.derived.meeting["C03"].area is Area.MARBURG
    assert ctx.derived.area("A18") is Area.GERMANY_OTHER  # residence unchanged: Frankfurt stays Frankfurt
    assert all(g.meeting is None for g in ctx.case.groups if g.id != "C03")  # no invented meeting place


def test_g5_includes_a_group_by_its_local_meeting_place_and_marks_who_lives_elsewhere(tmp_path):
    ctx = ctx_of(meeting_case(tmp_path))
    assert meeting_local_groups(ctx) == ["C03"]
    local = local_context(ctx)
    assert "A18" in local.case.contact_ids and ("C03", "A18") in {(g, c) for g, c, _r in local.case.memberships}
    assert local.derived.area("A18") is Area.GERMANY_OTHER
    details = g5_details(ctx)
    assert details["shown_residing_outside"] == ["A18"] and details["groups_local_by_meeting_place"] == ["C03"]
    figure = draw("G5", ctx)
    shown = texts(figure)
    assert "Begegnungsort Marburg" in shown and "Gruppe mit lokalem Begegnungsort" in shown
    assert "wohnt außerhalb von Marburg und Mittelhessen" in shown
    assert [p.get_gid() for p in figure.axes[0].patches if (p.get_gid() or "").startswith("outside-")] == ["outside-A18"]


def test_without_meeting_places_g5_stays_residence_based(tmp_path):
    ctx = ctx_of(copy_002(tmp_path))
    assert meeting_local_groups(ctx) == [] and g5_details(ctx)["shown_residing_outside"] == []
    assert "Begegnungsort" not in texts(draw("G5", ctx))


def test_g3_names_the_recorded_meeting_place_g2_does_not_move_anyone(tmp_path):
    ctx = ctx_of(meeting_case(tmp_path))
    assert "C03 · Arbeitsgruppe – Universität (6) · Begegnungsort Marburg" in texts(draw("G3", ctx))
    assert "Begegnungsort" not in texts(draw("G2", ctx))


def test_meeting_place_needs_country_and_basis(tmp_path):
    case = meeting_case(tmp_path)
    edit(case, "groups.csv", "C03", "meeting_country_iso3", "", key="group_id")
    edit(case, "groups.csv", "C03", "meeting_basis", "", key="group_id")
    found = codes_of(validate(read_case(case)), "warning")
    assert {"meeting_place_country", "meeting_place_basis"} <= found


# ----------------------------------------------------------------------------------- place check (intake) ---
@pytest.mark.parametrize("place, iso, status", [
    ("de viaje", "PER", "travel"), ("sin residencia fija", "", "no_fixed_residence"), ("no se sabe", "ECU", "unknown"),
    ("Nähe München", "DEU", "region"), ("", "ITA", "country_only"), ("Quito", "ECU", "place"), ("Bremen", "", "no_country"),
])
def test_residence_statements_are_told_apart(place, iso, status):
    assert residence_status(place, iso) == status


def test_no_residence_statement_is_placed_by_its_country():
    assert classify("de viaje", "PER").area is Area.UNRESOLVED and classify("no se sabe", "ECU").area is Area.UNRESOLVED
    assert classify("", "ITA").area is Area.EUROPE_OTHER  # a known country without place stays a country


def test_place_inventory_reuses_reports_and_documents(tmp_path):
    gazetteer = tmp_path / "gazetteer.csv"
    gazetteer.write_text("place;country_iso3;lat;lon;basis;group_with\nMarburg;DEU;50.81;8.77;Test;\n", encoding="utf-8")
    documented = tmp_path / "places_open.csv"
    documented.write_text("place;country_iso3;reason;checked\nOrt X;DEU;nicht eindeutig;0000-01-01\n", encoding="utf-8")
    entries = {(e["place"], e["country_iso3"]): e for e in place_inventory(gazetteer, [
        ("Marburg", "DEU"), ("marburg", "DEU"), ("Kleinort", "DEU"), ("Neustadt", "DEU"), ("Ort X", "DEU"), ("Nähe Marburg", "DEU"),
        ("de viaje", ""), ("", "ITA")], documented)}
    assert len(entries) == 7  # deduplicated, no case reference
    assert entries[("Marburg", "DEU")]["in_directory"] and entries[("Kleinort", "DEU")]["status"] == "place"
    assert not entries[("Kleinort", "DEU")]["in_directory"]  # to research
    assert entries[("Neustadt", "DEU")]["status"] == "ambiguous" and entries[("Ort X", "DEU")]["status"] == "researched"
    assert entries[("Nähe Marburg", "DEU")]["status"] == "region" and entries[("de viaje", "")]["status"] == "travel"
