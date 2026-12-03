# ADR-0032 – MaRC3a ist für personenbezogene MARES-Forschungsdaten freigegeben

**Datum:** 2026-12-03 · **Status:** in Kraft

Ersetzt den offenen Punkt „Freigabe von MaRC3a für personenbezogene Daten“ aus
[ADR-0001](ADR-0001_2026-10-12_projektfundament.md) und die Sperre in
[`modules.md`](../architecture/modules.md) (bisher: „Bis dahin läuft dort nur synthetisches Audio“).

## Kontext

Bisher durfte auf dem Marburger HPC-Cluster MaRC3a nur synthetisches Audio laufen, bis geklärt ist, ob der Cluster für
personenbezogene Forschungsdaten zugelassen ist. Der Audio-Pilot vom Oktober 2026 lief deshalb lokal auf der CPU
([Run-Bericht](../agent-runs/2026-10-12_audio-enhancement-pilot.md) §3).

Die Projektleitung hat am 2026-12-03 bestätigt: **Die Verarbeitung personenbezogener MARES-Forschungsdaten auf MaRC3a ist
geklärt und freigegeben.**

## Entscheidungen

1. **MaRC3a ist zugelassene Verarbeitungsinfrastruktur** für MARES-Audio, -Transkripte und -Derivate.
2. **Unverändert gelten:**
   - keine Übermittlung von Interviewaudio oder Transkripten an externe KI-Dienste, kommerzielle APIs oder öffentliche
     Demo-Plattformen;
   - alle Audio-, ASR- und Diarisierungsmodelle sind selbst gehostet;
   - Modellcode, Gewichte und Software dürfen aus offiziellen Quellen bezogen werden.
3. **Download und Verarbeitung sind getrennt.**
   - Modelle und Umgebungen werden einmalig auf dem Login-Knoten installiert. Dieser Schritt sieht kein Forschungsaudio.
   - GPU-Jobs laufen offline (`HF_HUB_OFFLINE=1`) aus festgelegten Revisionen.
4. **Eigener Arbeitsbereich.**
   - MARES rechnet in einem eigenen Bereich, dem Remote-Root `HPC` (`MARES_HPC_ROOT`, [Storage-Vertrag](../architecture/storage-contract.md) §1).
   - Er liegt nicht im CORAPAN-Bereich. Aus CORAPAN übernommene Container, Gewichte und Umgebungen sind dort Kopien.
   - Zur Laufzeit wird nichts aus CORAPAN gelesen oder dorthin geschrieben.
5. **Forschungsdaten auf dem Cluster sind Arbeitskopien.**
   - Sie liegen nur in Laufordnern (`runs/<RUN-ID>/`) mit Rechten `700`. Dateinamen tragen nur Interview-IDs.
   - Job-Logs enthalten nur Kennzahlen, keinen Transkripttext.
   - Nichts wird automatisch gelöscht. Wann Laufordner entfernt werden, entscheidet eine Person; Ergebnisse sind vorher
     zurückgeholt und hashgeprüft.

## Folgen

- Das Modul `mares.transcription` nutzt MaRC3a für Enhancement, ASR und Diarisierung
  ([ADR-0033](ADR-0033_2026-12-03_narrative-interviews-transkription-v1.md)).
- Löschfristen für Laufordner auf dem Cluster sind nicht festgelegt. Bis dahin gilt: Entfernen nur ausdrücklich und je
  Laufordner.
