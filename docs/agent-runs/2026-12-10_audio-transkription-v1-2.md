# Run-Bericht 2026-12-10 – Audio & Transkription v1.2: ASR-Vollständigkeit, Kuratierung, Audioreparatur

Historischer Bericht (AGENTS.md Regel 21). Geltende Regeln: [`narratives.md`](../architecture/narratives.md),
[ADR-0035 (Nachtrag)](../decisions/ADR-0035_2026-12-10_gezielte-audioreparatur-aus-gemastertem-original.md),
[ADR-0036](../decisions/ADR-0036_2026-12-10_asr-vollstaendigkeit-reparatur-konsolidierung.md),
[ADR-0037](../decisions/ADR-0037_2026-12-10_manuelle-kuratierung-korrekturschicht-player-editor.md).
Der Bericht enthält nur Zeiten, Zählungen und Kennwerte, keine Transkriptinhalte.

## Ziel und Scope

Auftrag der Projektleitung, vier Phasen in einem Run:

1. ASR-Vollständigkeit: die beim Hören aufgefallene fehlende Passage (~30 s) im zweiten Pilotinterview erklären. Eine
   allgemeine, ASR-unabhängige Prüfung und eine gezielte Reparatur bauen. Konsolidierte ASR vor WSA1.
2. Manuelle Kuratierung: Korrekturschicht und Editormodus im Offline-Player.
3. Audioreparatur: differenzierte Urteile, Übernahme des Hörurteils der Projektleitung, keine 3-%-Regel als Schalter.
4. Integration, Weitergabepaket, Tests, Dokumentation, Commits.

Außerhalb des Scopes, unverändert: CORAPAN (nur gelesen), der OneDrive-Lehrordner, laufende Jobs, Modellumgebungen.
Keine Inhalte an externe Dienste.

## Phase 1 – ASR-Vollständigkeit

**Ursachenanalyse.** Gefunden wurde die Langform-Dekodierung von faster-whisper (Details: ADR-0036):
- Im zweiten Pilotinterview fehlen bei 215,9–243,1 s alle Wörter; die RE-USE-ASR hat dort 59 Wörter.
- Bei 2455,9–2470,7 s liegen 3 Wörter auf einem gedehnten Zeitstempel; RE-USE hat dort 32 Wörter.
- Im ersten Pilotinterview gibt es vier zuvor unbekannte Lücken von 10–25 s.

Weder die frühere Prüfung auf leere Minuten noch der globale ASR-Vergleich haben das gezeigt.

**CORAPAN-Prüfung** (Subagent, nur lesend). Eine akustische Reparatur gibt es dort nicht. Übernommen wurden Prinzipien:
- keine Hörersignal-Schleifen;
- Wortratengrenze;
- ein Versuch;
- Nahtduplikate können echt sein.

Silero VAD steckt bereits in der vorhandenen faster-whisper-Umgebung. large-v3 liegt nicht auf MaRC3a.

**Implementiert:**
- `completeness.py`, `consolidate.py`;
- Remote-Skripte `vad_silero.py` und `redecode_whisper.py`;
- neue GPU-Stufen `vad` und `asr_repair`;
- lokale Stufen `completeness` und `consolidate`;
- WSA1 und das Transkript laufen auf `asr/consolidated.json`;
- `asr_completeness_review.html`.

Die vorhandenen ASR-Läufe wurden nicht neu gerechnet. Neu auf MaRC3a gerechnet wurden nur VAD und kurze Ausschnitte.

**Ergebnis an den Piloten** (Prüfung vorher → nach Konsolidierung):

