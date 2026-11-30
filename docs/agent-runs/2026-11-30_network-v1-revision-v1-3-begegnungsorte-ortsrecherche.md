# Run-Bericht 2026-11-30 – `network_v1`: Revision v1.3, Begegnungsorte, leere Kategorien, Ortsrecherche

Journal eines Laufs, keine Spezifikation. Maßgeblich sind
[`ADR-0031`](../decisions/ADR-0031_2026-11-30_netzwerk-v1-revision-v1-3-begegnungsorte-und-leere-kategorien.md),
[`network-v1.md`](../architecture/network-v1.md) und [`AGENTS.md`](../../AGENTS.md) §7. Der Bericht enthält keine Namen,
keine erhobenen Orte und keine Einzelwerte. Die recherchierten Orte stehen im Bericht `INTAKE:reports/2026-11-30_ortsrecherche.md`.

## 1. Ziel und Scope

Umgesetzt sind die nach der Besprechung beschlossenen Änderungen:
- Geschlecht und Aufenthaltsperspektive;
- gemeinsame Begegnungsorte von Gruppen;
- in Fallgrafiken nur belegte Kategorien;
- Ortsrecherche als Teil des Intakes;
- E-Mail als Kommunikationsform 7.

Danach wurden alle Bestandsfälle neu gerendert.

## 2. Vorprüfung

- Die überarbeiteten Instrumente lagen weder im Repository noch im INTAKE vor. Die Versionskennungen v1.3 sind deshalb
  vorläufig (ADR-0031).
- Der Mechanismus für leere Kategorien (`Scheme.drop_empty`) existierte nur für v0. Er gilt jetzt für alle Profile und
  zusätzlich für die Wohnortbereiche.
- G5 bezog das übrige Mittelhessen schon vollständig ein (Gemeindeverzeichnis der fünf Landkreise, `places.csv` für
  Ortsteile).
- Die vorherige Umbenennung K1 → A1 war noch nicht committet. Sie ging als eigener Commit vor diesem Lauf ein.

## 3. Code

- `codes.py`:
  - `V1_3` mit E-Mail (7);
  - `GENDER`, `STAY_PERSPECTIVE`;
  - Instrumente nach Kennung (`INSTRUMENTS`);
  - Zwischenwerte der Häufigkeit über eine Eigenschaft statt über die Identität von v1.2.
- `case.py`: optionale Spalten (`OPTIONAL_COLUMNS`) und `MeetingPlace` in `groups.csv`; Kommunikationsformen nach
  Instrument.
- `derive.py`: `Derived.meeting`, die Einordnung der Begegnungsorte.
- `validate.py`: Prüfung der Begegnungsorte, der Kontextfelder `gender` und `stay_perspective` und der Nutzung von
  `places.csv` durch Begegnungsorte.
- `places.py`: `residence_status` (Ort, nur Land, Region, Reisen, ohne festen Wohnsitz, unbekannt, ohne Land). Reisen,
  ohne festen Wohnsitz und unbekannt werden keinem Bereich zugeordnet.
- `gazetteer.py`: `place_inventory`, `places_open.csv`; Überspringen nach `residence_status`.
- `cli.py`: `v1 places`.
- `figures/base.py`:
  - `drop_empty` für v1;
  - `area_columns(present)` und `bracket_span`;
  - `SchemeV13`, Profile nach Kennung;
  - Legendenzeichen `outring`.
- `figures/networks.py`: G2-Bänder nur für belegte Bereiche; `meeting_text` im Gruppenlabel.
- `figures/matrices.py`: Bereichsspalten nur mit Kontakten.
- `figures/birth_country.py`: G5-Auswahl über lokale Begegnungsorte; Ring und Legende für außerhalb Wohnende;
  `details`.
- `figures/context_profile.py`: Geschlecht, Aufenthaltsperspektive, Kontextbogen v1.3, Versionsangabe in der Fußzeile.
- Tests: neu `tests/test_network_v1_v1_3.py` (23 Tests, synthetisch); ein Skip-Wortlaut in
  `test_network_v1_birth_country.py` angepasst.

