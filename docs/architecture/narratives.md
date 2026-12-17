# Narrative Interviews – Audio, Transkription, Player (`mares.transcription`)

**Status: implementiert (v1.3, 2026-12-17).** Entscheidungen und Begründungen:
[ADR-0032](../decisions/ADR-0032_2026-12-03_marc3a-freigabe-personenbezogene-daten.md) (MaRC3a),
[ADR-0033](../decisions/ADR-0033_2026-12-03_narrative-interviews-transkription-v1.md) (Modul),
[ADR-0034](../decisions/ADR-0034_2026-12-03_narrative-interviews-v1-1-reuse-speaker-continuity-player.md)
(RE-USE als Hörfassung, Speaker Continuity, universeller Player),
[ADR-0035](../decisions/ADR-0035_2026-12-10_gezielte-audioreparatur-aus-gemastertem-original.md) (gezielte Reparatur, Nachtrag v1.2),
[ADR-0036](../decisions/ADR-0036_2026-12-10_asr-vollstaendigkeit-reparatur-konsolidierung.md) (ASR-Vollständigkeit,
Neudekodierung, konsolidierte ASR),
[ADR-0037](../decisions/ADR-0037_2026-12-10_manuelle-kuratierung-korrekturschicht-player-editor.md) (Korrekturschicht,
Editor),
[ADR-0038](../decisions/ADR-0038_2026-12-17_kuratierung-revisionen-konventionen.md) (Revisionsablage, automatisches
Speichern, Normalisierung, Annotationen, Lesefassung). Transkriptionskonventionen:
[MARES – Transkriptionskonventionen v1.0](../methodology/transkriptionskonventionen-v1.md).
Code: [`src/mares/transcription/`](../../src/mares/transcription/). Bedienung: §9.

Das Modul macht aus Interviewaufnahmen in einem Intake-Ordner Studio-Hörfassungen, automatische Gesprächstranskripte mit
Sprecherzuordnung und Wortzeiten sowie Daten für einen universellen Offline-Player. Es ist für Inhalte gebaut, nicht für phonetische oder
gesprächsanalytische Feinanalyse.

## 1. Ablage

| Was | Wo | Bemerkung |
|---|---|---|
| Originale | `INTAKE:inbox/<Serie>/` | nur gelesen; nie verschoben, umbenannt oder gelöscht |
| Serienablage | `INTAKE:narratives/<Serie>/` | **Übergangsablage** (ADR-0033), solange `PRIMARY` nicht eingerichtet ist; kein Primärarchiv, keine Preservation, kein Backup |
| Universeller Player | `INTAKE:narratives/MARES_Player.html` | eine datenfreie Datei für alle Serien; bei jedem `run`/`render` aktualisiert |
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
- **Sprecher**: technische IDs der Diarisierung (`SPEAKER_00` …, nach erstem Einsatz) sind von Personen und Anzeigenamen
  getrennt. Eine *Person* wird durch ihren Hauptcluster benannt; weitere Cluster derselben Person sind `merged`, nicht
  zugeordnete Kleinstcluster `minor` (§6). `speakers.json` (`mares-narrative-speakers/v2`) ordnet zu: `INT`
  (interviewende Person), `PILOT_001` (interviewte Person = Interview-ID in Großbuchstaben), `SPK_03` … (weitere Person),
  `UNK` (nicht zuordenbar). Der automatische Vorschlag (meiste Redezeit der Person → interviewte Person, zweitmeiste →
  `INT`) ist **vorläufig**, bis eine Person `status: confirmed` setzt.
- **Erwartete Sprecherzahl** (`expected_speakers` in `speakers.json`: 2, 3 oder `null` = unbekannt) ist ein Metadatum des
  Interviews, gesetzt mit `speakers … --expected`. Für `pilot_001` und `pilot_002` bestätigt: 2.

## 3. Stufen

