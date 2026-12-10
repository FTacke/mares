# Run-Bericht 2026-12-10 – Finalisierung der Pilotinterviews für die Lehre

Journal eines Laufs, keine Spezifikation. Maßgeblich sind [`narratives.md`](../architecture/narratives.md) §5 und
[ADR-0035](../decisions/ADR-0035_2026-12-10_gezielte-audioreparatur-aus-gemastertem-original.md). Vorlauf:
[Run-Bericht v1.1](2026-12-03_audio-transkription-v1-1.md).

Der Bericht enthält keine Transkriptpassagen, keine Personennamen und keine absoluten Datenpfade. Alle Prüfungen
arbeiteten mit Zeiten, Pegeln und Zählungen.

## 1. Ziel und Scope

Auftrag der Projektleitung: zwei Interviewpakete für die Lehrveranstaltung fertigstellen, einschließlich des
universellen Players, aus den Ergebnissen von v1.1.

- Grundlage ist die menschliche Hörprüfung: Nur bestätigte Verluststellen werden gezielt aus dem gemasterten Original
  repariert.
- Keine neue Inferenz, Diarisierung oder Sprecherrekonstruktion.
- Kein allgemeines Reparatursystem, kein Editor, keine neuen Player-Funktionen.

## 2. Klärung der Verluststellen

Der Auftrag nannte zwei Stellen in zwei Interviews: „PILOT_001, Ausschnitt M1, 00:02:50–00:02:54“ und „PILOT_002,
Befund `reuse@171.23`“. Prüfseite und QA-Artefakte zeigen etwas anderes:

- **Ausschnitt M1 bei 00:02:50–00:02:54 gehört zu PILOT_002.** Die Prüfseite ist seit dem 03.12. unverändert; das M1
  von PILOT_001 liegt bei 00:00:39–00:00:43.
- **Beide Angaben bezeichnen dieselbe Stelle.** M1 von PILOT_002 (170,35–174,40 s) überdeckt Befund V1 = `reuse@171.23`
  (Ausschnitt 169,73–174,89 s).
- **PILOT_001 hat dort keinen messbaren Verlust.** Bei 00:00:39–43 und bei 00:02:45–03:00 erkennen Original-ASR und
  RE-USE-ASR dieselbe Wortzahl mit gleichen Zeiten. Es gibt keinen Absenkungsbefund mit Wörtern.

Auf Rückfrage hat die Projektleitung entschieden: **nur PILOT_002 reparieren**. PILOT_001 bleibt die vollständige
RE-USE-Fassung.

## 3. Reparatur PILOT_002

**Befund:** Segment 171,23–173,39 s, um 41 dB abgesenkt; 5 von 5 Wörtern fehlen in der RE-USE-ASR. Die Wörter der
Original-ASR liegen bei 170,86–173,18 s. Im Original ist die Äußerung leise (−15 bis −34 dBFS je 100 ms), in RE-USE
praktisch stumm (−53 bis −83 dBFS).

**Schnittpunkte** nach Pegelprofil (20 ms):

- Pause davor 170,17–170,50 s; Einsatz der Äußerung etwa 170,55 s.
- Die Äußerung reicht bis etwa 173,57 s. Die Folgesprache setzt bei 173,59 s ein und ist in beiden Fassungen
  vorhanden.

| | Zeit |
|---|---|
| Einblendung (linear, in der Pause) | 170,20–170,35 s |
| voll aus dem gemasterten Original | **170,35–173,57 s** |
| Ausblendung (linear, in gemeinsam vorhandener Sprache) | 173,57–173,67 s |
| Puffer zum ersten / letzten Wort der Original-ASR | 0,51 s / 0,39 s |

Die Grenzen wurden bewusst nicht weiter gezogen:

- Das Geräusch bei 169,9–170,1 s (eigener Befund ohne Wörter) bleibt außerhalb der Reparatur.
- Eine Ausblendung erst nach 173,57 s hätte die wiederhergestellte Äußerung abgeschnitten.

**Pegel:** Angleichung −0,99 dB, gemessen als Median über 2052 Frames derselben sprechenden Person ±120 s, nicht begrenzt.

**Quellen:**

- Grundlage: `enhancement/reuse_studio.flac`.
- Spender: `enhancement/original_studio.flac`.
- Die Reparaturliste `repairs.json` liegt im Interviewordner. Sie enthält Begründung, Bezug zur Prüfseite und
  Entscheidende.
- Der Befund ist in `qa/loss_review.json` als `content_lost` (Projektleitung) eingetragen.

## 4. Implementierte Änderungen

- `src/mares/transcription/repair.py` (neu): Reparaturliste lesen und prüfen, Blendgewichte, Pegelangleichung,
  Einsetzen, Prüfung „außen unverändert“.
- `pipeline.py`:
  - `playback_stage` wendet eingetragene Reparaturen an und verschiebt die vorige Wiedergabefassung nach
    `superseded/`. Reparaturliste, Verfahren und Spender gehen in Parameter und Eingaben der Stufe ein.
  - Die Auswahlregel lässt reparierte `content_lost`-Befunde nicht mehr auf das Original zurückschalten.
- Tests: `tests/test_transcription_repair.py` mit synthetischen Signalen.
- Dokumentation: ADR-0035, `narratives.md` §5.

Der Player blieb unverändert.

## 5. Prüfungen

**Bestandene technische Prüfungen, PILOT_002, reparierte Fassung:**

- **Außerhalb der Reparatur:** 0 von 138 634 176 Samples weichen von der vollständigen RE-USE-Fassung ab. Vor 170,20 s
  und nach 173,67 s ist die Fassung bitgleich.
