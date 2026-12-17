# Run-Bericht 2026-12-17: Transkription v1.3 – Kuratierung, Revisionssicherheit, Konventionen

## Ziel und Scope

Konsolidierung der Kuratierung aus v1.2 ([ADR-0037](../decisions/ADR-0037_2026-12-10_manuelle-kuratierung-korrekturschicht-player-editor.md)):

- revisionssichere Ablage menschlicher Korrekturen;
- automatisches Öffnen und Speichern im Offline-Player;
- vereinheitlichtes „Corregir“, Annotationen und Lesefassung;
- Transkriptionskonventionen als Methodendokument;
- konservative Normalisierung des Hörersignals *mhm*.

Pflichtkriterium war die verlustfreie Übernahme der realen Korrekturen der Projektleitung an `pilot_001`.

Entscheidungen und Verträge:

- [ADR-0038](../decisions/ADR-0038_2026-12-17_kuratierung-revisionen-konventionen.md);
- [`narratives.md`](../architecture/narratives.md) §7–§10;
- [`storage-contract.md`](../architecture/storage-contract.md) („Menschliche Kuratierung ist Primärarbeit“);
- [Transkriptionskonventionen v1.0](../methodology/transkriptionskonventionen-v1.md);
- [Anleitung Kuratierung](../methodology/anleitung-kuratierung.md).

## Durchgeführte Änderungen (implementiert)

- **Revisionsablage** `mares-curation-revision/v1`
  ([`revisions.py`](../../src/mares/transcription/revisions.py)):
  - unveränderliche Revisionen mit Vorgänger, Basisbindung, Person, Zeit, Art und Prüfsumme;
  - automatische Grundlagen unter `bases/`, Entwurf, `received/`;
  - Spitzen- und Konkurrenzerkennung; beschädigte Dateien werden gemeldet und nie benutzt;
  - Schreiben ohne Überschreiben (`.partial`, fsync, Zurücklesen);
  - Migration der v1.2-Datei, Wiederherstellen, Auflösen, Abgleich mit Arbeitskopien.
- **Übertragung auf neue automatische Grundlagen:**
  - automatisch nur mit Nachweis (die neue Basis ist die Normalisierung der alten; Äquivalenzprüfung nach
    Übersetzung);
  - sonst Stopp und ausdrückliches `curate … rebase --by`;
  - gleiche Wort-IDs allein genügen nie.
- **Normalisierung** `mares-normalize/v1` ([`normalize.py`](../../src/mares/transcription/normalize.py)):
  - Regel `backchannel-mhm/v1`, auch für auf zwei ASR-Wörter verteilte Formen;
  - ausgenommen: Verneinung *uh-uh*, englischer Kontext, verschiedene Sprecher:innen;
  - Roh-ASR, IDs und Zeiten bleiben; `asr_text` und Provenienz werden geschrieben;
  - standardmäßig in der Transkriptstufe aktiv, also auch für neu verarbeitete Interviews.
- **Kuratierungsoperationen** ([`curation.py`](../../src/mares/transcription/curation.py)):
  - `replace` (1→1, n→1, 1→n, n→m; neue Wörter ohne erfundene Zeiten, mit Zeitbereich; über Sprechergrenzen →
    Konflikt);
  - `mark` (unsicher, Rezeptionssignal, Inhalt);
  - Annotationen als Nicht-Wörter;
  - Lesefassungsregel `reading_hidden`.
- **Pipeline und CLI** ([`pipeline.py`](../../src/mares/transcription/pipeline.py),
  [`cli.py`](../../src/mares/transcription/cli.py)):
  - alle Schreibwege über die Revisionsablage;
  - `curate status|history|validate|import|migrate|restore|resolve|rebase|sync|apply`;
  - `export --update`, `--without-curation`;
  - Prüfpunkt „belassene Normalisierung“ (`norm_skipped`).
- **Player** ([`mares_player.html`](../../src/mares/transcription/templates/mares_player.html)):
  - File System Access API (Edge/Chrome): Ordner mit Schreibrecht öffnen, Spitze und Entwurf laden;
  - Zwischensicherung; „Guardar“/Strg+S schreibt eine Revision, Erfolg erst nach Zurücklesen;
  - veraltete Spitze → eigener Zweig mit Hinweis; Versionsübersicht mit Wiederherstellen und Auflösen;
  - Migration einer v1.2-Datei im Browser; Download-Weg für Firefox und ohne Schreibrecht;
  - Corregir, Anotar, Dudosa, Lesekennzeichen;
  - Ansichten Completa/Lectura; Leiste gegliedert nach Hablante/Texto/Estructura/Más.
  - Umgesetzt durch einen Subagenten nach Vorgabe, danach geprüft und an zwei Stellen nachgebessert (siehe unten).
- **Nachbesserungen nach der Prüfung:**
  - Eine bereits gespeicherte Grundlage mit gleichem Modell gilt als vorhanden, auch wenn Teile außerhalb des Modells
    (Prüfliste) abweichen. Sie wird weder überschrieben noch als Fehler gemeldet.
  - Der Editor nimmt die Prüfliste aus den aktuellen Playerdaten statt aus der gespeicherten Grundlage.
  - `render` berücksichtigt eine Version der Prüfpunkte als Eingang.
- **Dokumentation:** ADR-0038, Methodendokument, Anleitung, narratives.md, Storage-Vertrag, Statusvermerk in ADR-0037.

## Pilotdaten (nur Zählungen, keine Inhalte)

**Korrekturdatei der Projektleitung (`pilot_001`):**

