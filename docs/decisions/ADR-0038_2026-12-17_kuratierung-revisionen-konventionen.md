# ADR-0038 – Kuratierung v1.3: Revisionsablage, Normalisierung, Annotationen, Lesefassung

**Datum:** 2026-12-17 · **Status:** in Kraft · ersetzt die Ablage `transcript.corrections.json` aus
[ADR-0037](ADR-0037_2026-12-10_manuelle-kuratierung-korrekturschicht-player-editor.md); die Operationssemantik von
ADR-0037 gilt weiter und wird erweitert.

Aktuelle Regeln: [`narratives.md`](../architecture/narratives.md) §7–§9,
[Transkriptionskonventionen](../methodology/transkriptionskonventionen-v1.md). Verträge im Detail: Docstrings von
[`revisions.py`](../../src/mares/transcription/revisions.py), [`curation.py`](../../src/mares/transcription/curation.py),
[`normalize.py`](../../src/mares/transcription/normalize.py). Ablauf: [Run-Bericht](../agent-runs/2026-12-17_kuratierung-v1-3.md).

## Kontext

Die Projektleitung hat den Editor an einem Pilotinterview praktisch erprobt (74 Korrekturen). Dabei zeigte sich:

- Die Korrekturdatei war eine einzelne, überschreibbare Datei. Ein neuer Stand war nicht an den vorigen gebunden, eine
  veraltete Datei konnte importiert werden, und die genaue automatische Grundlage wurde nicht mitgesichert.
- Speichern hieß: herunterladen, Datei verschieben, importieren. Das ist im Alltag zu umständlich und fehleranfällig.
- Mehrwortkorrekturen („zwei falsch erkannte Wörter durch eines ersetzen“) waren möglich, aber schwer zu finden.
- Es gab keine verbindlichen Transkriptionskonventionen; die ASR schreibt das Hörersignal *mhm* als „Uh-huh“, meist
  auf zwei Wörter verteilt.

## Entscheidung

### 1. Revisionsablage je Interview (`mares-curation-revision/v1`)

Menschliche Kuratierung liegt im Interviewordner unter `curation/`:

```text
<Interview>/curation/
├── revisions/<Revision>.json    unveränderliche Revisionen, nie überschrieben
├── bases/<Digest>.player.json   exakte automatische Grundlage (Player-Daten v2) jeder benutzten Basis
├── bases/<Digest>.transcript.json   dazu das kanonische Transkript (nur zentrale Ablage)
├── draft.json                   automatische Zwischensicherung des Editors (eine Datei, wird ersetzt)
└── received/                    unverändert gesicherte Eingänge (z. B. alte Korrekturdateien), schreibgeschützt
```

- **Eine Revision** enthält: Interview-ID, Revisions-ID, laufende Nummer, Vorgänger (ID und Prüfsumme), Basis-Digest,
  Person (`by`), Zeit (`saved_at`), Art (`edit`, `migration`, `rebase`, `restore`, `resolve`, `import`), den
  **vollständigen** Operationsstand und `integrity.payload_sha256`.
- **Revisions-ID** `NNNN_<Kürzel>_<8 Hex>`: Nummer, Person, Anfang der Prüfsumme. Zwei Revisionen mit gleicher Nummer
  kollidieren nie; eine Datei wird nie ersetzt.
- **Integrität:** Prüfsumme über kanonisches JSON (Schlüssel sortiert, keine Leerzeichen, UTF-8, ganzzahlige
  Gleitkommazahlen als Ganzzahl). Python und JavaScript berechnen sie gleich; gemeinsame Fixtures prüfen das. Eine
  abgeschnittene oder veränderte Datei ist *beschädigt*: Sie wird gemeldet, nie gelöscht und nie benutzt.
- **Gültiger Stand** ist die einzige *Spitze*: die gültige Revision, die keine andere als Vorgänger nennt und die keine
  `resolve`-Revision als erledigt führt. Es gibt keine zweite Zeigerdatei, die davon abweichen könnte.