| # | Stufe | Ort | Eingabe → Ausgabe |
|---|---|---|---|
| 1 | Intake | lokal | Intake-Ordner → `series.json` (IDs, Hashes, Eigenschaften, Ablehnungen: ohne ID, Konflikt, Duplikat, unlesbar) |
| 2 | Vorbereitung | lokal | Original → `source/mono_48k.flac` (Modelleingabe), `source/mono_16k.flac` (ASR, Diarisierung) |
| 3 | Enhancement | MaRC3a | `mono_48k` → `enhancement/raw/reuse.flac` (Resemble nur mit `--with-resemble`, historische Referenz) |
| 4 | Mastering | lokal | Rohausgabe (und Original) → `enhancement/{reuse,original}_studio.flac`; RE-USE zusätzlich `reuse_studio_16k.flac` |
| 5 | Zeitprüfung | lokal | Original vs. Rohausgabe und Studiofassung → `qa/timing_<Variante>.json` |
| 6 | ASR | MaRC3a | `mono_16k` → `asr/original.json`; RE-USE-Studiofassung (nur nach bestandener Zeitprüfung) → `asr/reuse.json` |
| 7 | Diarisierung | MaRC3a | `mono_16k` des Originals → `diarization/dz2v2.json`, `evidence.npz` |
| 7a | VAD | MaRC3a | `mono_16k` → `vad/silero.json` (Silero VAD aus faster-whisper, §5a) |
| 8 | ASR-Vergleich | lokal | `qa/asr.json` (diagnostisch) |
| 8a | Vollständigkeit | lokal | Basis-ASR, zweite ASR, Diarisierung, VAD, Pegel → Befunde und Plan `asr/repair_plan.json` (§5a) |
| 8b | ASR-Reparatur | MaRC3a | Ausschnitte von `mono_16k` laut Plan → `asr/repair_turbo.json`; nur wenn der Plan Ausschnitte hat |
| 8c | Konsolidierung | lokal | → `asr/consolidated.json`, Nachprüfung `qa/asr_completeness.json` (§5a) |
| 8d | Sprachabsenkung | lokal | RE-USE gegen gemastertes Original, Belege aus der konsolidierten ASR → `qa/loss_reuse.json`, Befunde in `qa/loss_review.json` (§5) |
| 9 | Transkript | lokal | konsolidierte ASR + Diarisierung + WSA1 + Speaker Continuity + `speakers.json` → `transcript.json` (§6) |
| 10 | Hörfassung | lokal | gewählte Studiofassung, ggf. mit Reparaturen aus `repairs.json` (§5) → `audio_studio.flac`, `audio_playback.mp3` |
| 11 | Kuratierung, Export | lokal | `transcript.json` + Spitze von `curation/revisions/` (falls vorhanden) → `transcript.curated.json`, `transcript.txt`, `transcript.md`, `transcript.player.json` (§7, §8); `player.html` nur mit `render --legacy-player` |
| 12 | Serienseiten | lokal | `asr_completeness_review.html`, `signal_loss_review.html`, `speaker_structure_review.html`, `review/speakers.html`, `processing_report.md`, `MARES_Player.html` |
| – | Arbeits- und Weitergabepaket | lokal, auf Anforderung | `export` → Player + je Interview `audio_playback.mp3`, `transcript.player.json`, `curation/` (ohne mit `--without-curation`) (§8) |

**Zeitbasis.** Die dekodierte PCM des Originals, wie FFmpeg sie ausgibt: Sample 0 ist das erste dekodierte Sample;
Encoder-Delay und Priming entfernt FFmpeg nach den Angaben des Containers. Jede Arbeitsfassung, Modelleingabe und
Hörfassung stammt aus dieser einen Dekodierung.

**Kanäle.** Mittelwert der Kanäle (behält, was jedes Mikrofon aufnahm). Ausnahmen werden gemessen: ein Kanal ≥ 20 dB leiser
→ der andere; Gegenphase (Korrelation ≤ −0,3) → der lautere. Entscheidung und Messwerte stehen im Manifest.

**Wiederaufnahme und Gültigkeit.** Je Interview hält `manifest.json` für jede Stufe Parameter-Digest, Eingabe-Hashes und
Ausgabe-Hashes. Eine Stufe läuft erneut, wenn sich eines davon ändert oder eine Ausgabe auf der Platte anders ist. Folgen:
Neue Sprecherkürzel, eine geänderte Sprecherzahl oder Clusterentscheidung erneuern nur Transkript und Export. Ein neues
Player-Template ändert nur `MARES_Player.html`, ein neues Exportformat nur `render`. Ein neues
Mastering verwendet die Modell-Rohausgaben weiter. Eine andere ASR-Grundlage ist am Eingabe-Hash erkennbar. Ausgaben, die
eine GPU-Stufe ersetzen würde, wandern vorher nach `superseded/<Zeit>/`. Laufende Cluster-Jobs stehen in `hpc_jobs.json`;
ein unterbrochener Lauf holt sie beim nächsten Aufruf ab.

## 4. Modelle und Parameter

| Stufe | Modell | Festlegung |
|---|---|---|
| Enhancement (historische Referenz) | Resemble Enhance `enhancer_stage2` (MIT) | volle Enhancement-Funktion, `nfe=64`, `midpoint`, `lambd=0.9`, `tau=0.5`; 30-s-Abschnitte, 1 s Überlappung, **feste Positionen** mit linearer Überblendung statt der paketeigenen Kreuzkorrelations-Zusammenführung; Seed je Abschnitt |
| Enhancement (regulär) | NVIDIA NemotronLabs RE-USE-laughter @ `1b1521dd` (OpenMDW-1.1) | offizielle Chunk-Inferenz: 5-s-Hann-Fenster, Hop 50 %, letzter Abschnitt rechtsbündig, kein BWE |
| Mastering | FFmpeg, Profil `mares-studio-v1` | Hochpass 70 Hz, EQ −2 dB @ 250 Hz / +1,5 dB @ 3,5 kHz, De-Esser, `dynaudnorm` (Sprecherausgleich, Schwelle ≈ −40 dBFS), Kompressor 2:1, Loudnorm zweistufig auf −19 LUFS (FFmpeg wechselt in den dynamischen Modus, wenn die Lautheitsspanne der Quelle über 7 LU liegt; der Modus steht im Manifest, die Zeitprüfung gilt auch dann), statische Korrektur auf ≤ −1 dBTP; identisch für alle Varianten |
| ASR | faster-whisper large-v3-turbo @ `0a363e91` (MIT) | wie CORAPAN D187: CUDA, FP16, `beam_size=3`, `language=es`, `word_timestamps`, `vad_filter=False`, sonst Bibliotheksstandard |
| ASR-Reparatur | dasselbe Modell, Konfiguration `turbo-clip/v1` | wie ASR, aber `condition_on_previous_text=False`; Ausschnitte ≤ 22 s Kern + 3 s Kontext (§5a) |
| VAD | Silero VAD aus faster-whisper 1.1.1 (MIT) | Schwelle 0,5, Sprache ≥ 100 ms, Stille ≥ 300 ms, Polster 100 ms; nur als Beleg |
| Diarisierung | DiariZen v2 `DIARIZEN_DZ2V2_FB060_PF020` (Gewichte CC BY-NC 4.0) | wie CORAPAN D187: VBx `Fb=0.6`, Presence Floor 20 %, keine Sprecherzahlvorgabe |
| Wortzuordnung | WSA1 `wsa1:95f18969247f78ed` (Port aus CORAPAN) | Mittelpunkt im exklusiven Segment, Überlappung ab 30 % Abdeckung, Inseln ≤ 2 Wörter |
| Speaker Continuity | `mares-sc1/v1` (MARES, deterministisch) | §6; Parameter `continuity.PARAMS`; kein Sprachmodell |

