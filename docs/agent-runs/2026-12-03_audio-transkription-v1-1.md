# Run-Bericht 2026-12-03 – Audio & Transkription v1.1: Speaker Continuity, RE-USE-Produktion, universeller Player

Journal eines Laufs, keine Spezifikation. Maßgeblich sind [`narratives.md`](../architecture/narratives.md) und
[ADR-0034](../decisions/ADR-0034_2026-12-03_narrative-interviews-v1-1-reuse-speaker-continuity-player.md). Vorlauf:
[Run-Bericht v1](2026-12-03_audio-transkription-v1.md).

Der Bericht enthält keine Transkriptpassagen, keine Personennamen und keine absoluten Datenpfade. Die Ursachenanalyse
arbeitete nur mit Kennzahlen, Zeiten, Clustern und Wortklassen (Hörersignal, Funktionswort), nie mit Transkripttext im
Kontext des Agenten. Die Pfade zu den Ergebnissen stehen nur in der Übergabe an die Projektleitung.

Zu unterscheiden sind fünf Stufen:

| Stufe | Was |
|---|---|
| **Implementiert** | RE-USE als reguläre Hörfassung, Sprachabsenkung v2, RE-USE-ASR mit Vergleich, Speaker Continuity `mares-sc1`, Schema v2, Turns v2, Hör- und Prüfseiten, universeller Player, CLI |
| **Technisch getestet** | synthetische Tests der neuen Stufen; Player-Browsertests in Edge, Chrome und Firefox; Smoke-Test mit den echten Pilotpaketen in Edge und Firefox (§7) |
| **Automatisch plausibilisiert** | Zeitprüfung, Sprachabsenkung, ASR-Vergleich, Strukturkennzahlen vorher/nachher (§3–§5) |
| **Von einer Person bestätigt** | Hörurteil „RE-USE klingt am besten“ und Sprecherzahl 2 für beide Piloten (Projektleitung, Auftrag v1.1) |
| **Offen** | Hörprüfung der Absenkungsbefunde, Vorher-Nachher-Prüfung der Sprecherstruktur, Bestätigung der Sprecherrollen, Weitergabe, HPC-Löschfrist (§9) |

Keines der Ergebnisse ist wissenschaftlich validiert. Die Kennzahlen zeigen, dass die Struktur konsistenter mit der
akustischen Evidenz ist, nicht, dass sie richtig ist.

## 1. Ziel und Scope

Auftrag der Projektleitung nach der Begutachtung des v1-Piloten. Er umfasste sieben Punkte:

1. RE-USE-laughter + Mastering als reguläre Hörfassung, Resemble nur noch als Referenz.
2. Die gemeldeten möglichen Signalverluste (4,9 s bzw. 64,8 s) untersuchen und die pauschale 3-s-Regel ersetzen.
3. Eine vollständige RE-USE-ASR mit unveränderter Konfiguration, verglichen mit der Original-ASR.
4. Die fragmentierte Sprecherstruktur mit einer eigenen, versionierten Stufe beheben, unter Nutzung der bekannten
   Sprecherzahl.
5. Ein universeller Player statt einer HTML-Datei je Interview.
6. Beide Piloten neu exportieren.
7. Tests, Dokumentation, Commit.

Nicht im Scope: Änderungen an CORAPAN (nur gelesen), Weitergabe an Studierende, Bereinigung von HPC-Arbeitskopien.

## 2. Durchgeführte Änderungen

Code in `src/mares/transcription/`:

