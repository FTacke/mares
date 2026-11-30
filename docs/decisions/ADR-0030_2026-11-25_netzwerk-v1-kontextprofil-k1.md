# ADR-0030 – `network_v1`: Kontextprofil A1 als Standardgrafik

**Datum:** 2026-11-25 · **Status:** in Kraft (Code am selben Tag von K1 in A1 geändert; der Dateiname dieses ADR behält „k1“)

Aktuelle Regeln: [`network-v1.md`](../architecture/network-v1.md) §2.6 und §6.4.

## Kontext

Der Kontextbogen wird mit jedem v1-Fall übertragen (`context.csv`), ging bisher aber in keine Grafik ein. Für die
Auswertung fehlte eine kompakte Übersicht über das, was die Netzwerkdaten nicht zeigen: Herkunft und Migration, die
gegenwärtige Lebenssituation und vor allem das sprachliche Selbstprofil der befragten Person. Es gibt zwei Feldsätze:
den gedruckten Kontextbogen v1 (seit den v1.2-Fällen) und die vorläufigen Felder der früheren Fälle.

## Entscheidungen

1. **A1 „Kontextprofil“** ist eine reguläre Standardgrafik und steht im Register vor den Netzwerkgrafiken. Sie hat
   den Code A1: Er kollidiert mit keiner G-, P- oder X-Grafik, und die Datei steht bei alphabetischer Sortierung vor
   den Netzwerkgrafiken. Kontakt-IDs sind immer zweistellig (`A01`), A1 ist deshalb keine Kontakt-ID. A1 entsteht automatisch, sobald
   `context.csv` Zeilen hat; sonst ist sie `skipped`. Sie hängt nicht von Modul D ab.
2. **Nur der Kontextbogen.** Keine Netzwerkdaten, keine aus Kontaktsprachen rekonstruierten Sprachangaben, keine Notizen
   der erhebenden Person. Die Fußzeile nennt Bogenversionen und Erhebungsdatum statt der Kontaktzahl.
3. **Versionsbewusst ohne Umcodierung.** Die Version des Kontextbogens steht in `survey.context_form_version`.
   - Felder, die eine Version nicht hat, entfallen.
   - Felder der Version ohne Wert heißen „keine Angabe“.
   - Die fünfstufige Punktskala der Sprachsicherheit gilt nur für die Stufen des Kontextbogens v1. Vorläufige Angaben
     stehen als Text.
   - „nicht verwendet“ ist keine Stufe.
4. **Sprachmatrix:** Leere Zellen sind neutral, nie eine Verneinung. Eine Sprache mit Sicherheitsangabe, die keine
   Alltagssprache ist, behält beide Angaben.
5. **`network_v0`:** Die v0-Grafikstruktur enthält kein Kontextmodell. A1 gehört nicht zu den neun v0-Grafiken; die
   Trennung der Versionen bleibt.

## Folgen

- Alle elf v1-Fälle im INTAKE haben einen Kontextbogen und haben A1 über den regulären Lauf erhalten. Ihre 246 übrigen
  Grafikdateien sind bytegleich geblieben.
- `base.page` nimmt eine abweichende Fußzeile an. Für alle anderen Grafiken gilt der Standard unverändert.