## 5. Hörfassung, Sprachabsenkung, ASR-Grundlage

**Regulär ist RE-USE-laughter + Mastering** (menschliche Hörentscheidung, ADR-0034). Sie wird Hörfassung, wenn:

1. ihre **Zeitprüfung** besteht (Rohausgabe **und** Studiofassung): lokale Verschiebung in 10-s-Fenstern (Hop 5 s) über die
   ganze Aufnahme höchstens 20 ms, Median höchstens 5 ms, Drift höchstens 5 ms, Fenster an bekannten Chunk-Grenzen
   höchstens 20 ms, gleiche Länge, mindestens 60 % der Sprachfenster messbar;
2. die **Sprachabsenkungsprüfung** (v2) gelaufen ist und nicht *gravierend* ausfällt;
3. niemand einen Befund als `content_lost` beurteilt hat, der nicht gezielt repariert ist (s. u.).

Der Anteil belegt fehlender Wörter (früher: ≥ 3 % = gravierend) ist seit v1.2 nur noch ein Hinweis in der Begründung,
kein Schalter (ADR-0035, Nachtrag).

Sonst spielt das gemasterte Original (Rückfallfassung, gleiches Mastering). Die Wahl steht in `selection.json`; eine
Entscheidung einer Person (`select … --by`) wird nie automatisch überschrieben.

**Gezielte Reparatur** (ADR-0035). Ist ein Inhaltsverlust bestätigt, kann eine Person genau diese Stelle in
`repairs.json` des Interviews eintragen (`mares-audio-repairs/v1`): Befund, Intervall, Blenden, Begründung, Entscheidende.
Die Stufe `playback` ersetzt dann nur dieses Intervall aus dem gemasterten Original. Überlappende oder weniger als 0,5 s
auseinanderliegende Reparaturen werden zu einer Region zusammengefasst; Blenden enden am Aufnahmerand.

- Lineare Blenden liegen außerhalb des Intervalls.
- Der Pegel wird angeglichen: Median der Pegeldifferenz derselben Person ±120 s, höchstens ±3 dB.
- Außerhalb von Intervall und Blenden ist `audio_studio.flac` samplegleich mit der Studiofassung; das wird nach dem
  Schreiben geprüft. Länge und Zeitachse bleiben unverändert.
- Die vorige Wiedergabefassung wandert nach `superseded/`.

Eine solche Reparatur hält die Studiofassung trotz des `content_lost`-Urteils. Andere Befunde werden nie automatisch
ersetzt. Eine Reparatur gilt nur für die Studiofassung, für die sie eingetragen ist.

**Sprachabsenkung (v2).** Je diarisiertem Sprachsegment wird RE-USE gegen das *gleich gemasterte* Original gemessen. Ein
**Befund** ist ein Segment mit mindestens 10 dB Absenkung; belegt wird er mit den Wörtern der konsolidierten ASR
(§5a), die in der RE-USE-ASR fehlen. Durch die Konsolidierung neu belegte Befunde tragen `added`.

- Befunde mit Wörtern stehen in `qa/loss_review.json` und als Hörbeispiele in `signal_loss_review.html`.
- Sie bleiben **offen**, bis eine Person sie beurteilt: `loss … --set ID=JUDGEMENT --by`. Mögliche Urteile:
  `background`, `nonlexical`, `attenuated_but_intelligible`, `content_lost`, `unclear` (bleibt offen),
  `reviewed_no_repair` (geprüft, keine Reparatur nötig, ohne Aussage über die Art des Signals). Viele Befunde auf
  einmal: `loss … --all-open reviewed_no_repair --basis "<Begründung>" --by`.
- Pegelabsenkung ist kein nachgewiesener Inhaltsverlust, und ein guter Klangeindruck ist kein Beweis für vollständigen
  Inhalt.

Die frühere Pegelmessung (v1, Pegelabfälle in Whisper-Wortspannen) bleibt nur als Hinweis im Bericht. Sie misst
überwiegend Hintergrund in Pausen, weil Whisper-Wortzeiten in Pausen hineinreichen, und übersieht leise Nebensprache.

**ASR-Grundlage ist das Original.** Die RE-USE-ASR läuft mit derselben Konfiguration mit und dient dem Vergleich
(`qa/asr.json`, diagnostisch, keine WER) und als Beleg für die Absenkungsprüfung. Im Piloten war sie im Einzelwort
sicherer, verlor aber Hörersignale (ADR-0034). Hörfassung und Textgrundlage dürfen auseinanderfallen.

## 5a. ASR-Vollständigkeit und konsolidierte ASR