| Datei | Änderung |
|---|---|
| `pipeline.py` | `mares-narratives/v1.1`; RE-USE als Standardvariante, Resemble nur mit `--with-resemble`; neue Stufen `asr_input_reuse`, `asr_reuse`, `loss_reuse`; Auswahlregel neu; `speakers.json` v2 (Sprecherzahl, Clusterentscheidungen); Transkriptstufe mit Continuity, Code-Digest in den Parametern; einmalige v1-Referenz; `render` schreibt `transcript.player.json` und `MARES_Player.html` |
| `continuity.py` (neu) | Speaker Continuity `mares-sc1` (§4) und Strukturkennzahlen |
| `structure.py` | Turns nach Person; `mares-turns/v2` (Teilung ohne Satzzeichen an Pausen ≥ 0,8 s); Sprechervorschlag auf Personenebene |
| `transcript.py` | Schema v2 neben v1 (Evidenzfelder, `reconstructed`, Rollen) |
| `qa.py` | Sprachabsenkung v2 (`speech_attenuation`, `missing_words`) |
| `review.py` (neu) | Hörprüfung Signalverlust und Vorher-Nachher-Review der Sprecherstruktur |
| `reports.py` | Verarbeitungsbericht mit neuen Stufen, ASR-Vergleich, Absenkung, Strukturkennzahlen |
| `cli.py` | `speakers --expected/--merge/--separate`, `loss`, `render --legacy-player`, `run --with-resemble` |
| `player.py`, `templates/mares_player.html` (neu) | Player-Datenformat `mares-player-transcript/v1`, universeller Player |

Dokumentation: ADR-0034 (neu), `narratives.md` (auf v1.1 umgeschrieben), `modules.md`, `overview.md`,
`storage-contract.md`, `README.md`.

## 3. Signalverlust

**Untersuchung der v1-Werte.** Die v1-Messung suchte Pegelabfälle in Whisper-Wortspannen. Diese Spannen reichen in
Pausen hinein. Der größte Teil der gemeldeten Dauer lag außerhalb diarisierter Sprache: 4,3 von 4,9 s bzw. 43,3 von
64,8 s. Die v1-Messung erfasste damit überwiegend Hintergrund.

**Neue Messung (v2).** Gemessen wird je exklusivem Diarisierungssegment, RE-USE-Studiofassung gegen das gleich
gemasterte Original. Belegt werden Befunde mit fehlenden Wörtern der RE-USE-ASR.

| | pilot_001 | pilot_002 |
|---|---|---|
| Befunde (≥ 10 dB) mit Wörtern | 28 | 52 |
| belegt fehlende Wörter | 42 (1,8 %) | 35 (0,5 %) |
| gravierend (≥ 3 %) | nein | nein |

Die Sprache der Hauptsprecher ist praktisch nicht abgesenkt: Median je Segment 0,2–1,1 dB über alle Hauptsprecher
beider Interviews.

In pilot_001 entfernt RE-USE den Kleinstcluster `SPEAKER_03` fast vollständig: Median 28 dB, 30 von 32 Wörtern fehlen
in der RE-USE-ASR. Nach Clusterlage und Wortklassen handelt es sich vermutlich um leise Hörersignale. Gehört hat das
noch niemand.

Die Hörprüfungsseite stellt je Befund drei Fassungen nebeneinander: Original, gemastertes Original, RE-USE. Dazu kommt
ein Beispiel der v1-Messung. Die Seite läuft offline; ihre Ausschnitte liegen in der Serienablage.

**Ergebnis für die Auswahl.** Beide Piloten spielen jetzt RE-USE (automatisch, vorläufig). Alle Befunde sind offen
(`qa/loss_review.json`), bis die Projektleitung sie beurteilt.

## 4. RE-USE-ASR

Slurm-Job 11846361 auf MaRC3a, gleiche Whisper-Konfiguration wie die Original-ASR, Eingabe RE-USE-Studiofassung 16 kHz.
Der Vergleich (`qa/asr.json`) ist diagnostisch, ohne Referenztranskript, also keine WER.

| | pilot_001 | pilot_002 |
|---|---|---|
| Wörter p < 0,5 (Original → RE-USE) | 7,7 % → 3,6 % | 12,5 % → 11,5 % |
| Hörersignale gelöscht / neu | 98 / 10 | hier nicht berichtet |
| Lücken ≥ 3 Wörter fehlend / hinzugefügt | 18 / 1 | hier nicht berichtet |
| längste Folge identischer Segmente (Original / RE-USE) | hier nicht berichtet | 6 / 13 |

**Entscheidung:** ASR-Grundlage bleibt das Original (ADR-0034, Entscheidung 3). Hörfassung und Textgrundlage fallen
damit auseinander.

## 5. Speaker Continuity

**Ursachenanalyse.** Die Fragmentierung entsteht in der Wortzuordnung, nicht in der Diarisierung:

- WSA1 ordnet nach dem Wortmittelpunkt zu. Whisper dehnt das erste Wort eines Segments in die Pause davor.
- Nicht zugeordnete Wörter dauern im Median 0,54 bzw. 0,72 s.
- Von ihnen überlappen 159 von 177 bzw. 524 von 537 trotzdem ein Segment, 148 bzw. 429 nur das einer Person.
- In pilot_002 hat die ASR kaum Satzzeichen (1,7 % Satzenden, 2,7 Wörter je Segment). Die Lesefassung brauchte deshalb
  eine Teilung ohne Satzzeichen.

**Kleinstcluster.**

- pilot_001 `SPEAKER_03`: 44 Segmente von im Median 0,44 s. Die Embeddings sind inkohärent (Selbstähnlichkeit 0,67;
  0,35 zum Interviewer, 0,21 zur interviewten Person). Der Cluster wird deshalb nicht zugeschlagen.
- pilot_002 `SPEAKER_02`: per Embedding dem Interviewer zugeschlagen (0,56 gegen 0,29).

**Methode** `mares-sc1`: die Regeln in `narratives.md` §6. Die Parameter sind aus den gemessenen Fehlerklassen
abgeleitet, nicht aus einer Ziel-Turnzahl. Ein lokales Sprachmodell (Gemma auf MaRC3a) wurde geprüft und nicht
eingesetzt; die Begründung steht in ADR-0034, Entscheidung 6.

**Vorher (WSA1, v1) → nachher (mares-sc1):**

| | pilot_001 | pilot_002 |
|---|---|---|
| Turns | 406 → 131 | 1208 → 316 |
| Beiträge (ohne Lesefortsetzungen) | 404 → 117 | 1208 → 302 |
| Ein-Wort-Beiträge | 172 → 27 | 575 → 49 |
| `UNK`-Beiträge | 146 → 12 | 499 → 17 |
| Wörter ohne Sprecher | 7,8 % → 0,6 % | 8,4 % → 0,3 % |
| rekonstruiert zugeordnete Wörter | 9,2 % | 8,4 % |
| Sprecherwechsel innerhalb eines Whisper-Segments | 68 % → 33 % | 43 % → 20 % |
| Median Beitragslänge | 7 Wörter | 11 Wörter |

Weitere Kennzahlen:

- Wechsel nach einem Wort ohne Satzzeichen (pilot_001): 43 % → 16 %.
- Lesefortsetzungen: je 14.
- Beiträge ≥ 60 Wörter: 12 bzw. 27.

**Regelzählung** (Wörter):

| Regel | pilot_001 | pilot_002 |
|---|---|---|
| akustisch (WSA1) | 2045 | 5868 |
| `partial_coverage` | 100 | 408 |
| `gap_closure` | 51 | 52 |
| `minor_cluster_continuation` | 34 | – |
| `boundary_asr_segment` | 5 | 35 |
| `boundary_pause` | 11 | 13 |
| `boundary_coverage` | – | 5 |
| `island_continuation` | 5 | 26 |
| `minor_cluster_reply_two_speakers` | 3 | – |
| `cluster_merge` | – | 1 |
| offen | 13 | 22 |

Ein Teil der weggefallenen Hörersignal-Beiträge erklärt sich so:

- Viele waren schon akustisch derselben Person zugeordnet und nur durch `UNK`-Fragmente getrennt.
- Andere deckt jetzt Teilüberdeckung ab.

Hörersignale mit akustischer Evidenz für die andere Person bleiben eigene Beiträge.

**Prüfseite.** Die Vorher-Nachher-Seite zeigt ausgewählte Passagen vorher (WSA1) und nachher nebeneinander:

- Beginn;
- Inselkorrekturen, Kleinstcluster, offene Wörter;
- dichteste Rekonstruktion;
- langer Erzählbeitrag, kurze eigene Beiträge.

Dazu gibt es Audio des gemasterten Originals und Wortmarkierung.

## 6. Universeller Player

`MARES_Player.html` liegt einmal in der Serienablage, `transcript.player.json` je Interview (Format und Verhalten:
`narratives.md` §8). Die alten `player.html` der Piloten liegen mit der ersten v1-Fassung in `reference/wsa1-v1/`. Der
Player listet Unterordner eines vollständigen Pakets nicht als eigenes Interview.

