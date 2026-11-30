# Run-Bericht 2026-11-25 – `network_v1`: Kontextprofil K1

Journal eines Laufs, keine Spezifikation. Maßgeblich sind
[`ADR-0030`](../decisions/ADR-0030_2026-11-25_netzwerk-v1-kontextprofil-k1.md) und
[`network-v1.md`](../architecture/network-v1.md) §6.4. Der Bericht enthält keine Namen, Orte oder Einzelwerte.

## 1. Ziel und Scope

Eine neue Standardgrafik K1 (Kontextprofil) aus dem Kontextbogen, automatisch im regulären Fallauf. Sie wurde
rückwirkend für die fünf v1.2-Fälle und alle weiteren Fälle mit Kontextdaten erzeugt.

## 2. Bestandsprüfung

- `context.csv` liegt bei allen elf v1-Fällen im INTAKE vor:
  - fünf Fälle im Kontextbogen v1 (`cases/`);
  - sechs mit den vorläufigen Feldern (zwei Testfälle, vier student_pilot-Fälle).
- Die student_pilot-Daten wurden nicht gelesen. K1 entstand für sie nur über den regulären Lauf; geprüft wurden dort
  Feldnamen und Prüfsummen, nicht die Inhalte.
- `network_v0` hat in seiner Grafikstruktur kein Kontextmodell; kein v0-Fall bekommt K1.
- Die Original-PDFs wurden nicht erneut ausgelesen; alle benötigten Angaben stehen im Fallordner.

## 3. Code

- `figures/context_profile.py` (neu): K1 mit drei Bereichen, versionsbewussten Feldsätzen, Sprachmatrix und
  Sicherheitsskala.
- `figures/__init__.py`: K1 als erster Registereintrag.
- `figures/base.py`: Titel K1; `page(footer=…)`.
- Tests:
  - neu `tests/test_network_v1_k1.py` (8 Tests, synthetisch);
  - angepasst: Registerreihenfolge, Dateizahl 24 statt 22 und die Fußzeilenprüfung, die für K1 eine eigene Erwartung hat.

## 4. Prüfungen und Ergebnisse

- **Visuell geprüft:** alle fünf K1 der v1.2-Fälle und K1 des synthetischen Falls (Umbrüche, Überlagerungen, Abstände,
  Vergleichbarkeit). Bereich C ist je Fall gegen die Kontextdaten abgeglichen: Lebensbereiche und Sicherheit je Sprache.
  Bei JZ_01 bleibt die Sprache mit Sicherheitsangabe ohne Alltagsmarkierung erhalten.
- **Regression:**
  - Synthetischer Fall 002 mit HEAD- und neuem Code: 20 von 20 Netzwerkdateien bytegleich.
  - `render-all` über alle elf Fälle: 246 vorhandene Grafikdateien unverändert; hinzugekommen sind genau 22 K1-Dateien
    (PNG und SVG).
- **Gesamtsuite:** 540 bestanden, 0 fehlgeschlagen.

## 5. Status

- Implementiert und technisch geprüft.
- **Nicht wissenschaftlich validiert:** Die deutschen Bezeichnungen der Bogencodes sind Darstellungsentscheidungen.

## 6. Offene Punkte

- Die leere Vorlage des Kontextbogens v1 liegt nicht unter `templates/`. Die Bezeichnungen der Bogencodes sollten an ihr
  geprüft werden, besonders die Optionen, die in den fünf Fällen nicht vorkommen.
- Die Aufenthaltsperspektive ist vorgesehen (`stay_perspective`), wird aber von keiner vorliegenden Bogenversion erhoben.

## 7. Nachtrag: Umbenennung in A1

Am selben Tag wurde der Code von K1 auf A1 geändert, damit die Dateien bei alphabetischer Sortierung vor den
Netzwerkgrafiken stehen. Der Inhalt der Grafik blieb gleich. Die zuvor erzeugten K1-Dateien wurden aus den `graphics/`-Ordnern
in den Run-Ordner verschoben, nicht gelöscht. Oben steht der Stand vor der Umbenennung.
