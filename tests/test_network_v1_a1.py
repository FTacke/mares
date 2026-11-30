"""A1 context profile: only the context sheet, version-aware fields and confidence scale, no negatives from empty cells,
automatic drawing or skipping -- on synthetic variants of case 002 (year 0000)."""

from __future__ import annotations

import json

from matplotlib.text import Text

from mares.network_v0.figures.style import rc
from mares.network_v1 import codes
from mares.network_v1.case import read_case
from mares.network_v1.figures import FIGURES, render
from mares.network_v1.figures.base import Context, scheme_for
from mares.network_v1.figures.context_profile import (
    area_rows, confidence_display, date_text, a1, a1_missing, language_profile,
)
from mares.network_v1.validate import validate
from network_v1_fixtures import copy_002, set_metadata, write_rows

FORM_V1_ROWS = [
    ("age", "29"), ("grew_up_country", "COL"), ("grew_up_place", "Ort A"), ("germany_since", "0000-10"),
    ("migration_context", "study"), ("migration_context", "other"), ("residence_place", "Ort B"), ("residence_country", "DEU"),
    ("residence_since", "0000-02-01"), ("occupation", "study"), ("occupation", "paid_work"), ("housing", "partner"),
    ("marburg_relation", "study"), ("daily_languages", "1"), ("daily_languages", "2"),
    ("language_use:family_partner", "1"), ("language_use:friends", "1"), ("language_use:friends", "2"),
    ("language_use:everyday_institutions", "2"), ("language_confidence:1", "muy seguro"), ("language_confidence:2", "poco seguro"),
    ("language_confidence:4", "ni seguro ni inseguro"), ("language_confidence:3", "no lo uso"),
    ("interviewer_note", "Notiz-Xq nicht zeigen"), ("source_note", "Ergänzung Yq"),
]


def form_v1_case(base, rows=FORM_V1_ROWS):
    case = copy_002(base)
    meta = json.loads((case / "data" / "metadata.json").read_text(encoding="utf-8"))
    set_metadata(case, survey={**meta["survey"], "instrument_version": codes.INSTRUMENT_V1_2,
                               "context_form_version": "INS-kontextbogen@v1", "survey_date": "0000-11-19"})
    groups = (case / "data" / "groups.csv").read_text(encoding="utf-8").splitlines()
    fixed = [groups[0]] + [";".join(p if i != 3 else str(min(int(p), 3)) if p.isdigit() else p for i, p in enumerate(line.split(";")))
                           for line in groups[1:]]
    (case / "data" / "groups.csv").write_text("\n".join(fixed) + "\n", encoding="utf-8")
    write_rows(case, "context.csv", [{"field": f, "value": v, "comment": ""} for f, v in rows], ["field", "value", "comment"])
    return case


def ctx_of(case):
    c = read_case(case)
    return Context(c, validate(c).derived, None, scheme_for(c))


def texts_of(ctx):
    with rc():
        return " ".join(t.get_text() for t in a1(ctx).findobj(Text))


def test_a1_is_registered_first_and_skips_without_context(tmp_path):
    assert FIGURES[0].code == "A1" and FIGURES[0].absent == "skipped"
    case = copy_002(tmp_path)
    write_rows(case, "context.csv", [], ["field", "value", "comment"])
    entries = render(ctx_of(case), tmp_path / "out")
    a1_entry = next(e for e in entries if e["code"] == "A1")
    assert a1_entry["status"] == "skipped" and a1_entry["reason"] == "kein Kontextbogen erfasst"
    assert not list((tmp_path / "out").glob("*_A1_*"))


def test_form_v1_areas_with_labels_dates_and_multiple_answers(tmp_path):
    ctx = ctx_of(form_v1_case(tmp_path))
    a, b = map(dict, area_rows(ctx))
    assert a["Alter"] == "29 Jahre" and a["Aufgewachsen in"] == "Ort A, COL"  # without basemap the ISO code, never a guess
    assert a["In Deutschland seit"] == "10/0000" and a["Migrationskontext"] == "Studium · Sonstiges"
    assert b["Am Wohnort seit"] == "01.02.0000" and b["Tätigkeit"] == "Studium · Erwerbsarbeit"
    assert "Aufenthaltsdauer" not in a and "Herkunft (Land)" not in a  # provisional fields are no gaps of sheet v1
    assert "Aufenthaltsperspektive" not in b  # not recorded by sheet v1: left out, not 'keine Angabe'
    assert date_text("0000") == "0000" and date_text("unbekannt") == "unbekannt"