Entscheidung und Begründung: ADR-0036. Code: [`completeness.py`](../../src/mares/transcription/completeness.py),
[`consolidate.py`](../../src/mares/transcription/consolidate.py), Parameter jeweils in `PARAMS`.

- **Prüfung** (`asr-completeness/v1`): Sprache ist belegt, wenn zwei von drei Quellen sie zeigen: DiariZen, Silero-VAD,
  Pegel ≥ 12 dB über Grundrauschen. Sie gilt als abgedeckt durch Basiswörter (≤ 1,2 s je Wort, ±0,25 s; Schleifen decken
  nichts ab). Wörter der zweiten ASR ohne Gegenstück sind zusätzliche Belege. Befunde: `urgent` (≥ 4 s oder ≥ 8 fehlende
  Wörter), `minor` (≥ 1,5 s oder ≥ 3), sonst `ambiguous`; dazu das Muster.
- **Reparatur:** Stufe 0 sind die Wörter der zweiten ASR. Stufe 1 ist die Neudekodierung von Ausschnitten des Originals
  (`turbo-clip/v1`). Dringende Befunde werden immer neu dekodiert, andere nur, wenn Stufe 0 nicht trägt.
- **Prüfung der Kandidaten:** keine Schleife, ≤ 6 Wörter/s, ≤ 20 % gedehnte Wörter, Sprache belegt, Lücke deutlich
  kleiner.
- **Vorrang:** Neudekodierung vor zweiter ASR; sonst bleibt der Befund offen.
- **Konsolidierte ASR** `asr/consolidated.json`: Basis-IDs bleiben (`w000123`). Eingefügte Wörter tragen `wr…`
  (RE-USE), `wo…` (Original) oder `wt<Clip>_<k>` (Neudekodierung) und ihre Herkunft. Jede Entscheidung steht mit Quelle
  und Prüfwerten dort und in `provenance.asr.repairs` des Transkripts.
- **Nachprüfung:** `qa/asr_completeness.json` (vorher/nachher). Offene Befunde erscheinen im Bericht, in
  `asr_completeness_review.html` (Hörstelle mit Basis, zweiter ASR, Neudekodierung, Ergebnis) und in der Prüfliste des
  Players.
- Kein Sprachmodell ergänzt Text. Kurze Auslassungen (< 1 s), die in beiden ASR-Läufen fehlen, bleiben unerkennbar.

## 6. Speaker Continuity (`mares-sc1`)

WSA1 ordnet jedem Wort den Cluster am Wortmittelpunkt zu und lässt es sonst offen; Turns entstanden bei jedem Wechsel der
technischen ID. In narrativen Interviews zerlegt das zusammenhängende Beiträge: Whisper dehnt Wortzeiten in Pausen, der
Mittelpunkt fällt in die Lücke zwischen zwei Segmenten desselben Sprechers, Kleinstcluster schneiden Stücke heraus.

Die Stufe [`continuity.py`](../../src/mares/transcription/continuity.py) rekonstruiert die sprechenden Personen, ohne die
Evidenz zu verändern. Reihenfolge, jede Regel nur auf dem, was die vorige offen ließ:

1. **Personen.** Hauptcluster sind Personen: bei bekannter Sprecherzahl die *n* größten, sonst jeder Cluster mit ≥ 5 %
   Redezeit. Ein kleinerer Cluster wird nur bei **akustischer Evidenz** zugeschlagen (`merged`): Mittelwert seiner
   DiariZen-Embeddings mit Kosinus ≥ 0,5 zum Profil der Person und ≥ 0,15 über jeder anderen. Der Redeanteil allein
   entscheidet nie. `speakers … --merge/--separate` hat Vorrang.
2. **Teilüberdeckung.** Ein offenes Wort, das genau eine Person mit ihren exklusiven Segmenten überdeckt (≥ 10 % seiner
   Dauer), gehört ihr.
3. **Kleinstcluster** (nicht zugeschlagen). Innerhalb eines Beitrags einer Person und kein abgesetztes Hörersignal →
   Fortsetzung dieser Person. Ein abgesetztes Hörersignal zwischen zwei Abschnitten von A gehört nur bei **bestätigten
   zwei Sprechern** der anderen Person, sonst bleibt es `UNK`. Abschnitte über 3 s bleiben offen.
4. **Lückenschluss.** Bis zu vier offene Wörter (≤ 3 s, Pausen ≤ 1 s) zwischen zwei Abschnitten derselben Person gehören
   ihr. Ausnahme: nur Hörersignale (`sí`, `claro`, `ajá` …), durch ≥ 0,3 s Pause abgesetzt – sie bleiben offen.
5. **Grenzwörter** zwischen zwei Personen: Schnitt an der klar längsten Pause; sonst nach dem Whisper-Segment, mit dem
   sie dekodiert wurden; sonst nach klarer Mehrheit der Segmentüberdeckung; sonst offen.
6. **Inseln.** Ein oder zwei Wörter von B mitten in einem Beitrag von A werden A zugeordnet, wenn sie mit einem
   Funktionswort beginnen und eng anschließen, oder ohne jede Pause (≤ 0,15 s) dort stehen, wo auch A's Stimme aktiv ist.
   Hörersignale werden nie umgeordnet.

Jedes Wort behält `acoustic_speaker`, `wsa1`, `wsa1_speaker` und trägt `rule`. `attribution: reconstructed` heißt:
Sprecher aus Kontext oder Teil-Evidenz, nicht aus dem Wortmittelpunkt. Überlappung zählt zwischen Personen, nicht
zwischen Clustern einer Person. Was keine vertretbare Zuordnung hat, bleibt ohne Sprecher und bildet einen `UNK`-Beitrag.

