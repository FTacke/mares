# Remote-Skripte (GPU-Cluster)

Dateien in diesem Ordner laufen **nicht** im MARES-Paket, sondern einzeln auf dem GPU-Cluster
(MaRC3a, A100, Apptainer). Sie importieren nichts aus `mares`.

## `diarize_dz2v2.py`

Sprecherdiarisierung einer oder mehrerer Aufnahmen (16 kHz, mono, 16-bit-PCM-FLAC) mit dem
DiariZen-Profil `DIARIZEN_DZ2V2_FB060_PF020`. Ablauf in einem Prozess:

1. **Pin-Prüfung vor jeder Inferenz:** sha256 aller festgelegten Modelldateien beider
   HF-Snapshots und `refs/main` gegen die eingebetteten Pins. Abweichung: Exit-Code 2, keine
   Inferenz.
2. **GPU-Durchlauf:** `DiariZenPipeline` (DiariZen @ `844f5555`, Modell
   `BUT-FIT/diarizen-wavlm-large-s80-md-v2` @ `027b3e22`, Embedding
   `pyannote/wespeaker-voxceleb-resnet34-LM` @ `837717dd`), offline, FP32, `config.toml`
   unverändert. Die Zwischenergebnisse (Segmentierung, Embeddings, Cluster, Sprecherzahl) werden
   mitgeschrieben.
3. **Nachverarbeitung auf der CPU:** VBx-Neuclusterung der Embeddings und Sprecherzahl mit
   Präsenzboden (FB060/PF020, siehe unten), daraus die reguläre und die exklusive Sicht.
4. **Projektion:** Zeiten in ganze Millisekunden (`int(round(x * 1000))`), auf die Aufnahmedauer
   begrenzt, überlappende oder anstoßende Zeilen desselben Sprechers vereinigt, Sprecher als
   `SPEAKER_NN` nach erstem Einsatz benannt. Ausgabe in Sekunden (drei Nachkommastellen).

Ausgaben: `<output>` (JSON, Schema `mares-diarization/v1`), `<evidence>` (`.npz` mit den
aufgezeichneten Arrays, für eine spätere Wiederholung der Nachverarbeitung ohne GPU) und zuletzt
`<output>.done` mit dem sha256 der JSON-Datei. Alles wird atomar geschrieben; eine Aufnahme mit
passender `.done`-Datei wird übersprungen. Exit-Codes: 0 fertig, 2 Pins falsch, 3 mindestens
eine Aufnahme fehlgeschlagen, 4 Aufruffehler. Log-Zeilen nennen Aufnahmen nur über ihre
Job-Nummer.

Aufruf (Einzelfall oder Jobliste, die das Modell nur einmal lädt):

```text
python diarize_dz2v2.py --input A.flac --output A.json --evidence A.npz --hub HUB [--expect-sha256 SHA]
python diarize_dz2v2.py --jobs jobs.json --hub HUB
```

`jobs.json` ist eine Liste von Objekten `{"input", "output", "evidence", "sha256" (optional)}`.
`HUB` ist das HF-Hub-Cache-Verzeichnis mit den beiden Snapshots. Das Skript setzt
`HF_HUB_OFFLINE=1` selbst.

### Herkunft

Portiert aus dem Geschwisterprojekt CORAPAN, Commit `d217cdde77be8bf7392261128a196b293e2b59a4`:

- GPU-Durchlauf: `scripts/hpc/diar_eval_v1_run_dz2.py` und `scripts/hpc/diar_eval_v1_common.py`;
- Nachverarbeitung: `scripts/dz2v2_replay_core.py` (sha256 `494f383f…`), angewandt wie in
  `scripts/hpc/diarizen_production_replay_v1.py` mit dem Eintrag `FB060_PF020` aus
  `config/dz2v2_variants_round2.json`; die benutzten Funktionen sind unverändert übernommen;
- Projektion: `src/corapan_playground/diarization/neutral_foundation.py` und
  `production_foundation.py`;
- Pins: `config/diarization_providers/diarizen_dz2v2_fb060_pf020_v1.json`;
- Laufzeit: `scripts/hpc/slurm/diarization_stage_marc3a_v1.sbatch`.

CORAPAN schreibt GPU-Durchlauf und Nachverarbeitung als zwei Schritte mit einem Bündel auf der
Platte dazwischen; hier laufen beide in einem Prozess auf denselben float32-Arrays.

### FB060 und PF020

- **FB060:** VBx-Parameter `Fb = 0.6` statt `0.8` aus der Modellkonfiguration. Kleineres `Fb`
  lässt VBx Sprecher eher getrennt halten. In der CORAPAN-Entwicklung gab es damit weniger falsche
  Zusammenlegungen und etwas mehr Aufspaltungen.
- **PF020:** Präsenzboden 0,2 auf die Sprecherzahl je Frame. Hat die Pipeline für einen Frame
  null Sprecher gezählt, hören aber mindestens 20 % der überlappenden Analysefenster dort irgendeinen
  Sprecher, wird die Zahl auf 1 gesetzt. Überlappungszahlen ≥ 2 bleiben unverändert. So gehen
  weniger leise oder kurze Wörter ohne Sprecher verloren.

Alles andere (Schwellen 0,5/0,5 beim Binarisieren, AHC-Schwelle 0,6, `Fa = 0.07`, LDA 128,
höchstens 20 Sprecher) entspricht der Pipeline. Lizenz der Gewichte: CC BY-NC 4.0, nur für
nicht-kommerzielle Forschung.
