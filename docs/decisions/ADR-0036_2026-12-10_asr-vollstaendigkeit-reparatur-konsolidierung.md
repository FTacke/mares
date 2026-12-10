# ADR-0036 – ASR-Vollständigkeit, gezielte Neudekodierung und konsolidierte ASR

**Datum:** 2026-12-10 · **Status:** in Kraft · ergänzt [ADR-0033](ADR-0033_2026-12-03_narrative-interviews-transkription-v1.md)
und [ADR-0034](ADR-0034_2026-12-03_narrative-interviews-v1-1-reuse-speaker-continuity-player.md)

Aktuelle Regeln: [`narratives.md`](../architecture/narratives.md) §3, §5a. Ablauf des Runs:
[Run-Bericht](../agent-runs/2026-12-10_audio-transkription-v1-2.md).

## Kontext

Beim Hören fiel in einem Pilotinterview eine Passage von etwa 30 s auf, die im Transkript fehlte. Die Analyse
(nur Zeiten und Zählungen) ergab:

- **Ursache:** faster-whisper dekodiert lange Aufnahmen in 30-s-Fenstern. Mit `condition_on_previous_text=True`
  (Bibliotheksstandard) und ohne VAD überspringt der Decoder gelegentlich den Rest eines Fensters, oder er legt viele
  Wörter in einen einzigen Zeitstempel (ein „Wort“ von 14 s). Das ist ein bekanntes Fehlerbild der Langform-Dekodierung,
  kein Defekt des Audios.
- **Umfang:** Im betroffenen Interview zwei solche Stellen (27 s ohne Wörter, 15 s gedehnt). Im anderen Interview vier
  bis dahin unbekannte Lücken von 10–25 s.
- **Warum es nicht auffiel:** Die bisherige Prüfung suchte leere Minuten. Der globale Vergleich beider ASR-Läufe mittelt
  lokale Ausfälle weg.

CORAPAN (nur gelesen) hat keine akustische ASR-Reparatur. Übernommen werden Prinzipien: Hörersignale sind keine
Schleifen (mindestens zwei Wörter je Kettenglied), Obergrenze der Wortrate, höchstens ein Wiederholungsversuch.
Außerdem gilt: Doppelte Wörter an Nahtstellen können echt sein. Ein historischer Neudekodierungsweg wurde in CORAPAN nie
aktiviert. large-v3 wurde dort wegen eines Wiederholungs-Fehlerbilds verworfen.

## Entscheidung

1. **Vollständigkeitsprüfung unabhängig von der ASR** (`asr-completeness/v1`, `completeness.py`):
   - Sprache gilt als belegt, wenn zwei von drei Quellen sie zeigen: DiariZen-Sprachsegmente, Silero-VAD (Stufe `vad`)
     und der Pegel mindestens 12 dB über dem Grundrauschen.
   - Abgedeckt ist ein Zeitbereich nur durch Wörter der Basis-ASR mit plausibler Dauer: höchstens 1,2 s je Wort, ±0,25 s.
     Wörter aus Schleifensegmenten decken nichts ab.
   - Die zweite ASR (RE-USE) liefert zusätzliche Belege: Wörter ohne Gegenstück in der Basis (±1 s, normalisierte Form).
   - Ein Befund ist belegte Sprache ohne Abdeckung, zusammengefasst über Löcher ≤ 1 s. Er wird klassifiziert:
     - `urgent`: ≥ 4 s oder ≥ 8 fehlende Wörter;
     - `minor`: ≥ 1,5 s oder ≥ 3 Wörter;
     - sonst `ambiguous`.
   - Muster: zwischen Segmenten, dünnes Segment, gedehnte Zeitstempel, Schleife, Beginn/Ende.
   - Die Schwellen sind allgemein begründet (Wortdauern, Pausenlängen) und nicht auf die beobachtete Lücke eingestellt.
     Ein kontrollierter Entfernungstest hat sie geprüft (Run-Bericht).