Ein Sprachmodell wird nicht eingesetzt (ADR-0034): Die offenen Restfälle sind überwiegend Hörersignale an
Sprecherwechseln – eine akustische, keine sprachliche Frage.

**Prüfung.** `speaker_structure_review.html` stellt ausgewählte Passagen (Beginn, Inselkorrekturen, Kleinstcluster,
offene Wörter, dichteste Rekonstruktion, langer Erzählbeitrag, kurze eigene Beiträge) vorher (WSA1 allein) und nachher
nebeneinander, mit Audio des gemasterten Originals und Wortmarkierung. Die Kennzahlen (`continuity.structure_metrics`)
sind Diagnose, keine Validierung.

## 7. Kanonisches Transkript

`transcript.json` (`mares-narrative-transcript/v2`) ist die maßgebliche Quelle; TXT, Markdown und Player-Daten werden
deterministisch daraus erzeugt. Felder und Regeln: Docstring von
[`transcript.py`](../../src/mares/transcription/transcript.py). Kern:

- Zeiten in Sekunden, auf Millisekunden gerundet; keine Präzision über die Modellzeitstempel hinaus.
- Wörter behalten ihre ASR-Position als ID (`w000123`), Text, Zeiten und Wahrscheinlichkeit unverändert. `speaker` ist
  die Person, `attribution` ∈ {`assigned`, `overlap`, `reconstructed`, `unassigned`}, dazu die Evidenzfelder (§6). Ein
  Wort ohne belastbare Zeit ist `timed: false` und trägt keine Zeit.
- Ein Wechsel der **Person** beginnt einen neuen Turn; Clusterwechsel derselben Person, Whisper-Segmentgrenzen und
  geschlossene Lücken nicht. Lange Beiträge werden zum Lesen geteilt – an Satzenden mit Pause, ohne Satzzeichen an
  Pausen ≥ 0,8 s; die Fortsetzung trägt `continues: true` und ist kein Sprecherwechsel.
- `speakers` je Cluster mit `role` (`main`/`merged`/`minor`) und ggf. `merged_into`; `provenance.continuity` hält
  Methode, Parameter, Sprecherzahl, Clusterentscheidungen und Regelzählung.
- v1-Dokumente bleiben lesbar. Die erste v1-Fassung eines Interviews liegt als Vergleichsreferenz in
  `reference/wsa1-v1/` (mit dem damaligen `player.html`).
- Wörter aus der ASR-Reparatur tragen `origin` (`asr_reuse`, `asr_repair`, `asr_original`) und ihre stabile ID (§5a).
  Ursprüngliche ASR-Wörter bleiben in `asr/*.json` erhalten. Die v1.1-Fassung der Piloten liegt als Referenz in
  `reference/v1.1/`.
- Status: `processing: automatic`, `review: unreviewed`, `speakers: provisional|confirmed`.

**Normalisierung** (`mares-normalize/v1`, ADR-0038 §4, [`normalize.py`](../../src/mares/transcription/normalize.py)).
Die Transkriptstufe schreibt die ASR-Schreibungen des Hörersignals *mhm* („Uh-huh“, „mm-hmm“, auch auf zwei ASR-Wörter
verteilt) als `mhm`.

- Das Wort behält die ID des ersten ASR-Wortes und die echten Zeiten. Es trägt `asr_text`, `norm` und `absorbed`.
- `provenance.normalization` zählt Anwendungen und belassene Kandidaten mit Grund.
- Belassene Stellen stehen in der Prüfliste des Editors (`norm_skipped`).
- Die Roh-ASR bleibt unverändert.

**Kuratierung** (ADR-0037, ADR-0038; Verträge in den Docstrings von [`curation.py`](../../src/mares/transcription/curation.py)
und [`revisions.py`](../../src/mares/transcription/revisions.py)). Menschliche Arbeit steht nie im automatischen
`transcript.json`, sondern in **Revisionen** unter `<Interview>/curation/`:

```text
curation/revisions/NNNN_<Kürzel>_<Hash>.json   unveränderlich; vollständiger Operationsstand, Vorgänger, Basis, Person, Zeit, Prüfsumme
curation/bases/<Digest>.player.json            automatische Grundlage jeder Revision (+ .transcript.json in der zentralen Ablage)
curation/draft.json                            Zwischensicherung des Editors
curation/received/                             unverändert gesicherte Eingänge (z. B. v1.2-Korrekturdatei)
```

- **Gültig** ist die einzige Spitze der Revisionskette. Zwei Spitzen (konkurrierende Stände) stoppen Export und
  Editor, bis eine Person wählt (`curate … resolve`). Beide bleiben erhalten.
- **Beschädigte oder unvollständige Dateien** (Prüfsumme, abgebrochenes Schreiben) werden gemeldet, nie benutzt und nie
  gelöscht.
- **Frühere Stände** werden als neue Revision wiederhergestellt (`restore`). Die spätere Geschichte bleibt.
- **Neue automatische Grundlage:** Eine Revision wird nur übertragen, wenn die neue Basis nachweislich die
  Normalisierung der alten ist. Die Übertragung ist eine Revision `rebase` mit Protokoll und Nachweis. Sonst stoppt
  `render`; `curate … rebase` prüft jede Operation ausdrücklich. Gleiche Wort-IDs allein genügen nie.
