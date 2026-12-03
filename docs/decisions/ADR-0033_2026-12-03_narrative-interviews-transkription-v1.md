# ADR-0033 – Narrative Interviews: Audio, Transkription und Player v1 (`mares.transcription`)

**Datum:** 2026-12-03 · **Status:** in Kraft

Aktuelle Regeln: [`narratives.md`](../architecture/narratives.md); Ablage:
[Storage-Vertrag](../architecture/storage-contract.md); Cluster: [ADR-0032](ADR-0032_2026-12-03_marc3a-freigabe-personenbezogene-daten.md).

## Kontext

Für die narrativen Interviews braucht das Projekt ein Werkzeug, das neue Aufnahmen aus einem definierten Intake in
hörbare Studiofassungen, zeitcodierte Gesprächstranskripte und portable Offline-Player überführt. Der Audio-Pilot vom
Oktober 2026 ([Run-Bericht](../agent-runs/2026-10-12_audio-enhancement-pilot.md)) hatte gezeigt:

- Resemble Enhance verschob einzelne Abschnitte um bis zu 437 ms. Ursache ist die paketeigene Zusammenführung der
  Abschnitte (`merge_chunks`), die jeden Abschnitt per Mel-Kreuzkorrelation neu platziert.
- Eine gleiche Gesamtdauer beweist keine zeitliche Integrität.

Eine menschliche Hörprüfung hat Resemble Enhance als Referenzrichtung bestätigt. CrispVoice, MossFormer2 und StuPASE
werden nicht weiterverfolgt. Seit ADR-0032 darf personenbezogenes Audio auf MaRC3a verarbeitet werden. `PRIMARY` ist
noch nicht eingerichtet.

## Entscheidungen

1. **Ein Modul `mares.transcription`** mit Kommandozeile (`python -m mares.transcription`), Manifest je Interview und
   Wiederaufnahme. Es gibt keinen Dienst, keine Datenbank und keine Warteschlange außer Slurm.
2. **Übergangsablage `INTAKE:narratives/<Serie>/`**, solange `PRIMARY` nicht eingerichtet ist.
   - Sie ist ausdrücklich kein Primärarchiv: keine Preservation, kein Backup, kein Ersatz für ADR-0011/0012.
   - Ist `PRIMARY` konfiguriert, verweigert das Modul die Arbeit. Die Übergangsablage wird dann nicht weiterbenutzt; der
     reguläre Weg ist ein eigener Schritt.
   - Die Originale im Intake bleiben unberührt.
3. **Interview-IDs aus dem Dateinamenspräfix** (`pilot_001`, `pilot_002`). Sie sind provisorische Pilotkennungen und
   kein Identifikatorensystem. Der Rest des Dateinamens erscheint in keiner Ausgabe. Eine Fall-ID wird nur über das Feld
   `case_id` zugeordnet.
4. **Genau zwei Enhancement-Verfahren:**
   - Resemble Enhance (MIT), Stufe `enhancer_stage2`;
   - NVIDIA NemotronLabs RE-USE-laughter (OpenMDW-1.1), festgelegte Revision `1b1521dd`.
   Beide laufen selbst gehostet auf MaRC3a. Weitere Verfahren werden in v1 nicht aufgenommen.
5. **Resemble mit fester Abschnittsplatzierung.**
   - Die Inferenz je Abschnitt bleibt die des Pakets (`inference_chunk`; 30 s, 1 s Überlappung, `nfe=64`, `midpoint`,
     `lambd=0.9`, `tau=0.5`).
   - Die Abschnitte werden an ihren nominellen Positionen mit linearer Überblendung zusammengesetzt. `merge_chunks`
     wird nicht benutzt.
   - Seed je Abschnitt, damit die Ausgabe reproduzierbar ist.
6. **RE-USE mit der offiziellen Chunk-Inferenz** des Modellrepositorys (5-s-Hann-Fenster, Hop 50 %, letzter Abschnitt
   rechtsbündig, ohne Bandbreitenerweiterung).
7. **Ein gemeinsames Mastering** (`mares-studio-v1`, FFmpeg, −19 LUFS, ≤ −1 dBTP) für alle Varianten und das Original.
   - Die Hörvergleiche unterscheiden sich so nur im Modell.
   - Sprecherausgleich über `dynaudnorm` mit Schwelle, damit Pausen nicht angehoben werden.
   - Auf synthetischen Signalen nachgewiesen zeitneutral: Klicks innerhalb von 0,1 ms, gleiche Sampleanzahl.