## 7. Tests

**Bestandene Tests:**

- **Gesamte Suite:** 772 bestanden, 2 übersprungen (Browsertests ohne verfügbaren Browser beziehungsweise Playwright).
- **Neue synthetische Tests:**
  - `test_transcription_continuity.py`: 25 Tests zu Personenbildung, Merge-Schwellen, Hand-Entscheidungen, allen
    Regeln, Hörersignal-Schutz, Sprecherzahl 2/3/unbekannt und Kennzahlen.
  - Ergänzungen in `test_transcription_core.py`:
    - Auswahlregel mit Absenkung und Urteilen;
    - Sprachabsenkung an synthetischen Tönen;
    - einmalige v1-Referenz;
    - `speakers --expected/--merge/--separate`.
  - Player-Tests (`test_transcription_player_universal*.py`), darunter Browsertests in Edge 158, Chrome 158 und
    Firefox 159: je 38 bestanden. Zusammen mit den bestehenden Player-Tests 109 bestanden in Edge und Firefox.
- **Smoke-Test mit den echten Pilotpaketen** (lokal, Edge und Firefox, ohne Ausgabe von Inhalten):
  - Der Serienordner listet genau die zwei Interviews; Einzelordner öffnen direkt.
  - Die Audiodauer stimmt auf die Millisekunde mit dem JSON überein.
  - Turns 131 bzw. 316; die Wortmarkierung läuft.
  - Keine nicht lokalen Anfragen, keine Seitenfehler, kein Namensbestandteil des Originaldateinamens in der Seite.

**Nicht getestet:**

- der native Ordnerdialog des Betriebssystems;
- Safari und mobile Browser;
- Drag-and-drop (nicht vorhanden).

## 8. Status der Piloten

- Alle Stufen beider Interviews sind erledigt.
- Auswahl: Hörfassung RE-USE, ASR-Grundlage Original (automatisch, vorläufig).
- `expected_speakers = 2`, gesetzt mit Verweis auf den Auftrag der Projektleitung.
- Sprecherrollen: vorgeschlagen, nicht bestätigt.
- Neu exportiert: Transkript v2, TXT, Markdown und Player-Daten.
- Neu erzeugt: Verarbeitungsbericht, Hörprüfung Signalverlust, Vorher-Nachher-Review.
- Vorhandene Resemble-Ergebnisse und HPC-Laufordner sind unverändert erhalten; nichts wurde gelöscht.

## 9. Offene Punkte

**Entscheidungen der Projektleitung:**

1. Absenkungsbefunde anhören und beurteilen (`loss … --set`). Erst danach ist die RE-USE-Auswahl mehr als vorläufig.
2. Vorher-Nachher-Review der Sprecherstruktur prüfen; Sprecherrollen bestätigen (`speakers … --confirm`).
3. Löschfrist der HPC-Arbeitskopien (weiter offen, nicht eigenmächtig bereinigt).
4. Weitergabe an Studierende (nicht automatisch; das reduzierte Paket ist nicht anonymisiert).

**Einschränkungen:**

- Die Regeln sind an zwei Interviews mit zwei Sprechenden abgeleitet. Drei Sprechende sind nur synthetisch getestet.
- Die Wortlisten sind spanisch.
- Ein Korrekturwerkzeug und Pseudonymisierung fehlen weiterhin.

## Subagenten und Modellwahl

Die Verantwortung lag beim Hauptagenten (Opus 5.5). Er übernahm selbst:

- Ursachenanalyse und Methode der Speaker Continuity;
- Signalverlustanalyse und ASR-Vergleich;
- Pipeline-Integration, Prüfseiten und Dokumentation.

Er prüfte das Ergebnis des Subagenten und ergänzte es: Filter für Unterordner, Testfall, Smoke-Test mit echten Daten.

| Aufgabe | Modell / Aufwand | Ergebnis |
|---|---|---|
| Universeller Player mit Datenformat und Browsertests | Sonnet 5.5, hoch | `player.py`, `templates/mares_player.html`, `test_transcription_player_universal*.py` |

Der Subagent arbeitete nur mit synthetischen Daten und hat kein Forschungsaudio und keine Transkriptinhalte gelesen.
