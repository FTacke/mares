"""Local review pages for the project lead: speech-attenuation findings and speaker structure.

Both pages are written into the series store next to the interviews (never into the repository)
and contain transcript text and audio clips -- research data. They are for checking, not for
passing on.

* ``signal_loss_review.html`` -- the most telling speech-attenuation findings of the RE-USE studio
  version (:func:`.qa.speech_attenuation`), each as the same clip in three versions: original,
  mastered original, RE-USE + mastering; plus one example of what the earlier level measurement
  flagged. The listener's judgement goes into ``qa/loss_review.json``.
* ``speaker_structure_review.html`` -- selected passages of each interview, the conversation
  structure before (WSA1 only, one turn per change of technical id) and after the speaker-continuity
  stage side by side, with a clip from the mastered original (it keeps every voice) and word
  highlighting while it plays.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from . import listening, structure
from .continuity import RECONSTRUCTED
from .state import write_json_atomic, write_text_atomic
from .transcript import UNKNOWN_LABEL

LOSS_CLIPS_PER_INTERVIEW = 6
LOSS_CONTEXT = 1.5
LOSS_VARIANTS = [
    {"key": "original", "label": "Original", "note": "Aufnahme, Mono-Mischung, Originalpegel", "src": "source/mono_48k.flac"},
    {"key": "original_studio", "label": "Original + Mastering", "note": "gleiches Mastering wie RE-USE (Rückfallfassung)",
     "src": "enhancement/original_studio.flac"},
    {"key": "reuse", "label": "RE-USE-laughter + Mastering", "note": "reguläre Hörfassung", "src": "enhancement/reuse_studio.flac"},
]
PASSAGE_SECONDS = 45.0


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


# -- speech attenuation ----------------------------------------------------------------------------

def pick_loss_findings(result: dict[str, Any], labels: dict[str, str], k: int = LOSS_CLIPS_PER_INTERVIEW) -> list[dict[str, Any]]:
    """The most telling findings: most words missing from the RE-USE ASR first, then strongest
    attenuation; at most two per speaker label so that every affected voice is represented."""
    ranked = sorted((f for f in result["findings"] if f["words"]),
                    key=lambda f: (-(f["missing_in_candidate_asr"] or 0), -f["words"], -f["attenuation_db"]))
    chosen, per_label = [], {}
    for f in ranked:
        label = labels.get(f["cluster"], UNKNOWN_LABEL)
        if per_label.get(label, 0) >= 2 or any(abs(f["start"] - c["start"]) < 8 for c in chosen):
            continue
        per_label[label] = per_label.get(label, 0) + 1
        chosen.append(f)
        if len(chosen) >= k:
            break
    return sorted(chosen, key=lambda f: f["start"])


def loss_review_entry(ctx, iid: str) -> dict[str, Any] | None:
    folder = ctx.folder(iid)
    result = _json(folder / "qa/loss_reuse.json")
    speakers = _json(folder / "speakers.json")
    timing = _json(folder / "qa/timing_reuse.json")
    if result is None or speakers is None:
        return None
    labels = {sid: e["label"] for sid, e in speakers["speakers"].items()}
    out_dir = ctx.store / "loss_review" / iid
    duration = ctx.manifest(iid).meta["duration"]
    clips = []
    for n, f in enumerate(pick_loss_findings(result, labels), 1):
        role = speakers["speakers"].get(f["cluster"], {}).get("role", "main")
        clips.append({"key": f"V{n}", "start": max(0.0, f["start"] - LOSS_CONTEXT), "end": min(duration, f["end"] + LOSS_CONTEXT),
                      "situation": f"Befund reuse@{f['start']:.2f} · {labels.get(f['cluster'], UNKNOWN_LABEL)}"
                                   + (" (Kleinstcluster, nicht zusammengeführt)" if role == "minor" else "")
                                   + (" · Überlappung" if f["overlap"] else ""),
                      "reason": f"Segment {f['start']:.2f}–{f['end']:.2f} s um {f['attenuation_db']:.0f} dB abgesenkt; "
                                f"{f['words']} Wort/Wörter der Original-ASR, davon {f['missing_in_candidate_asr']} in der RE-USE-ASR nicht mehr vorhanden"})
    old = (timing or {}).get("studio", {}).get("signal_loss", {}).get("spans", [])
    if old:  # one example of what the earlier level measurement flagged
        span = max(old, key=lambda s: s["seconds"])
        clips.append({"key": "M1", "start": max(0.0, span["start"] - LOSS_CONTEXT), "end": min(duration, span["start"] + span["seconds"] + LOSS_CONTEXT),
                      "situation": "Beispiel der früheren Pegelmessung (v1)",
                      "reason": f"{span['seconds']:.2f} s ab {span['start']:.2f} s markiert; die v1-Messung nimmt Whisper-Wortgrenzen als "
                                "Sprachmaske, die oft in Pausen hineinreichen"})
    rows = []
    for clip in clips:
        files = {}
        for variant in LOSS_VARIANTS:
            src = folder / variant["src"]
            if not src.is_file():
                continue
            name = f"{clip['key']}_{variant['key']}.flac"
            target = out_dir / name
            if not target.is_file() or target.stat().st_mtime < src.stat().st_mtime:
                listening.cut_clip(src, clip["start"], clip["end"], target)
            files[variant["key"]] = {"path": f"loss_review/{iid}/{name}"}
        rows.append({**clip, "files": files})
    write_json_atomic(out_dir / "clips.json", clips)
    per = result["per_cluster"]
    summary = [f"{labels.get(c, c)} ({c}): {v['attenuated_segments']} von {v['segments']} Segmenten ≥ {result['parameters']['min_db']:.0f} dB "
               f"abgesenkt ({v['attenuated_seconds']} s); Absenkung Median/P90 {v['attenuation_db_p50_p90'][0]}/{v['attenuation_db_p50_p90'][1]} dB; "
               f"{v['missing_in_attenuated']} von {v['words_in_attenuated']} Wörtern darin fehlen in der RE-USE-ASR"
               for c, v in sorted(per.items())]
    summary.append(f"Insgesamt {result['findings_with_words']} Befunde mit Wörtern, {result['words_missing_in_findings']} fehlende Wörter "
                   f"({result['missing_word_share']:.1%} aller Wörter). Gemessen gegen das gleich gemasterte Original. "
                   "Urteile bitte in qa/loss_review.json eintragen (background, nonlexical, attenuated_but_intelligible, content_lost).")
    return {"id": iid.upper(), "duration": duration, "summary": summary,
            "variants": [{k: v[k] for k in ("key", "label", "note")} for v in LOSS_VARIANTS], "clips": rows}


def write_loss_review(ctx) -> Path | None:
    entries = [e for i in ctx.intake.interviews if (e := loss_review_entry(ctx, i.id))]
    if not entries:
        return None
    page = listening.build_comparison_page(f"MARES – Hörprüfung möglicher Signalverluste (RE-USE) · {ctx.location.series}", entries)
    target = ctx.store / "signal_loss_review.html"
    write_text_atomic(target, page)
    return target


# -- speaker structure -----------------------------------------------------------------------------

def before_turns(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Turns as WSA1 alone made them: one per change of technical id (merged clusters not joined)."""
    words = [{**w, "speaker": w["wsa1_speaker"]} for w in doc["words"]]
    return structure.build_turns(words)