| | erstes Interview | zweites Interview |
|---|---|---|
| Befunde vorher: urgent / minor / ambiguous | 5 / 3 / 12 | 2 / 2 / 47 |
| Sprache ohne Wörter vorher (s): urgent / minor / ambiguous | 55,0 / 5,7 / 7,6 | 35,6 / 3,7 / 30,3 |
| Stellen mit eingefügten Wörtern | 12 | 27 |
| eingefügte / ersetzte Wörter | 149 / 6 | 112 / 2 |
| offene urgent/minor danach | 0 | 1 minor (1598,0–1600,2 s; keine Quelle liefert Wörter) |
| Übereinstimmung Neudekodierung ↔ RE-USE | 0,77–1,0 | 0,95–0,97 |
| Wort-IDs gegenüber v1.1: behalten / entfallen / neu | 2261 / 6 / 149 | 6428 / 2 / 112 |
| Turns v1.1 → v1.2 | 131 → 135 | 316 → 324 |

Die gemeldete Passage ist gefüllt. large-v3 wurde nicht eingesetzt: turbo hat alle dringenden Befunde gelöst. Für den
einen offenen Befund hat keine Quelle Wörter, also wäre auch large-v3 keine belegte Verbesserung.

**Kontrollierter Entfernungstest.** In Kopien der echten ASR wurden bekannte Wörter entfernt, nur in der Basis
(`alt`: die RE-USE-ASR hat sie noch) oder in beiden (`shared`). Ein Ausschnitt wurde neu dekodiert. Gezählt sind nur
Treffer.
- *Recall*: wiedergewonnene / entfernte Wörter.
- *Precision*: davon passende / eingefügte Wörter.
- Als Basislinie gibt es 19 bzw. 26 legitime Wiederholungen gleicher Form.

| Fall | erstes Interview alt | erstes shared | zweites alt | zweites shared |
|---|---|---|---|---|
| ein Hörersignal | 1/1, 1/2 | erkannt, offen | 1/1, 1/1 | nicht erkannt |
| drei Wörter | 3/3, 3/3 | nicht erkannt | 2/3, 2/2 | nicht erkannt |
| ein Satz | 15/16, 15/15 | 15/16, 15/15 | 3/6, 3/3 | nicht erkannt |
| 5 s | 6/11, 6/7 | 6/11, 6/7 | 14/14, 14/14 | 14/14, 14/14 |
| 15 s | 33/39, 33/34 | 33/39, 33/33 | 28/31, 28/28 | 27/31, 27/27 |
| 30 s | 57/70, 57/60 | 58/70, 58/61 | 77/81, 77/81 | 70/81, 70/73 |
| Beginn (8 s) | 15/15, 15/15 | 15/15, 15/15 | 5/5, 5/5 | 4/5, 4/4 |
| Ende (8 s) | 6/16, 6/14 | 11/16, 11/12 | erkannt, offen (0/16) | 5/16, 5/7 |

Was der Test zeigt:
- Lücken ab etwa 5 s und am Beginn werden erkannt und weitgehend gefüllt.
- Kurze Auslassungen werden erkannt und gefüllt, solange die zweite ASR sie enthält.
- Kurze Auslassungen in beiden Läufen bleiben unerkennbar.
- Am Ende ist die Erkennung nur teilweise wirksam. Die Befunde bleiben dort gemeldet, sind aber oft nicht gefüllt.

Der Test prüft den Mechanismus, nicht die Richtigkeit der eingefügten Wörter.

## Phase 2 – Kuratierung und Editor

**Implementiert:**
- `curation.py` mit Korrekturschema, Anwendung, Konfliktprüfung und kuratierter Fassung;
- Player-Daten v2;
- die CLI `curate` (status, validate, import, apply);
- Integration von `speakers --set/--confirm` in die Korrekturschicht;
- Editormodus in `MARES_Player.html` (JavaScript-Port derselben Semantik);
- gemeinsame synthetische Fixtures in `examples/synthetic/curation/` (20 Fälle).

Entscheidungen: ADR-0037.

An den echten Interviews wurden **keine** Korrekturen erzeugt. Sie haben keine `transcript.corrections.json`.

## Phase 3 – Audioreparatur und Hörprüfung

