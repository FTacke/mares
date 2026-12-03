"""Series-level pages: listening comparison, speaker review, processing report.

* ``enhancement_comparison.html`` (series store) with clips under ``comparison/<id>/``: the same
  intervals from the original (actual level), the original matched to the studio loudness, and
  every mastered variant. Intervals are chosen once from measured evidence
  (:func:`listening.select_clips`) and kept in ``comparison/<id>/clips.json`` so a listening
  evaluation always refers to the same excerpts; delete that file to choose again.
* ``<id>/review/speakers.html`` with short, unambiguous samples per technical speaker id, cut from
  the original.
* ``processing_report.md``: technical summary in German (numbers, decisions, file names relative
  to the store). It contains no transcript text.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import audio, export, listening, master, qa, structure
from .state import write_json_atomic, write_text_atomic

COMPARISON_VARIANTS = [
    {"key": "original", "label": "Original", "note": "nivel real de la grabación (mezcla mono)", "src": "source/mono_48k.flac"},
    {"key": "original_matched", "label": "Original (nivel igualado)", "note": "ganancia estática a −19 LUFS por fragmento", "src": "source/mono_48k.flac"},
    {"key": "resemble", "label": "Resemble Enhance + mastering", "note": "", "src": "enhancement/resemble_studio.flac"},
    {"key": "reuse", "label": "RE-USE-laughter + mastering", "note": "", "src": "enhancement/reuse_studio.flac"},
]


def _json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _levels(folder: Path) -> listening.LevelTrack:
    return listening.LevelTrack.from_signal(qa.load_analysis(folder / "source/mono_48k.flac"), qa.ANALYSIS_RATE)


def comparison(ctx, iid: str) -> dict[str, Any] | None:
    folder = ctx.folder(iid)
    doc = _json(folder / "transcript.json")
    diarization = _json(folder / "diarization/dz2v2.json")
    if doc is None or diarization is None:
        return None
    out_dir = ctx.store / "comparison" / iid
    clips_file = out_dir / "clips.json"
    clips = _json(clips_file)
    if clips is None:
        clips = listening.select_clips(doc, diarization, _levels(folder))
        write_json_atomic(clips_file, clips)
    rows = []
    for clip in clips:
        files = {}
        for variant in COMPARISON_VARIANTS:
            src = folder / variant["src"]
            if not src.is_file():
                continue
            name = f"{clip['key']}_{variant['key']}.flac"
            target = out_dir / name
            if not target.is_file() or target.stat().st_mtime < src.stat().st_mtime:
                listening.cut_clip(src, clip["start"], clip["end"], target)
                if variant["key"] == "original_matched":
                    gain = listening.loudness_matched_gain(target, master.PROFILE["target_lufs"])
                    listening.cut_clip(src, clip["start"], clip["end"], target, gain_db=gain["gain_db"])
            lufs = audio.loudness(target)["integrated_lufs"]
            files[variant["key"]] = {"path": f"comparison/{iid}/{name}", "lufs": lufs}
        rows.append({**{k: clip[k] for k in ("key", "start", "end", "situation", "reason")}, "files": files})
    summary = qa_summary(ctx, iid)
    return {"id": iid.upper(), "duration": ctx.manifest(iid).meta["duration"], "summary": summary,
            "variants": [{k: v[k] for k in ("key", "label", "note")} for v in COMPARISON_VARIANTS], "clips": rows}


def qa_summary(ctx, iid: str) -> list[str]:
    folder = ctx.folder(iid)
    lines = []
    for variant in ("resemble", "reuse", "original"):
        report = _json(folder / f"qa/timing_{variant}.json")
        if report is None:
            continue
        studio = report["studio"]
        t = studio["timing"]
        verdict = "zeitlich integer" if report["released_for_listening_and_asr"] else "NICHT freigegeben: " + "; ".join(report["blocking"])
        loss = studio.get("signal_loss", {}).get("lost_seconds")
        loud = studio["loudness"]
        lines.append(
            f"{variant}: {verdict}; lokale Verschiebung max. {t['windows']['max_abs_lag_ms']} ms "
            f"(Median {t['windows']['median_lag_ms']} ms, {t['windows']['reliable']} Fenster), Chunk-Grenzen max. "
            f"{t['boundaries']['max_abs_lag_ms']} ms; {loud['integrated_lufs']} LUFS, {loud['true_peak_dbtp']} dBTP"
            + (f"; mögliche Signalverluste {loss} s" if loss is not None else "")
        )
    chosen = _json(folder / "selection.json")
    if chosen:
        lines.append(f"Vorläufige Hörfassung im Player: {chosen['studio']} ({chosen['decided_by']}); ASR-Grundlage: {chosen['asr']}")
    return lines


def speaker_review(ctx, iid: str) -> Path | None:
    folder = ctx.folder(iid)
    doc = _json(folder / "transcript.json")
    diarization = _json(folder / "diarization/dz2v2.json")
    speakers = _json(folder / "speakers.json")
    if doc is None or diarization is None or speakers is None:
        return None
    samples = listening.speaker_samples(doc, diarization)
    files: dict[str, list[str]] = {}
    for sid, items in samples.items():
        files[sid] = []
        for k, item in enumerate(items, 1):
            name = f"samples/{sid}_{k}.flac"
            target = folder / "review" / name
            if not target.is_file():
                listening.cut_clip(folder / "source/mono_48k.flac", item["start"], item["end"], target)
            files[sid].append(name)
    page = listening.build_speaker_review_page(iid.upper(), speakers["speakers"], samples, files)
    write_text_atomic(folder / "review/speakers.html", page)
    write_json_atomic(folder / "review/samples.json", samples)
    return folder / "review/speakers.html"


def processing_report(ctx) -> str:
    lines = [f"# Verarbeitungsbericht {ctx.location.series}", "",
             "Automatisch erzeugt aus den Manifesten. Enthält keine Transkripttexte. Messwerte ersetzen keine Hörbewertung;",
             "automatische Transkripte und Sprecherzuordnungen sind nicht menschlich geprüft.", "",
             f"Ablage: {ctx.location.describe()}", ""]
    for interview in ctx.intake.interviews:
        m = ctx.manifest(interview.id)
        folder = ctx.folder(interview.id)
        lines += [f"## {interview.id}", "",
                  f"- Dauer: {export.clock(round(m.meta.get('duration', 0)))} ({m.meta.get('duration')} s); Original-Codec "
                  f"{interview.probe['codec']}, {interview.probe['sample_rate']} Hz, {interview.probe['channels']} Kanäle; SHA-256 {interview.sha256[:16]}…"]
        prep = m.stages.get("prepare")
        if prep:
            ch = prep.details["channels"]
            lines.append(f"- Modell-Eingabe: {ch['method']} – {ch['reason']}; Messwerte {json.dumps(ch['measurements'], ensure_ascii=False)}")
        for stage in ("enhance_resemble", "enhance_reuse", "asr_original", "asr_resemble", "diarize"):
            record = m.stages.get(stage)
            if record is None:
                lines.append(f"- {stage}: nicht gelaufen")
                continue
            d = record.details
            res = d.get("result", {})
            extra = ", ".join(f"{k}={res[k]}" for k in ("gpu_seconds", "decode_seconds", "chunks", "segments", "words", "static_gain") if k in res)
            lines.append(f"- {stage}: {record.status}; Slurm {d.get('slurm', {}).get('job_id')} auf {d.get('gpu') or d.get('device')}; "
                         f"{extra}; Job {d.get('wall_seconds_job')} s")
        for stage in ("master_resemble", "master_reuse", "master_original"):
            record = m.stages.get(stage)
            if record:
                r = record.details["result"]
                lines.append(f"- {stage}: {r['integrated_lufs']} LUFS, LRA {r['lra_lu']} LU, {r['true_peak_dbtp']} dBTP "
                             f"(Quelle {record.details['source_loudness']['integrated_lufs']} LUFS; loudnorm {record.details.get('normalization_type')})")
        lines += [f"- {line}" for line in qa_summary(ctx, interview.id)]
        asr = _json(folder / "qa/asr.json")
        if asr:
            o = asr["original"]
            lines.append(f"- ASR original: {o['segments']} Segmente, {o['words']} Wörter, {o['words_below_p05_share']:.1%} unter p=0,5, "
                         f"längste Folge identischer Segmente {o['longest_identical_segment_run']}, Segmente außer Reihenfolge {o['out_of_order_segments']}")
            if "original_vs_resemble" in asr:
                c = asr["original_vs_resemble"]
                lines.append(f"- ASR original vs. Resemble (diagnostisch): {c['reference_words']} / {c['other_words']} Wörter; "
                             f"abweichend {c['difference_share_of_reference']:.1%} der Original-Wörter; Lücken ≥3 Wörter: {c['missing_run_count']}, "
                             f"Zusätze ≥3 Wörter: {c['added_run_count']}; Wortstart-Differenz Median {c['matched_word_start_delta_ms']['median']} ms")
        tr = m.stages.get("transcript")
        if tr:
            d = tr.details
            lines.append(f"- Transkript: {d['words']} Wörter, {d['turns']} Turns, WSA1-Entscheidungen {d['decisions']}, "
                         f"nicht zugeordnet {d['unassigned_share']:.1%}, ohne Zeit {d['untimed_words']}")
        spk = _json(folder / "speakers.json")
        if spk:
            lines.append("- Sprecher (vorläufig, solange nicht bestätigt): " + "; ".join(
                f"{sid} → {e['label']} ({e['status']}, {e.get('share', 0):.1%})" for sid, e in sorted(spk["speakers"].items())))
        pb = m.stages.get("playback")
        if pb:
            lines.append(f"- Player-Audio: {pb.details['studio']}; MP3 gegen FLAC {pb.details['mp3_vs_flac']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def series_pages(ctx) -> None:
    interviews = []
    for interview in ctx.intake.interviews:
        speaker_review(ctx, interview.id)
        entry = comparison(ctx, interview.id)
        if entry:
            interviews.append(entry)
    if interviews:
        page = listening.build_comparison_page(f"MARES – Comparación de versiones de audio · {ctx.location.series}", interviews)
        write_text_atomic(ctx.store / "enhancement_comparison.html", page)
    write_text_atomic(ctx.store / "processing_report.md", processing_report(ctx))
