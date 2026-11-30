"""A1 -- context profile: what the context sheet says about the interviewed person, next to the network figures.

Three areas: A origin and migration, B current living situation, C linguistic self-profile (everyday languages, a matrix
languages x areas of life, subjective language confidence). Only the context sheet (``context.csv``) is read -- never the
contacts, groups, languages of contacts or module D.

Rules:

* **Versions.** The printed context sheet v1 (``survey.context_form_version: INS-kontextbogen@v1``) has a fixed set of
  fields and a five-step confidence scale; earlier cases have the provisional fields (``origin_country``,
  ``stay_duration`` ...) and confidence as free text. A field the version does not have is never shown as a gap; a field
  of the version without a value is ``keine Angabe``.
* **Values as recorded.** Codes of the sheet get a German label (display only); anything unknown is shown as recorded.
  Dates keep their precision (year, month/year, full date).
* **No negatives from empty cells.** An unmarked area of life is a neutral cell; ``nicht verwendet`` is a statement of
  its own, never the lowest confidence step. A language with a confidence answer but not marked as everyday language
  keeps both answers.
* **No network data** and no interviewer notes; the footer names version and survey date, not the number of contacts.
"""

from __future__ import annotations

import re

from matplotlib.patches import FancyBboxPatch

from .. import codes
from .base import (
    FOOT_PT, HEAT, INK, LABEL_PT, MISSING_LABEL, MUTED, NOTE_PT, Context, ordinal_dots, page,
)
from .local_contexts import wrap

CONTEXT_FORM_V1, CONTEXT_FORM_V1_3 = codes.CONTEXT_FORM_V1, codes.CONTEXT_FORM_V1_3
A1_W = 11.5
COL_GAP = 0.5
LABEL_W = 1.75  # label column of areas A and B
ROW_H = 0.2
SECTION_TITLE_H = 0.34
CELL_W, CELL_H = 1.25, 0.3
LANG_LABEL_W = 1.6
MARKED = HEAT
CELL_RIM = "#C9D1D9"

# Fields of the printed context sheet v1 (a missing value there is 'keine Angabe'); the provisional fields of earlier cases.
FORM_V1_FIELDS = frozenset({"age", "grew_up_country", "grew_up_place", "germany_since", "migration_context", "residence_place",
                            "residence_country", "residence_since", "occupation", "housing", "marburg_relation", "daily_languages"})
FORM_V1_3_EXTRA = frozenset({"gender", "stay_perspective"})  # asked from the v1.3 revision on: missing there = 'keine Angabe'
PROVISIONAL_FIELDS = frozenset({"origin_country", "age", "stay_duration", "migration_context", "residence_place", "marburg_relation",
                                "occupation", "housing", "daily_languages"})

# German labels of the option codes of context sheet v1 (display only; unknown values stay as recorded).
OPTION_LABELS = {
    "migration_context": {"study": "Studium", "work": "Arbeit", "partner_family": "Partnerschaft / Familie", "refuge": "Flucht",
                          "other": "Sonstiges"},
    "marburg_relation": {"residence": "Wohnort", "study": "Studium", "work": "Arbeit", "personal_ties": "persönliche Beziehungen",
                         "regular_presence": "regelmäßige Anwesenheit"},
    "occupation": {"study": "Studium", "paid_work": "Erwerbsarbeit", "language_course_or_training": "Sprachkurs / Ausbildung",
                   "job_search": "Arbeitssuche", "other": "Sonstiges"},
    "housing": {"alone": "allein", "partner": "mit Partner:in", "children": "mit Kind(ern)", "family": "mit Familie",
                "shared_flat": "Wohngemeinschaft", "other": "Sonstiges"},
}
DOMAIN_LABELS = {"family_partner": "Familie /\nPartnerschaft", "friends": "Freundschaften", "study_work": "Studium /\nArbeit",
                 "everyday_institutions": "Alltag /\nInstitutionen", "digital_transnational": "digital /\ntransnational"}
