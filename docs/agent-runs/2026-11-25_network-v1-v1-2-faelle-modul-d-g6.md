# Run-Bericht 2026-11-25 – `network_v1`: fünf empirische v1.2-Fälle, Modul D und G6

Journal eines Laufs, keine Spezifikation. Maßgeblich sind
[`ADR-0029`](../decisions/ADR-0029_2026-11-25_netzwerk-v1-instrument-v1-2-modul-d-und-g6.md) und
[`network-v1.md`](../architecture/network-v1.md) §2.7, §2.8, §6.3 und §7. Der Bericht enthält keine Namen, Orte oder
Einzelwerte, nur Zählungen, IDs und Kürzel.

## 1. Ziel und Scope

- Die fünf Informant:innenfälle LS_01, LS_02, MT_01, MT_02 und JZ_01 (Netzwerk-Erhebungstabellen v1.2, Kontextbogen v1)
  in das kanonische Fallmodell übernehmen.
- Die Fälle prüfen und ihre Standardgrafiken erzeugen.
- Eine automatische Grafik der lokalen Begegnungsräume (Modul D) ergänzen.
- Grundlage war eine strukturierte Transkription im Übergabeformat `mares_manual_transcription_1`, mit Klärungen der
  Projektleitung.

## 2. Bestandsprüfung vor den Änderungen

- Das Repository kannte nur Instrument v1:
  - Zugehörigkeit 1–5;
  - Kontakthäufigkeit ohne Zwischenwerte;
  - Bedeutung 1 ohne Fürsorge;
  - kein Modul D, keine Grafik G6.
- G5 verwendet als lokalen Bereich bereits Marburg (Stadt) und übriges Mittelhessen nach dem Gemeindeverzeichnis; nichts
  zu ändern.
- Die bestehenden student_pilot-Fälle wurden nicht gelesen; die Freigabe galt nur für die fünf neuen Fälle.

## 3. Daten (nur im geschützten Speicher)

- **Übergabe** in `INTAKE:inbox/MARES_v1_2_Faelle_LS_MT_JZ_2026-11-25/`:
  - byte-identische Kopie des ZIP, entpackte Transferdateien, Übertragungsskript, `SHA256SUMS.txt` und `LIEFERUNG.md`
    (Kuratierung und Prüfpunkte).
  - Die Kopien im Repository-Root (ZIP, Auftrag) wurden nach dem Prüfsummenvergleich entfernt.
- **Original-PDFs: nicht vorhanden.** Sie wurden weder in INTAKE noch im Root noch in den Nutzerordnern gefunden.
  - Der SHA-256-Abgleich und der direkte Abgleich der handschriftlichen Korrekturen stehen aus.
  - Abweichungen zwischen PDF und Transfer konnten deshalb nicht festgestellt werden.
- **Fälle** `INTAKE:network_v1/cases/001_ls_01` … `005_jz_01`:
  - `case_type: regular`, `UNREVIEWED`, `empirical_analysis_eligible: false`;
  - Einwilligung nicht geprüft, Freigabe `NOT_DECIDED`.
- **Ortsverzeichnis:** 14 Orte aus lokalen GeoNames-Länderdateien ergänzt (ADR-0028). Ein regionaler Ortsname blieb ohne
  eindeutigen Treffer. Drei deutsche Orte stehen begründet in `places.csv`; ein mehrdeutiger Ortsname bleibt nicht
  zugeordnet.

| Fall | Kontakte | Gruppen | D-Einträge | Paare + / − / ? |
|---|---|---|---|---|
| LS_01 | 27 | 4 | 0 (keine nennbar) | 82 / 0 / 269 |
| LS_02 | 22 | 5 | 2 | 52 / 1 / 178 |
| MT_01 | 21 | 4 | 2 | 82 / 4 / 124 |
| MT_02 | 19 | 4 | 2 | 69 / 0 / 102 |
| JZ_01 | 30 | 3 | 0 (keine nennbar) | 155 / 0 / 280 |
| **Summe** | **119** | **20** | **6** | **440 / 5 / 953** |

Alle Zahlen stimmen mit `manifest.json` überein. Die Paare sind aus T-Gruppen und den berichteten Regeln unabhängig neu
abgeleitet worden. Das Ergebnis ist identisch mit den expandierten `observed_pairs` der Übergabe, und der Validator
leitet aus dem Fallordner dieselben Paarzustände ab: kein Widerspruch, keine Selbstkante, keine Kante aus D.