- **v1.2-Korrekturdateien** (`transcript.corrections.json`) werden unverändert nach `received/` gesichert und als
  Revision `migration` übernommen, mit Person, Zeiten und Prüfsumme der Quelle.
- `render` wendet die Spitze an und schreibt `transcript.curated.json` (`processing: curated`, `provenance.curation`
  mit Revision). Alle Exporte stammen dann aus der kuratierten Fassung.
- **Operationen** (ADR-0037, erweitert durch ADR-0038):
  - Sprecher, Grenzen, Text;
  - `replace`: Corregir, auch mehrere Wörter. Wort für Wort bleiben Zeiten erhalten; mehrere Wörter zu einem ergeben
    die äußeren Zeiten; sonst neue Wörter ohne eigene Zeit mit dem Zeitbereich als `span` und Verweis `replaces`;
  - Löschen, Einfügen ohne Zeit;
  - Annotationen (`kind: annotation`, z. B. `[inaudible]`, `[risas]`; keine Wörter, nicht gezählt);
  - `mark`: unsicher `[¿…?]`, Lesekennzeichen Rezeptionssignal/Inhalt;
  - Sprecherlabel und -bestätigung, Prüfvermerke.
  Turns sind abgeleitet: Ein Sprecherwechsel beginnt immer einen Turn, eine gesetzte Grenze ebenso, sofern nicht
  aufgehoben.
- Kuratierte Wörter tragen bei Bedarf `edited`, `attribution_auto`, `uncertain`, `kind`, `reading`, `span` und
  `replaces`.

## 8. Universeller Player und Weitergabepaket

`MARES_Player.html` ist **eine** datenfreie Datei (HTML, CSS, Vanilla-JavaScript; keine externen Ressourcen, keine
Netzanfragen, kein Server). Sie liegt in `INTAKE:narratives/` und kann beliebig kopiert werden. Nach Doppelklick:

- **Abrir entrevista** – einen Ordner wählen. Ein Interviewordner öffnet sich direkt; ein Serienordner zeigt die
  enthaltenen Interviews (ID, Dauer, Review-Status) zur Auswahl. Ein Paket ist ein Ordner mit `transcript.player.json`
  (Vorrang) oder `transcript.json` und `audio_playback.mp3` – sonst genau einer abspielbaren Audiodatei; bei mehreren ohne
  `audio_playback.mp3` wählt der Player nicht still aus. Unterordner eines vollständigen Pakets (`reference/`,
  `superseded/`, `enhancement/` …) sind kein eigenes Interview.
- **Audio und Transkription getrennt wählen** – beliebige Namen, für abweichende Ablagen.
- Wechsel zwischen Interviews ohne Neuladen; Audio über Objekt-URLs (nie ganz im Speicher), alte URLs werden
  freigegeben.
- Prüfungen mit verständlichen Meldungen: fehlende Dateien, ungültiges JSON, unbekannte Schemaversion, mehrdeutiges
  Audio; weicht die Audiodauer um mehr als max(2 s, 1 %) von der Transkriptdauer ab, blockiert ein Hinweis
  („Abrir de todos modos“).
- Gesprächsansicht wie bisher: Wiedergabe, ±10 s, Geschwindigkeit, Wortmarkierung, Sprung per Wort oder Zeitangabe,
  abschaltbares Mitscrollen, Suche, Kopieren, TXT-Download; rekonstruierte Sprecherzuordnung dezent punktiert
  unterstrichen. Daten werden als nicht vertrauenswürdig behandelt (Formprüfung, nur `textContent`).

**Editormodus** (ADR-0037, ADR-0038). Die Leiste für ausgewählte Wörter ist gegliedert:

- **Hablante:** Sprecherzuordnung;
- **Texto:** Corregir, Insertar, Anotar, Eliminar, Dudosa;
- **Estructura:** Dividir turno, Unir turnos, Párrafo;
- **Más:** seltene Aktionen.

Speicherstatus, „Guardar“ und „Versiones“ stehen in der Editorleiste darüber und sind auch ohne Auswahl sichtbar.

Dazu kommen eine Prüfliste (ASR-Reparaturen, offene ASR- und Audiobefunde, belassene Normalisierungen) mit Vermerken,
der Interviewstatus sowie Rückgängig und Wiederholen.

**Ansichten:** „Completa“ ist die vollständige Fassung und Bearbeitungsgrundlage. „Lectura“ ist ein reversibler Filter,
der nur eindeutige Rezeptionssignal-Turns ausblendet (ADR-0038 §6).

**Speichern:**
- **Edge/Chrome:** „Abrir entrevista“ fragt einmal nach Lese- und Schreibrecht für den gewählten Ordner. Der Editor legt
  `curation/` selbst an, lädt die aktuelle Revision, sichert nach kurzer Ruhe in `draft.json` zwischen und schreibt
  mit „Guardar“/Strg+S eine Revision. Erfolg meldet er erst nach Zurücklesen und Prüfsummenprüfung. Hat sich die
  Revisionskette seit dem Öffnen geändert, entsteht ein eigener Zweig mit Hinweis; nichts wird überschrieben.
- **Firefox** oder ohne Schreibrecht: Lesen wie bisher. „Guardar“ lädt die Revisionsdatei herunter; sie gehört nach
  `<Interview>/curation/revisions/` oder wird mit `curate … import` übernommen.
- Kein Server, kein `localStorage`, keine Netzanfragen.