- Unverändert in die zentrale Ablage gesichert (`curation/received/`, Prüfsumme in einer Nebendatei, schreibgeschützt).
  Identisch mit der Quelle; die Quelle im Testpaket ist unverändert.
- Inhalt:
  - Schema v1;
  - Basis identisch mit dem zentralen `transcript.json` und den Playerdaten des Pakets;
  - 74 Operationen einer Person, Zeitraum 16 Minuten;
  - Validierung ohne Befund; 74 angewandt, 0 Konflikte.
- Die zentrale Ablage enthielt keinen anderen menschlichen Stand. Es gab also keinen Konflikt.

**Migration:**

- Revision `0001_FT_39bd135a`: Art `migration`, alle 74 Operationen mit Person und Zeit, Quelle mit Prüfsumme.

**Normalisierung, Regel `backchannel-mhm/v1`:**

| | Angewandt | Belassen | Grund | Danach |
|---|---|---|---|---|
| `pilot_001` | 49 | 2 | verschiedene Sprecher:innen | 2361 Wörter, 135 Turns |
| `pilot_002` | 1 | 2 | – | Die 26 Vorkommen von „Ah“ sind bewusst nicht normalisiert. |

**Übertragung der Korrekturen in `pilot_001`:**

- Automatisch als Revision `0002_MARES_718fb635` (Art `rebase`, Person MARES).
- 74 → 68 Operationen: In 6 Gruppen hatte die Projektleitung beide Hälften gelöscht. Diese 12 Löschungen wurden zu je
  einer zusammengeführt; Person und Zeit der Originale bleiben erhalten.
- 0 Konflikte; der Nachweis hält.
- Kuratierte Fassung: 68 Korrekturen angewandt, 2350 Wörter.

**Pakete:**

- Zentrale Ablage und Testpaket `v1.2-testpaket-2026-12-10` (OneDrive-Ordner der Lehrveranstaltung) wurden mit
  `export --update` abgeglichen. Die Revisionen sind in beiden byte-identisch.
- Die ersetzten Paketdateien liegen dort unter `superseded/`. Die v1.2-Korrekturdatei bleibt unverändert im Paket und
  wird als bereits migriert erkannt.
- Die Kopf-Revision lässt sich auf die Paketgrundlage anwenden: 68 angewandt, 0 Konflikte.

Keine erneute GPU-Verarbeitung. Keine Inhalte an externe Dienste oder an Subagenten.

## Tests

- **Python:** Die Gesamtsuite im Repository-`.venv` ergibt 892 bestanden und 3 übersprungen (die Browsertests,
  weil Playwright dort fehlt). Neu sind:
  - 24 Tests für Normalisierung und Revisionen;
  - 12 Pipeline-Tests für Kuratierung (Migration, Kette, veraltet, konkurrierend und Auflösen, Wiederherstellen,
    beschädigt, neue ASR verweigert, Rebase mit Nachweis, Teillöschung verweigert, Import, Paket mit `--update` und
    `sync`);
  - gemeinsame synthetische Fixtures `examples/synthetic/curation/` (`cases.json`, `revisions.json`).
- **Browser, automatisch:** Edge 159 und Firefox 162 je 201 Tests bestanden. Darunter:
  - Parität zu Python an allen Fixtures, einschließlich Prüfsummen;
  - rund 20 Speicherszenarien. Das Dateisystem ist darin eine **Simulation im Browser**, das Ergebnis prüft jeweils
    Python.
- **Echter Speicherweg in Edge** (Windows 11, Edge 159, synthetischer Ordner), einmal per UI-Automatisierung:
  - nativer Ordnerdialog und Berechtigungsabfrage „Zulassen“;
  - Löschen eines Wortes, Strg+S;
  - Revision, Grundlage und Entwurf auf der Platte; Python liest die Revision als gültig;
  - Wiederöffnen in einem frischen Browser zeigt den gespeicherten Stand.
  Ein erster Wiederöffnungsversuch lief in eine Zeitüberschreitung der Automatisierung; der zweite gelang. Das ist
  kein manueller Test durch eine Person.
- **Nicht getestet:**
  - echte Schreibfehler der Platte;
  - Firefox mit echtem Schreibzugriff (Firefox hat keine Ordnerauswahl mit Schreibrecht);
  - Safari und mobile Browser;
  - Bedienung durch die Projektleitung.

## Status

Implementiert und automatisch getestet. **Nicht wissenschaftlich validiert:**

- Die Normalisierungsregel und die Lesefassungsregel sind Projektentscheidungen und noch nicht an Annotationen geprüft.
- Die Konventionen sind eine eigene Kombination nach der genannten Literatur. Deren bibliografische Angaben wurden in
  diesem Run nicht gegen die Originalquellen geprüft.

## Offene Punkte

- Zwei belassene Normalisierungskandidaten je Pilot entscheidet eine Person (Prüfliste „Normalización pendiente“).
- Beobachtungen aus dem Subagenten-Bericht:
  - Revisionsnamen haben Sekundenauflösung: Eine Wiederholung in derselben Sekunde nach einem Schreibfehler meldet
    „ya existe“, überschreibt aber nichts.
  - JavaScript berechnet den Basis-Digest nicht neu.
  - Kanonisches JSON weicht von Python nur bei extremen Zahlenformaten ab.
  - Bekannte Rundlaufunterschiede bei den Flags 2 und 8 in `to_transcript` bestehen weiter.
- Die Kuratierung liegt in der Übergangsablage ohne Backup (Storage-Vertrag); es wurde kein neues Speicherziel
  eingerichtet.
- **Subagent:** ein Agent (Sonnet, hohe Stufe) für den JavaScript-Editor und dessen Browsertests, nur mit Code und
  synthetischen Daten.
