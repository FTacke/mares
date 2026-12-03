# Run-Bericht 2026-12-03 – Audio & Transkription v1 (`mares.transcription`) mit End-to-End-Pilot

Journal eines Laufs, keine Spezifikation. Maßgeblich sind [`narratives.md`](../architecture/narratives.md),
[ADR-0032](../decisions/ADR-0032_2026-12-03_marc3a-freigabe-personenbezogene-daten.md) und
[ADR-0033](../decisions/ADR-0033_2026-12-03_narrative-interviews-transkription-v1.md). Der Bericht enthält keine
Transkriptpassagen, keine Personennamen und keine absoluten Datenpfade. Die Pfade zu den Ergebnissen stehen nur in der
Übergabe an die Projektleitung.

Implementiert, getestet und wissenschaftlich validiert sind drei verschiedene Dinge:

- **Implementiert und technisch funktionsfähig:** das Modul und beide Pilotinterviews, durchgehend verarbeitet.
- **Automatisch geprüft:** Zeitintegrität, Lautheit, Signalverlust, ASR-Plausibilität, Konsistenz der Formate und
  Offline-Funktion des Players.
- **Nicht menschlich bestätigt:** Hörqualität der Varianten, Transkriptqualität und Sprecherrollen.

## 1. Ausgangsstand und wiederverwendete Komponenten

- `mares.transcription` enthielt nur eine Beschreibung. MaRC3a war bis zu diesem Tag für personenbezogene Daten gesperrt;
  die Freigabe steht jetzt in ADR-0032.
- Der Audio-Pilot vom Oktober ([Bericht](2026-10-12_audio-enhancement-pilot.md)) lief lokal auf der CPU. Er fand bei
  Resemble Enhance lokale Verschiebungen bis 437 ms.
- Das Pilotmaterial sind zwei Aufnahmen in `INTAKE:inbox/MARES_Narratives_Pilot_v0` mit den IDs `pilot_001` und
  `pilot_002`. Die zweite ist bytegleich mit einer Aufnahme des Oktober-Piloten.
- Wiederverwendet: Roots-Resolver (`mares.core.roots`), Projektregeln, der CORAPAN-Stand D187 (§3) und die Erkenntnisse
  des Oktober-Piloten.

## 2. Implementierte Funktionen

Modul `src/mares/transcription/`. Stufen, Ablage und Bedienung stehen in `narratives.md`; hier nur, was der Lauf gebaut
hat:

- **Intake und Ablage:**
  - `series.py`: IDs, Hashes, Ablehnung von Duplikaten, Konflikten und unlesbaren Dateien;
  - `layout.py`: Übergangsablage, verweigert die Arbeit, sobald `PRIMARY` konfiguriert ist;
  - `audio.py`: Zeitbasis und Kanalregel.
- **Ablauf:**
  - `state.py`: Manifest je Interview mit Gültigkeit über Parameter, Eingabe- und Ausgabe-Hashes; ersetzte Ausgaben
    wandern nach `superseded/`;
  - `pipeline.py`, `cli.py`: Kommandos `run`, `status`, `collect`, `speakers`, `select`, `render`, `--redo <Gruppe>`,
    `--no-wait`.
- **Cluster:**
  - `hpc.py`: SSH-Transport, Job-Bündel, Slurm-Einreichung, Hash-Prüfung bei Up- und Download, Abholung nach
    Unterbrechung;
  - `remote/`: Einrichtungsskript für MaRC3a und vier eigenständige Jobskripte (Resemble, RE-USE, Whisper, DiariZen).
- **Audio:**
  - `master.py`: Mastering-Profil `mares-studio-v1`;
  - `qa.py`: Zeitprüfung, Signalverlust, ASR-Plausibilität, ASR-Vergleich.
- **Gesprächsstruktur:**
  - `attribution.py`: WSA1-Port;
  - `structure.py`: Wortliste, Turns, Sprechervorschlag, Zusammenführung mit menschlichen Zuordnungen.
- **Transkript und Ausgaben:**
  - `transcript.py`: Schema `mares-narrative-transcript/v1`;
  - `export.py`: TXT und Markdown, Konsistenzprüfung;
  - `player.py` mit `templates/player.html`: Offline-Player.
- **Hören und Berichte:**
  - `listening.py`: Clipauswahl aus Diarisierung und Pegel, Vergleichsseite, Sprecherproben;
  - `reports.py`: `enhancement_comparison.html`, `review/speakers.html`, `processing_report.md`.