Die Semantik ist dieselbe wie in Python. Gemeinsame synthetische Fixtures in `examples/synthetic/curation/` prüfen
das, einschließlich der Prüfsummen.

**`transcript.player.json`** (`mares-player-transcript/v2`) ist die reduzierte Wiedergabefassung: Titel, Dauer, Status,
Sprecher (Schlüssel, Art, Name, bestätigt), Turns mit Wörtern `[Text, Start, Ende, Kennzeichen, ID]`, Basis-Digest,
Prüfliste, TXT. Kennzeichen sind Bits: 1 rekonstruiert, 2 Sprecher von Hand, 4 Text geändert, 8 von Hand eingefügt,
16 aus ASR-Reparatur, 32 unsicher, 64 Annotation, 128 normalisiert, 256/512 Lesekennzeichen Rezeptionssignal/Inhalt.
Ein Token ohne Zeit kann als sechstes Element seinen Zeitbereich tragen; eine kuratierte Fassung nennt ihre `revision`.
Sie enthält keine Hashes außer dem Basis-Digest, keine Originaldateinamen, Pfade, Modellangaben oder
Wahrscheinlichkeiten. v1-Dateien bleiben lesbar. Der Player öffnet für den internen Gebrauch auch das kanonische
`transcript.json` (v1, v2).

**Pakete.** `export <Serie> --interview <ID> … --to <Ordner>` stellt zusammen:

- den Player;
- je Interview `audio_playback.mp3`, `transcript.player.json` und `curation/` (Revisionen und ihre Grundlagen), damit
  der Editor dort weiterarbeitet.

Mit `--without-curation` entsteht ein reines Lesepaket. Vorher wird geprüft, dass alle Stufen aktuell sind.
`--update` erneuert ein bestehendes Paket: Geänderte abgeleitete Dateien wandern dort nach `superseded/`, Revisionen
werden nur ergänzt. Hält das Paket Revisionen, die die Ablage nicht kennt, verweigert `export` das; zuerst holt
`curate … sync --with <Paket>/<ID>` sie in die zentrale Ablage. **Auch das reduzierte Paket enthält personenbezogene Forschungsdaten** – die Reduktion der
Metadaten ist keine Anonymisierung. Die Weitergabe ist eine Entscheidung der Projektleitung und geschieht nicht
automatisch.

**Browser** (geprüft 2026-12-17, Windows, `file://`; Stand v1.3):

- Edge 159 (Chromium) und Firefox 162 bestehen je 201 automatische Browsertests: Lesen, Serie, Wiedergabe, Export und
  Editor.
- Gleichheit mit Python an allen gemeinsamen Fixtures, einschließlich Revisionsprüfsummen und Lesefassung.
- Etwa 20 Speicherszenarien, jeweils von Python geprüft:
  - Laden der Spitze, Zwischensicherung, Wiederaufnahme nach Absturz;
  - Schreibfehler in vier Formen;
  - veraltete Spitze, konkurrierende Stände, Wiederherstellen, beschädigte Dateien, Migration;
  - Download ohne Schreibrecht.
- Keine Netzanfragen; die Bearbeitungszeit bei 7000 Wörtern bleibt meist unter 15 ms.

In diesen Szenarien ist das Dateisystem eine **Simulation im Browser**, weil Playwright den nativen Dialog umgeht und
OPFS unter `file://` in Edge nicht verfügbar ist.

**Echter Speicherweg:** Einmal per UI-Automatisierung geprüft, mit synthetischem Ordner, Edge 159, Windows 11.

- Nativer Dialog „Ordner auswählen“, Berechtigungsabfrage „Zulassen“.
- Löschen eines Wortes, Strg+S.
- Revision, Basis und Entwurf liegen danach auf der Platte; Python liest die Revision als gültig.
- Neues Öffnen in einem frischen Browser zeigt den gespeicherten Stand.

Nicht geprüft:
- echte Schreibfehler auf der Platte;
- Safari und mobile Browser;
- Firefox mit echtem Schreibzugriff (Firefox hat keine Ordnerauswahl mit Schreibrecht).

Ein sehr großer Serienordner (mit allen FLAC-Arbeitsdateien) kann im Auswahldialog langsam sein; einen einzelnen
Interviewordner zu wählen ist schnell. Kein Drag-and-drop.

## 9. Bedienung

