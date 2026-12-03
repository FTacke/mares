# Narrative Interviews – Audio, Transkription, Player (`mares.transcription`)

**Status: implementiert (v1, 2026-12-03).** Entscheidungen und Begründungen:
[ADR-0032](../decisions/ADR-0032_2026-12-03_marc3a-freigabe-personenbezogene-daten.md) (MaRC3a),
[ADR-0033](../decisions/ADR-0033_2026-12-03_narrative-interviews-transkription-v1.md) (Modul).
Code: [`src/mares/transcription/`](../../src/mares/transcription/). Bedienung: §8.

Das Modul macht aus Interviewaufnahmen in einem Intake-Ordner Studio-Hörfassungen, automatische Gesprächstranskripte mit
Sprecherzuordnung und Wortzeiten sowie portable Offline-Player. Es ist für Inhalte gebaut, nicht für phonetische oder
gesprächsanalytische Feinanalyse.

## 1. Ablage

| Was | Wo | Bemerkung |
|---|---|---|
| Originale | `INTAKE:inbox/<Serie>/` | nur gelesen; nie verschoben, umbenannt oder gelöscht |
| Serienablage | `INTAKE:narratives/<Serie>/` | **Übergangsablage** (ADR-0033), solange `PRIMARY` nicht eingerichtet ist; kein Primärarchiv, keine Preservation, kein Backup |
| Arbeitsdateien | `WORKSPACE:runs/<RUN-ID>/narratives/<Serie>/` | Job-Bündel für den Cluster; regenerierbar |
| Rechenbereich | Remote-Root `HPC` (`MARES_HPC_ROOT`) | Umgebungen, Gewichte, `runs/<RUN-ID>/<Stufe>/`; Audio dort nur als Arbeitskopie |

Ist `PRIMARY` konfiguriert, verweigert das Modul die Arbeit, bis der reguläre Weg (Preservation, dann
`PRIMARY:derived/transcripts/`) implementiert ist; es weicht nicht in die Übergangsablage aus.

## 2. Kennungen

- **Interview-ID**: führender Teil `<Buchstaben>_<drei Ziffern>` des Dateinamens, klein geschrieben (`pilot_001`). Der Rest des
  Namens – oft ein Personenname – erscheint in keiner Ausgabe, keinem Player und keinem Dateinamen eines Derivats; er steht
  nur als Originalname in `series.json` der Serienablage.
- Die IDs sind **provisorische Pilotkennungen**, kein Identifikatorensystem. Die Zuordnung zu einer Fall-ID ist das Feld
  `case_id` (in `series.json`, übernommen ins Transkript).
- **Sprecher**: technische IDs der Diarisierung (`SPEAKER_00` …, nach erstem Einsatz) sind von Anzeigenamen getrennt.
  `speakers.json` ordnet zu: `INT` (interviewende Person), `PILOT_001` (interviewte Person = Interview-ID in
  Großbuchstaben), `SPK_03` … (weitere Person), `UNK` (nicht zuordenbar). Der automatische Vorschlag (meiste Redezeit →
  interviewte Person, zweitmeiste → `INT`) ist **vorläufig**, bis eine Person `status: confirmed` setzt.

## 3. Stufen

| # | Stufe | Ort | Eingabe → Ausgabe |
|---|---|---|---|
| 1 | Intake | lokal | Intake-Ordner → `series.json` (IDs, Hashes, Eigenschaften, Ablehnungen: ohne ID, Konflikt, Duplikat, unlesbar) |
| 2 | Vorbereitung | lokal | Original → `source/mono_48k.flac` (Modelleingabe), `source/mono_16k.flac` (ASR, Diarisierung) |
| 3 | Enhancement | MaRC3a | `mono_48k` → `enhancement/raw/{resemble,reuse}.flac` |
| 4 | Mastering | lokal | Rohausgabe (und Original) → `enhancement/{resemble,reuse,original}_studio.flac` |
| 5 | Zeitprüfung | lokal | Original vs. Rohausgabe und Studiofassung → `qa/timing_<Variante>.json` |
| 6 | ASR | MaRC3a | `mono_16k` → `asr/original.json`; Resemble-Studiofassung (nur nach bestandener Zeitprüfung) → `asr/resemble.json` |
| 7 | Diarisierung | MaRC3a | `mono_16k` des Originals → `diarization/dz2v2.json`, `evidence.npz` |
| 8 | Transkript | lokal | ASR + Diarisierung + WSA1 + `speakers.json` → `transcript.json` |
| 9 | Hörfassung | lokal | gewählte Studiofassung → `audio_studio.flac`, `audio_playback.mp3` |
| 10 | Export, Player | lokal | `transcript.json` → `transcript.txt`, `transcript.md`, `player.html` |
| 11 | Serienseiten | lokal | Hörvergleich `enhancement_comparison.html`, `review/speakers.html`, `processing_report.md` |