- **Roots:** neuer Remote-Root `HPC` (`MARES_HPC_ROOT`) in `core/roots.py`, `config/storage_roots.toml` und
  `.env.example`.

## 3. Übernommene CORAPAN-Komponenten und Versionen

CORAPAN blieb read-only:

- Container, Modell-Snapshots, die DiariZen-Umgebung und der DiariZen-Quellcode wurden in den MARES-Bereich auf MaRC3a
  **kopiert** (`readlink -f`, keine Links nach außen). Die Kopien wurden gegen die festgelegten Hashes geprüft.
- Kein CORAPAN-Job, kein CORAPAN-Repository und keine CORAPAN-Konfiguration wurde verändert. Einzige Berührung: Bei der
  Kopie wurde ein eigener, versehentlich angelegter Symlink im MARES-Bereich gezielt entfernt.

| Komponente | Stand |
|---|---|
| Container | `corapan-gpu-2026-09-10.sif` (faster-whisper 1.1.1, CTranslate2 4.8.2, torch 2.8.0+cu128), `py310.sif` |
| Whisper | `mobiuslabsgmbh/faster-whisper-large-v3-turbo@0a363e91…`, `model.bin` SHA-256 geprüft |
| DiariZen | `BUT-FIT/diarizen-wavlm-large-s80-md-v2@027b3e22…`, `pyannote/wespeaker-voxceleb-resnet34-LM@837717dd…`, Code @ `844f5555` |
| Profil | `DIARIZEN_DZ2V2_FB060_PF020` (VBx Fb 0,6, Presence Floor 0,2) |
| WSA1 | `wsa1:95f18969247f78ed`, als eigenständiger Code portiert, Parameter-ID per Test gesichert |

## 4. Modelllizenzen und Revisionen

| Modell | Lizenz | Revision |
|---|---|---|
| Resemble Enhance `enhancer_stage2` | MIT (Code und Gewichte) | Paket 0.0.1; Gewichte per SHA-256 geprüft |
| NVIDIA NemotronLabs RE-USE-laughter | OpenMDW-1.1 | `1b1521dd659608e1e063ada83e0acfe1da473a8b` |
| faster-whisper large-v3-turbo | MIT | wie §3 |
| DiariZen-Gewichte | CC BY-NC 4.0 (nicht-kommerzielle Forschung) | wie §3 |

## 5. HPC-Umgebungen

- MaRC3a, eigener Bereich `$HOME/mares` des Projektkontos (Rechte 700), Apptainer, Slurm.
- Alle Jobs laufen offline (`HF_HUB_OFFLINE=1`) mit eigenem `--home` je Lauf.
- GPU-Klasse `gpu:a100`: A100-PCIE 40 GB, 8 CPUs, 40 GB RAM. Die 80-GB-Knoten sind durch CORAPAN-Jobs desselben
  Kontos belegt (ADR-0033 Nr. 11).
- Umgebungen:
  - Resemble: Python 3.10, torch 2.1.1+cu121, resemble-enhance 0.0.1, deepspeed 0.12.4;
  - RE-USE: Python 3.10, torch 2.4.0+cu121, mamba-ssm 2.2.2, causal-conv1d 1.4.0;
  - ASR und Diarisierung: die kopierten CORAPAN-Container und -Umgebungen.
- Vor den echten Jobs liefen Smoke-Jobs mit synthetischem Audio. Gefunden und behoben:
  - Whisper fand `libcublas.so.12` nicht. Behoben, indem das Skript `torch` vor CTranslate2 importiert; die Decodierung
    bleibt unverändert.
  - Dem DiariZen-Skript fehlte die Option `--report`.

## 6. Audio- und Mastering-Parameter

- **Zeitbasis:** die FFmpeg-Dekodierung des Originals.
- **Modelleingabe:** Mittelwert der Kanäle bei beiden Interviews. Messwerte: Korrelation 0,51 bzw. 0,58; Pegeldifferenz
  0 bzw. 2,7 dB; kein toter Kanal, keine Gegenphase.
- **Arbeitsfassungen:** 48 kHz 24 bit und 16 kHz 16 bit, FLAC.
- **Resemble:** 30-s-Abschnitte, 1 s Überlappung, feste Positionen mit linearer Überblendung, `nfe=64`, `midpoint`,
  `lambd=0.9`, `tau=0.5`, Seed je Abschnitt; Ausgabe 44,1 kHz.