- **Im Intervall:** gleich dem gemasterten Original × −0,99 dB (maximale Abweichung 1,2·10⁻⁷).
- **Dauer:** FLAC und MP3 je 2888,212 s, wie vorher.
- **Zeitintegrität:** MP3 gegen FLAC global 0,0 ms, lokal an der Reparatur 0 Samples. Die Pegelverläufe von MP3 und
  FLAC im Intervall decken sich.
- **Lautheit:** integriert −19,0 LUFS, LRA 6,8 LU, True Peak −1,5 dBTP, wie die vollständige RE-USE-Fassung.
- **Übergänge:**
  - Einblendung in der Pause: Der Pegel steigt stetig vom Rauschboden.
  - Ausblendung: Beide Fassungen sind dort zu 0,994 korreliert. Keine Pegeldelle; der Pegel liegt stets zwischen beiden
    Fassungen.
  - Größter Sprung zwischen Samples in den Blenden: 0,0011 bzw. 0,056, gegenüber bis zu 0,46 in der anschließenden
    Sprache. Kein Knacken zu erwarten.
- **Wortsynchronität:** Die sieben Wörter der Original-ASR im Intervall haben in der MP3 −17 bis −27 dBFS, vorher −53
  bis −72 dBFS.

**Bestandene Prüfungen der Transkripte:**

- `transcript.player.json` beider Interviews ist byte-gleich mit dem, was sich aus dem kanonischen `transcript.json`
  neu erzeugen lässt.
- Wortzahl, Turnzahl und Dauer stimmen. Kennzeichnung: automatisch, nicht revidiert, Sprecher vorläufig.
- `transcript.json` ist seit dem 03.12. unverändert; die Transkriptstufe lief nicht erneut.

**Lehrpaket am Zielort** (OneDrive-Ordner der Lehrveranstaltung):

- Genau fünf Dateien, SHA-256 gleich den Quellen.
- Die MP3 von PILOT_002 ist die reparierte Fassung (Prüfsumme verschieden von der nach `superseded/` verschobenen).
- Keine Bestandteile des Originaldateinamens, keine technischen Sprecher-IDs, Hashes, Pfade oder Modellangaben in den
  Player-Daten.

**Browserprüfung am Zielort** mit Playwright, `file://`, ohne Server:

Edge und Firefox bestehen jeweils alle Prüfpunkte:

- Der Serienordner ist wählbar; beide Interviews werden erkannt.
- Wechsel zwischen den Interviews ohne Neuladen der Seite.
- Keine Dauerwarnung; Audiodauer gleich Transkriptdauer (1011,481 s bzw. 2888,212 s).
- Alle Turns und Wörter werden angezeigt; die Sprecheranzeige zeigt nur INT, die interviewte Person und UNK.
- Ein Klick auf ein Wort springt an dessen Zeit.
- Die Wortmarkierung folgt der Wiedergabe in allen Stichproben. Die sieben Wörter der reparierten Stelle werden
  nacheinander markiert.
- Beide Audiodateien laufen vollständig bis zum Ende durch (16-fach beschleunigt, stumm), ohne Fehler.
- Keine Netzanfragen, keine Seiten- oder Konsolenfehler.

Nicht geprüft: der Doppelklick selbst und der native Ordnerdialog des Betriebssystems (Playwright öffnet die Datei und
setzt die Ordnerauswahl direkt).

**Gesamte Testsuite:** 779 bestanden, 2 übersprungen (die beiden Browsertest-Module, weil Playwright in der Projektumgebung fehlt; dieselben Abläufe liefen am Zielort separat).

## 6. Status

- **Implementiert:** gezielte Reparatur (`splice/v1`), Auswahlregel.
- **Technisch getestet:** synthetische Tests, die Prüfungen in §5 und die Browserprüfung am Zielort.
- **Von einer Person bestätigt:** Hörurteil zu RE-USE; Auswahl der zu reparierenden Stelle (Projektleitung).
- **Nicht bestätigt:**
  - das Hörergebnis der reparierten Stelle; empfohlen ist ein kurzes Anhören bei 00:02:49–00:02:54;
  - Wortlaut und Sprecherzuordnung der Transkripte.

Wissenschaftlich validiert ist nichts davon.

## 7. Offene Punkte und Einschränkungen

- **Rauschteppich:** Während der 3,2 s der Reparatur ist der leise Rauschteppich des Originals hörbar
  (Pause ≈ −40 dBFS), den RE-USE sonst entfernt. Die Blenden machen den Wechsel weich, heben ihn aber nicht auf.
- **Übrige Befunde:** Sie bleiben in `qa/loss_review.json` ohne Einzelurteil. Die Projektleitung hat sie insgesamt als
  „keine Reparatur nötig“ beurteilt; das steht in `repairs.json`, nicht als Kategorie je Befund. Der
  Verarbeitungsbericht zählt sie deshalb weiter als „nicht beurteilt“.
- **Sprecherrollen** sind weiter vorläufig (`speakers … --confirm`).
- **Löschfrist** der HPC-Arbeitskopien: weiter offen.
- **Weitergabe:** Das Lehrpaket liegt im beauftragten OneDrive-Ordner. Freigaben wurden weder erstellt noch geändert.
  Auch dieses Paket enthält personenbezogene Forschungsdaten.

## Subagenten und Modellwahl

Keine Subagenten. Der Hauptagent (Opus 5.5) hat alle Schritte selbst ausgeführt.
