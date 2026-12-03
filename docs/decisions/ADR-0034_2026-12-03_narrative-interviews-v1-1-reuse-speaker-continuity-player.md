# ADR-0034 – Narrative Interviews v1.1: RE-USE als Hörfassung, Speaker Continuity, universeller Player

**Datum:** 2026-12-03 · **Status:** in Kraft · ergänzt [ADR-0033](ADR-0033_2026-12-03_narrative-interviews-transkription-v1.md)

Aktuelle Regeln: [`narratives.md`](../architecture/narratives.md). Ablauf und Messwerte des Runs:
[Run-Bericht](../agent-runs/2026-12-03_audio-transkription-v1-1.md).

## Kontext

Die Projektleitung hat die Ergebnisse des End-to-End-Piloten vom 03.12.2026 (ADR-0033) begutachtet:

- **Hörfassung:** Im Hörvergleich liefert RE-USE-laughter + Mastering eindeutig das beste Ergebnis. Resemble Enhance war
  zudem zeitlich nicht freigegeben.
- **Signalverluste:** Die automatische Wahl war trotzdem auf das gemasterte Original gefallen. Grund war die pauschale
  Grenze von 3 s „möglicher Signalverluste“ (RE-USE: 4,9 s bzw. 64,8 s).
- **Sprecherstruktur:** Die Gesprächsstruktur war stark fragmentiert: 406 bzw. 1208 Turns, etwa ein Turn je fünf
  Wörter. Dazu kamen zahlreiche isolierte `UNK`-Beiträge, obwohl in beiden Interviews nachweislich nur zwei Personen
  sprechen.
- **Player:** Der Player war je Interview eine eigene HTML-Datei mit eingebetteten Daten.

Die Ursachenanalyse dieses Runs (nur Kennzahlen, kein Transkripttext) ergab vier Punkte.

1. **Die Fragmentierung entsteht überwiegend in der Wortzuordnung, nicht in der Diarisierung.**
   - Whisper dehnt die Zeit des ersten Worts eines Segments in die vorangehende Pause; Median der Wortdauer der nicht
     zugeordneten Wörter: 0,54 bzw. 0,72 s.
   - Dadurch fällt der Wortmittelpunkt, nach dem WSA1 zuordnet, in die Lücke zwischen zwei Diarisierungssegmenten, meist
     zwischen zwei Segmenten **desselben** Sprechers.
   - Von den nicht zugeordneten Wörtern überlappt die große Mehrheit trotzdem ein Segment, fast immer nur das einer
     Person: 159 von 177 bzw. 524 von 537 überlappen eines; 148 bzw. 429 nur das einer einzigen Person.
   - Jedes solche Wort erzeugte zwei Turn-Grenzen. Einzelwortlücken innerhalb eines Beitrags: 102 bzw. 371.
2. **Kleinstcluster kommen hinzu.**
   - pilot_001: 44 Segmente von im Median 0,44 s mitten in der Rede der interviewten Person (2,2 % der Sprechzeit),
     akustisch inkohärent.
   - pilot_002: 1 s, per Embedding klar dem Interviewer zuzuordnen.
3. **Die bisherige Signalverlustmessung (v1) ist wenig spezifisch.**
   - Sie nutzt die gedehnten Whisper-Wortspannen als Sprachmaske. Den größten Teil der Dauer fand sie dort, wo die
     Diarisierung keine Sprache sieht: 4,3 von 4,9 s bzw. 43,3 von 64,8 s, Hintergrund zwischen Wörtern.
   - Leise Nebensprache prüft sie gar nicht.
   - Gegen das gleich gemasterte Original ist die Sprache beider Hauptsprecher praktisch nicht abgesenkt: Median
     0,2–1,1 dB je Segment.
   - RE-USE entfernt aber den Kleinstcluster in pilot_001 fast vollständig, vermutlich leise Hörersignale: Absenkung im
     Median 28 dB, 30 von 32 Wörtern fehlen in der RE-USE-ASR.