## 4. Code

- `codes.py`: `Instrument` mit V1 und V1_2, `instrument_of`. Neu sind `read_frequency` (Zwischenwerte nur bei v1.2),
  `read_count` und `read_group_refs`.
- `case.py`: Die Codelisten richten sich nach der Instrumentversion. Neu ist die optionale Tabelle `local_contexts.csv`
  (`LocalContext`).
- `validate.py`: Modul-D-Prüfung (Status ↔ Tabelle, IDs, Bezüge, nur v1.2) und die Felder des Kontextbogens v1.
- `figures/base.py`: `SchemeV12` und `scheme_for`. Skalenlegende mit wählbarer Stufenzahl. G5 behält das Profil des
  Falls.
- `figures/networks.py`, `matrices.py`: Die Zahl der Zugehörigkeitsstufen kommt aus dem Profil; in P2 erscheinen
  Zwischenwertzeilen nur, wenn sie vorkommen.
- `figures/local_contexts.py` (neu): G6.
- `figures/__init__.py`: G6 registriert, Status `not_applicable`, `expected_files(optional=…)`.
- `run.py`: Profil je Fall, `derived/local_contexts.csv`, eine veraltete G6 nach `superseded_graphics/`, `module_d` und
  `instrument_rules` im Run-Record.
- Tests: neu `tests/test_network_v1_v1_2.py` (19 Tests, synthetisch). Bestehende Tests sind auf „elf plus optionale G6“
  angepasst.

## 5. Prüfungen und Ergebnisse

- **Validierung:** 0 Fehler in allen fünf Fällen.
  - Warnungen: ein mehrdeutiger Wohnort (LS_02); zwei Beziehungstypen bei JZ_01 A24, wie dokumentiert.
  - Hinweise: Sprachgebrauch S ohne Kommentar, wie berichtet.
- **Rendering**, jeweils `COMPLETED`, PNG und SVG:
  - LS_01: 11 Grafiken, G6 `not_applicable`.
  - LS_02, MT_01, MT_02: je 12 Grafiken mit G6.
  - JZ_01: 10 Grafiken. G5 ist übersprungen, weil keine Gruppe ein Mitglied in Marburg oder Mittelhessen hat; G6 ist
    `not_applicable`.
- **Visuell geprüft:**
  - alle drei G6 (Lesbarkeit, Überlagerung, IDs, Größenklassen, Zuordnungen);
  - G3 und G5 mit dreistufiger Skala, P2 mit Zwischenwertzeile, P5 mit neuer Bezeichnung, X1 und G5 auf die lokale
    Region.
  - Die übrigen Grafiken entstehen aus unverändertem Code und sind stichprobenartig angesehen.
- **Regression:** Der synthetische Fall 002 wurde mit HEAD- und neuem Code gerendert: 20 von 20 Dateien bytegleich.
  - Bestehende `graphics/`-Ordner früherer Fälle sind nicht neu geschrieben.
  - v0 ist nicht betroffen (eigene Auswahl ohne G6).
- **Gesamtsuite:** 532 bestanden (513 bisherige, 19 neue), 0 fehlgeschlagen.

## 6. Status

- **Implementiert:** v1.2-Codelisten, Modul D, G6 und die Behandlung veralteter Ausgaben.
- **Bestanden:** technische Prüfung aller fünf Fälle und die Testsuite.
- **Nicht wissenschaftlich validiert:** Weder die Fälle noch die Gestaltung von G6 sind fachlich abgenommen. Die Freigabe
  ist offen.

## 7. Offene Punkte

- Direkter Abgleich mit den fünf Original-PDFs, einschließlich SHA-256. Bis dahin beruhen die Fälle allein auf der
  Transkription.
- LS_01: letzte Mitglieds-ID in C02 (gelesen A12), eine unsichere Wohnortlesung und ein regionaler Ortsname ohne
  Kartenpunkt.
- LS_02: ein mehrdeutiger Ortsname.
- MT_01: einheitliche Bedeutung bei allen Kontakten am Original bestätigen.
- Einwilligungsnachweise für alle fünf Fälle.
- Die leere v1.2-Vorlage unter `templates/` ablegen, sobald sie vorliegt.
