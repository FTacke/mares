# ADR-0035 – Gezielte Audioreparatur aus dem gemasterten Original

**Datum:** 2026-12-10 · **Status:** in Kraft · ergänzt [ADR-0034](ADR-0034_2026-12-03_narrative-interviews-v1-1-reuse-speaker-continuity-player.md)

Aktuelle Regeln: [`narratives.md`](../architecture/narratives.md) §5. Ablauf des Runs:
[Run-Bericht](../agent-runs/2026-12-10_finalisierung-pilotinterviews-lehre.md).

## Kontext

Die Projektleitung hat die Signalverlust-Hörprüfung der Piloten ausgewertet. Ergebnis:

- In einem Interview hat RE-USE an einer Stelle tatsächlich relevante, leise Sprache entfernt.
- Alle übrigen Befunde brauchen keine Reparatur.
- RE-USE bleibt klanglich klar die beste Fassung.

Nach ADR-0034 hätte ein `content_lost`-Urteil das ganze Interview auf das gemasterte Original zurückgeschaltet. Das
wäre für eine Stelle von wenigen Sekunden ein unverhältnismäßiger Qualitätsverlust gewesen.

## Entscheidung

1. **Bestätigte Verluststellen werden gezielt aus dem gemasterten Original ersetzt.**
   - Grundlage ist eine von einer Person geschriebene Liste `repairs.json` im Interviewordner.
   - Eine Reparatur ist nur für die Studiofassung gültig, für die sie eingetragen ist.
   - Andere Befunde werden nie automatisch ersetzt.
2. **Verfahren `splice/v1`:**
   - Das Intervall wird voll aus dem Original genommen, mit linearen Blenden außerhalb des Intervalls. Beide Fassungen
     sind samplegenau ausgerichtet (Zeitprüfung); an den Nahtstellen liegen gleiche Signale oder Stille, daher
     gleichsummige Blenden.
   - Pegelangleichung über den Median der Pegeldifferenz derselben Person in ungestörten Segmenten ±120 s, begrenzt auf
     ±3 dB.
   - Nach dem Schreiben wird geprüft, dass außerhalb der Reparatur kein Sample verändert und die Länge gleich ist.
3. **Auswahl:** Ein `content_lost`-Befund, für den eine Reparatur eingetragen ist, schaltet nicht mehr auf das Original
   zurück.
4. **Erhalt:** Originale, gemastertes Original und vollständige RE-USE-Fassung bleiben unverändert. Die vorige
   Wiedergabefassung wird nach `superseded/` verschoben.

## Verworfene Alternativen

- **Ganzes Interview auf das Original:** unverhältnismäßig bei wenigen Sekunden Verlust.
- **Allgemeines Reparatursystem mit automatischer Erkennung:** Die Erkennung ist nicht spezifisch genug (ADR-0034). Der
  Bedarf an zwei Pilotinterviews rechtfertigt es nicht.
- **Rauschangleichung des eingesetzten Abschnitts:** Sie würde die leise, wiederhergestellte Sprache selbst angreifen.
  Der Rauschteppich des Originals bleibt für die Dauer der Reparatur hörbar.

## Nachtrag v1.2 (2026-12-10)

Mit v1.2 ([Run-Bericht](../agent-runs/2026-12-10_audio-transkription-v1-2.md)) gilt zusätzlich:

1. **Mehrere Reparaturen:** Überlappende Reparaturen oder solche mit weniger als 0,5 s Abstand werden zu einer Region
   zusammengefasst (`repair.regions`). Blenden am Aufnahmeanfang oder -ende werden auf die Aufnahme begrenzt.
   Wiederholte IDs und negative Zeiten werden abgewiesen.
2. **Differenzierte Urteile:**
   - `content_lost`, `attenuated_but_intelligible`, `background`, `nonlexical`;
   - neu `unclear` (bleibt offen);
   - neu `reviewed_no_repair` (geprüft, keine Reparatur nötig, ohne Aussage über die Art des Signals).
   Das Urteil der Projektleitung zu den Pilotbefunden („keine Reparatur nötig“) ist als `reviewed_no_repair`
   eingetragen, nicht als `background`.
3. **Keine globale 3-%-Regel mehr als Schalter.** Der Anteil belegt fehlender Wörter steht als Hinweis in der Auswahl.
   Über die Hörfassung entscheiden die lokalen Urteile je Befund und die eingetragenen Reparaturen.
4. **Belege aus der konsolidierten ASR** (ADR-0036): Die Absenkungsprüfung vergleicht mit den Wörtern von
   `asr/consolidated.json`. Dadurch neu belegte Befunde sind als `added` gekennzeichnet und bleiben offen, bis eine
   Person sie beurteilt.

Die bestehende Reparatur im zweiten Pilotinterview ist unverändert:

- Kern 170,35–173,57 s;
- Blenden 170,20–170,35 s und 173,57–173,67 s;
- Pegelangleichung −0,99 dB.
