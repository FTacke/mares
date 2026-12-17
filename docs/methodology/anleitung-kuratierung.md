# Anleitung: Transkripte im MARES-Player korrigieren

Für Personen, die Interviewtranskripte im Offline-Player prüfen und korrigieren. Verträge und Begründungen:
[`narratives.md`](../architecture/narratives.md) §7–§9, [ADR-0038](../decisions/ADR-0038_2026-12-17_kuratierung-revisionen-konventionen.md).
Was wie transkribiert wird: [Transkriptionskonventionen v1.0](transkriptionskonventionen-v1.md).

## Öffnen

1. `MARES_Player.html` in **Edge oder Chrome** öffnen (Doppelklick genügt, kein Server nötig).
2. **„Abrir entrevista“** wählen und den Ordner eines Interviews (oder den Ordner mit mehreren Interviews) auswählen.
3. Der Browser fragt, ob die Seite Änderungen in diesem Ordner speichern darf: **„Zulassen“**.
4. Bereits gespeicherte Korrekturen werden automatisch geladen; ein Entwurf, der noch nicht als Revision gespeichert
   war, wird wiederhergestellt (Hinweis oben).

Ohne Schreibrecht: „Abrir solo para lectura“. In Firefox kann der Player nicht in den Ordner schreiben (siehe unten).

## Korrigieren

„Modo edición“ einschalten. Wörter anklicken oder mit der Maus über mehrere Wörter ziehen; unten erscheint die Leiste:

| Gruppe | Aktion | Taste | Wirkung |
|---|---|---|---|
| Hablante | Sprecher:in | – | Auswahl einer anderen Person zuordnen |
| Texto | Corregir | E | Ausgewählte Wörter durch neuen Text ersetzen (auch mehrere Wörter, z. B. „aslo bella“ → „Ausländerbehörde“) |
| | Insertar | I | Wörter danach einfügen (ohne eigene Zeit) |
| | Anotar | A | Annotation einfügen: `[inaudible]`, `[pausa]`, `[risas]` … oder Auswahl durch `[inaudible]` ersetzen |
| | Eliminar | Supr | Wörter löschen |
| | Dudosa | D | Unsicher gehört: erscheint als `[¿palabra?]` |
| Estructura | Dividir turno / Unir turnos / Párrafo | T / – / P | Turngrenzen und Absätze |

- Eine Auswahl über zwei Sprecher:innen hinweg kann nicht mit „Corregir“ ersetzt werden; zuerst die Zuordnung klären.
- Neue Wörter haben keine eigenen Zeitstempel; sie erben nur den Zeitbereich der ersetzten Wörter.
- Das Menü am Turnnamen markiert einen Turn als Rezeptionssignal oder als Inhalt (für die Ansicht „Lectura“).
- Wörter mit einem kleinen hochgestellten Punkt wurden automatisch normalisiert (z. B. „Uh-huh“ → `mhm`; Tooltip
  „Normalizado según la convención MARES“). Die ursprüngliche ASR-Schreibung steht in `transcript.json`.
- „Panel“ zeigt die Prüfliste (u. a. ASR-Reparaturen, offene Audiobefunde, „Normalización pendiente (mhm)“) und die
  Sprecher:innen.
- Rückgängig/Wiederholen: „Deshacer“/„Rehacer“.

**Ansichten:** „Completa“ ist die vollständige Fassung, in der korrigiert wird. „Lectura“ blendet nur eindeutige
Rezeptionssignal-Turns („mhm“, „sí“ …) aus; nichts wird gelöscht.

## Speichern

- **Automatisch:** Einige Sekunden nach der letzten Änderung sichert der Player einen Entwurf
  (`curation/draft.json`). Anzeige: „Guardado automático HH:MM:SS“.
- **Dauerhaft:** **„Guardar“** oder **Strg+S** schreibt eine neue, unveränderliche Revision nach
  `curation/revisions/`. Erfolg wird erst gemeldet, wenn die Datei zurückgelesen und geprüft ist.
- Beim ersten Speichern fragt der Player einmal nach Ihrem Kürzel; es steht in jeder Ihrer Revisionen.
- Nichts wird überschrieben. Hat inzwischen jemand anderes im selben Ordner gespeichert, entsteht ein eigener Stand mit
  Hinweis; beide bleiben erhalten.

**Firefox oder ohne Schreibrecht:** „Guardar“ lädt die Revisionsdatei herunter. Diese Datei in den Ordner
`curation/revisions/` des Interviews legen oder der Projektleitung geben (`curate … import`). Bis dahin sind die
Änderungen nicht gesichert.

## Versionen

„Versiones“ zeigt alle Revisionen mit Person und Zeit.

- **Restaurar:** Ein früherer Stand wird als neue Revision zum aktuellen; die Geschichte bleibt.
- **Versiones en competencia:** Zwei Stände nebeneinander (z. B. zwei Personen gleichzeitig). Der Editor bleibt nur
  lesbar, bis jemand mit „Continuar con esta versión“ wählt. Der andere Stand wird nicht gelöscht.
- Beschädigte Dateien werden angezeigt, aber weder benutzt noch gelöscht.

## Was danach passiert (Projektleitung)

`python -m mares.transcription curate <Serie> <ID> sync --with <Arbeitsordner>` übernimmt Revisionen aus einer
Arbeitskopie in die zentrale Ablage, `render` erzeugt daraus die kuratierte Fassung und die Exporte.
`export … --update` erneuert ein Arbeitspaket, ohne dort Revisionen zu entfernen.