- **RE-USE:** offizielle Chunk-Inferenz, 5 s, Hop 50 %, Hann; Ausgabe 48 kHz.
- **Mastering `mares-studio-v1`:** Kette in `narratives.md` §4. Ergebnis aller sechs Studiofassungen: −19,0 LUFS,
  −1,4 bis −1,5 dBTP, LRA 4,9–6,8 LU.
  - Loudnorm lief jeweils im dynamischen Modus, weil die Lautheitsspanne der Quellen über 7 LU lag. Die Zeitprüfung zeigt
    auch dann keine Verschiebung: gemastertes Original höchstens 3,1 ms.
- **Player-Audio:** MP3 mit 128 kbit/s aus der gewählten Studiofassung. Gegen das FLAC geprüft: Versatz 0,0 ms.

## 7. Laufzeiten und Ressourcen

Beide Interviews zusammen (1011 s + 2888 s Audio), je Stufe ein Slurm-Job auf einer A100 40 GB:

| Stufe | Job-Wandzeit | reine Modellzeit |
|---|---|---|
| Resemble | 284 s | 66 s + 186 s |
| RE-USE | 881 s | 222 s + 632 s |
| Whisper (Original) | 77 s | 14 s + 58 s Decodierung |
| DiariZen | 101 s | – |

Wartezeit in der Queue: einige Minuten bis etwa eine Stunde, abhängig von CORAPAN-Jobs desselben Kontos. Lokale Stufen
(Mastering, Prüfungen, Transkript, Player) brauchten auf dem Arbeitsplatz zusammen etwa 15 min.

## 8. Ergebnisse für beide Pilotinterviews

| | pilot_001 | pilot_002 |
|---|---|---|
| Dauer | 16:51 | 48:08 |
| Resemble: Zeitprüfung | **nicht freigegeben**: Median +10,7 ms, lokal bis 38 ms, Chunk-Grenzen bis 25 ms | **nicht freigegeben**: Median +6,6 ms (Grenze 5 ms), lokal bis 16,5 ms |
| RE-USE: Zeitprüfung | bestanden: lokal ≤ 1,7 ms | bestanden: lokal ≤ 9,7 ms |
| gemastertes Original | bestanden: lokal ≤ 1,5 ms | bestanden: lokal ≤ 3,1 ms |
| möglicher Signalverlust (Studio gegen Original) | Resemble 9,0 s, RE-USE 4,9 s | Resemble 88,7 s, RE-USE 64,8 s |
| vorläufige Hörfassung (automatisch) | gemastertes Original | gemastertes Original |
| Whisper-Wörter / Segmente | 2267 / 220 | 6430 / 2381 |
| Diarisierung: Cluster | 4 (zwei Hauptsprecher, zwei Kleinstcluster mit 2,2 % und 0,1 %) | 3 (zwei Hauptsprecher, ein Kleinstcluster mit 1 s) |
| Redeanteil der Hauptsprecher | 79 % / 19 % | 74 % / 26 % |
| WSA1: zugeordnet / Überlappung / nicht zugeordnet | 88 % / 4 % / 8 % | 88 % / 4 % / 8 % |
| Turns | 406 | 1208 |
| Ausgaben | Transkript JSON, TXT, MD, Player, MP3, Studio-FLAC, Sprecherproben | dto. |

- Die Hörvergleichsseite zeigt je Interview 4 Ausschnitte von 30 s in 4 Fassungen: Original in Ausgangslautheit,
  Original pegelangeglichen, Resemble, RE-USE.
- Die zweite ASR auf der Resemble-Fassung lief nicht, weil deren Zeitprüfung nicht bestand (Vorgabe). Der ASR-Vergleich
  entfällt deshalb in diesem Lauf.

## 9. Technische Qualitätsbefunde

- **Resemble.**
  - Die feste Abschnittsplatzierung hat die großen Sprünge beseitigt. Es gibt keine Häufung an Chunk-Grenzen und keine
    Drift (−1,8 ms).
  - Übrig bleibt ein **systematischer positiver Versatz** von 6–11 ms mit größerer Streuung als bei den anderen
    Fassungen. Vermutete Ursache ist die Latenz der Synthese des Modells. Bestätigt ist das nicht: Das synthetische
    Smoke-Signal ist periodisch und erlaubt keine eindeutige Messung.
  - Eine Kompensation um einen festen Wert würde pilot_001 nicht freigeben, denn lokal blieben bis etwa 29 ms. Sie
    wurde deshalb nicht eingebaut.
  - Für die Wortmarkierung im Player wäre der Versatz kaum wahrnehmbar. Die Freigaberegel ist aber bewusst strenger,
    und ihre Schwellen wurden nachträglich nicht geändert.