- **Konkurrierende Stände:** Haben zwei Revisionen denselben Vorgänger, gibt es zwei Spitzen. Beide bleiben erhalten;
  Export und Editor stoppen mit einer verständlichen Meldung, bis eine Person eine Spitze wählt (`resolve`).
- **Frühere Stände wiederherstellen** heißt: eine neue Revision mit dem alten Operationsstand anlegen (`restore`). Die
  spätere Geschichte bleibt.
- **Speichern** prüft vorher: Operationen gültig und konfliktfrei auf der Basis; die Spitze hat sich seit dem Öffnen
  nicht geändert. Sonst wird nicht still überschrieben: Die neue Revision entsteht als eigener Zweig und wird gemeldet.
  Erfolg meldet der Editor erst, nachdem er die geschriebene Datei zurückgelesen und ihre Prüfsumme bestätigt hat.
- **Zwischensicherung:** Der Editor schreibt Änderungen nach kurzer Ruhe in `draft.json` (mit Vorgänger und Prüfsumme).
  Beim Öffnen wird ein passender Entwurf (Vorgänger = Spitze) automatisch fortgesetzt; ein Entwurf auf einem anderen
  Vorgänger wird gezeigt, nicht still geladen.
- **Alte Korrekturdatei** (`transcript.corrections.json`, ADR-0037): wird unverändert nach `received/` gesichert und
  als Revision `migration` übernommen (Person, Zeiten, Operationen unverändert; Quelle mit Prüfsumme). Liegt sie neben
  Revisionen und ist keine Migration mit ihrer Prüfsumme bekannt, ist das ein gemeldeter Konflikt.

### 2. Bindung an die automatische Grundlage und Übertragung (`rebase`)

- Jede Revision nennt den Digest ihrer Basis; die Basis selbst liegt unter `bases/`.
- Ändert sich die automatische Grundlage, werden Korrekturen **nie** wegen gleicher Wort-IDs übernommen. Übertragen
  wird nur, wenn die neue Basis nachweislich aus der alten hervorgeht: Die dokumentierte Transformation (derzeit die
  Normalisierung, §4) wird auf die alte Basis angewandt und muss die neue Basis exakt ergeben (gleicher Digest).
  Dann werden die Operationen übersetzt und das Ergebnis geprüft: alte Revision auf alter Basis, transformiert, muss
  der neuen Revision auf neuer Basis entsprechen. Das Ergebnis ist eine Revision `rebase` mit Protokoll.
- Andernfalls (etwa neue ASR) gibt es keine automatische Übertragung. `curate rebase --by` versucht sie ausdrücklich;
  nicht passende Operationen werden aufgelistet und erst nach Bestätigung (`--drop-conflicts`) weggelassen.

### 3. Editor: Öffnen und Speichern

- **Edge/Chrome:** „Abrir carpeta“ öffnet den Ordner über die File System Access API mit Lese- und Schreibrecht (eine
  Rückfrage des Browsers). Der Editor legt `curation/` selbst an, lädt die Spitze automatisch, sichert zwischen und
  speichert mit „Guardar“/Strg+S eine Revision. Fehlende oder entzogene Schreibrechte werden gemeldet; dann gilt der
  manuelle Weg.
- **Firefox** und Ordnerwahl ohne Schreibrecht: Lesen wie bisher (`webkitdirectory`). Der Editor lädt vorhandene
  Revisionen und speichert per Download einer Revisionsdatei, die in `curation/revisions/` gelegt oder mit
  `curate import` übernommen wird.
- Kein lokaler Server, kein `localStorage`, keine Netzanfragen.

### 4. Normalisierung (`mares-normalize/v1`)

- Regel `backchannel-mhm/v1`: ASR-Schreibungen des Hörersignals (*uh-huh*, *mm-hmm*, *mm-hm*, *mhm*, auch auf zwei
  ASR-Wörter verteilt, z. B. „Uh“ + „-huh“) werden zu **mhm**. Groß-/Kleinschreibung des Anfangs und Satzzeichen am
  Ende bleiben. Nicht normalisiert werden *uh-uh* (Verneinung), einzelnes *uh* oder *ah* und Vorkommen in erkennbar
  englischem Kontext.