def _contribution_windows(turns: list[dict[str, Any]]) -> list[tuple[float, float, int]]:
    out, current = [], None
    for t in turns:
        if t["start"] is None:
            continue
        if t["continues"] and current:
            current = (current[0], t["end"], current[2] + len(t["word_ids"]))
        else:
            if current:
                out.append(current)
            current = (t["start"], t["end"], len(t["word_ids"]))
    if current:
        out.append(current)
    return out


def pick_passages(doc: dict[str, Any], seconds: float = PASSAGE_SECONDS) -> list[dict[str, Any]]:
    """Passages worth checking: the beginning, densest reconstruction, island corrections, minor
    clusters, unresolved words, a long narrative and kept short replies. No overlap between them."""
    words = [w for w in doc["words"] if w["timed"]]
    duration = doc["audio"]["duration"]
    chosen: list[dict[str, Any]] = []

    def free(start: float, end: float) -> bool:
        return all(end <= c["start"] or start >= c["end"] for c in chosen)

    def add(start: float, why: str, length: float = seconds) -> bool:
        start = max(0.0, min(start, duration - length))
        end = min(duration, start + length)
        if free(start, end):
            chosen.append({"start": round(start, 2), "end": round(end, 2), "why": why})
            return True
        return False

    add(0.0, "Beginn des Interviews", 2 * seconds)
    for rule, why, want in (("island_continuation", "Inselkorrektur (Wort eines anderen Sprechers mitten im Beitrag)", 2),
                            ("minor_cluster_reply_two_speakers", "Kleinstcluster als Hörersignal der anderen Person (bei bestätigten zwei Sprechern)", 1),
                            ("minor_cluster_continuation", "Kleinstcluster als Fortsetzung des laufenden Beitrags", 1)):
        got = 0
        for t in (w["start"] for w in words if w["rule"] == rule):
            got += add(t - seconds / 3, why)
            if got >= want:
                break
    unresolved = [w["start"] for w in words if w["speaker"] is None]
    if unresolved:
        add(unresolved[len(unresolved) // 2] - seconds / 3, "weiterhin ungelöste Zuordnung (UNK)")
    best, best_t = 0, None
    marks = [w["start"] for w in words if w["attribution"] == RECONSTRUCTED]
    hi = 0
    for lo, start in enumerate(marks):  # densest reconstruction in a window (two pointers)
        while hi < len(marks) and marks[hi] < start + seconds:
            hi += 1
        if hi - lo > best:
            best, best_t = hi - lo, start
    if best_t is not None:
        add(best_t - 2.0, f"dichteste Rekonstruktion ({best} Wörter neu zugeordnet)")
    windows = _contribution_windows(doc["turns"])
    if windows:
        longest = max(windows, key=lambda w: w[2])
        add(longest[0] - 2.0, f"langer Erzählbeitrag ({longest[2]} Wörter)")
    replies = [t for t in doc["turns"] if not t["continues"] and 0 < len(t["word_ids"]) <= 2 and t["speaker"] is not None]
    if replies:
        add(replies[len(replies) // 2]["start"] - seconds / 2, "kurze eigene Beiträge (bleiben erhalten)")
    return sorted(chosen, key=lambda c: c["start"])


_STRUCT_CSS = """
body{font-family:system-ui,'Segoe UI',Roboto,Arial,sans-serif;color:#1F2933;margin:0 auto;max-width:78rem;padding:1rem 1.25rem 3rem;line-height:1.45}
h1{font-size:1.35rem;margin:.2rem 0}h2{font-size:1.15rem;margin:2rem 0 .3rem;border-bottom:1px solid #E6E9ED}
h3{font-size:1rem;margin:1.4rem 0 .3rem}.meta{color:#5B6670;font-size:.9rem;margin:.2rem 0}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:1rem}.col h4{margin:.3rem 0;font-size:.85rem;color:#5B6670;text-transform:uppercase;letter-spacing:.05em}
.turn{margin:.35rem 0;padding:.15rem .5rem;border-left:3px solid #AEB8C2;font-family:Georgia,'Palatino Linotype',serif;font-size:.98rem}
.turn .h{font-family:system-ui,'Segoe UI',sans-serif;font-size:.78rem;color:#5B6670}
.k-int{border-color:#5B6670}.k-main{border-color:#0072B2}.k-unk{border-color:#9A9A9A;background:#F7F7F7}.k-third{border-color:#D55E00}
.w.r{text-decoration:underline dotted #0072B2;text-underline-offset:3px}.w.u{color:#7D8892;font-style:italic}
.w.cur{background:#FFE8A3}.cont{color:#7D8892}
table.m{border-collapse:collapse;font-size:.88rem;margin:.5rem 0}table.m td,table.m th{border:1px solid #E6E9ED;padding:.2rem .5rem;text-align:right}
table.m th:first-child,table.m td:first-child{text-align:left}
audio{width:100%;max-width:36rem}.legend{font-size:.85rem;color:#5B6670}
@media (max-width:760px){.cols{grid-template-columns:1fr}}
"""

_STRUCT_JS = """
document.querySelectorAll('section.p').forEach(function(sec){
  var a=sec.querySelector('audio'); var t0=parseFloat(sec.getAttribute('data-t0'))||0;
  var ws=[].slice.call(sec.querySelectorAll('.w[data-s]'));
  a.addEventListener('timeupdate',function(){var t=t0+a.currentTime;
    ws.forEach(function(w){var on=t>=parseFloat(w.getAttribute('data-s'))&&t<parseFloat(w.getAttribute('data-e'));
      if(on!==w.classList.contains('cur'))w.classList.toggle('cur');});});
  ws.forEach(function(w){w.addEventListener('click',function(){a.currentTime=Math.max(0,parseFloat(w.getAttribute('data-s'))-t0);a.play();});});
});
"""

RULE_TEXT = {
    "partial_coverage": "Teilüberdeckung durch ein Sprechersegment",
    "gap_closure": "Lücke im fortlaufenden Beitrag geschlossen",
    "boundary_pause": "Sprechergrenze an der längsten Pause",
    "boundary_asr_segment": "Sprechergrenze nach Whisper-Segment",
    "boundary_coverage": "Sprechergrenze nach Segmentüberdeckung",
    "edge_continuation": "Fortsetzung am Rand",
    "island_continuation": "Insel als Fortsetzung korrigiert",
    "minor_cluster_continuation": "Kleinstcluster als Fortsetzung",
    "minor_cluster_boundary": "Kleinstcluster an Sprechergrenze",
    "minor_cluster_reply_two_speakers": "Kleinstcluster als Hörersignal der anderen Person",
    "cluster_merge": "Cluster per Embedding zusammengeführt",
    "untimed_between_one_person": "Wort ohne Zeit zwischen Wörtern einer Person",
}


def _kind(label: str, interviewee: str) -> str:
    return "int" if label == "INT" else "unk" if label == UNKNOWN_LABEL else "main" if label == interviewee else "third"


def _turn_html(doc: dict[str, Any], turn: dict[str, Any], words: dict[str, dict[str, Any]], labels: dict[str, str], *, after: bool) -> str:
    label = labels.get(turn["speaker"], UNKNOWN_LABEL) if turn["speaker"] else UNKNOWN_LABEL
    interviewee = doc["interview_id"].upper()
    spans = []
    for wid in turn["word_ids"]:
        w = words[wid]
        cls = ["w"]
        title = ""
        if after and w["attribution"] == RECONSTRUCTED:
            cls.append("r")
            title = RULE_TEXT.get(w["rule"] or "", w["rule"] or "")
        if w["speaker" if after else "wsa1_speaker"] is None:
            cls.append("u")
        attrs = f' data-s="{w["start"]}" data-e="{w["end"]}"' if w["timed"] else ""
        spans.append(f'<span class="{" ".join(cls)}"{attrs}{f" title={chr(34)}{_esc(title)}{chr(34)}" if title else ""}>{_esc(w["text"])}</span>')
    head = f"{_esc(label)}{' <span class=cont>(cont.)</span>' if turn['continues'] else ''} · {turn['start']:.1f}–{turn['end']:.1f} s"
    return f'<div class="turn k-{_kind(label, interviewee)}"><div class="h">{head}</div>{" ".join(spans)}</div>'


def structure_entry(ctx, iid: str) -> str | None:
    from .continuity import structure_metrics

    folder = ctx.folder(iid)
    doc = _json(folder / "transcript.json")
    if doc is None or not doc["schema"].endswith("/v2"):
        return None
    words = {w["id"]: w for w in doc["words"]}
    labels = {sid: e["label"] for sid, e in doc["speakers"].items()}
    old = before_turns(doc)
    old_doc = {**doc, "turns": old, "words": [{**w, "speaker": w["wsa1_speaker"], "attribution": "unassigned" if w["wsa1_speaker"] is None else "assigned"}
                                              for w in doc["words"]], "schema": "mares-narrative-transcript/v1"}
    m_old, m_new = structure_metrics(old_doc), structure_metrics(doc)
    rows = [("Turns", "turns"), ("Beiträge (echte Sprecherwechsel + 1)", "contributions"), ("Leseunterteilungen", "reading_splits"),
            ("Ein-Wort-Beiträge", "one_word_contributions"), ("Zwei-Wort-Beiträge", "two_word_contributions"),
            ("UNK-Beiträge", "unk_contributions"), ("Wörter ohne Sprecher", "unresolved_share"),
            ("Beitragslänge Median (Wörter)", "median_contribution_words"), ("Beitragslänge Mittel (Wörter)", "mean_contribution_words"),
            ("Beiträge ≥ 60 Wörter", "long_contributions")]
    table = "".join(f"<tr><td>{_esc(n)}</td><td>{_esc(_fmt(m_old[k]))}</td><td>{_esc(_fmt(m_new[k]))}</td></tr>" for n, k in rows)
    out_dir = ctx.store / "structure_review" / iid
    src = folder / "enhancement/original_studio.flac"
    if not src.is_file():
        src = folder / "source/mono_48k.flac"
    parts = [f"<h2>{_esc(iid.upper())}</h2>",
             f'<table class="m"><tr><th>Kennzahl</th><th>vorher (WSA1)</th><th>nachher (mares-sc1)</th></tr>{table}</table>',
             f'<p class="meta">Neu zugeordnete Wörter: {m_new["reconstructed_share"]:.1%} · Wörter mit geändertem Sprecher: '
             f'{m_new["changed_speaker_share"]:.1%} · Regeln: {_esc(json.dumps(doc["provenance"]["continuity"]["rules"], ensure_ascii=False))}</p>']
    for n, passage in enumerate(pick_passages(doc), 1):
        name = f"P{n}.flac"
        target = out_dir / name
        if not target.is_file() or target.stat().st_mtime < src.stat().st_mtime:
            listening.cut_clip(src, passage["start"], passage["end"], target, fade=0.02)
        in_window = lambda t: t["start"] is not None and t["end"] > passage["start"] and t["start"] < passage["end"]  # noqa: E731
        before = "".join(_turn_html(doc, t, words, labels, after=False) for t in old if in_window(t))
        after = "".join(_turn_html(doc, t, words, labels, after=True) for t in doc["turns"] if in_window(t))
        parts.append(f'<section class="p" data-t0="{passage["start"]}"><h3>P{n} · {listening.hms(passage["start"])}–{listening.hms(passage["end"])} · '
                     f'{_esc(passage["why"])}</h3><audio controls preload="none" src="structure_review/{_esc(iid)}/{name}"></audio>'
                     f'<div class="cols"><div class="col"><h4>vorher</h4>{before}</div><div class="col"><h4>nachher</h4>{after}</div></div></section>')
    return "\n".join(parts)


def _fmt(value: Any) -> str:
    return f"{value:.1%}" if isinstance(value, float) and value < 1 and value != 0 else str(value)


def write_structure_review(ctx) -> Path | None:
    sections = [s for i in ctx.intake.interviews if (s := structure_entry(ctx, i.id))]
    if not sections:
        return None
    page = ("<!DOCTYPE html>\n<html lang=\"de\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>MARES – Sprecherstruktur vorher/nachher · {_esc(ctx.location.series)}</title><style>{_STRUCT_CSS}</style></head><body>"
            f"<h1>Sprecherstruktur vorher / nachher · {_esc(ctx.location.series)}</h1>"
            "<p class=\"meta\">Vorher: Wortzuordnung WSA1 allein, jeder Wechsel der technischen Sprecher-ID ist ein neuer Beitrag. "
            "Nachher: Speaker-Continuity-Stufe mares-sc1 (ADR-0034). Audio: gemastertes Original (enthält alle Stimmen). "
            "Ein Klick auf ein Wort springt dorthin.</p>"
            "<p class=\"legend\"><span class=\"w r\">unterstrichen</span> = Sprecher aus Kontext oder Teil-Evidenz rekonstruiert "
            "(Tooltip nennt die Regel) · <span class=\"w u\">grau kursiv</span> = ohne Sprecher. "
            "Automatisch erzeugt, nicht menschlich geprüft; enthält Interviewinhalte – nicht weitergeben.</p>"
            + "\n".join(sections) + f"<script>{_STRUCT_JS}</script></body></html>\n")
    target = ctx.store / "speaker_structure_review.html"
    write_text_atomic(target, page)
    return target