- **Signalverlust.** Beide Modelle senken bei pilot_002 einzelne Passagen um mehr als 20 dB ab, an denen im Original
  Sprache liegt: 141–186 kurze Stellen, zusammen 65–89 s. Das passt zu einer leisen Stimme, die als Störung behandelt
  wird. Für RE-USE ist dokumentiert, dass es bei Überlappung die dominante Stimme bevorzugt. Ob dabei Inhalte verloren
  gehen, muss eine Person anhören.
- **Automatische Wahl.** Sie verlangt höchstens 3 s möglichen Verlust und wählt deshalb bei beiden Interviews das
  gemasterte Original, das ebenfalls −19 LUFS hat. Das ist die „sichere Audiofassung“ des Auftrags für den Fall, dass
  beide Enhancement-Fassungen Befunde haben.
- **Whisper.**
  - Sprache `es` mit Wahrscheinlichkeit 1,0, über 99 % der Segmente mit Temperatur 0, Median-`avg_logprob` −0,22.
  - Keine Segmente außer Reihenfolge, keine auffälligen Wiederholungsschleifen (längste Folge: 6 identische
    Ein-Wort-Segmente), keine leeren Minuten, Abdeckung bis zum Ende.
  - Bei pilot_002 sind die Segmente sehr kurz (Median 2 Wörter, 0,86 s). Das ist eine Eigenart der Segmentierung; die
    Turns entstehen aus Wörtern und Diarisierung, nicht aus Segmenten.
  - 7,7 % bzw. 12,5 % der Wörter haben eine Wahrscheinlichkeit unter 0,5.
- **Sprecherstruktur.** Je zwei Hauptsprecher, plausibel für ein Interview mit zwei Personen. Die Kleinstcluster sind
  als `UNK` vorgeschlagen und als möglicherweise keine eigene Person gekennzeichnet.
- **Konsistenz.**
  - TXT und Markdown werden beim Rendern gegen das JSON geprüft; die Stufe bricht bei einer Abweichung ab.
  - Wortzeiten: keine Wörter ohne Zeit.
  - Player: Anzahl der Wortelemente gleich der Wortanzahl im JSON.
- **Offline-Player (Edge headless, `file://`, beide echten Player):**
  - Laden in 140–170 ms;
  - Audiodauer passt zur Aufnahme;
  - Wiedergabe läuft, Wortmarkierung nach Sprung vorhanden;
  - nur `file://`-Anfragen, keine Konsolenfehler;
  - kein Namensbestandteil des Original-Dateinamens in Derivatnamen, Titel oder Kopf.
  Dieser Test gibt nur Zahlen und Ja/Nein aus.
- **Originale.** SHA-256 nach dem Lauf identisch mit dem Intake-Stand. Im Intake-Ordner wurde nichts verschoben,
  umbenannt oder angelegt.

## 10. Testresultate

- Gesamte Suite (`pytest`) mit allen neuen Tests: 729 bestanden, 1 übersprungen (Browser-Test ohne Playwright in
  `.venv`). Danach kam ein Test für die Sprecheränderung hinzu; er besteht ebenfalls.
- Die Netzwerkmodule (`network_v0`, `network_v1`) sind unverändert grün.
- Der Browser-Smoke-Test des Player-Templates mit synthetischem Fall (Playwright, Edge, `file://`): 52 von 52 Prüfungen
  bestanden. Geprüft wurden Wiedergabe, Navigation, Wortmarkierung, Suche, Sprecheranzeige, Download, mobile Breite,
  keine Netzanfragen.
- Die neuen Tests decken ab:
  - Intake und ID-Erkennung, Konflikte und Duplikate;
  - Manifest, Wiederaufnahme und ungültig gewordene Stufen;
  - Remote-Root;
  - Schema-Validierung, WSA1 (Parameter-ID, Fälle), Turn-Bildung, Zeitformate, Exportkonsistenz;
  - Sprecheränderung ohne GPU, Player-Erzeugung und sichere Einbettung;
  - Mastering-Zeitneutralität, Clipauswahl;
  - Speichergrenzen: kein Fallback bei konfiguriertem `PRIMARY`, keine Pfadliterale.

## 11. Bekannte Einschränkungen