```text
# einmalig: Rechenbereich auf MaRC3a einrichten (Login-Knoten, mit Netz)
scp -P <port> src/mares/transcription/remote/setup_marc3a.sh <user>@<host>:mares/code/
ssh -p <port> <user>@<host> 'bash mares/code/setup_marc3a.sh $HOME/mares $HOME/corapan'

# je Serie
python -m mares.transcription run <Serie>            # alles, was nicht aktuell ist; wartet auf Cluster-Jobs
python -m mares.transcription run <Serie> --no-wait  # einreichen und zurückkehren; später erneut aufrufen
python -m mares.transcription status <Serie>
python -m mares.transcription speakers <Serie> <ID> --expected 2 --by <Kürzel>   # Sprecherzahl (2, 3, unknown)
python -m mares.transcription speakers <Serie> <ID> --set SPEAKER_00=INT --set SPEAKER_01=PILOT_001 --confirm
python -m mares.transcription speakers <Serie> <ID> --merge SPEAKER_03=SPEAKER_00   # Cluster derselben Person (--separate hebt auf)
python -m mares.transcription loss <Serie> <ID>      # Absenkungsbefunde von RE-USE anzeigen
python -m mares.transcription loss <Serie> <ID> --set reuse@123.45=background --by <Kürzel>
python -m mares.transcription loss <Serie> <ID> --all-open reviewed_no_repair --basis "Hörprüfung" --by <Kürzel>
python -m mares.transcription curate <Serie> <ID> status          # Spitze, Verlauf, konkurrierende Stände, Entwurf
python -m mares.transcription curate <Serie> <ID> history         # Revisionskette
python -m mares.transcription curate <Serie> <ID> validate <Datei>   # Revision oder v1.2-Datei prüfen
python -m mares.transcription curate <Serie> <ID> import <Datei> --by <Kürzel>   # Revision (z. B. aus Firefox) übernehmen
python -m mares.transcription curate <Serie> <ID> sync --with <Ordner>   # mit Arbeitskopie abgleichen (nur ergänzen)
python -m mares.transcription curate <Serie> <ID> restore <Revision> --by <Kürzel>   # früheren Stand wiederherstellen
python -m mares.transcription curate <Serie> <ID> resolve <Revision> --by <Kürzel>   # konkurrierende Stände auflösen
python -m mares.transcription curate <Serie> <ID> rebase --by <Kürzel> [--drop-conflicts]   # auf neue ASR-Basis übertragen
python -m mares.transcription curate <Serie> <ID> apply           # kuratierte Fassung und Exporte neu
python -m mares.transcription export <Serie> --interview <ID> --to <Paket> --update   # Paket erneuern
python -m mares.transcription export <Serie> --interview <ID> --to <leerer Ordner>   # Weitergabepaket
python -m mares.transcription select <Serie> <ID> --studio original --by <Kürzel>   # Hörfassung von Hand festlegen
python -m mares.transcription render <Serie>         # Transkript, Exporte, Player-Daten, Seiten neu, ohne GPU
python -m mares.transcription render <Serie> --legacy-player   # zusätzlich alter player.html je Interview
python -m mares.transcription run <Serie> --with-resemble      # historische Resemble-Referenz mitrechnen
python -m mares.transcription run <Serie> --redo master   # eine Stufengruppe gezielt wiederholen
```

`.env` braucht `MARES_INTAKE_ROOT`, `MARES_WORKSPACE_ROOT` und `MARES_HPC_ROOT`
(`ssh://<user>@<host>:<port>/<Pfad>?identity=<Schlüsseldatei>`). FFmpeg muss auf `PATH` liegen.

**Neues Interview, Ablauf:** Original nach `INTAKE:inbox/<Serie>/` legen → `run <Serie>` → bekannte Sprecherzahl mit
`speakers … --expected` setzen und `render` → `speaker_structure_review.html`, `review/speakers.html` und
`signal_loss_review.html` prüfen → Sprecherrollen bestätigen (`--confirm`), Absenkungsbefunde beurteilen (`loss --set`) →
`render`. Danach `MARES_Player.html` öffnen und den Interviewordner wählen.

**ASR-Vollständigkeit prüfen:** nach `run` den Bericht (`processing_report.md`, Zeile „ASR completeness“) und
`asr_completeness_review.html` ansehen. Offene Befunde anhören und, wo nötig, im Editor ergänzen.

**Korrigieren (Edge/Chrome):**
1. `MARES_Player.html` öffnen, „Abrir entrevista“ wählen und den Interview- oder Serienordner auswählen.
2. Die Schreibfreigabe bestätigen. Die vorhandene Kuratierung lädt automatisch.
3. „Modo edición“ einschalten und korrigieren. Der Editor sichert zwischen.
4. „Guardar“ oder Strg+S schreibt eine Revision.
5. Beim nächsten Öffnen geht es am letzten Stand weiter.

Danach holt `curate … sync --with <Ordner>` (nur für Arbeitskopien außerhalb der Ablage) und `render` die Arbeit in
die zentrale Ablage und die Exporte. Anleitung: [Kuratierung im Player](../methodology/anleitung-kuratierung.md).

## 10. Grenzen

- Automatische Transkripte und Sprecherrollen sind nicht menschlich geprüft. ASR-Vergleiche sind diagnostisch, keine WER.
- Paralleles Bearbeiten durch mehrere Personen wird erkannt und erhalten (konkurrierende Stände), aber nicht
  zusammengeführt.
- Automatisches Speichern gibt es nur in Chromium-Browsern (File System Access API); Firefox speichert per Download.
- Die Kuratierung liegt in der Übergangsablage ohne Backup (Storage-Vertrag §4.4).
- Die Normalisierung kennt eine Regel (*mhm*); Paare, deren Hälften verschiedenen Sprechern zugeordnet sind, bleiben zur
  Entscheidung offen.
- ASR-Vollständigkeit: Die Schwellen sind an zwei Pilotinterviews und einem kontrollierten Entfernungstest geprüft, nicht
  validiert. Kurze Auslassungen in beiden ASR-Läufen und Lücken am Aufnahmeende werden nur teilweise erkannt.
- Keine Pseudonymisierung der Transkripttexte; Namen, die im Gespräch fallen, stehen im Transkript.
- Löschfristen für Laufordner auf dem Cluster sind nicht festgelegt.
- Die Speaker-Continuity-Regeln sind an zwei Pilotinterviews mit zwei Sprechenden abgeleitet; Gespräche mit drei
  Personen oder starker Überlappung sind nur synthetisch getestet.
- Die Funktionswort- und Hörersignallisten sind spanisch.
