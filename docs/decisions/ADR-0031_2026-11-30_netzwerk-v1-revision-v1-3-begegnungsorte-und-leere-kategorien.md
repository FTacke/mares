# ADR-0031 – `network_v1`: Revision v1.3, Begegnungsorte, nur belegte Kategorien und Ortsprüfung

**Datum:** 2026-11-30 · **Status:** in Kraft

Aktuelle Regeln: [`network-v1.md`](../architecture/network-v1.md) §2.3, §2.6, §2.7, §3, §5.1, §6.2, §6.4; Intake-Regel
[`AGENTS.md`](../../AGENTS.md) §7.

## Kontext

Nach der Besprechung der ersten Erhebungen und Grafiken hat die Projektleitung Kontextbogen und Netzwerktabelle
überarbeitet. Dazu kamen Regeln für die Fallgrafiken und den geografischen Intake. Die überarbeiteten Instrumente lagen
bei der Umsetzung nicht im Repository oder im INTAKE vor. Umgesetzt sind die fachlichen Vorgaben des Auftrags.

## Entscheidungen

1. **Revision v1.3** als dritte Instrumentversion von `network_v1` (`codes.V1_3`): `INS-netzwerk-tabelle@v1.3` und
   `INS-kontextbogen@v1.3`.
   - Die Kennungen sind vorläufig. Weichen die gelieferten Instrumente ab, werden nur die Konstanten in `codes.py`
     angepasst.
   - v1.3 übernimmt alle Regeln von v1.2 und ergänzt E-Mail als Kommunikationsform 7. Die Codes 1–6 und alle früheren
     Versionen bleiben unverändert.
2. **Kontextbogen v1.3:** `gender` (`woman`, `man`, `other` mit Freitext, `prefer_not_to_say`) und `stay_perspective`
   (`temporary`, `long_term`, `undecided`).
   - Eine verweigerte Antwort ist nicht dieselbe wie eine fehlende.
   - Nichts wird erschlossen oder nachgetragen.
   - A1 zeigt beide Felder. Bei älteren Bögen erscheinen sie nur mit Wert, ohne Platzhalter.
3. **Gemeinsamer Begegnungsort einer Gruppe:** optionale Spalten in `groups.csv` (`meeting_place`,
   `meeting_country_iso3`, `meeting_setting`, `meeting_basis`).
   - Er wird wie ein Wohnort eingeordnet (`Derived.meeting`), bleibt aber vom Wohnort getrennt.
   - G2 und X1 zeigen weiter nur Wohnorte.
   - G3, G4 und G5 nennen den Ort im Gruppenlabel.
   - G5 nimmt die Mitglieder von Gruppen mit lokalem Begegnungsort hinzu und kennzeichnet, wer nicht lokal wohnt
     (gestrichelter Ring).
   - G6 und Modul D bleiben getrennt.
   - Keine Spalte je Kontakt, keine Ableitung.
4. **Nur belegte Kategorien** in Fallgrafiken (v0 und v1, `Scheme.drop_empty`).
   - Betroffen sind Kommunikationsformen, Sprachen, Funktionen und Wohnortbereiche (Spalten von P1–P4, Bänder von G2),
     dazu die schon dynamischen Legenden.
   - Ordinale Skalen, das Lebensbereichsraster von A1, feste Farben und die Nennung nicht zuordenbarer Kontakte bleiben.
5. **Art der Wohnortangabe** (`places.residence_status`): Ort, nur Land, Region, auf Reisen, ohne festen Wohnsitz,
   unbekannt, ohne Land.
   - Reisen, ohne festen Wohnsitz und unbekannt sind nie einem Bereich zugeordnet, auch nicht über das Land.
6. **Ortsprüfung beim Intake** (`v1 places`, `places_open.csv`) als verbindliche Agentenregel.
   - Es gibt keine Geocoding-API und keinen Dienst.
   - Recherchiert wird mit Ortsname und Land, der lokale GeoNames-Bestand zuerst.
   - Die Renderer bleiben offline.

## Folgen

- Bestehende Fälle bleiben gültig. Ihre Grafiken ändern sich nur dort, wo leere Kategorien entfallen oder ein Ort neu im
  Ortsverzeichnis steht.
- Die leeren Vorlagen der Revision v1.3 sollen unter `templates/` abgelegt und mit den Kennungen und Codes abgeglichen
  werden.