- Resemble ist nach der Freigaberegel nicht freigegeben (§9). Ursache und mögliche Kompensation sind offen.
- Die Signalverlustmessung zeigt Kandidaten, keine Belege für Inhaltsverlust.
- Transkripte und Sprecherrollen sind automatisch und ungeprüft. Es gibt keine WER, weil ein Referenztranskript fehlt.
- Die Übergangsablage in `INTAKE` ist nicht erhalten und nicht gesichert (ADR-0033).
- Für die Laufordner auf MaRC3a gibt es keine Löschfrist und keine automatische Löschung. Sie enthalten Arbeitskopien
  der Pilotaudios.
- Es gibt kein Korrekturwerkzeug und keine Pseudonymisierung.
- Ein SSH-Verbindungsabbruch beim Abfragen hat `collect` einmal beendet. Seitdem gilt: `wait` toleriert kurze Abbrüche,
  die Jobliste wird nach jedem Job fortgeschrieben, und ein beendeter Job wird nicht mehr als Fehler gelesen.

## 12. Ausstehende menschliche Entscheidungen

1. **Hörfassung:** Resemble, RE-USE oder gemastertes Original, nach Anhören der Vergleichsseite und der als
   Signalverlust markierten Stellen.
   - Wechsel zu einer freigegebenen Variante: `select <Serie> <ID> --studio reuse --by <Kürzel>`.
   - Resemble kann erst Hörfassung werden, wenn über eine Kompensation oder eine geänderte Freigaberegel entschieden ist.
2. **Sprecherrollen:** Zuordnung bestätigen oder korrigieren, mit den Proben in `review/speakers.html`, dann `speakers …
   --confirm`. Die Kleinstcluster prüfen.
3. **Löschfrist** für Laufordner auf MaRC3a.
4. **Weitergabe** von Playern an Studierende. Sie geschieht nicht automatisch.

## 13. Bedienung für künftige Interviews

1. Aufnahmen in `INTAKE:inbox/<Serie>/` ablegen. Der Dateiname beginnt mit der ID, zum Beispiel `pilot_003_….m4a`.
2. `python -m mares.transcription run <Serie>` ausführen. Neue Interviews werden verarbeitet, bestehende nur bei
   Änderungen. Mit `--no-wait` kehrt der Aufruf nach der Einreichung zurück; ein späterer Aufruf holt die Ergebnisse ab.
3. `python -m mares.transcription status <Serie>` zeigt den Stand.
4. Sprecher und Hörfassung festlegen (§12). Danach `render <Serie>`; das braucht keine GPU.

Voraussetzungen und Einrichtung des Rechenbereichs: `narratives.md` §8.

## 14. Lokale Pfade

Die genauen lokalen Pfade zu Playern, Transkripten, Vergleichsseite und Verarbeitungsbericht stehen in der
Übergabenachricht an die Projektleitung, nicht in diesem versionierten Bericht. Logisch liegen sie in
`INTAKE:narratives/MARES_Narratives_Pilot_v0/`.

## Subagenten und Modellwahl

Die Verantwortung blieb beim Hauptagenten (Opus 5.5). Er hat Architektur, Pipeline, HPC-Anbindung, Mastering,
Zeitprüfung, Clusterbetrieb, Auswertung und Dokumentation selbst übernommen und die Ergebnisse der Subagenten geprüft
und integriert.

| Aufgabe | Modell / Aufwand | Ergebnis |
|---|---|---|
| Rekonstruktion des CORAPAN-Stands D187 (Pins, Parameter, Ablauf) | Opus 5.5, mittel | Grundlage für §3 |
| Port DiariZen-GPU-Pass und WSA1 mit Tests | Opus 5.5, mittel | `remote/diarize_dz2v2.py`, `attribution.py`, Tests |
| Lesen der Modellseiten RE-USE und Resemble (Lizenz, Inferenz) | Sonnet 5.5 | Lizenz- und Parameterangaben |
| Offline-Player mit Browser-Smoke-Test | Sonnet 5.5, hoch | `player.py`, Template, Tests |
| Clipauswahl, Vergleichs- und Sprecherseiten | Sonnet 5.5, hoch | `listening.py`, Tests |
| Kern- und FFmpeg-Tests | Sonnet 5.5, mittel | `test_transcription_core.py`, `test_transcription_audio.py` |

Haiku wurde nicht eingesetzt. Kein Subagent hat Forschungsaudio oder Transkriptinhalte gelesen.