## 4. Ortsrecherche (einmaliger Abgleich aller Fälle)

- **v1:** `v1 places` über alle elf Fälle ergab 64 Ortsangaben, davon drei offene Orte.
  - Ein Ort außerhalb Europas ist ergänzt, mit GeoNames-ID und der Genauigkeit Verwaltungseinheit (Kanton), ausdrücklich
    kein Stadtpunkt.
  - Ein deutscher Ortsname hat keinen Treffer in GeoNames. Eine Schreibvariante einer Gemeinde ist möglich, wurde aber
    nicht ohne fachliche Bestätigung angenommen; der Eintrag steht in `places_open.csv`.
  - Ein deutscher Ortsname bleibt offen, weil er mehrdeutig ist (Testfall).
- **Nicht lokalisierbar nach Art** (korrekt so): eine regionale Angabe, eine Angabe „auf Reisen“ ohne Land, ein Kontakt
  mit bekanntem Wohnland ohne Ort.
- **v0:** Die Ergänzung beim Rendern fand keine fehlenden Orte. Offen bleiben nur zwei regionale Angaben („Nähe …“).
- **Datenschutz:** Recherchiert wurde ausschließlich im lokalen GeoNames-Bestand. Es gab keine Online-Abfrage; kein Fall-
  oder Personenbezug hat den Rechner verlassen.
- **Sicherung:** Das Ortsverzeichnis vor der Änderung liegt im Scratchpad des Laufs. Der neue Eintrag nennt Quelle,
  Genauigkeit und Prüfdatum.

## 5. Neu gerenderte Bestandsfälle

- **Sicherung:** Alle 304 Grafikdateien wurden vorher nach
  `WORKSPACE:runs/SNAPSHOT-20261130-graphics-before-ADR-0031/` kopiert.
- **v1:** `render-all` über die elf Fälle (v1.2-Fälle, Testfälle, student_pilot), alle `COMPLETED`.
- **v0:** `render-case` für die Pilotfälle 001 und 002, beide `COMPLETED`.
- **Vergleich der PNG-Dateien mit dem Stand vorher:**

  | Grafik | geändert | gleich | Grund |
  |---|---|---|---|
  | G2, P1–P4 | 8 bis 10 je Grafik | Rest | leere Wohnortbereiche, Sprachen und Formen entfallen |
  | P5 | 9 | 4 | leere Funktionen entfallen |
  | X1 | 1 | 12 | ergänzter Ort; fünf Kontakte eines v1.2-Falls jetzt auf der Karte |
  | A1, G1, G3, G4, G5, G6 | 0 | alle | bytegleich, weil in den Bestandsdaten keine Begegnungsorte und keine v1.3-Felder vorkommen |

- **Visuell geprüft:**
  - X1, P3, P4, P5 und G2 je an einem der v1.2-Fälle;
  - synthetisch (v1.3 mit Begegnungsort und E-Mail): G5, G3, P3, A1.

## 6. Tests

- Gesamtsuite: 563 bestanden, 0 fehlgeschlagen.
- Ein Kontrolllauf nach den Dokuänderungen ist im Abschlussbericht genannt.

## 7. Status

- Implementiert, technisch geprüft und neu gerendert.
- **Nicht wissenschaftlich validiert.** Die Codes und Kennungen von v1.3 sind gegen die Vorlagen noch abzugleichen.

## 8. Offene Punkte

- Die überarbeiteten Instrumente (Netzwerktabelle und Kontextbogen v1.3) unter `templates/` ablegen und mit
  Kennungen, Codes und Wortlauten abgleichen.
- Den Ortsnamen in `places_open.csv` fachlich klären (Einzelheiten im INTAKE-Bericht).
- Mehrdeutige Ortsnamen bleiben ohne `places.csv`-Entscheidung nicht zuordenbar: einer in einem Testfall, einer in
  einem v1.2-Fall.