DOMAIN_ORDER = tuple(DOMAIN_LABELS)
LANGUAGE_NAMES = {"french": "Französisch", "italian": "Italienisch", "russian": "Russisch", "arabic": "Arabisch", "turkish": "Türkisch"}
# Confidence of context sheet v1: label -> step (1 sehr sicher ... 5 sehr unsicher); 'not used' is no step.
CONFIDENCE_STEPS = {
    "muy seguro": 1, "muy segura": 1, "sehr sicher": 1,
    "bastante seguro": 2, "bastante segura": 2, "ziemlich sicher": 2,
    "ni seguro ni inseguro": 3, "ni segura ni insegura": 3, "weder sicher noch unsicher": 3,
    "poco seguro": 4, "poco segura": 4, "wenig sicher": 4,
    "muy inseguro": 5, "muy insegura": 5, "sehr unsicher": 5,
}
STEP_LABELS = {1: "sehr sicher", 2: "ziemlich sicher", 3: "weder sicher noch unsicher", 4: "wenig sicher", 5: "sehr unsicher"}
NOT_USED = frozenset({"no la uso", "no lo uso", "no uso", "nicht verwendet", "not used"})


def form_version(ctx: Context) -> str | None:
    """The printed context sheet the case names (v1 or v1.3), or None (provisional fields of earlier cases)."""
    survey = ctx.case.metadata.get("survey") if isinstance(ctx.case.metadata.get("survey"), dict) else {}
    version = survey.get("context_form_version")
    return version if version in (CONTEXT_FORM_V1, CONTEXT_FORM_V1_3) else None


def is_form_v1(ctx: Context) -> bool:
    """A printed context sheet (v1 or its revision v1.3): fixed fields and the five-step confidence scale."""
    return form_version(ctx) is not None


def _values(ctx: Context, name: str) -> list[str]:
    return [v.strip() for f, v, _c, _r in ctx.case.context if f == name and v.strip()]


def _qualified(ctx: Context, base: str) -> list[tuple[str, str]]:
    return [(f.split(":", 1)[1], v.strip()) for f, v, _c, _r in ctx.case.context if f.startswith(base + ":") and v.strip()]


def date_text(value: str) -> str:
    """Keep the precision: 2020 -> 2020, 2024-10 -> 10/2024, 2026-09-01 -> 01.09.2026; anything else as recorded."""
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value):
        return f"{m[3]}.{m[2]}.{m[1]}"
    if m := re.fullmatch(r"(\d{4})-(\d{2})", value):
        return f"{m[2]}/{m[1]}"
    return value


def country_text(ctx: Context, iso: str) -> str:
    props = ((ctx.geo.countries if ctx.geo else {}) or {}).get(iso.upper(), {}).get("properties", {})
    return props.get("NAME_DE") or iso


def language_name(key: str) -> str:
    key = key.strip()
    if key in codes.LANGUAGES and key != codes.LANGUAGE_OTHER:
        return codes.LANGUAGES[key]
    return LANGUAGE_NAMES.get(key.casefold(), key[:1].upper() + key[1:])


def domain_label(domain: str) -> str:
    """Areas of sheet v1 by their label; a free area of earlier cases as recorded, capitalised."""
    if domain in DOMAIN_LABELS:
        return DOMAIN_LABELS[domain]
    text = domain.replace("_", " ")
    return text[:1].upper() + text[1:]


def _labelled(field: str, values: list[str]) -> str:
    labels = OPTION_LABELS.get(field, {})
    return " · ".join(labels.get(v, v) for v in values)


