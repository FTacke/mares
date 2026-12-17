# ADR-0037 – Manuelle Kuratierung: Korrekturschicht und Editormodus im Player

**Datum:** 2026-12-10 · **Status:** in Kraft · ergänzt [ADR-0034](ADR-0034_2026-12-03_narrative-interviews-v1-1-reuse-speaker-continuity-player.md) · Ablage und Speicherweg ersetzt durch [ADR-0038](ADR-0038_2026-12-17_kuratierung-revisionen-konventionen.md) (Revisionen statt `transcript.corrections.json`)

Aktuelle Regeln: [`narratives.md`](../architecture/narratives.md) §7, §8, §9. Vertrag im Detail: Docstring von
[`curation.py`](../../src/mares/transcription/curation.py). Ablauf des Runs:
[Run-Bericht](../agent-runs/2026-12-10_audio-transkription-v1-2.md).

## Kontext

Automatische Transkripte und Sprecherzuordnungen sind nicht menschlich geprüft. Für Lehre und Analyse müssen Personen
Sprecher, Turngrenzen und Wörter korrigieren können:

- ohne Server, im selben Offline-Player (`file://`);
- ohne dass ein neuer automatischer Lauf ihre Arbeit still überschreibt;
- ohne dass ein automatisches Ergebnis an Ort und Stelle verändert wird.

## Entscheidung

1. **Korrekturen sind eine eigene Schicht.** `transcript.corrections.json` (`mares-transcript-corrections/v1`) liegt
   neben dem automatischen `transcript.json`.
   - Die Datei enthält eine geordnete Liste von Operationen: Sprecher setzen, Grenze setzen oder aufheben, Text ändern,
     Wort löschen, ohne Zeit einfügen, Wort teilen oder zusammenführen, Sprecherlabel, Sprecherbestätigung, Person
     hinzufügen, Prüfvermerk, Interviewstatus.
   - Jede Operation trägt Person (`by`), Zeit und den erwarteten Vorzustand (`prev`).
   - Die Datei enthält keine Zeiten, die eine Person erfunden hätte. Eingefügte Wörter sind `timed: false`, höchstens mit
     grobem Bereich (`span`). Geteilte Wörter teilen sich die Spanne des Originals.
2. **Abgeleitet, nicht überschrieben.** `transcript.curated.json` und alle Exporte (TXT, Markdown, Player-Daten) werden
   aus automatischem Transkript und Korrekturen erzeugt (`render`). Die automatische Fassung bleibt unverändert.
3. **Bindung und Konflikte.**
   - Die Datei nennt Interview und Basis-Digest der automatischen Fassung. Der Digest umfasst Sprecher, Wörter mit ID,
     Text, Zeiten, Sprecher und die automatischen Lesegrenzen.
   - Ändert sich die Basis (etwa durch eine neue ASR-Konsolidierung), wird jede Operation nur angewandt, wenn ihre Wörter
     mit dem erwarteten Zustand noch existieren.
   - Sonst ist sie ein **Konflikt**: Sie wird gemeldet und nicht angewandt, nie auf andere Wörter verschoben.
     `render` bricht ab, bis eine Person entscheidet.
   - Nichts geht still verloren. Eine ersetzte Korrekturdatei wandert nach `superseded/`.
4. **Eine Semantik, zwei Implementierungen.** Python (`curation.apply`) und der JavaScript-Editor im Player wenden die
   Operationen gleich an. Gemeinsame synthetische Fixtures (`examples/synthetic/curation/`) prüfen beide auf gleiches
   Ergebnis.
5. **Player-Daten v2** (`mares-player-transcript/v2`):
   - Wörter sind `[Text, Start, Ende, Kennzeichen, ID]`; Kennzeichen sind Bits: rekonstruiert, Sprecher von Hand, Text
     geändert, von Hand eingefügt, aus ASR-Reparatur.
   - Sprecher sind über einen Schlüssel adressiert.
   - Dazu kommen Basis-Digest und Prüfliste (ASR-Reparaturen, offene ASR-Befunde, Audioreparaturen, offene
     Audiobefunde).
   - Technische IDs sind Schlüssel ohne Modellangaben. Die v1-Fassung bleibt lesbar.
6. **Speichern im Browser.**
   - Unter `file://` speichert der Editor als Download einer Korrekturdatei. Er lädt sie per Import wieder.
   - Wo der Browser es erlaubt (File System Access API), kann er direkt in den gewählten Ordner schreiben; das ist eine
     Option, nie der einzige Weg.
   - Kein `localStorage`, keine Daten im Browserprofil. Ungesicherte Änderungen meldet der Player beim Verlassen.
7. **Übernahme in die Ablage** nur über die CLI: `curate … validate|import|apply|status`. Der Import prüft Schema,
   Interview und Konflikte und stempelt Person und Zeit.
8. **Sprecherbestätigung integriert.** `speakers … --set/--confirm` für Hauptpersonen schreibt Operationen in dieselbe
   Korrekturschicht (mit `--by`). Kleinstcluster-, Zusammenführungs- und Sprecherzahlentscheidungen bleiben in
   `speakers.json`, weil sie die automatische Rekonstruktion steuern.

## Verworfene Alternativen

- **Transkript direkt bearbeiten:** Jede neue automatische Stufe würde menschliche Arbeit überschreiben oder müsste sie
  heuristisch zusammenführen.
- **Korrekturen über Positionen oder Zeiten adressieren:** Beides verschiebt sich bei einer neuen ASR. Wort-IDs sind
  stabil (ADR-0036) und lassen Konflikte erkennen.
- **Speichern im Browser (`localStorage`/IndexedDB):** Die Daten lägen unsichtbar im Profil, außerhalb der Ablage, und
  gingen beim Profilwechsel verloren.
- **Server oder Webanwendung:** widerspricht dem Offline-Grundsatz und AGENTS.md Regel 14.

## Grenzen

- Mehrere Personen, die parallel dasselbe Interview bearbeiten, erzeugen getrennte Dateien. Ein Zusammenführen gibt es
  nicht; der Import ersetzt die vorige Datei (die vorige wandert nach `superseded/`).
- Eingefügte Wörter haben keine Wortzeit und werden bei der Wiedergabe nicht markiert.
- An den echten Pilotinterviews liegen noch keine menschlichen Korrekturen vor.