- Zwei Wörter werden nur verbunden, wenn sie direkt aufeinander folgen, derselben Person gehören und höchstens 0,5 s
  auseinanderliegen. Das Ergebnis behält die ID des ersten Wortes und die echten Zeiten (Anfang des ersten bis Ende
  des letzten Wortes); `asr_text`, `norm` und `absorbed` halten Herkunft und aufgenommene Wörter fest.
- Die Roh-ASR (`asr/*.json`) bleibt unverändert; die Normalisierung geschieht in der Transkriptstufe und steht mit
  Zählung in `provenance.normalization`. Sie gilt für alle neu verarbeiteten Interviews.
- Menschliche Entscheidungen haben Vorrang: Eine Korrektur an einem normalisierten Wort wird übertragen (§2), nicht
  durch die Normalisierung ersetzt.

### 5. Neue Operationen und Kennzeichen

- `replace` (Corregir): ersetzt benachbarte Wörter derselben Person durch eine neue Wortfolge.
  - gleich viele Wörter: jedes behält ID und Zeit;
  - mehrere → eines: ID des ersten, Zeiten Anfang des ersten bis Ende des letzten;
  - sonst: neue Wörter **ohne** eigene Zeit, mit dem Zeitbereich der ersetzten Wörter als `span` und Verweis
    `replaces`.
  Wörter verschiedener Personen werden nicht gemeinsam ersetzt; der Editor erklärt das.
- Annotationen sind Tokens mit `kind: annotation` und Text in eckigen Klammern (`[inaudible]`, `[pausa]`, `[risas]`,
  `[llanto]` …). Sie sind keine Wörter: Sie zählen nicht in Wortzahlen und tragen keine Wortzeit.
- `mark`: setzt oder entfernt `uncertain` (Darstellung `[¿palabra?]`) sowie die Lesekennzeichen `reception` und
  `content` (schließen sich aus).
- Kennzeichen (Bits) zusätzlich zu ADR-0037: 32 unsicher, 64 Annotation, 128 normalisiert, 256 Rezeptionssignal
  (Person), 512 Inhalt (Person).

### 6. Lesefassung (Lectura)

Ein reiner Darstellungsfilter im Player, keine zweite Fassung. Ausgeblendet wird ein Turn nur, wenn er **eindeutig**
ein Rezeptionssignal ist: höchstens drei Tokens, alle aus der Liste (*mhm, ajá, sí, ya, vale, claro, ok, okey, ah,
aha*), kein Fragezeichen, zwischen zwei Turns derselben anderen Person, und der vorige Turn endet nicht mit einer
Frage. Eine Person kann einen Turn ausdrücklich als Rezeptionssignal oder als Inhalt kennzeichnen; das geht vor.
Alles Unsichere bleibt sichtbar.

## Verworfene Alternativen

- **Zeigerdatei `current.json` neben den Revisionen:** zweite Quelle für den gültigen Stand; kann der Historie
  widersprechen. Die Spitze ergibt sich aus der Kette.
- **Zeitstempel als Revisionsnamen:** kollidieren; Prüfsummenanteil im Namen nicht.
- **Lokaler Launcher (Python-Server):** In Edge/Chrome genügt die File System Access API unter `file://`; ein Server
  wäre zusätzliche Infrastruktur.
- **Normalisierung als Ersetzung im Text ohne Zusammenführung:** ließe „-huh“ als eigenes Wort stehen.
- **Alle Hörersignale in der Lesefassung ausblenden:** würde inhaltliche Antworten („sí“ auf eine Frage) verbergen.

## Speicher und Sicherung

Menschliche Kuratierung ist **Primärarbeit**, kein regenerierbares Derivat. Bis `PRIMARY` und Backup eingerichtet sind
(ADR-0033), liegt sie in der Übergangsablage ohne Backup; das ist ein offenes Risiko. Arbeitskopien im Austausch- oder
Lehrordner werden mit `curate sync` mit der zentralen Ablage abgeglichen (nur fehlende, unveränderliche Dateien;
gleiche Namen mit anderem Inhalt sind ein Konflikt).