- Die bestehende Reparatur im zweiten Interview ist unverändert:
  - Kern 170,35–173,57 s;
  - Blenden 170,20–170,35 s und 173,57–173,67 s;
  - Pegel −0,99 dB.
  Der Auftrag nannte „+0,99 dB“; gemessen und angewandt ist −0,99 dB, das Original wird also leicht abgesenkt. Das
  erste Interview hat keine Reparatur.
- Das Hörurteil der Projektleitung („keine Reparatur nötig“) ist für alle zuvor offenen Befunde als
  `reviewed_no_repair` eingetragen, mit Begründung und Datum: 28 im ersten Interview, 51 im zweiten, dazu dort der
  eine `content_lost`-Befund. Es ist nicht als `background` eingetragen.
- Die Absenkungsprüfung belegt jetzt mit den Wörtern der konsolidierten ASR. Dadurch ist je Interview **ein neuer
  Befund** entstanden (`added`). Er ist offen und braucht ein Hörurteil.
- Neu: Regionen-Zusammenfassung und Randbehandlung (`repair.regions`), Urteile `unclear` und `reviewed_no_repair`.
  Die 3-%-Regel ist nur noch ein Hinweis.
- Die Hörfassung des zweiten Interviews wurde nicht neu erzeugt: Reparatur und Studiofassung sind unverändert.

## Phase 4 – Integration und Weitergabe

- `run` rechnet in dieser Reihenfolge:
  1. VAD mit dem ersten GPU-Paket;
  2. Vollständigkeit;
  3. bei Bedarf `asr_repair`;
  4. Konsolidierung;
  5. Transkript.
- `export` stellt das minimale Paket zusammen (Player + je Interview `audio_playback.mp3`, `transcript.player.json`)
  und prüft vorher die Aktualität.
- `processing_report.md` hat neue Zeilen zur ASR-Vollständigkeit und zur Kuratierung.
- Lokales Testpaket (beide Piloten, 5 Dateien, nicht weitergegeben) unter
  `WORKSPACE:exports/v1.2-testpaket-2026-12-10/`.
- v1.1 bleibt als Referenz je Interview in `reference/v1.1/`.

## Subagenten und Modellwahl

| Aufgabe | Typ, Modell, Aufwand | Begründung | Kontext |
|---|---|---|---|
| CORAPAN-Recherche (nur lesend) | general-purpose, Opus, mittel | Viel fremder Code, Bewertung von Designentscheidungen | nur Code und Doku von CORAPAN, keine MARES-Daten |
| Editormodus im Player + Browsertests | general-purpose, Sonnet, hoch | Umfangreiche, gut spezifizierte Implementierung nach festem Python-Vertrag | nur Code, Vertrag, synthetische Fixtures |

Kein Subagent hat Forschungsdaten, Audio oder Transkriptinhalte gesehen. Ursachenanalyse, Pilotläufe und Auswertung
liefen im Hauptkontext und gaben nur Zeiten und Zählungen aus.

## Tests

- Neue Testdateien:
  - `test_transcription_completeness.py` (16);
  - `test_transcription_curation.py` (37, inklusive der gemeinsamen Fixtures);
  - `test_transcription_curation_pipeline.py` (7, inklusive Export);
  - erweitert: `test_transcription_repair.py` (10).
- Die Player-Tests sind auf v2 umgestellt.
- Browsertests (Playwright, synthetische Daten, `file://`), gesamt mit dem bisherigen Player je **140 bestanden** in
  Edge 158 und Firefox 159. Neu ist `test_transcription_player_editor_browser.py`. Es prüft:
  - Gleichheit JS ↔ Python an allen 20 gemeinsamen Fällen (Wörter, Zeiten, IDs, Kennzeichen, Turns, TXT);
  - Rundlauf Download → Import;
  - Fortsetzung einer kuratierten Fassung;
  - Warnungen bei ungesicherten Änderungen;
  - keine Netzanfragen;
  - Wörter ohne Zeit;
  - Bearbeitungszeit bei 7000 Wörtern (Edge typisch 2–9 ms, Firefox 4–12 ms je Änderung).