4. **Die RE-USE-ASR ist kein Ersatz für die Original-ASR.**
   - Sie ist sicherer im Einzelwort; der Anteil der Wörter mit p < 0,5 sinkt von 7,7 auf 3,6 % bzw. von 12,5 auf 11,5 %.
   - Sie verliert aber Hörersignale: pilot_001 98 gegen 10 neu erkannte; Lücken ab drei Wörtern 18-mal fehlend
     gegenüber 1-mal hinzugefügt.
   - In pilot_002 zeigt sie eine längere Folge identischer Segmente (13 statt 6).

## Entscheidungen

1. **RE-USE-laughter + Mastering `mares-studio-v1` ist die reguläre Hörfassung.**
   - Modellrevision und Mastering bleiben unverändert.
   - Resemble Enhance läuft für neue Interviews nicht mehr. Für einen Vergleich lässt es sich mit `run --with-resemble`
     anfordern.
   - Vorhandene Resemble-Ergebnisse, Code und Dokumentation bleiben als historische Referenz.
   - Das gemasterte Original bleibt die Rückfallfassung.
2. **Signalverlust wird als Sprachabsenkung geprüft (v2).**
   - **Messung:** Gemessen wird je diarisiertem Sprachsegment, RE-USE gegen das *gleich gemasterte* Original.
   - **Befund:** Ein Befund ist ein Segment mit mindestens 10 dB Absenkung. Belegt wird er mit den Wörtern der
     Original-ASR, die in der RE-USE-ASR fehlen.
   - **Automatische Wahl:** RE-USE, wenn alle drei Bedingungen erfüllt sind:
     - die Zeitprüfung besteht;
     - die Absenkungsprüfung ist gelaufen und *gravierend* (≥ 3 % aller Wörter fehlen belegt) ist sie nicht;
     - niemand hat einen Befund als `content_lost` beurteilt.
   - Andernfalls spielt das gemasterte Original.
   - **Offene Befunde:** Befunde mit Wörtern stehen als offene Punkte in `qa/loss_review.json` und auf einer Hörprüfungsseite.
     Sie gelten nicht als geprüft, bis eine Person sie beurteilt: `background`, `nonlexical`,
     `attenuated_but_intelligible` oder `content_lost`.
   - **v1-Messung:** Sie bleibt als Pegelhinweis im Bericht und entscheidet nichts mehr.
   - **Begründung der 3-%-Grenze:**
     - Eine relative Grenze hängt nicht von der Interviewlänge ab.
     - Sie zählt nur belegte Wortverluste in tatsächlicher Sprache.
     - Sie trennt den Normalfall (Hörersignale, einzelne Wörter) von einem gravierenden Ausfall.
     - Für die Piloten (1,8 % bzw. 0,5 %) wurde sie nicht nachträglich verschoben.
3. **RE-USE-ASR läuft regulär mit, ASR-Grundlage bleibt das Original.**
   - Die RE-USE-ASR läuft mit unveränderter Konfiguration auf der RE-USE-Studiofassung (16 kHz), nur nach bestandener
     Zeitprüfung.
   - Sie dient als diagnostischer Vergleich und als Beleg für die Absenkungsprüfung.
   - Grundlage des Transkripts bleibt die Original-ASR: Sie ist inhaltlich vollständiger, besonders bei Hörersignalen,
     und liegt auf derselben akustischen Evidenz wie die Diarisierung.
   - Hörfassung (RE-USE) und Textgrundlage (Original) dürfen und sollen auseinanderfallen.
4. **Speaker Continuity `mares-sc1` als eigene Stufe über WSA1.**
   - WSA1, Diarisierung, ASR-Wörter und Wortzeiten bleiben unverändert. Jedes Wort behält `acoustic_speaker`, `wsa1`
     und `wsa1_speaker`.
   - Darauf setzt die Stufe die sprechende *Person* (`speaker`), die Art der Zuordnung (`reconstructed`) und die
     angewandte Regel (`rule`).
   - Die Regeln in fester Reihenfolge:
     - Personen aus Hauptclustern;
     - Teilüberdeckung;
     - Kleinstcluster;
     - Lückenschluss;
     - Grenzwörter nach Pause, Whisper-Segment oder Überdeckung;
     - Inseln.
   - Hörersignale (`sí`, `claro`, `ajá` …), die durch eine Pause abgesetzt sind, werden nie in einen Beitrag
     aufgesogen.
   - Was keine Evidenz hat, bleibt `UNK`.
   - Parameter wurden aus den gemessenen Fehlerklassen abgeleitet, nicht aus einer Ziel-Turnzahl.