**Zeitbasis.** Die dekodierte PCM des Originals, wie FFmpeg sie ausgibt: Sample 0 ist das erste dekodierte Sample;
Encoder-Delay und Priming entfernt FFmpeg nach den Angaben des Containers. Jede Arbeitsfassung, Modelleingabe und
Hörfassung stammt aus dieser einen Dekodierung.

**Kanäle.** Mittelwert der Kanäle (behält, was jedes Mikrofon aufnahm). Ausnahmen werden gemessen: ein Kanal ≥ 20 dB leiser
→ der andere; Gegenphase (Korrelation ≤ −0,3) → der lautere. Entscheidung und Messwerte stehen im Manifest.

**Wiederaufnahme und Gültigkeit.** Je Interview hält `manifest.json` für jede Stufe Parameter-Digest, Eingabe-Hashes und
Ausgabe-Hashes. Eine Stufe läuft erneut, wenn sich eines davon ändert oder eine Ausgabe auf der Platte anders ist. Folgen:
Neue Sprecherkürzel erneuern nur Transkript, Export und Player. Ein neues Player-Template erneuert nur `render`. Ein neues
Mastering verwendet die Modell-Rohausgaben weiter. Eine andere ASR-Grundlage ist am Eingabe-Hash erkennbar. Ausgaben, die
eine GPU-Stufe ersetzen würde, wandern vorher nach `superseded/<Zeit>/`. Laufende Cluster-Jobs stehen in `hpc_jobs.json`;
ein unterbrochener Lauf holt sie beim nächsten Aufruf ab.

## 4. Modelle und Parameter

| Stufe | Modell | Festlegung |
|---|---|---|
| Enhancement A | Resemble Enhance `enhancer_stage2` (MIT) | volle Enhancement-Funktion, `nfe=64`, `midpoint`, `lambd=0.9`, `tau=0.5`; 30-s-Abschnitte, 1 s Überlappung, **feste Positionen** mit linearer Überblendung statt der paketeigenen Kreuzkorrelations-Zusammenführung; Seed je Abschnitt |
| Enhancement B | NVIDIA NemotronLabs RE-USE-laughter @ `1b1521dd` (OpenMDW-1.1) | offizielle Chunk-Inferenz: 5-s-Hann-Fenster, Hop 50 %, letzter Abschnitt rechtsbündig, kein BWE |
| Mastering | FFmpeg, Profil `mares-studio-v1` | Hochpass 70 Hz, EQ −2 dB @ 250 Hz / +1,5 dB @ 3,5 kHz, De-Esser, `dynaudnorm` (Sprecherausgleich, Schwelle ≈ −40 dBFS), Kompressor 2:1, Loudnorm zweistufig auf −19 LUFS (FFmpeg wechselt in den dynamischen Modus, wenn die Lautheitsspanne der Quelle über 7 LU liegt; der Modus steht im Manifest, die Zeitprüfung gilt auch dann), statische Korrektur auf ≤ −1 dBTP; identisch für alle Varianten |
| ASR | faster-whisper large-v3-turbo @ `0a363e91` (MIT) | wie CORAPAN D187: CUDA, FP16, `beam_size=3`, `language=es`, `word_timestamps`, `vad_filter=False`, sonst Bibliotheksstandard |
| Diarisierung | DiariZen v2 `DIARIZEN_DZ2V2_FB060_PF020` (Gewichte CC BY-NC 4.0) | wie CORAPAN D187: VBx `Fb=0.6`, Presence Floor 20 %, keine Sprecherzahlvorgabe |
| Wortzuordnung | WSA1 `wsa1:95f18969247f78ed` (Port aus CORAPAN) | Mittelpunkt im exklusiven Segment, Überlappung ab 30 % Abdeckung, Inseln ≤ 2 Wörter |

## 5. Freigabe einer Hörfassung

Eine Variante wird Hör- und ASR-Grundlage nur, wenn ihre Zeitprüfung besteht (Rohausgabe **und** Studiofassung):
lokale Verschiebung in 10-s-Fenstern (Hop 5 s) über die ganze Aufnahme höchstens 20 ms, Median höchstens 5 ms, Drift
höchstens 5 ms, Fenster an allen bekannten Chunk-Grenzen höchstens 20 ms, gleiche Länge, mindestens 60 % der
Sprachfenster messbar. Gleiche Gesamtdauer allein genügt nicht.