8. **Freigabe nur nach lokaler Zeitprüfung** von Roh- und Studiofassung: Fenster über die ganze Aufnahme und an jeder
   Chunk-Grenze; Grenzwerte in `narratives.md` §5. Eine Variante, die nicht besteht, wird mit Grund als „nicht
   freigegeben“ dokumentiert und weder Hör- noch ASR-Grundlage.
9. **ASR, Diarisierung und Wortzuordnung übernehmen den CORAPAN-Stand D187 unverändert:**
   - faster-whisper large-v3-turbo (CORAPAN-Konfiguration);
   - DiariZen v2 `DIARIZEN_DZ2V2_FB060_PF020`;
   - WSA1 `wsa1:95f18969247f78ed`.
   Modelle, Umgebungen und Container werden **kopiert**, nicht verlinkt; CORAPAN bleibt read-only. Kopierte
   Modellgewichte werden gegen die festgelegten Hashes geprüft. Die Diarisierungs- und WSA1-Logik ist als eigenständiger
   Code nach MARES portiert, mit Test gegen den Parameter-Identifikator.
   - Einzige Abweichung im Ablauf: Das ASR-Skript importiert `torch` vor CTranslate2, damit die CUDA-Bibliotheken des
     Containers geladen sind. Die Decodierung bleibt unverändert.
   - Die DiariZen-Gewichte stehen unter CC BY-NC 4.0. Die Nutzung in nicht-kommerzieller Forschung ist davon gedeckt.
10. **ASR-Grundlage ist das Original.**
    - Die Resemble-Studiofassung wird zusätzlich transkribiert, wenn ihre Zeitprüfung besteht. Beide Ergebnisse bleiben
      erhalten.
    - Der Vergleich ist diagnostisch (Abweichungen, Auffälligkeiten). Eine WER entsteht nicht, weil es kein menschliches
      Referenztranskript gibt.
    - Das Original bleibt Grundlage, weil es die unveränderte akustische Evidenz ist und weil die Diarisierung darauf
      läuft. Eine Person kann das mit `select --asr` ändern.
11. **GPU-Klasse A100 40 GB** (`gpu:a100`). Die 80-GB-Knoten teilt das Konto mit vielen wartenden CORAPAN-Jobs; alle vier
    Stufen passen in 40 GB.
12. **Remote-Root `HPC`** (`MARES_HPC_ROOT`, `ssh://…`) als neue Art eines Roots.
    - Er wird wie die übrigen Roots aufgelöst und ist fail-closed.
    - Er ist Rechenbereich, keine Datenquelle: Audio liegt dort nur als Arbeitskopie eines Laufs.
    - Jedes hoch- und heruntergeladene Artefakt wird per SHA-256 geprüft.
13. **Sprecherkürzel getrennt von technischen IDs.** `speakers.json` mit `INT`, `<INTERVIEW-ID>`, `SPK_03`, `UNK`. Der
    automatische Vorschlag bleibt vorläufig, bis eine Person bestätigt. Menschliche Zuordnungen werden nie überschrieben.
    Eine Änderung erneuert Transkript, Exporte und Player ohne GPU.
14. **Kanonisches Transkript als JSON** (`mares-narrative-transcript/v1`). TXT, Markdown und Player werden daraus
    abgeleitet. Die Ausgabeformate sind spanisch, weil die Interviews spanisch sind.
15. **Player als einzelne HTML-Datei** neben einem MP3 mit 128 kbit/s. Er funktioniert offline per `file://`. Eine
    Weitergabe an Studierende geschieht nicht automatisch; sie ist eine Entscheidung der Projektleitung.

## Folgen

- `PRIMARY` und Preservation fehlen weiter. Die Übergangsablage muss später kontrolliert in den regulären Weg überführt
  werden.
- Für Laufordner auf MaRC3a gibt es keine automatische Löschung und noch keine festgelegte Frist (offener Punkt,
  ADR-0032).
- Transkripte sind automatisch und ungeprüft. Ein Korrekturwerkzeug fehlt.
