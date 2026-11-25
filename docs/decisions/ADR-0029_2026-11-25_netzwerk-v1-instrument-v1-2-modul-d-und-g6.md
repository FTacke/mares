# ADR-0029 – `network_v1`: Instrument v1.2, Modul D (lokale Begegnungsräume) und Grafik G6

**Datum:** 2026-11-25 · **Status:** in Kraft

Aktuelle Regeln: [`network-v1.md`](../architecture/network-v1.md) §2.7, §2.8, §6.3 und §7.

## Kontext

Die ersten empirischen Fälle mit den gedruckten Netzwerk-Erhebungstabellen **v1.2** und dem Kontextbogen v1 liegen vor
(LS_01, LS_02, MT_01, MT_02, JZ_01). v1.2 weicht an drei Stellen vom bisher allein unterstützten v1-Bogen ab:

- Die Zugehörigkeit zu einer Gruppe hat drei Stufen (1 stark/mucho, 2 mittel/moderadamente, 3 gering/poco) statt fünf.
- Bedeutung 1 nennt ausdrücklich Fürsorge (apoyo personal o cuidados).
- Es gibt ein Modul D: lokale Begegnungsräume (Aktivität, ungefähre Teilnehmendenzahl, berichtete Herkunft, Sprachen,
  Austausch, genannte Kontakte).

Die Projektleitung hat am 2026-11-25 zusätzlich entschieden: Zwischenwerte der Kontakthäufigkeit (1,5 … 4,5) sind
zulässig, ergänzend zum gedruckten Bogen.

## Entscheidungen

1. **Ein Datenmodell, versionsbewusste Codelisten.** Ein Fall nennt sein Instrument in
   `survey.instrument_version`. Erkannt wird nur `INS-netzwerk-tabelle@v1.2`; jeder andere Wert behält die v1-Regeln.
   So bleiben alle früheren Fälle unverändert. Die abweichenden Listen stehen in `codes.Instrument`. Werte werden nie
   zwischen den Versionen umcodiert: Eine v1-Zugehörigkeit 3 ist nicht die v1.2-Zugehörigkeit 3.
2. **Zwischenwerte der Häufigkeit nur bei v1.2.** Der Rohtext bleibt erhalten, gerechnet wird mit `2.5`. In P2 erscheint
   eine Zwischenwertzeile nur, wenn ein dargestellter Kontakt sie hat. Alte Rohwerte und Vorlagen bleiben unverändert.
3. **Modul D als eigene optionale Tabelle** `local_contexts.csv` mit dem Status `metadata.module_d_status` (`reported` |
   `no_contexts_could_be_named`).
   - Ein D-Raum ist **keine Gruppe** von Tabelle C.
   - Genannte A-IDs sind berichtete Teilnahme. Daraus werden keine Paare und keine Alter-Alter-Kanten abgeleitet.
   - Ein Gruppenbezug trägt seinen Umfang (`full`, `partial`, `unknown`) und wird nie zu Mitgliedschaften expandiert.
   - Die Teilnehmendenzahl bleibt eine ungefähre Angabe.
   - Modul D ist bei v1-Fällen ein Fehler.
4. **G6 „Lokale Begegnungsräume und persönliches Netzwerk“** ist die zwölfte Standardgrafik. Sie entsteht automatisch
   genau dann, wenn mindestens ein D-Eintrag vorliegt; fallbezogenen Code gibt es nicht.
   - Ohne Eintrag entsteht keine Datei und kein Platzhalter. Das Register vermerkt `not_applicable` mit Grund.
   - Wird ein Fall aktualisiert und G6 entfällt, verschiebt der Lauf die alte Datei aus `graphics/` in den Run-Ordner
     (`superseded_graphics/`). Sie wird nicht gelöscht, erscheint aber nicht mehr als aktuelle Ausgabe.
5. **Gestaltung von G6:**
   - D-Räume sind weich begrenzte, abgerundete, gestrichelte Flächen. Sie sehen anders aus als Knoten und Gruppenumrisse.
   - Die Größe ist ordinal in drei Klassen nach der ungefähren Zahl: bis 10, 11–30, über 30. Das ist eine gestalterische
     Konvention und keine Analysekategorie. Ohne Zahl hat der Raum die neutrale mittlere Größe.
   - Keine Punkte für Teilnehmende, keine Anteile, keine Ego- oder Kontakt-Kontakt-Linien.
   - Genannte Kontakte stehen als A-ID-Knoten im Raum, farbig nach Beziehungstyp; darunter klein ihre C-Gruppen.
   - Ein Kontakt in mehreren Räumen erscheint einmal unter den Räumen, mit punktierten Zuordnungslinien.
6. **G5 bleibt unverändert.** „Lokal“ heißt dort schon Marburg (Stadt) oder übriges Mittelhessen nach dem
   Gemeindeverzeichnis (§3). Die Unterscheidung beider Bereiche bleibt erhalten.
7. **Ablage der Fälle:** `network_v1/cases/<NNN_kürzel>` mit `case_type: regular`, `empirical_analysis_eligible: false`
   (Freigabe offen) und `display_code` = Dateikürzel (`FALL · LS_01`). Die Fälle sind getrennt von `student_pilot`.

## Folgen

- Frühere Fälle rendern byte-identisch: am synthetischen Fall 002 mit HEAD- und neuem Code verglichen, 20 von 20 Dateien.
- `expected_files(…, optional=False)` liefert die elf Dateien, die jeder Fall hat; mit `optional=True` (Standard) gehört
  G6 zu den erlaubten Dateien in `graphics/`.
- Die Felder des Kontextbogens v1 ergänzen die bisher vorläufige Liste. Kontextdaten gehen weiterhin in keine Grafik ein.
- Die leere v1.2-Vorlage liegt noch nicht unter `templates/`. Maßgeblich für die Codes ist bis dahin das Codebuch in
  `codes.py` und in diesem ADR.