Automatische Wahl (vorläufig, `selection.json`): Resemble, wenn freigegeben und höchstens 3 s mögliche Signalverluste;
sonst RE-USE unter denselben Bedingungen; sonst das gemasterte Original. ASR-Grundlage ist das Original, solange niemand
anders entscheidet: Es gibt kein menschliches Referenztranskript, das Original ist die unveränderte akustische Evidenz und
die Grundlage der Diarisierung. Eine Entscheidung einer Person (`select … --by`) wird nie automatisch überschrieben.

## 6. Kanonisches Transkript

`transcript.json` (`mares-narrative-transcript/v1`) ist die maßgebliche Quelle; TXT, Markdown und Player werden
deterministisch daraus erzeugt. Felder und Regeln: Docstring von
[`transcript.py`](../../src/mares/transcription/transcript.py). Kern:

- Zeiten in Sekunden, auf Millisekunden gerundet; keine Präzision über die Modellzeitstempel hinaus.
- Wörter behalten ihre ASR-Position als ID (`w000123`), ihre Wahrscheinlichkeit, die technische Sprecher-ID und die
  Zuordnungsart (`assigned`, `overlap`, `unassigned`). Ein Wort ohne belastbare Zeit ist `timed: false` und trägt keine Zeit.
- Ein Sprecherwechsel beginnt einen neuen Turn, eine Whisper-Segmentgrenze nicht. Lange Beiträge werden an Satzenden
  geteilt; die Fortsetzung trägt `continues: true` und ist kein Sprecherwechsel.
- `corrections` ist für spätere Korrekturen vorgesehen; ursprüngliche ASR-Wörter bleiben in `asr/*.json` erhalten.
- Status: `processing: automatic`, `review: unreviewed`, `speakers: provisional|confirmed`.

## 7. Player

`player.html` ist eine einzelne Datei (HTML, CSS, Vanilla-JavaScript, eingebettete Daten). Sie spielt
`audio_playback.mp3` aus demselben Ordner ab und funktioniert nach dem Entpacken per Doppelklick, ohne Server, Netz oder
externe Ressourcen. Text wird nur als Text eingefügt. Funktionen: Wiedergabe, ±10 s, Geschwindigkeit, Wortmarkierung,
Sprung per Klick auf Wort oder Zeitangabe, abschaltbares Mitscrollen, Suche, TXT-Download. Das MP3 wird gegen die
Studiofassung auf gleiche Zeitbasis geprüft. Minimales Weitergabepaket: `player.html` + `audio_playback.mp3`; die
Weitergabe selbst ist eine Entscheidung der Projektleitung und geschieht nicht automatisch.

## 8. Bedienung

```text
# einmalig: Rechenbereich auf MaRC3a einrichten (Login-Knoten, mit Netz)
scp -P <port> src/mares/transcription/remote/setup_marc3a.sh <user>@<host>:mares/code/
ssh -p <port> <user>@<host> 'bash mares/code/setup_marc3a.sh $HOME/mares $HOME/corapan'

# je Serie
python -m mares.transcription run <Serie>            # alles, was nicht aktuell ist; wartet auf Cluster-Jobs
python -m mares.transcription run <Serie> --no-wait  # einreichen und zurückkehren; später erneut aufrufen
python -m mares.transcription status <Serie>
python -m mares.transcription speakers <Serie> <ID> --set SPEAKER_00=INT --set SPEAKER_01=PILOT_001 --confirm
python -m mares.transcription select <Serie> <ID> --studio reuse --by <Kürzel>
python -m mares.transcription render <Serie>         # Transkript, Player, Seiten neu, ohne GPU
python -m mares.transcription run <Serie> --redo master   # eine Stufengruppe gezielt wiederholen
```

`.env` braucht `MARES_INTAKE_ROOT`, `MARES_WORKSPACE_ROOT` und `MARES_HPC_ROOT`
(`ssh://<user>@<host>:<port>/<Pfad>?identity=<Schlüsseldatei>`). FFmpeg muss auf `PATH` liegen.

## 9. Grenzen

- Automatische Transkripte und Sprecherrollen sind nicht menschlich geprüft. ASR-Vergleiche sind diagnostisch, keine WER.
- Kein Editor; Korrekturen sind im Datenmodell vorgesehen, aber noch nicht als Werkzeug vorhanden.
- Keine Pseudonymisierung der Transkripttexte; Namen, die im Gespräch fallen, stehen im Transkript.
- Löschfristen für Laufordner auf dem Cluster sind nicht festgelegt.