- Beim Abgleich fielen Lücken in der Python-Validierung auf (fehlende Pflichtschlüssel, doppelte IDs beim Einfügen,
  Zeilenende in IDs) und Kennzeichen, die beim Rundlauf verloren gingen. Beides ist behoben. Die kuratierte Fassung
  trägt dafür `edited` und `attribution_auto`.
- Nachträglich ergänzt: Neben einer kuratierten Fassung schreibt `render` `transcript.auto.player.json`, damit der
  Editor auf der automatischen Basis weiterarbeiten kann.

## Status

Die vier Ebenen sind getrennt zu lesen; die eine folgt nicht aus der anderen:

- **Implementiert:** alles oben Genannte.
- **Getestet:** automatisierte Tests mit synthetischen Daten (s. Tests).
- **Automatisch plausibilisiert:**
  - Pilotläufe (Vorher/Nachher, Übereinstimmung der Quellen);
  - kontrollierter Entfernungstest;
  - Stabilität der Wort-IDs.
- **Menschlich bestätigt:**
  - nur das bereits vorliegende Hörurteil der Projektleitung zu den Absenkungsbefunden;
  - die bestehende Reparatur;
  - die Sprecherzahl.

Nicht menschlich geprüft sind die eingefügten Wörter, die neuen Turns, die zwei neuen Absenkungsbefunde und der offene
ASR-Befund. Wissenschaftlich validiert ist nichts davon.

## Offene Punkte

1. Hörprüfung durch die Projektleitung:
   - der eine offene ASR-Befund im zweiten Interview;
   - je ein neuer Absenkungsbefund;
   - Stichproben der eingefügten Stellen in `asr_completeness_review.html`.
2. Erste echte Kuratierung mit dem Editor, danach `curate import` und `render`.
3. Weitergabe an Studierende nur auf Entscheidung der Projektleitung. Der OneDrive-Lehrordner ist unverändert und
   enthält noch v1.1.
4. **Vorschlag zur Bereinigung des Rechenbereichs auf MaRC3a** (nichts wurde gelöscht). Stand: `runs/` 1,5 GB; dazu
   Umgebungen 13 GB und Modelle 2,6 GB (bleiben).

   | Laufordner | Größe | Inhalt | Vorschlag |
   |---|---|---|---|
   | `RUN-20261203T084053Z-e59ce1` | 20 MB | erster Versuch v1 | löschen |
   | `RUN-20261203T084848Z-5f9a4d` | 30 MB | zweiter Versuch v1 | löschen |
   | `RUN-20261203T085022Z-887439` | 1,1 GB | Enhancement, ASR, Diarisierung v1 (Rohausgaben lokal gesichert) | löschen, nachdem lokal Hashes verglichen sind |
   | `RUN-20261203T091246Z-fc434d` | 103 MB | ASR, Diarisierung | löschen |
   | `RUN-20261203T141607Z-c05b2e` | 63 MB | ASR RE-USE v1.1 | löschen |
   | `RUN-20261210T131125Z-d765d2` | 49 MB | VAD v1.2 | löschen |
   | `RUN-20261210T131359Z-2acba3` | 49 MB | erster Reparaturlauf (ersetzt) | löschen |
   | `RUN-20261210T131859Z-a1e421` | 13 MB | abgebrochener Kontrolltest (Job ohne Abholung) | löschen |
   | `RUN-20261210T131918Z-dd0ba1`, `…131930Z-ba6a1b` | 13 + 37 MB | kontrollierter Entfernungstest | löschen |
   | `RUN-20261210T132410Z-8c5141` | 49 MB | aktueller Reparaturlauf | behalten, bis v1.2 abgenommen ist |

   Alle Ausgaben sind lokal mit Hash im Manifest gesichert. Die Arbeitskopien enthalten Interviewaudio. Eine
   Löschfrist ist weiterhin nicht festgelegt (narratives.md §10).
5. large-v3 als Rückfall ist vorgesehen, aber nicht eingerichtet. Das ist nur bei einem belegten Bedarf nötig.