def test_a_missing_field_of_the_version_is_keine_angabe(tmp_path):
    rows = [r for r in FORM_V1_ROWS if r[0] != "housing"]
    _, b = area_rows(ctx_of(form_v1_case(tmp_path, rows)))
    assert dict(b)["Wohnsituation"] == "keine Angabe"


def test_no_migration_is_constructed_for_someone_who_grew_up_in_germany(tmp_path):
    rows = [r for r in FORM_V1_ROWS if r[0] not in ("germany_since", "migration_context", "grew_up_country")] + [("grew_up_country", "DEU")]
    a, _ = area_rows(ctx_of(form_v1_case(tmp_path, rows)))
    assert "In Deutschland seit" not in dict(a) and "Migrationskontext" not in dict(a)


def test_language_matrix_keeps_marks_confidence_and_not_used_apart(tmp_path):
    ctx = ctx_of(form_v1_case(tmp_path))
    daily, domains, marked, confidence, rows, names = language_profile(ctx)
    assert daily == ["Spanisch", "Deutsch"]
    assert domains == ["family_partner", "friends", "study_work", "everyday_institutions"]  # the four areas of the sheet always
    assert [names[k] for k in rows] == ["Spanisch", "Deutsch", "Englisch", "Portugiesisch"]
    assert marked["spanisch"] == {"family_partner", "friends"} and marked["deutsch"] == {"friends", "everyday_institutions"}
    assert "portugiesisch" not in marked  # confidence only: no mark invented, the row stays
    assert confidence_display(ctx, confidence["spanisch"]) == (1, "sehr sicher")
    assert confidence_display(ctx, confidence["deutsch"]) == (4, "wenig sicher")
    assert confidence_display(ctx, confidence["englisch"]) == (None, "nicht verwendet")  # not the lowest step
    assert confidence_display(ctx, None) == (None, "keine Angabe")


def test_provisional_fields_of_earlier_cases_keep_their_text(tmp_path):
    ctx = ctx_of(copy_002(tmp_path))  # case 002: provisional fields, confidence as free text
    a, b = map(dict, area_rows(ctx))
    assert a["Herkunft (Land)"] == "COL" and a["Aufenthaltsdauer"] == "4 Jahre" and "Aufgewachsen in" not in a
    _daily, domains, _m, confidence, rows, _n = language_profile(ctx)
    assert domains == ["familie", "partnerschaft", "arbeit", "behoerden"]
    assert confidence_display(ctx, confidence["deutsch"]) == (None, "eher sicher")  # no scale invented for free text
    assert confidence_display(ctx, confidence["spanisch"]) == (None, "sehr sicher")


def test_a1_shows_only_the_context_sheet(tmp_path):
    ctx = ctx_of(form_v1_case(tmp_path))
    with rc():
        figure = a1(ctx)
    texts = " ".join(t.get_text() for t in figure.findobj(Text))
    assert "Kontextprofil" in texts and "Notiz-Xq" not in texts and "Ergänzung Yq" in texts
    assert "Kontakte" not in texts and "A01" not in texts and "C01" not in texts  # no network data
    assert "MARES · network_v1 · Netzwerktabelle v1.2 · Kontextbogen v1 · Erhebung 19.11.0000" in texts
    cells = [p.get_gid() for p in figure.axes[0].patches if (p.get_gid() or "").startswith("cell-")]
    assert "cell-spanisch-family_partner-on" in cells and "cell-portugiesisch-friends-off" in cells
    dots = [p for p in figure.axes[0].patches if p.get_gid() == "scale-on"]
    assert len(dots) == 3  # Spanish, German, Portuguese; 'nicht verwendet' has no step


def test_many_free_areas_stay_on_the_page(tmp_path):
    rows = [(f"language_use:bereich{i}", "Spanisch") for i in range(9)] + [("daily_languages", "Spanisch")]
    case = copy_002(tmp_path)
    write_rows(case, "context.csv", [{"field": f, "value": v, "comment": ""} for f, v in rows], ["field", "value", "comment"])
    ctx = ctx_of(case)
    assert a1_missing(ctx) is None
    with rc():
        figure = a1(ctx)
    width = figure.axes[0].get_xlim()[1]
    assert all(p.get_x() + p.get_width() <= width for p in figure.axes[0].patches if (p.get_gid() or "").startswith("cell-"))