# ------------------------------------------------------------------------------------------------ areas A, B ---
def area_rows(ctx: Context) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(label, text) rows of area A and B. A field of the case's sheet version without a value is 'keine Angabe'; a field
    the version does not have is left out."""
    fields = (FORM_V1_FIELDS | FORM_V1_3_EXTRA if form_version(ctx) == CONTEXT_FORM_V1_3 else FORM_V1_FIELDS) if is_form_v1(ctx)         else PROVISIONAL_FIELDS
    one = lambda name: (_values(ctx, name) or [""])[0]  # noqa: E731

    def row(rows, label, name, text):
        if text:
            rows.append((label, text))
        elif name in fields:
            rows.append((label, MISSING_LABEL))

    a: list[tuple[str, str]] = []
    row(a, "Alter", "age", f"{one('age')} Jahre" if one("age").isdigit() else one("age"))
    row(a, "Geschlecht", "gender", gender_text(ctx))
    grew = ", ".join(x for x in (one("grew_up_place"), country_text(ctx, one("grew_up_country")) if one("grew_up_country") else "") if x)
    if "grew_up_country" in fields or grew:
        row(a, "Aufgewachsen in", "grew_up_country", grew)
    if one("origin_country") or "origin_country" in fields:
        row(a, "Herkunft (Land)", "origin_country", country_text(ctx, one("origin_country")) if one("origin_country") else "")
    grew_in_germany = one("grew_up_country").upper() == "DEU"
    if not (grew_in_germany and not one("germany_since")):  # no migration constructed for someone who grew up in Germany
        row(a, "In Deutschland seit", "germany_since", date_text(one("germany_since")))
    row(a, "Aufenthaltsdauer", "stay_duration", one("stay_duration"))
    if not (grew_in_germany and not _values(ctx, "migration_context")):
        row(a, "Migrationskontext", "migration_context", _labelled("migration_context", _values(ctx, "migration_context")))

    b: list[tuple[str, str]] = []
    place, country = one("residence_place"), one("residence_country")
    row(b, "Wohnort", "residence_place", ", ".join(x for x in (place, country_text(ctx, country) if country else "") if x))
    row(b, "Am Wohnort seit", "residence_since", date_text(one("residence_since")))
    row(b, "Tätigkeit", "occupation", _labelled("occupation", _values(ctx, "occupation")))
    row(b, "Wohnsituation", "housing", _labelled("housing", _values(ctx, "housing")))
    row(b, "Bezug zu Marburg\nund Umgebung", "marburg_relation", _labelled("marburg_relation", _values(ctx, "marburg_relation")))
    row(b, "Aufenthaltsperspektive", "stay_perspective", stay_text(ctx))  # sheet v1.3, or as recorded on an earlier sheet
    return a, b


def _with_comment(ctx: Context, name: str, labels: dict[str, str]) -> str:
    """The coded answer as its German label (or as recorded), with the free text of its comment (e.g. 'Otro: …')."""
    for f, v, comment, _r in ctx.case.context:
        if f == name and v.strip():
            text = labels.get(v.strip(), v.strip())
            return f"{text} ({comment.strip()})" if comment.strip() else text
    return ""


def gender_text(ctx: Context) -> str:
    """Self-identification as recorded; 'möchte nicht antworten' is an answer, a missing row is no answer."""
    return _with_comment(ctx, "gender", codes.GENDER)


def stay_text(ctx: Context) -> str:
    """Personal plans for the stay in Germany, never a legal status and never inferred (e.g. from the migration context)."""
    return _with_comment(ctx, "stay_perspective", codes.STAY_PERSPECTIVE)


# ------------------------------------------------------------------------------------------------ area C ---
def language_profile(ctx: Context) -> tuple[list[str], list[str], dict[str, set[str]], dict[str, str], list[str], dict[str, str]]:
    """Everyday languages, domains (columns), marked domains per language, confidence answer per language, row order and
    display name per language key.
    Languages are matched by name (codes of sheet v1 and names of earlier cases alike); nothing is inferred."""
    def key(text: str) -> str:
        return language_name(text).casefold()

    names: dict[str, str] = {}
    order: list[str] = []

    def see(text: str) -> str:
        k = key(text)
        if k not in names:
            names[k] = language_name(text)
            order.append(k)
        return k

    daily = [see(v) for v in _values(ctx, "daily_languages")]
    marked: dict[str, set[str]] = {}
    domains: list[str] = []
    for domain, value in _qualified(ctx, "language_use"):
        if domain not in domains:
            domains.append(domain)
        for lang in (part for part in re.split(r"\s*,\s*", value) if part):
            marked.setdefault(see(lang), set()).add(domain)
    confidence = {see(lang): value for lang, value in _qualified(ctx, "language_confidence")}
    if is_form_v1(ctx):  # the four areas of the printed sheet always stand; further recorded areas follow
        domains = [d for d in DOMAIN_ORDER[:4]] + [d for d in domains if d not in DOMAIN_ORDER[:4]]
    code_rank = {codes.LANGUAGES[c].casefold(): i for i, c in enumerate(codes.LANGUAGES)}
    rows = sorted(order, key=lambda k: (code_rank.get(k, 99), order.index(k)))
    return [names[k] for k in daily], domains, marked, confidence, rows, names


def confidence_display(ctx: Context, answer: str | None) -> tuple[int | None, str]:
    """(step or None, text). Steps only for the five labels of sheet v1; other answers as recorded."""
    if not answer:
        return None, MISSING_LABEL
    low = answer.strip().casefold()
    if low in NOT_USED:
        return None, "nicht verwendet"
    step = CONFIDENCE_STEPS.get(low) if is_form_v1(ctx) else None
    return (step, STEP_LABELS[step]) if step else (None, answer.strip())


# ------------------------------------------------------------------------------------------------ figure ---
def _footer(ctx: Context) -> str:
    survey = ctx.case.metadata.get("survey") if isinstance(ctx.case.metadata.get("survey"), dict) else {}
    parts = [f"MARES · {ctx.scheme.version}"]
    if ctx.case.instrument is not codes.V1:
        parts.append(f"Netzwerktabelle {ctx.case.instrument.version.split('@')[1]}")
    form = form_version(ctx)
    parts.append(f"Kontextbogen {form.split('@')[1]}" if form else "Kontextbogen (vorläufige Felder)")
    if survey.get("survey_date"):
        parts.append(f"Erhebung {date_text(str(survey['survey_date']))}")
    return " · ".join(parts)


def _wrapped_rows(rows: list[tuple[str, str]], width: float) -> list[tuple[str, list[str]]]:
    return [(label, wrap(text, width - LABEL_W, NOTE_PT + 0.6)) for label, text in rows]


def _rows_height(rows: list[tuple[str, list[str]]]) -> float:
    return sum(max(len(lines), label.count("\n") + 1) * ROW_H + 0.08 for label, lines in rows)


def _section_title(ax, x: float, y: float, w: float, text: str) -> float:
    ax.text(x, y, text, fontsize=LABEL_PT + 1, fontweight="bold", color=INK, ha="left", va="top")
    ax.plot([x, x + w], [y - 0.26, y - 0.26], color="#D5DBE1", linewidth=0.8)
    return y - SECTION_TITLE_H


def _draw_rows(ax, x: float, y: float, rows: list[tuple[str, list[str]]]) -> None:
    for label, lines in rows:
        ax.text(x, y, label, fontsize=NOTE_PT + 0.6, color=MUTED, ha="left", va="top", linespacing=1.15)
        for i, line in enumerate(lines):
            missing = line == MISSING_LABEL
            ax.text(x + LABEL_W, y - i * ROW_H, line, fontsize=NOTE_PT + 0.6, color=MUTED if missing else INK,
                    style="italic" if missing else "normal", ha="left", va="top")
        y -= max(len(lines), label.count("\n") + 1) * ROW_H + 0.08


def a1(ctx: Context):
    half = (A1_W - COL_GAP) / 2
    a, b = area_rows(ctx)
    wa, wb = _wrapped_rows(a, half), _wrapped_rows(b, half)
    notes = _values(ctx, "source_note")
    note_lines = wrap("Ergänzungen auf dem Bogen: " + " · ".join(notes), A1_W, FOOT_PT + 0.5) if notes else []
    daily, domains, marked, confidence, rows, names = language_profile(ctx)
    top_h = SECTION_TITLE_H + max(_rows_height(wa), _rows_height(wb)) + len(note_lines) * 0.17 + 0.25
    lang_h = SECTION_TITLE_H + 0.3 + (0.6 + len(rows) * (CELL_H + 0.06) if rows else 0.3)
    height = top_h + lang_h
    uses_scale = any(confidence_display(ctx, confidence.get(k))[0] for k in rows)
    sections = []
    entries = []
    if rows and domains:
        entries += [("area", "Lebensbereich markiert", {"facecolor": MARKED, "edgecolor": "none"}),
                    ("area", "nicht markiert (keine Verneinung)", {"facecolor": "#FFFFFF", "edgecolor": CELL_RIM, "linewidth": 0.6})]
    if uses_scale:
        entries.append(("scale", "Sprachsicherheit (Selbsteinschätzung): 1 sehr sicher – 5 sehr unsicher", ("2", 5)))
    if entries:
        sections.append((None, entries))
    p = page(ctx, "A1", main_w=A1_W, main_h=height, legend="bottom", sections=sections, footer=_footer(ctx))
    ax = p.main
    y = height - 0.02
    ya = _section_title(ax, 0, y, half, "A · Herkunft und Migration")
    _draw_rows(ax, 0, ya, wa)
    yb = _section_title(ax, half + COL_GAP, y, half, "B · Gegenwärtige Lebenssituation")
    _draw_rows(ax, half + COL_GAP, yb, wb)
    yn = height - top_h + 0.12 + len(note_lines) * 0.17
    for line in note_lines:
        ax.text(0, yn, line, fontsize=FOOT_PT + 0.5, color=MUTED, ha="left", va="top")
        yn -= 0.17
    y = _section_title(ax, 0, height - top_h, A1_W, "C · Sprachliches Selbstprofil")
    ax.text(0, y, "Alltagssprachen:", fontsize=NOTE_PT + 0.6, color=MUTED, ha="left", va="top")
    ax.text(LANG_LABEL_W, y, " · ".join(daily) if daily else MISSING_LABEL, fontsize=NOTE_PT + 1, ha="left", va="top",
            color=INK if daily else MUTED, fontweight="bold" if daily else "normal", style="normal" if daily else "italic")
    y -= 0.3
    if not rows:
        return p.figure
    cell_w = min(CELL_W, (A1_W - LANG_LABEL_W - 3.4) / max(len(domains), 1))  # many areas: narrower cells, never off the page
    x_conf = LANG_LABEL_W + len(domains) * cell_w + 0.35
    ax.text(0, y - 0.38, "Sprache", fontsize=NOTE_PT + 0.2, color=MUTED, ha="left", va="bottom")
    for i, d in enumerate(domains):
        ax.text(LANG_LABEL_W + i * cell_w + cell_w / 2, y - 0.38, domain_label(d), fontsize=NOTE_PT + 0.2,
                color=MUTED, ha="center", va="bottom", linespacing=1.1)
    ax.text(x_conf, y - 0.38, "Subjektive Sprachsicherheit", fontsize=NOTE_PT + 0.2, color=MUTED, ha="left", va="bottom")
    y -= 0.6
    for k in rows:
        cy = y - CELL_H / 2
        ax.text(0, cy, names[k], fontsize=NOTE_PT + 1, color=INK, ha="left", va="center", fontweight="bold")
        for i, d in enumerate(domains):
            on = d in marked.get(k, set())
            cell = FancyBboxPatch((LANG_LABEL_W + i * cell_w + 0.08, y - CELL_H), cell_w - 0.16, CELL_H,
                                  boxstyle="round,pad=0,rounding_size=0.05", facecolor=MARKED if on else "#FFFFFF",
                                  edgecolor="none" if on else CELL_RIM, linewidth=0.6)
            cell.set_gid(f"cell-{k}-{d}-{'on' if on else 'off'}")
            ax.add_patch(cell)
        step, text = confidence_display(ctx, confidence.get(k))
        x = x_conf
        if step:
            x += ordinal_dots(ax, x, cy, str(step), 5) + 0.12
        ax.text(x, cy, text, fontsize=NOTE_PT + 0.6, color=INK if step or text not in (MISSING_LABEL,) else MUTED,
                style="italic" if text in (MISSING_LABEL, "nicht verwendet") else "normal", ha="left", va="center")
        y -= CELL_H + 0.06
    return p.figure


def a1_missing(ctx: Context) -> str | None:
    return None if ctx.case.context else "kein Kontextbogen erfasst"