2. **Reparaturstufen**, deterministisch (`consolidate.py`, `asr-consolidation/v1`):
   - **Stufe 0:** Wörter der zweiten ASR im Befund.
   - **Stufe 1:** Neudekodierung kurzer Ausschnitte des Originals (16 kHz) mit demselben turbo-Modell, aber
     `condition_on_previous_text=False` (`turbo-clip/v1`). Kerne höchstens 22 s, 3 s Kontext je Seite. Übernommen wird
     nur, was mit dem Mittelpunkt im Kern liegt.
     - Dringende Befunde werden immer neu dekodiert.
     - Die übrigen nur, wenn Stufe 0 nicht trägt und Belege vorliegen.
   - Ein Kandidat wird übernommen, wenn alle Prüfungen bestehen:
     - keine Schleife;
     - höchstens 6 Wörter/s;
     - höchstens 20 % gedehnte Wörter;
     - kein Nicht-Sprache-Befund des Modells;
     - mindestens die Hälfte der Wörter auf belegter Sprache;
     - die Lücke danach höchstens halb so groß oder < 0,8 s.
   - **Vorrang:**
     1. Neudekodierung des Originals; ihre Übereinstimmung mit der zweiten ASR wird festgehalten (≥ 0,5 =
        gestützt).
     2. Sonst die zweite ASR.
     3. Sonst bleibt der Befund offen.
   - Doppelte Wörter gleicher Form innerhalb 1 s werden verworfen, ebenso Wörter, die ein behaltenes Basiswort zu mehr
     als der Hälfte überdecken.
   - Gedehnte oder Schleifenwörter der Basis werden nur ersetzt, wenn der Kandidat sie enthält.
3. **Konsolidierte ASR** `asr/consolidated.json` (`mares-asr-consolidated/v1`) ist die Eingabe von WSA1:
   - Basiswörter behalten ihre ID (`w000123`).
   - Eingefügte Wörter erhalten stabile IDs aus Quelle und Index: `wr…` (RE-USE), `wo…` (Original), `wt<Clip>_<k>`
     (Neudekodierung).
   - Jedes Wort trägt seine Herkunft. Jede Entscheidung steht mit Befund, Quelle, Prüfwerten und Unsicherheit in der
     Datei, im Transkript (`provenance.asr.repairs`) und in `qa/asr_completeness.json`.
4. **Nachprüfung:** Nach der Konsolidierung läuft die Prüfung erneut. Was offen bleibt, wird gemeldet (Bericht,
   `asr_completeness_review.html`, Prüfliste im Player). Eskaliert wird höchstens einmal: Stufe 1 läuft je Befund
   einmal. large-v3 ist als begründeter Rückfall vorgesehen (Präfix `wv`), aber nicht eingerichtet.
5. **Keine textgenerative Rekonstruktion.** Kein Sprachmodell ergänzt Text. Jedes eingefügte Wort stammt aus einer
   akustischen Dekodierung desselben Audios.

## Verworfene Alternativen

- **Ganze Aufnahme mit VAD oder ohne Kontextbedingung neu dekodieren:** Das hätte alle Wortzeiten und IDs verändert
  und WSA1, Sprecherbestätigungen und Korrekturen entwertet. Ein Fehler an wenigen Stellen rechtfertigt keinen
  Totalumbau.
- **Einfach die RE-USE-ASR an Lücken einsetzen:** Sie stammt aus einem veränderten Signal und verlor im Piloten
  Hörersignale (ADR-0034). Sie bleibt Beleg und Rückfall, nicht erste Wahl.
- **large-v3 sofort:** Das Modell liegt nicht auf MaRC3a, und CORAPAN hat ein Wiederholungs-Fehlerbild beobachtet.
  turbo mit Ausschnittdekodierung löste alle dringenden Befunde der Piloten. Für den einzigen offenen Befund lieferte
  keine Quelle Wörter, also wäre auch large-v3 dort keine belegte Verbesserung.
- **Schwellen auf die beobachtete Lücke einstellen:** Damit hätte man nur die bekannte Stelle gefunden. Der Entfernungstest
  prüft dagegen auch Sätze, kurze Auslassungen, Anfänge und Enden.

## Grenzen

- Kurze Auslassungen unter etwa 1 s mitten in laufender Sprache, die in **beiden** ASR-Läufen fehlen, sind nicht
  erkennbar: Die Nachbarwörter überdecken sie.
- Am Aufnahmeende ist die Erkennung im Test nur teilweise wirksam.
- Die Prüfung belegt Sprache ohne Wörter, nicht die Richtigkeit vorhandener Wörter (keine WER).
