"""``asr_completeness_review.html``: the ASR completeness findings of a series for a listener (ADR-0036).

Written into the series store next to the interviews (never into the repository). It contains
transcript text and plays the interviews' listening versions -- research data, for checking only.

Per finding that matters -- every ``urgent`` or ``minor`` one, every one that got words inserted
and every one still open after the consolidation -- the page shows the interval with a player for
exactly that stretch (media fragment of ``audio_playback.mp3``, a little context on both sides),
the class and pattern, the automatic decision with source, agreement and uncertainty, and four
texts side by side: the base ASR around the gap, the second ASR in it, the re-decode (if any) and
the consolidated result. Text is inserted escaped.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from . import consolidate as K
from .state import write_text_atomic

CONTEXT = 3.0
FILE = "asr_completeness_review.html"
CLASS_DE = {"urgent": "dringend", "minor": "kleiner", "ambiguous": "mehrdeutig"}
DECISION_DE = {"inserted": "ergänzt", "inserted_partial": "teilweise ergänzt", "open": "offen"}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _hms(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}"


def _text(words: list[dict[str, Any]], lo: float, hi: float, mark: tuple[float, float] | None = None) -> str:
    out = []
    for w in words:
        mid = (w["start"] + w["end"]) / 2
        if lo <= mid < hi:
            inside = mark is not None and mark[0] <= mid < mark[1]
            token = _esc(w["word"].strip())
            out.append(f"<mark>{token}</mark>" if inside else token)
    return " ".join(out) or "<i>—</i>"


def entries(folder: Path) -> list[dict[str, Any]]:
    report = _json(folder / "qa/asr_completeness.json")
    consolidated = _json(folder / "asr/consolidated.json")
    if not report or not consolidated:
        return []
    base_name = consolidated["base"]["name"]
    base = K.indexed_words(_json(folder / f"asr/{base_name}.json"), base_name)
    alt_name = next((n for n in consolidated["sources"] if not n.startswith("repair")), None)
    alt = K.indexed_words(_json(folder / f"asr/{alt_name}.json"), alt_name) if alt_name else []
    plan = _json(folder / "asr/repair_plan.json") or {}
    repair_doc = _json(folder / "asr/repair_turbo.json")
    clips = {c["id"]: c for c in plan.get("clips", [])}
    redecoded = K.clip_words(repair_doc, "repair_turbo", clips) if repair_doc else {}
    result = [w for s in consolidated["segments"] for w in s["words"]]
    out = []
    remaining = {(f["start"], f["end"]) for f in report.get("remaining", [])}
    for d in report["decisions"]:
        still_open = any(s < d["end"] and d["start"] < e for s, e in remaining)
        if d["class"] == "ambiguous" and d["decision"] == "open" and not d.get("redecoded"):
            continue
        lo, hi = d["start"] - CONTEXT, d["end"] + CONTEXT
        out.append({"d": d, "lo": lo, "hi": hi, "still_open": still_open,
                    "base": _text(base, lo, hi), "alt": _text(alt, d["start"] - 0.5, d["end"] + 0.5) if alt else None,
                    "repair": _text(redecoded.get(d["finding"], []), lo, hi) if d.get("redecoded") else None,
                    "result": _text(result, lo, hi, (d["start"] - 0.5, d["end"] + 0.5))})
    return out


def page(series: str, interviews: list[tuple[str, dict[str, Any], list[dict[str, Any]]]]) -> str:
    rows = []
    for iid, report, items in interviews:
        t = report["totals"]
        rows.append(f"<h2>{_esc(iid)}</h2><p class='sum'>Befunde vorher: {_esc(report['before']['by_class'])} · "
                    f"nachher: {_esc(report['after']['by_class'])} · ergänzt: {t['inserted'] + t['inserted_partial']} Stellen, "
                    f"{t['words_inserted']} Wörter · ersetzt (gestreckte Zeitstempel/Schleifen): {t['words_superseded']} · "
                    f"offen: {t['open']} (davon dringend/kleiner nach der Konsolidierung: {t['remaining_urgent_minor']})</p>")
        for e in items:
            d = e["d"]
            need = "Prüfung empfohlen" if (e["still_open"] or d["class"] == "urgent" or (d.get("uncertainty") or "").endswith("disagree")
                                          or d["decision"] == "open") else "Stichprobe"
            fragment = f"#t={max(0.0, e['lo']):.1f},{e['hi']:.1f}"
            cands = "; ".join(f"{k}: {'ok' if v['passed'] else ', '.join(v['problems'])} ({v['words']} W.)" for k, v in d["candidates"].items())
            rows.append(
                f"<section class='f {_esc(d['class'])}'><div class='head'><b>{_hms(d['start'])}–{_hms(d['end'])}</b> · "
                f"{_esc(CLASS_DE.get(d['class'], d['class']))} · {_esc(d['pattern'])} · Sprache ohne Wörter: {d['uncovered_speech_seconds']} s · "
                f"<b>{_esc(DECISION_DE.get(d['decision'], d['decision']))}</b>"
                + (f" aus {_esc(d['source'])}" if d.get("source") else "")
                + (f" · Übereinstimmung mit zweiter ASR {d['agreement_with_second_asr']}" if d.get("agreement_with_second_asr") is not None else "")
                + f" · <span class='need'>{need}</span></div>"
                f"<audio controls preload='none' src='{_esc(iid)}/audio_playback.mp3{fragment}'></audio>"
                f"<div class='meta'>{_esc(d.get('uncertainty') or d.get('reason') or '')} · Kandidaten: {_esc(cands)}</div>"
                f"<table><tr><th>Basis-ASR (Kontext ±{CONTEXT:.0f} s)</th><td>{e['base']}</td></tr>"
                + (f"<tr><th>Zweite ASR (in der Lücke)</th><td>{e['alt']}</td></tr>" if e["alt"] is not None else "")
                + (f"<tr><th>Nachdekodierung (Original)</th><td>{e['repair']}</td></tr>" if e["repair"] is not None else "")
                + f"<tr><th>Konsolidiert (markiert: in der Lücke)</th><td>{e['result']}</td></tr></table></section>")
    return ("<!DOCTYPE html><html lang='de'><head><meta charset='utf-8'><title>MARES – ASR-Vollständigkeit</title><style>"
            "body{font-family:system-ui,sans-serif;max-width:1100px;margin:1.5rem auto;padding:0 1rem;color:#222}"
            "section.f{border:1px solid #ccc;border-left:6px solid #999;border-radius:6px;padding:.6rem .8rem;margin:.8rem 0}"
            "section.urgent{border-left-color:#b3261e}section.minor{border-left-color:#e8a317}section.ambiguous{border-left-color:#7a8ca3}"
            ".head{margin-bottom:.3rem}.meta{color:#555;font-size:.85rem;margin:.3rem 0}.need{background:#fde8e6;padding:0 .3rem;border-radius:3px}"
            "table{border-collapse:collapse;width:100%;font-size:.95rem}th{text-align:left;vertical-align:top;width:15rem;color:#444;font-weight:600;padding:.2rem .4rem}"
            "td{padding:.2rem .4rem;border-top:1px solid #eee}mark{background:#fff3b0}audio{width:100%;height:2rem}.sum{color:#333}</style></head><body>"
            f"<h1>ASR-Vollständigkeit · {_esc(series)}</h1>"
            "<p>Automatisch erkannte Stellen, an denen Sprache ohne transkribierte Wörter vorliegt, und was die Konsolidierung daraus gemacht hat. "
            "Enthält Transkripttext und Audio (Forschungsdaten) – nur zur lokalen Prüfung, nicht weitergeben. Eine ergänzte Stelle ist automatisch "
            "plausibilisiert, nicht menschlich bestätigt.</p>" + "".join(rows) + "</body></html>")


def write(ctx) -> Path | None:
    interviews = []
    for interview in ctx.intake.interviews:
        folder = ctx.folder(interview.id)
        report = _json(folder / "qa/asr_completeness.json")
        if report:
            interviews.append((interview.id, report, entries(folder)))
    if not interviews:
        return None
    target = ctx.store / FILE
    write_text_atomic(target, page(ctx.location.series, interviews))
    return target

