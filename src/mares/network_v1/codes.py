"""The coding rules of the network_v1 survey: code lists, missing-value markers and how one cell is read.

Every cell is read into a :class:`Cell`: the raw text is kept, and next to it either the parsed value(s) or the
reason why there is none. Five states are kept apart and never collapse into each other:

* a recorded value                                    -- ``Cell.values``
* ``NS`` unknown (the respondent does not know)      -- ``Missing.UNKNOWN``
* ``KA`` no answer                                    -- ``Missing.NO_ANSWER``
* ``NA`` not applicable                               -- ``Missing.NOT_APPLICABLE``
* an empty cell: not collected (or not entered)       -- ``Missing.NOT_COLLECTED``

A missing value is never ``0``. The one rule-conform empty cell (language use with exactly one language) is
decided where the languages are known (:mod:`.validate`), not here.

Multiple codes in one cell are separated by ``,`` or ``;`` (``1, 3`` or ``1;3``). Closeness is a single value, so a
comma there is a decimal comma (``2,5``). ``|`` is the separator of the v0 package format and is rejected.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field


class Missing(enum.Enum):
    UNKNOWN = "NS"
    NO_ANSWER = "KA"
    NOT_APPLICABLE = "NA"
    NOT_COLLECTED = ""


MARKERS = {m.value: m for m in Missing if m.value}
MISSING_LABELS = {
    Missing.UNKNOWN: "weiß nicht (NS)",
    Missing.NO_ANSWER: "keine Antwort (KA)",
    Missing.NOT_APPLICABLE: "nicht anwendbar (NA)",
    Missing.NOT_COLLECTED: "nicht erhoben",
}

# The code lists and their German labels follow the coding key of the final survey sheet
# (templates/network_v1/05_MARES_Netzwerk_Tabelle_v1.pdf, page 6); figures use these labels.

# ---------------------------------------------------------------- table A: contacts and relations -------------
CLOSENESS = {
    1.0: "sehr nah",
    1.5: "zwischen sehr nah und nah",
    2.0: "nah",
    2.5: "zwischen nah und weniger nah",
    3.0: "weniger nah",
    3.5: "zwischen weniger nah und außerhalb",
    4.0: "außerhalb der Kreise",
}
CLOSENESS_LEVELS = tuple(sorted(CLOSENESS))  # 1 = very close ... 4 = outside the circles
# The sheet allows an intermediate value written as a range: 1–2 = 1,5 · 2–3 = 2,5 · 3–4 = 3,5.
CLOSENESS_RANGES = {(1, 2): 1.5, (2, 3): 2.5, (3, 4): 3.5}

RELATION_TYPE = {
    "1": "Familie",
    "2": "Partner:in",
    "3": "Freund:in",
    "4": "Bekannte:r",
    "5": "Professionell / institutionell",
    "6": "Sonstige Beziehung",
}
CONTACT_FREQUENCY = {
    "1": "(Fast) täglich",
    "2": "Wöchentlich",
    "3": "Mehrmals monatlich",
    "4": "Etwa monatlich",
    "5": "Wenige Male/Jahr oder seltener",
}
FUNCTIONS = {
    "1": "Persönlicher Rückhalt / Rat",
    "2": "Gemeinsame Aktivitäten / Gespräche",
    "3": "Praktische Hilfe im Alltag",
    "4": "Sprachliche Hilfe / Übersetzung",
    "5": "Sonstiges",
    "0": "Nichts davon",
}
FUNCTION_NONE = "0"  # exclusive: never combined with another function
FUNCTION_OTHER = "5"  # to be explained (comment)

# ---------------------------------------------------------------- table B: communication and languages --------
COMMUNICATION_FORMS = {
    "1": "Persönlich",
    "2": "Videoanruf",
    "3": "Telefonat",
    "4": "Sprachnachrichten",
    "5": "Textnachrichten / Chat",
    "6": "Sonstiges",
}
COMMUNICATION_OTHER = "6"  # to be explained (comment)
LANGUAGES = {
    "1": "Spanisch",
    "2": "Deutsch",
    "3": "Englisch",
    "4": "Portugiesisch",
    "5": "Andere Sprache",
}
LANGUAGE_OTHER = "5"  # to be named: on the sheet in the comment, in the case folder in the column other_languages
LANGUAGE_USE_FLAGS = {"M": "Regelmäßige Mischung", "S": "Nach Situation oder Medium"}

# ---------------------------------------------------------------- table C: groups and connections -------------
GROUP_STATUS = {
    "T": "Todos: alle Personen haben untereinander Kontakt",
    "P": "Parcial: manche Paare, andere nicht",
    "N": "Ninguno: keine Kontakte untereinander",
    "NS": "No sabe: Kenntnis fehlt",
}
BELONGING = {"1": "Sehr stark", "2": "Stark", "3": "Mittel", "4": "Wenig", "5": "Überhaupt nicht"}
CONNECTION = {"1": "Kontakt bestätigt", "0": "Kein Kontakt bestätigt", "?": "Unklar oder nicht erhoben"}

# ---------------------------------------------------------------- instrument versions -------------------------
# The sheet exists in three versions. A case names its version in ``metadata.survey.instrument_version``; every
# other value (test cases, older pilots) is read with the v1 rules. Values of one version are never recoded into the
# other: a v1 belonging 3 ('Mittel' on five steps) is not a v1.2 belonging 3 ('Gering' on three steps).
INSTRUMENT_V1 = "INS-netzwerk-tabelle@v1"
INSTRUMENT_V1_2 = "INS-netzwerk-tabelle@v1.2"
# v1.3 (revision decided 2026-11-30): e-mail as communication form 7; the context sheet of the revision records gender
# and the stay perspective; table C may name a shared meeting place of a group. The identifiers are provisional until
# the revised instruments are filed under templates/ (ADR-0031).
INSTRUMENT_V1_3 = "INS-netzwerk-tabelle@v1.3"
CONTEXT_FORM_V1 = "INS-kontextbogen@v1"
CONTEXT_FORM_V1_3 = "INS-kontextbogen@v1.3"

# v1.2: belonging on three steps (stark/mucho · mittel/moderadamente · gering/poco).
BELONGING_V1_2 = {"1": "Stark", "2": "Mittel", "3": "Gering"}
# v1.2: contact frequency with intermediate values 1.5 ... 4.5 -- a decision of the project lead of 2026-11-25 that
# supplements the printed v1.2 sheet (an answer between two steps, e.g. written '2,3' on the sheet, is 2.5).
CONTACT_FREQUENCY_V1_2 = {
    "1": CONTACT_FREQUENCY["1"], "1.5": "zwischen (fast) täglich und wöchentlich",
    "2": CONTACT_FREQUENCY["2"], "2.5": "zwischen wöchentlich und mehrmals monatlich",
    "3": CONTACT_FREQUENCY["3"], "3.5": "zwischen mehrmals monatlich und etwa monatlich",
    "4": CONTACT_FREQUENCY["4"], "4.5": "zwischen etwa monatlich und wenige Male/Jahr",
    "5": CONTACT_FREQUENCY["5"],
}
# v1.2: function 1 names care explicitly (apoyo personal o cuidados); v1 keeps its own wording.
FUNCTIONS_V1_2 = {**FUNCTIONS, "1": "Persönlicher Rückhalt / Fürsorge"}

# v1.3: e-mail as its own communication form; codes 1-6 unchanged. Earlier versions have no code 7 -- an e-mail there is
# at most a free text under 6 'Sonstiges' and is never recoded.
COMMUNICATION_FORMS_V1_3 = {**COMMUNICATION_FORMS, "7": "E-Mail"}

# Context sheet of the v1.3 revision: gender (self-identification) and the stay perspective in Germany (personal plans,
# not a legal status). An explicitly declined answer is a value of its own, never the same as a missing row.
GENDER = {"woman": "Frau", "man": "Mann", "other": "anders", "prefer_not_to_say": "möchte nicht antworten"}
STAY_PERSPECTIVE = {"temporary": "vorübergehend", "long_term": "langfristig / dauerhaft", "undecided": "noch unentschieden"}

# Module D of v1.2 (local encounter spaces): the documented state of the module in ``metadata.module_d_status``.
MODULE_D_STATUS = {
    "reported": "Begegnungsräume genannt",
    "no_contexts_could_be_named": "keine Begegnungsräume konnten genannt werden",
}
# Extent of an explicit group reference of an encounter space: a reference is never expanded to all members.
GROUP_EXTENT = {"full": "vollständig", "partial": "teilweise", "unknown": "Umfang unbekannt"}


@dataclass(frozen=True)
class Instrument:
    """The coding rules that differ between the printed versions of the sheet."""

    version: str
    belonging: dict[str, str]
    contact_frequency: dict[str, str]
    functions: dict[str, str]
    module_d: bool  # table D (local encounter spaces) is part of the sheet
    communication_forms: dict[str, str] = field(default_factory=lambda: COMMUNICATION_FORMS)

    @property
    def intermediate_frequencies(self) -> bool:
        return any("." in k for k in self.contact_frequency)

    @property
    def belonging_levels(self) -> int:
        return len(self.belonging)


V1 = Instrument(INSTRUMENT_V1, BELONGING, CONTACT_FREQUENCY, FUNCTIONS, False)
V1_2 = Instrument(INSTRUMENT_V1_2, BELONGING_V1_2, CONTACT_FREQUENCY_V1_2, FUNCTIONS_V1_2, True)
V1_3 = Instrument(INSTRUMENT_V1_3, BELONGING_V1_2, CONTACT_FREQUENCY_V1_2, FUNCTIONS_V1_2, True, COMMUNICATION_FORMS_V1_3)
INSTRUMENTS = {i.version: i for i in (V1, V1_2, V1_3)}


def instrument_of(metadata: dict) -> Instrument:
    """The version the case names (v1.2, v1.3); anything else keeps the v1 rules (unchanged for all earlier cases)."""
    survey = metadata.get("survey") if isinstance(metadata.get("survey"), dict) else {}
    return INSTRUMENTS.get(survey.get("instrument_version"), V1)

# ---------------------------------------------------------------- closing block of table C (ABSCHLUSS) ---------
CONTACT_NAMING = {"completed": "abgeschlossen", "ended_early": "vorzeitig beendet"}
CONNECTIONS_CLARIFIED = {"complete": "vollständig geklärt", "partial": "teilweise ungeklärt"}

CONTACT_ID = re.compile(r"A\d{2,}")
GROUP_ID = re.compile(r"C\d{2,}")
LOCAL_CONTEXT_ID = re.compile(r"D\d{2,}")
_SEPARATORS = re.compile(r"\s*[,;]\s*")
_RANGE = re.compile(r"([1-4])\s*[-–]\s*([1-4])")


@dataclass(frozen=True)
class Cell:
    """One cell as recorded and as read."""

    raw: str
    values: tuple[str, ...] = ()
    missing: Missing | None = None
    error: str | None = None  # why the cell could not be read (an invalid code, a forbidden combination ...)

    @property
    def recorded(self) -> bool:
        return bool(self.values) and self.error is None

    @property
    def value(self) -> str | None:
        return self.values[0] if self.recorded else None


def _missing(text: str) -> Missing | None:
    if not text:
        return Missing.NOT_COLLECTED
    return MARKERS.get(text.upper())


def read_single(raw: str | None, codes: dict[str, str]) -> Cell:
    text = (raw or "").strip()
    missing = _missing(text)
    if missing is not None:
        return Cell(text, missing=missing)
    if "|" in text:
        return Cell(text, error=f"'|' ist der Trenner des v0-Paketformats, nicht von network_v1: {text!r}")
    if text not in codes:
        return Cell(text, error=f"ungültiger Code {text!r} (zulässig: {', '.join(codes)}, NS, KA, NA)")
    return Cell(text, (text,))


def read_multi(raw: str | None, codes: dict[str, str] | None, *, exclusive: str | None = None) -> Cell:
    """Several codes in one cell; ``codes=None`` accepts any non-empty item (free text lists)."""
    text = (raw or "").strip()
    missing = _missing(text)
    if missing is not None:
        return Cell(text, missing=missing)
    if "|" in text:
        return Cell(text, error=f"'|' ist der Trenner des v0-Paketformats, nicht von network_v1: {text!r}")
    items = [item for item in _SEPARATORS.split(text)]
    if any(not item for item in items):
        return Cell(text, error=f"leeres Element in einer Mehrfachangabe: {text!r}")
    if any(item.upper() in MARKERS for item in items):
        return Cell(text, error=f"NS/KA/NA stehen allein, nicht neben Codes: {text!r}")
    if codes is not None:
        bad = [item for item in items if item not in codes]
        if bad:
            return Cell(text, error=f"ungültige Codes {', '.join(bad)} (zulässig: {', '.join(codes)})")
    if len(set(items)) != len(items):
        return Cell(text, error=f"doppelter Code in {text!r}")
    if exclusive is not None and exclusive in items and len(items) > 1:
        return Cell(text, error=f"Code {exclusive} ist exklusiv und darf nicht mit weiteren Codes stehen: {text!r}")
    if codes is not None:
        order = list(codes)
        items.sort(key=order.index)
    return Cell(text, tuple(items))


def read_closeness(raw: str | None) -> Cell:
    """1, 1,5, 2, 2,5, 3, 3,5 or 4 (decimal comma or point), or an intermediate value as a range (``1–2`` = 1,5).
    The original text is kept."""
    text = (raw or "").strip()
    missing = _missing(text)
    if missing is not None:
        return Cell(text, missing=missing)
    span = _RANGE.fullmatch(text)
    if span:
        number = CLOSENESS_RANGES.get((int(span[1]), int(span[2])))
        if number is None:
            return Cell(text, error=f"Nähe {text!r}: als Spanne sind nur 1–2, 2–3 und 3–4 zulässig")
        return Cell(text, (format_closeness(number),))
    try:
        number = float(text.replace(",", "."))
    except ValueError:
        return Cell(text, error=f"Nähe {text!r} ist keine Zahl (zulässig: 1, 1,5, 2, 2,5, 3, 3,5, 4, NS, KA, NA)")
    if number not in CLOSENESS:
        hint = " – die Skala 1–5 gehört zu network_v0" if number == 5 else ""
        return Cell(text, error=f"Nähe {text!r} liegt nicht auf der Skala 1–4 in halben Schritten{hint}")
    return Cell(text, (format_closeness(number),))


def closeness_value(cell: Cell) -> float | None:
    return float(cell.value) if cell.recorded else None


def format_closeness(value: float) -> str:
    """Normalised spelling: ``1``, ``1.5`` ..."""
    return f"{value:g}"


def closeness_label(value: float) -> str:
    """German spelling in figures: ``2,5``."""
    return format_closeness(value).replace(".", ",")


def read_frequency(raw: str | None, instrument: Instrument = V1) -> Cell:
    """Contact frequency: a code 1-5; with v1.2 also 1,5 ... 4,5 (decimal comma or point, kept as raw text, the value
    normalised to ``2.5``). Under v1 an intermediate value stays an invalid code."""
    text = (raw or "").strip()
    if instrument.intermediate_frequencies and _missing(text) is None and "|" not in text:
        normal = text.replace(",", ".")
        if normal.endswith(".0"):
            normal = normal[:-2]
        if normal in instrument.contact_frequency:
            return Cell(text, (normal,))
    return read_single(text, instrument.contact_frequency)


_APPROX = re.compile(r"(?:ca\.?|circa|~|≈)?\s*(\d+)", re.IGNORECASE)


def read_count(raw: str | None) -> Cell:
    """An approximate number of participants (module D): ``25``, ``ca. 25`` or ``~25``; kept as an approximate
    statement even when written as a whole number. NS/KA/NA or empty: no number."""
    text = (raw or "").strip()
    missing = _missing(text)
    if missing is not None:
        return Cell(text, missing=missing)
    match = _APPROX.fullmatch(text)
    if not match or int(match[1]) < 1:
        return Cell(text, error=f"ungefähre Teilnehmendenzahl {text!r} ungültig (eine ganze Zahl ≥ 1, z. B. 25 oder ca. 25)")
    return Cell(text, (str(int(match[1])),))


def read_group_refs(raw: str | None) -> Cell:
    """Groups named for an encounter space (module D): ``C02:full, C03:partial, C04`` -- the extent is ``full``,
    ``partial`` or ``unknown`` (a bare ID). Values are ``C02:full`` ...; a reference is never expanded to members."""
    text = (raw or "").strip()
    if not text:
        return Cell(text)
    if "|" in text:
        return Cell(text, error=f"'|' ist der Trenner des v0-Paketformats, nicht von network_v1: {text!r}")
    values = []
    for item in _SEPARATORS.split(text):
        gid, _, extent = item.partition(":")
        gid, extent = gid.strip(), (extent.strip() or "unknown")
        if not GROUP_ID.fullmatch(gid) or extent not in GROUP_EXTENT:
            return Cell(text, error=f"Gruppenbezug {item!r} ungültig (C01, C01:full, C01:partial, C01:unknown)")
        values.append(f"{gid}:{extent}")
    if len({v.split(':')[0] for v in values}) != len(values):
        return Cell(text, error=f"doppelte Gruppe in {text!r}")
    return Cell(text, tuple(values))


def read_group_status(raw: str | None) -> Cell:
    """T, P, N or NS. Here ``NS`` is a recorded answer (the respondent does not know), not a missing value."""
    text = (raw or "").strip()
    if text.upper() in GROUP_STATUS:
        return Cell(text, (text.upper(),))
    return read_single(text, GROUP_STATUS)


def read_language_use(raw: str | None) -> Cell:
    """Empty, a language code 1-5, ``M``, ``S`` or ``M;S`` (order and separator free). Whether an empty cell is
    rule-conform depends on the number of languages and is decided by the validator."""
    text = (raw or "").strip()
    missing = _missing(text)
    if missing is not None:
        return Cell(text, missing=missing)
    if "|" in text:
        return Cell(text, error=f"'|' ist der Trenner des v0-Paketformats, nicht von network_v1: {text!r}")
    items = [item.upper() for item in _SEPARATORS.split(text)]
    if len(items) == 1 and items[0] in LANGUAGES:
        return Cell(text, (items[0],))
    if set(items) <= set(LANGUAGE_USE_FLAGS) and len(set(items)) == len(items):
        return Cell(text, tuple(sorted(items)))
    return Cell(text, error=f"Sprachgebrauch {text!r} ungültig (zulässig: leer, 1–5, M, S, M;S, NS, KA, NA)")


def language_use_label(values: tuple[str, ...]) -> str:
    if not values:
        return ""
    if values[0] in LANGUAGES:
        return f"überwiegend {LANGUAGES[values[0]]}"
    return " und ".join(LANGUAGE_USE_FLAGS[v] for v in values)