5. **Erwartete Sprecherzahl als Interview-Metadatum** (`speakers.json`: `expected_speakers` 2, 3 oder unbekannt).
   - Für beide Piloten ist sie von der Projektleitung als 2 bestätigt.
   - Sie bestimmt nur zweierlei:
     - wie viele Hauptcluster es gibt;
     - dass bei genau zwei Personen ein abgesetztes Hörersignal eines Kleinstclusters mitten in einem Beitrag der
       anderen Person gehört.
   - Ein Kleinstcluster wird nur mit akustischer Evidenz einer Person zugeschlagen: Embedding-Ähnlichkeit ≥ 0,5 und
     Abstand ≥ 0,15 zur nächsten Person. Der Redeanteil allein entscheidet nie.
   - Zusammenführen und Trennen von Hand (`speakers --merge/--separate`) hat Vorrang.
   - Welcher Hauptsprecher der Interviewer ist, bleibt ein korrigierbarer Vorschlag.
6. **Kein Sprachmodell in v1.1.**
   - Nach der deterministischen Stufe bleiben 0,6 % bzw. 0,3 % der Wörter ohne Sprecher, überwiegend Hörersignale an
     Sprecherwechseln.
   - Ob ein „sí“ der einen oder der anderen Person gehört, ist eine akustische Frage. Ein Sprachmodell kann sie aus dem
     Text nicht verlässlich beantworten.
   - Die Option (Gemma auf MaRC3a, nur IDs vorhandener Wörter) bleibt für einen späteren, belegten Bedarf.
7. **Transkriptschema v2** (`mares-narrative-transcript/v2`).
   - Wörter tragen zusätzlich die Evidenzfelder.
   - Sprecher tragen `role` (`main`/`merged`/`minor`) und `merged_into`. Nur Hauptcluster sind Sprecher von Wörtern
     und Turns.
   - Neue Turns entstehen nur bei einem Wechsel der Person.
   - Ohne Satzzeichen teilt die Lesefassung lange Beiträge an Pausen ≥ 0,8 s (`mares-turns/v2`).
   - v1-Dokumente bleiben lesbar. Die erste v1-Fassung eines Interviews wird einmalig als Vergleichsreferenz nach
     `reference/wsa1-v1/` kopiert.
8. **Universeller Player `MARES_Player.html` statt einer HTML-Datei je Interview.**
   - Eine datenfreie Datei öffnet einen Interviewordner, eine Serie oder ein frei gewähltes Paar aus Audio und JSON.
   - Die Pipeline schreibt je Interview die reduzierte Wiedergabedatei `transcript.player.json`
     (`mares-player-transcript/v1`).
   - Minimales Weitergabepaket: `audio_playback.mp3` + `transcript.player.json`; der Player wird einmal verteilt.
   - Das reduzierte JSON ist keine Anonymisierung.
   - Die bisherigen Player je Interview wandern mit der ersten v1-Referenz nach `reference/wsa1-v1/`.

## Konsequenzen

- Die Player der Piloten spielen RE-USE. Die Absenkungsbefunde sind offen, bis die Projektleitung sie anhört.
- Sprecherkorrekturen, die Sprecherzahl und Clusterentscheidungen ändern nur Transkript und Exporte, nie eine GPU-Stufe.
- Die Kennzahlen der neuen Struktur sind Diagnose, keine Validierung. Ob die Struktur besser ist, entscheidet die
  Vorher-Nachher-Prüfung durch die Projektleitung.

## Verworfene Alternativen

- **Neu-Diarisierung mit fester Sprecherzahl:** Sie ändert die akustische Evidenz statt ihrer Auswertung. Die Ursache
  lag aber in der Wortzuordnung.
- **Pauschales Aufsaugen aller kurzen Inseln oder aller `UNK`-Wörter:** Es würde echte Hörersignale und kurze
  Antworten verschlucken.
- **Schwelle der v1-Messung nur anheben:** Das ändert nichts an der falschen Sprachmaske und an der fehlenden Prüfung
  leiser Nebensprache.
- **RE-USE-ASR als Textgrundlage:** Sie verliert belegt Hörersignale.
