"""The narrative pipeline: stages, dependencies, resumption.

Per interview folder ``<store>/<interview_id>/``::

    source/mono_48k.flac            model input on the interview's time base (channel rule recorded)
    source/mono_16k.flac            ASR / diarization input (16 kHz mono s16)
    enhancement/raw/<variant>.flac  model output, untouched                  (GPU)
    enhancement/<variant>_studio.flac  mastered (same profile for every variant; also "original")
    enhancement/<variant>_studio_16k.flac  ASR input from a studio version
    asr/original.json, asr/resemble.json   native faster-whisper output       (GPU)
    diarization/dz2v2.json, diarization/evidence.npz                          (GPU)
    qa/timing_<variant>.json, qa/asr_comparison.json, qa/summary.json
    selection.json                  which studio version and which ASR result are used
    speakers.json                   technical id -> label (editable; provisional until confirmed)
    transcript.json / .txt / .md    canonical transcript and its readable forms
    audio_studio.flac, audio_playback.mp3, player.html
    review/                         speaker samples and review page
    manifest.json                   stage records (see :mod:`.state`)

A stage runs when it is not current (:meth:`Manifest.check`): never ran, failed, other parameters,
other inputs, or an output changed on disk. Local stages run directly; GPU stages are collected
into one Slurm job per stage over all interviews that need it (:mod:`.hpc`). Outputs a GPU stage
would replace are first moved to ``superseded/``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

from mares.core.hashing import sha256_file
from mares.core.ids import new_run_id
from mares.core.roots import Roots

from . import attribution, audio, completeness, consolidate, continuity, export, hpc, layout, master, normalize, qa, repair, revisions, series, structure
from .state import Manifest, digest, utc_now, write_json_atomic, write_text_atomic
from .transcript import validate

PIPELINE_VERSION = "mares-narratives/v1.2"
# RE-USE-laughter + mastering is the regular enhancement (human listening decision, ADR-0034).
# Resemble Enhance is kept as a historical reference: existing results are still mastered and
# checked, but new interviews get it only on request (``run --with-resemble``).
DEFAULT_VARIANTS = ("reuse",)
VARIANTS = ("reuse", "resemble")
STUDIO_CHOICES = ("reuse", "original", "resemble")
ASR_CHOICES = ("original", "reuse", "resemble")
VARIANT_LABEL = {"resemble": "Resemble Enhance + mastering", "reuse": "RE-USE-laughter + mastering", "original": "Original + mastering"}
PREPARE_PARAMS = {"version": "prepare/v1", "rates": [48000, 16000], "dead_channel_db": audio.DEAD_CHANNEL_DB,
                  "antiphase_correlation": audio.ANTIPHASE_CORRELATION, "resampler": "soxr precision 28"}
PLAYBACK_PARAMS = {"version": "playback/v1", "mp3": "libmp3lame CBR 128k mono", "rate": "studio rate"}


def _script_digest(name: str) -> str:
    return hashlib.sha256(hpc.remote_script(name).encode("utf-8")).hexdigest()[:16]


GPU_STAGES: dict[str, dict[str, Any]] = {
    "enhance_resemble": {"hpc": "enhance_resemble", "input": "source/mono_48k.flac", "output": "enhancement/raw/resemble.flac"},
    "enhance_reuse": {"hpc": "enhance_reuse", "input": "source/mono_48k.flac", "output": "enhancement/raw/reuse.flac"},
    "asr_original": {"hpc": "asr", "input": "source/mono_16k.flac", "output": "asr/original.json"},
    "asr_reuse": {"hpc": "asr", "input": "enhancement/reuse_studio_16k.flac", "output": "asr/reuse.json"},
    "asr_resemble": {"hpc": "asr", "input": "enhancement/resemble_studio_16k.flac", "output": "asr/resemble.json"},
    "diarize": {"hpc": "diarize", "input": "source/mono_16k.flac", "output": "diarization/dz2v2.json", "evidence": "diarization/evidence.npz"},
    "vad": {"hpc": "vad", "input": "source/mono_16k.flac", "output": "vad/silero.json"},
    # targeted re-decoding of the original's 16 kHz input; the clips come from asr/repair_plan.json (ADR-0036)
    "asr_repair": {"hpc": "asr_repair", "input": "source/mono_16k.flac", "output": "asr/repair_turbo.json"},
}
REPAIR_PLAN = "asr/repair_plan.json"


def gpu_params(stage: str, folder: Path | None = None) -> dict[str, Any]:
    spec = hpc.STAGES[GPU_STAGES[stage]["hpc"]]
    params = {"script": spec["script"], "script_digest": _script_digest(spec["script"]), "container": spec["container"],
              "python": spec["python"], "args": spec["args"], "gpu": hpc.GPU}
    if stage == "asr_repair":
        plan = repair_plan(folder) if folder is not None else None
        params["plan"] = None if plan is None else {"config": plan["config"], "clips": [{k: c[k] for k in ("id", "start", "end")} for c in plan["clips"]]}
    return params


def repair_plan(folder: Path) -> dict[str, Any] | None:
    path = folder / REPAIR_PLAN
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _repair_job(folder: Path) -> dict[str, Any]:
    plan = repair_plan(folder) or {}
    config = plan.get("config", {})
    return {"config_id": config.get("config_id"), "model": config.get("model"), "decode": config.get("decode"),
            "clips": [{k: c[k] for k in ("id", "start", "end")} for c in plan.get("clips", [])]}


def say(message: str) -> None:
    print(message, flush=True)


@dataclass
class Context:
    roots: Roots
    location: layout.SeriesLocation
    store: Path
    intake: series.SeriesIntake

    @classmethod
    def open(cls, name: str, roots: Roots | None = None) -> "Context":
        roots = roots or Roots.load()
        location = layout.locate(name, roots)
        store = layout.store_dir(location, roots)
        return cls(roots, location, store, series.SeriesIntake.load(store))

    def folder(self, interview_id: str) -> Path:
        return self.store / interview_id

    def manifest(self, interview_id: str) -> Manifest:
        return Manifest.load(self.folder(interview_id), interview_id)

    def interviews(self, only: list[str] | None = None) -> list[series.Interview]:
        chosen = [i for i in self.intake.interviews if not only or i.id in only]
        if only and len(chosen) != len(set(only)):
            raise SystemExit(f"unknown interview id(s): {sorted(set(only) - {i.id for i in chosen})}")
        return chosen


# -- intake and preparation --------------------------------------------------------------------

def intake(name: str, roots: Roots | None = None) -> Context:
    roots = roots or Roots.load()
    location = layout.locate(name, roots)
    source = layout.intake_dir(location, roots)
    store = layout.store_dir(location, roots, create=True)
    previous = series.SeriesIntake.load(store) if (store / series.SERIES_FILE).is_file() else None
    result = series.scan(name, source, previous=previous)
    series.save(result, store)
    say(f"intake {name}: {len(result.interviews)} interview(s), {len(result.refused)} refused file(s)")
    for refusal in result.refused:
        say(f"  refused: {refusal['reason']}")
    return Context(roots, location, store, result)


def prepare(ctx: Context, interview: series.Interview, force: bool = False) -> None:
    m = ctx.manifest(interview.id)
    params = digest(PREPARE_PARAMS)
    inputs = {"original": interview.sha256}
    current, why = m.check("prepare", params, inputs)
    if current and not force:
        return
    say(f"{interview.id}: prepare ({why})")
    started = utc_now()
    original = layout.intake_dir(ctx.location, ctx.roots) / interview.source_name
    if sha256_file(original) != interview.sha256:
        raise SystemExit(f"{interview.id}: the original in the intake folder changed since the scan; run intake again")
    folder = ctx.folder(interview.id)
    native = audio.decode(original, rate=48000)
    decision = audio.analyse_channels(native, 48000)
    mono = audio.to_mono(native, decision)
    del native
    audio.write_flac(folder / "source/mono_48k.flac", mono, 48000, bits=24)
    audio.run([audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(folder / "source/mono_48k.flac"),
               "-af", "aresample=resampler=soxr:precision=28", "-ar", "16000", "-ac", "1", "-c:a", "flac", "-sample_fmt", "s16",
               str(folder / "source/mono_16k.flac")])
    frames48 = len(mono)
    frames16 = audio.probe(folder / "source/mono_16k.flac")["duration"]
    m.meta.update({"interviewee_label": series.interviewee_label(interview.id), "case_id": interview.case_id,
                   "duration": round(frames48 / 48000, 3), "asset_sha256": interview.sha256,
                   "time_base": {"definition": "decoded PCM of the original as FFmpeg outputs it; sample 0 = first decoded sample",
                                 "frames_48k": frames48, "ffmpeg": audio.ffmpeg_version(), "original_probe": interview.probe}})
    m.record("prepare", params, inputs, ["source/mono_48k.flac", "source/mono_16k.flac"], started=started,
             details={"channels": decision.to_dict(), "duration_16k_probe": frames16})


# -- GPU stages ----------------------------------------------------------------------------------

def _gpu_inputs(m: Manifest, stage: str) -> dict[str, str] | None:
    rel = GPU_STAGES[stage]["input"]
    for upstream in m.stages.values():
        if rel in upstream.outputs and upstream.status == "done":
            return {"input": upstream.outputs[rel]}
    return None


def gpu_due(ctx: Context, stage: str, interviews: list[series.Interview], force: bool = False) -> list[series.Interview]:
    due = []
    for interview in interviews:
        m = ctx.manifest(interview.id)
        inputs = _gpu_inputs(m, stage)
        if inputs is None:
            continue
        if stage == "asr_repair":
            plan = repair_plan(ctx.folder(interview.id))
            if plan is None or not plan["clips"] or _out(m, "completeness", REPAIR_PLAN) is None:
                continue
        current, why = m.check(stage, digest(gpu_params(stage, ctx.folder(interview.id))), inputs)
        if force or not current:
            say(f"{interview.id}: {stage} due ({why})")
            due.append(interview)
    return due


def _jobs_file(ctx: Context) -> Path:
    return ctx.store / "hpc_jobs.json"


def _pending(ctx: Context) -> list[dict[str, Any]]:
    path = _jobs_file(ctx)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def _save_pending(ctx: Context, jobs: list[dict[str, Any]]) -> None:
    write_json_atomic(_jobs_file(ctx), jobs)


def submit_gpu(ctx: Context, stages: list[str], interviews: list[series.Interview], force: bool = False,
               after: dict[str, str] | None = None) -> None:
    pending = _pending(ctx)
    busy = {(j["stage"], i) for j in pending for i in j["interviews"]}
    remote = ctx.roots.remote("HPC")
    transport = hpc.Transport(remote)
    run_id = new_run_id()
    local_root = layout.workspace_dir(ctx.roots, "runs", run_id, "narratives", ctx.location.series)
    for stage in stages:
        due = [i for i in gpu_due(ctx, stage, interviews, force) if (stage, i.id) not in busy]
        if not due:
            continue
        spec = GPU_STAGES[stage]
        items = []
        for interview in due:
            folder = ctx.folder(interview.id)
            item = {"key": interview.id, "input": folder / spec["input"], "input_name": f"{interview.id}.{Path(spec['input']).name}",
                    "output_name": f"{interview.id}.{Path(spec['output']).name}"}
            if spec.get("evidence"):
                item["evidence_name"] = f"{interview.id}.{Path(spec['evidence']).name}"
            if stage == "asr_repair":
                item["job"] = _repair_job(folder)
            items.append(item)
        bundle = hpc.build(spec["hpc"], run_id, local_root / stage, items, remote)
        job_id = hpc.submit(bundle, transport, after=(after or {}).get(stage))
        say(f"{stage}: Slurm job {job_id} for {', '.join(i.id for i in due)}")
        pending.append({"stage": stage, "run_id": run_id, "local": str(bundle.local.relative_to(layout.workspace_dir(ctx.roots))),
                        "hpc_stage": spec["hpc"], "interviews": [i.id for i in due], "job_id": job_id,
                        "inputs": {i.id: sha256_file(ctx.folder(i.id) / spec["input"]) for i in due},
                        "params_digest": digest(gpu_params(stage)),
                        "params_digests": {i.id: digest(gpu_params(stage, ctx.folder(i.id))) for i in due}, "submitted": utc_now()})
        _save_pending(ctx, pending)


def collect_gpu(ctx: Context, *, wait: bool = True) -> list[str]:
    """Fetch finished jobs, import their outputs, record the stages. Returns problems."""
    pending = _pending(ctx)
    if not pending:
        return []
    transport = hpc.Transport(ctx.roots.remote("HPC"))
    problems, remaining = [], []
    for index, job in enumerate(pending):
        if index:  # what is handled is off the list, so an interruption does not import it twice
            _save_pending(ctx, remaining + pending[index:])
        local = layout.workspace_dir(ctx.roots) / job["local"]
        spec = GPU_STAGES[job["stage"]]
        items = []
        for iid in job["interviews"]:
            item = {"key": iid, "input": ctx.folder(iid) / spec["input"], "input_name": f"{iid}.{Path(spec['input']).name}",
                    "output_name": f"{iid}.{Path(spec['output']).name}"}
            if spec.get("evidence"):
                item["evidence_name"] = f"{iid}.{Path(spec['evidence']).name}"
            items.append(item)
        bundle = hpc.Bundle(job["hpc_stage"], job["run_id"], local, items)
        state = hpc.wait(bundle, transport) if wait else hpc.job_state(bundle, transport)
        if state in ("PENDING", "RUNNING", "CONFIGURING", "COMPLETING"):
            remaining.append(job)
            say(f"{job['stage']}: job {job['job_id']} {state}")
            continue
        if state != "COMPLETED":
            problems.append(f"{job['stage']}: job {job['job_id']} ended {state}")
            say(problems[-1])
            say(hpc.job_log_tail(bundle, transport, 25))
            for iid in job["interviews"]:
                ctx.manifest(iid).record_failure(job["stage"], job.get("params_digests", {}).get(iid, job["params_digest"]), job["submitted"], f"Slurm {state}")
            continue
        report = hpc.fetch(bundle, transport)
        for item in items:
            iid = item["key"]
            m = ctx.manifest(iid)
            folder = ctx.folder(iid)
            targets = [spec["output"]] + ([spec["evidence"]] if spec.get("evidence") else [])
            m.set_aside([t for t in targets if (folder / t).is_file()])
            (folder / spec["output"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local / "outputs" / item["output_name"], folder / spec["output"])
            if spec.get("evidence"):
                shutil.copyfile(local / "outputs" / item["evidence_name"], folder / spec["evidence"])
            result = next((r for r in report.get("results", []) if r.get("output") == item["output_name"]), {})
            details = {"slurm": report.get("slurm"), "gpu": report.get("gpu"), "device": report.get("device"),
                       "versions": report.get("versions"), "parameters": report.get("parameters"), "model": report.get("model"),
                       "result": {k: v for k, v in result.items() if k not in ("text",)}, "run_id": job["run_id"],
                       "wall_seconds_job": report.get("wall_seconds")}
            m.record(job["stage"], job.get("params_digests", {}).get(iid, job["params_digest"]), {"input": job["inputs"][iid]}, targets,
                     started=job["submitted"], details=details)
            say(f"{iid}: {job['stage']} imported")
    _save_pending(ctx, remaining)
    return problems


# -- local stages after the GPU ------------------------------------------------------------------

def _local(ctx: Context, interview_id: str, stage: str, params: Any, inputs: dict[str, str], outputs: list[str],
           work: Callable[[Path], dict[str, Any] | None], force: bool = False) -> bool:
    m = ctx.manifest(interview_id)
    current, why = m.check(stage, digest(params), inputs)
    if current and not force:
        return False
    say(f"{interview_id}: {stage} ({why})")
    started = utc_now()
    try:
        details = work(ctx.folder(interview_id)) or {}
    except Exception as error:
        ctx.manifest(interview_id).record_failure(stage, digest(params), started, f"{type(error).__name__}: {error}")
        raise
    m = ctx.manifest(interview_id)
    m.record(stage, digest(params), inputs, outputs, started=started, details=details)
    return True


def _out(m: Manifest, stage: str, rel: str) -> str | None:
    try:
        return m.output_hash(stage, rel)
    except LookupError:
        return None


def master_stage(ctx: Context, iid: str, variant: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    source_rel = "source/mono_48k.flac" if variant == "original" else f"enhancement/raw/{variant}.flac"
    source_stage = "prepare" if variant == "original" else f"enhance_{variant}"
    h = _out(m, source_stage, source_rel)
    if h is None:
        return
    out = f"enhancement/{variant}_studio.flac"
    outputs = [out] + ([f"enhancement/{variant}_studio_16k.flac"] if variant == "resemble" else [])

    def work(folder: Path) -> dict[str, Any]:
        info = master.master(folder / source_rel, folder / out)
        if variant == "resemble":
            audio.run([audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(folder / out),
                       "-af", "aresample=resampler=soxr:precision=28", "-ar", "16000", "-ac", "1", "-c:a", "flac", "-sample_fmt", "s16",
                       str(folder / f"enhancement/{variant}_studio_16k.flac")])
        info["source_loudness"] = audio.loudness(folder / source_rel)
        return info

    _local(ctx, iid, f"master_{variant}", master.PROFILE, {"source": h}, outputs, work, force)


ASR_INPUT_PARAMS = {"version": "asr-input/v1", "resampler": "soxr precision 28", "rate": 16000, "format": "flac s16 mono"}


def asr_input_stage(ctx: Context, iid: str, variant: str, force: bool = False) -> None:
    """16 kHz ASR input from a mastered studio version (Resemble's is still made inside ``master_resemble``)."""
    m = ctx.manifest(iid)
    h = _out(m, f"master_{variant}", f"enhancement/{variant}_studio.flac")
    if h is None:
        return
    out = f"enhancement/{variant}_studio_16k.flac"

    def work(folder: Path) -> dict[str, Any]:
        audio.run([audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(folder / f"enhancement/{variant}_studio.flac"),
                   "-af", "aresample=resampler=soxr:precision=28", "-ar", "16000", "-ac", "1", "-c:a", "flac", "-sample_fmt", "s16",
                   str(folder / out)])
        return {"variant": variant}

    _local(ctx, iid, f"asr_input_{variant}", ASR_INPUT_PARAMS, {"studio": h}, [out], work, force)


def chunk_boundaries(m: Manifest, variant: str) -> list[float]:
    details = m.stages.get(f"enhance_{variant}")
    if details is None:
        return []
    result = details.details.get("result", {})
    if variant == "resemble":
        rate = result.get("output_rate") or 44100
        starts = result.get("chunk_starts_samples") or []
        overlap = int(rate * 1.0)
        # Crossfade regions: [start_i, start_i + overlap) for i >= 1, centre at start + overlap/2.
        return [(s + overlap / 2) / rate for s in starts[1:]]
    if variant == "reuse":
        chunks, frames, rate = result.get("chunks"), result.get("input_frames"), result.get("input_rate") or 48000
        if not chunks or not frames:
            return []
        hop = 2.5
        return [k * hop for k in range(1, chunks - 1)][::8]  # every 8th of the 2.5 s seams is enough to sample them
    return []


def qa_stage(ctx: Context, iid: str, variant: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    ref_h = _out(m, "prepare", "source/mono_48k.flac")
    raw_h = _out(m, f"enhance_{variant}", f"enhancement/raw/{variant}.flac")
    studio_h = _out(m, f"master_{variant}", f"enhancement/{variant}_studio.flac")
    asr_h = _out(m, "asr_original", "asr/original.json")
    if None in (ref_h, raw_h, studio_h, asr_h):
        return
    out = f"qa/timing_{variant}.json"

    def work(folder: Path) -> dict[str, Any]:
        ref = qa.load_analysis(folder / "source/mono_48k.flac")
        asr_doc = structure.read_json(folder / "asr/original.json")
        words = [(w["start"], w["end"]) for s in asr_doc["segments"] for w in s["words"]]
        boundaries = chunk_boundaries(ctx.manifest(iid), variant)
        report = {"variant": variant}
        for kind, rel in (("raw", f"enhancement/raw/{variant}.flac"), ("studio", f"enhancement/{variant}_studio.flac")):
            cand = qa.load_analysis(folder / rel)
            report[kind] = {"timing": qa.timing(ref, cand, boundaries=boundaries), "signal_loss": qa.signal_loss(ref, cand, words),
                            "loudness": audio.loudness(folder / rel)}
        report["released_for_listening_and_asr"] = bool(report["studio"]["timing"]["passed"] and report["raw"]["timing"]["passed"])
        report["blocking"] = report["raw"]["timing"]["failures"] + report["studio"]["timing"]["failures"]
        write_json_atomic(folder / out, report)
        return {"passed": report["released_for_listening_and_asr"], "failures": report["blocking"],
                "lost_seconds_studio": report["studio"]["signal_loss"]["lost_seconds"]}

    _local(ctx, iid, f"qa_{variant}", {"timing": qa.TIMING, "loss": qa.LOSS}, {"reference": ref_h, "raw": raw_h, "studio": studio_h, "asr": asr_h}, [out], work, force)


def qa_original_master(ctx: Context, iid: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    ref_h = _out(m, "prepare", "source/mono_48k.flac")
    studio_h = _out(m, "master_original", "enhancement/original_studio.flac")
    if None in (ref_h, studio_h):
        return

    def work(folder: Path) -> dict[str, Any]:
        t = qa.timing(qa.load_analysis(folder / "source/mono_48k.flac"), qa.load_analysis(folder / "enhancement/original_studio.flac"))
        report = {"variant": "original", "studio": {"timing": t, "loudness": audio.loudness(folder / "enhancement/original_studio.flac")},
                  "released_for_listening_and_asr": t["passed"], "blocking": t["failures"]}
        write_json_atomic(folder / "qa/timing_original.json", report)
        return {"passed": t["passed"], "failures": t["failures"]}

    _local(ctx, iid, "qa_original", {"timing": qa.TIMING}, {"reference": ref_h, "studio": studio_h}, ["qa/timing_original.json"], work, force)


def qa_asr_stage(ctx: Context, iid: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    a = _out(m, "asr_original", "asr/original.json")
    if a is None:
        return
    others = {v: h for v in ("reuse", "resemble") if (h := _out(m, f"asr_{v}", f"asr/{v}.json")) is not None}

    def work(folder: Path) -> dict[str, Any]:
        original = structure.read_json(folder / "asr/original.json")
        report: dict[str, Any] = {"original": qa.asr_sanity(original)}
        for variant in others:
            other = structure.read_json(folder / f"asr/{variant}.json")
            report[variant] = qa.asr_sanity(other)
            report[f"original_vs_{variant}"] = qa.compare_asr(original, other)
        write_json_atomic(folder / "qa/asr.json", report)
        return {f"words_{k}": report[k]["words"] for k in ("original", *others)}

    _local(ctx, iid, "qa_asr", {"version": "qa-asr/v1"}, {"original": a, **others}, ["qa/asr.json"], work, force)


def _asr_pair(chosen: dict[str, Any]) -> tuple[str, str]:
    """Base ASR (the selection's) and the second one used for completeness (ADR-0036)."""
    base = chosen["asr"]
    return base, ("reuse" if base != "reuse" else "original")


def _completeness_inputs(ctx: Context, iid: str) -> tuple[str, str, dict[str, str]] | None:
    m = ctx.manifest(iid)
    base, alt = _asr_pair(selection(ctx, iid))
    hashes = {"base": _out(m, f"asr_{base}", f"asr/{base}.json"), "diarization": _out(m, "diarize", "diarization/dz2v2.json"),
              "vad": _out(m, "vad", "vad/silero.json"), "audio16": _out(m, "prepare", "source/mono_16k.flac")}
    if None in hashes.values():
        return None
    alt_h = _out(m, f"asr_{alt}", f"asr/{alt}.json")
    if alt_h:
        hashes["alt"] = alt_h
    elif alt != "original" and asr_variant_allowed(ctx, iid, alt):
        return None  # the second ASR will come; checking without it would plan needless re-decoding
    return base, alt, hashes


def _completeness_material(folder: Path, base: str, alt: str, with_alt: bool, duration: float) -> dict[str, Any]:
    return {"base_asr": structure.read_json(folder / f"asr/{base}.json"), "base_name": base,
            "alt_asr": structure.read_json(folder / f"asr/{alt}.json") if with_alt else None, "alt_name": alt if with_alt else None,
            "diarization": structure.read_json(folder / "diarization/dz2v2.json"), "duration": duration,
            "level_db": qa.frame_db(qa.load_analysis(folder / "source/mono_16k.flac"), qa.ANALYSIS_RATE, completeness.PARAMS["frame"]),
            "vad": structure.read_json(folder / "vad/silero.json")["speech"]}


def completeness_stage(ctx: Context, iid: str, force: bool = False) -> None:
    """Speech without words in the base ASR, the cheap candidate per finding, and the re-decode plan (ADR-0036)."""
    found = _completeness_inputs(ctx, iid)
    if found is None:
        return
    base, alt, hashes = found

    def work(folder: Path) -> dict[str, Any]:
        mat = _completeness_material(folder, base, alt, "alt" in hashes, ctx.manifest(iid).meta["duration"])
        a = consolidate.analyse(**mat)
        plan = consolidate.plan(a["detection"]["findings"], a["tier0"], mat["duration"])
        plan |= {"interview_id": iid, "base": base, "alt": alt if "alt" in hashes else None,
                 "detection": consolidate.summary(a["detection"]),
                 "finding_list": [{k: f[k] for k in ("id", "start", "end", "class", "pattern", "uncovered_speech_seconds", "alt_unmatched_words")}
                                  for f in a["detection"]["findings"]]}
        write_json_atomic(folder / REPAIR_PLAN, plan)
        return {"findings": a["detection"]["by_class"], "redecode_findings": len(plan["findings"]), "clips": len(plan["clips"]),
                "clip_seconds": round(sum(c["end"] - c["start"] for c in plan["clips"]), 1)}

    _local(ctx, iid, "completeness", {"completeness": completeness.PARAMS, "consolidation": consolidate.PARAMS, "base": base},
           hashes, [REPAIR_PLAN], work, force)


def consolidate_stage(ctx: Context, iid: str, force: bool = False) -> None:
    """``asr/consolidated.json`` and ``qa/asr_completeness.json``: base ASR plus accepted repairs, checked again."""
    found = _completeness_inputs(ctx, iid)
    m = ctx.manifest(iid)
    plan_h = _out(m, "completeness", REPAIR_PLAN)
    if found is None or plan_h is None:
        return
    base, alt, hashes = found
    folder = ctx.folder(iid)
    plan = repair_plan(folder) or {}
    inputs = {**hashes, "plan": plan_h}
    if plan.get("clips"):
        repair_h = _out(m, "asr_repair", "asr/repair_turbo.json")
        current, _why = m.check("asr_repair", digest(gpu_params("asr_repair", folder)), _gpu_inputs(m, "asr_repair") or {})
        if repair_h is None or not current:
            return  # the re-decode of the current plan is not there yet
        inputs["repair_turbo"] = repair_h

    def work(folder: Path) -> dict[str, Any]:
        mat = _completeness_material(folder, base, alt, "alt" in hashes, ctx.manifest(iid).meta["duration"])
        repairs = {"repair_turbo": structure.read_json(folder / "asr/repair_turbo.json")} if "repair_turbo" in inputs else {}
        segments, report = consolidate.run(**mat, repair_plan=plan, repairs=repairs)
        base_doc = mat["base_asr"]
        doc = {"schema": consolidate.SCHEMA, "interview_id": iid, "base": {"name": base, "file": f"asr/{base}.json", "sha256": hashes["base"]},
               "sources": {**({alt: {"file": f"asr/{alt}.json", "sha256": hashes["alt"]}} if "alt" in hashes else {}),
                           **({"repair_turbo": {"file": "asr/repair_turbo.json", "sha256": inputs["repair_turbo"],
                                                "config": plan["config"]}} if "repair_turbo" in inputs else {})},
               "params": {"completeness": completeness.PARAMS, "consolidation": consolidate.PARAMS},
               "model": base_doc["model"], "decode": base_doc["decode"], "versions": base_doc["versions"], "audio": base_doc["audio"],
               "repairs": report["decisions"], "segments": segments}
        write_json_atomic(folder / "asr/consolidated.json", doc)
        write_json_atomic(folder / "qa/asr_completeness.json", {"schema": "mares-asr-completeness/v1", "interview_id": iid, **report})
        return report["totals"]

    _local(ctx, iid, "consolidate", {"completeness": completeness.PARAMS, "consolidation": consolidate.PARAMS, "base": base},
           inputs, ["asr/consolidated.json", "qa/asr_completeness.json"], work, force)


# Listener judgements of a speech-attenuation finding (v1.2, ADR-0035 amended):
#   content_lost                 relevant speech lost -> repair required (repairs.json; "repaired" once listed there)
#   attenuated_but_intelligible  speech still sufficiently audible -> no repair
#   background / nonlexical      intended removal of background noise / a non-lexical sound
#   unclear                      needs a further listening check
#   reviewed_no_repair           a listener found no repair necessary, without classifying the finding further
JUDGEMENTS = ("content_lost", "attenuated_but_intelligible", "background", "nonlexical", "unclear", "reviewed_no_repair")


def loss_review_path(ctx: Context, iid: str) -> Path:
    return ctx.folder(iid) / "qa" / "loss_review.json"


def loss_stage(ctx: Context, iid: str, variant: str = "reuse", force: bool = False) -> None:
    """Speech attenuation of a studio version against the equally mastered original (qa v2).

    Writes ``qa/loss_<variant>.json`` and keeps ``qa/loss_review.json`` -- the findings with words,
    each waiting for a listener's judgement (:data:`JUDGEMENTS`). Judgements already made are kept.
    """
    m = ctx.manifest(iid)
    hashes = {"original_studio": _out(m, "master_original", "enhancement/original_studio.flac"),
              "studio": _out(m, f"master_{variant}", f"enhancement/{variant}_studio.flac"),
              "diarization": _out(m, "diarize", "diarization/dz2v2.json"), "asr_original": _out(m, "asr_original", "asr/original.json")}
    if None in hashes.values():
        return
    asr_variant = _out(m, f"asr_{variant}", f"asr/{variant}.json")
    if asr_variant:
        hashes["asr_variant"] = asr_variant
    # The words that make a finding worth a listener come from the consolidated ASR when it exists:
    # a passage the original ASR dropped would otherwise hide a loss there (ADR-0036).
    consolidated = _out(m, "consolidate", "asr/consolidated.json")
    if consolidated:
        hashes["asr_consolidated"] = consolidated
    reference_rel = "asr/consolidated.json" if consolidated else "asr/original.json"
    out = f"qa/loss_{variant}.json"

    def work(folder: Path) -> dict[str, Any]:
        result = qa.speech_attenuation(qa.load_analysis(folder / "enhancement/original_studio.flac"),
                                       qa.load_analysis(folder / f"enhancement/{variant}_studio.flac"),
                                       structure.read_json(folder / "diarization/dz2v2.json"), structure.read_json(folder / reference_rel),
                                       structure.read_json(folder / f"asr/{variant}.json") if asr_variant else None)
        result["variant"] = variant
        result["reference_words"] = reference_rel
        write_json_atomic(folder / out, result)
        path = loss_review_path(ctx, iid)
        review = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {
            "schema": "mares-loss-review/v1", "interview_id": iid,
            "note": "Listen to each finding (signal_loss_review.html) and set 'judgement' to one of " + ", ".join(JUDGEMENTS)
                    + " -- or use: python -m mares.transcription loss <series> <id> --set ID=JUDGEMENT --by NAME",
            "findings": []}
        known = {f["id"]: f for f in review["findings"]}
        for f in result["findings"]:
            if not f["words"]:
                continue
            fid = f"{variant}@{f['start']:.2f}"
            entry = known.get(fid, {"id": fid, "judgement": None, "by": None, "at": None,
                                    **({"added": "v1.2: words from the consolidated ASR"} if known and consolidated else {})})
            entry.update({k: f[k] for k in ("start", "end", "cluster", "overlap", "attenuation_db", "words", "missing_in_candidate_asr")})
            known[fid] = entry
        review["findings"] = sorted(known.values(), key=lambda f: f["start"])
        write_json_atomic(path, review)
        return {k: result[k] for k in ("finding_count", "findings_with_words", "words_in_findings", "words_missing_in_findings",
                                       "missing_word_share", "severe", "asr_corroboration")}

    _local(ctx, iid, f"loss_{variant}", qa.ATTENUATION, hashes, [out], work, force)


def set_loss_judgements(ctx: Context, iid: str, assignments: list[str], by: str, *, all_open: str | None = None,
                        basis: str | None = None, at: str | None = None) -> dict[str, Any]:
    """Record judgements; ``all_open`` gives every finding still without a judgement the same one
    (e.g. ``reviewed_no_repair`` after a listener went through all of them), each recorded on its own."""
    path = loss_review_path(ctx, iid)
    if not path.is_file():
        raise SystemExit(f"{iid}: no loss review yet (the loss stage creates it)")
    review = json.loads(path.read_text(encoding="utf-8"))
    by_id = {f["id"]: f for f in review["findings"]}
    stamp = {"by": by, "at": at or utc_now(), **({"basis": basis} if basis else {})}
    for item in assignments:
        fid, _, judgement = item.partition("=")
        if fid not in by_id or judgement not in JUDGEMENTS:
            raise SystemExit(f"--set needs FINDING=JUDGEMENT with a known finding id and one of {JUDGEMENTS}")
        by_id[fid].update({"judgement": judgement, **stamp})
    if all_open:
        if all_open not in JUDGEMENTS or all_open == "content_lost":
            raise SystemExit(f"--all-open takes one of {[j for j in JUDGEMENTS if j != 'content_lost']}")
        for f in review["findings"]:
            if not f.get("judgement"):
                f.update({"judgement": all_open, **stamp})
    write_json_atomic(path, review)
    return review


# -- selection -----------------------------------------------------------------------------------

def selection_path(ctx: Context, iid: str) -> Path:
    return ctx.folder(iid) / "selection.json"


def automatic_selection(ctx: Context, iid: str) -> dict[str, Any]:
    """RE-USE + mastering is the regular listening version (human listening decision, ADR-0034).

    It is used when its time-integrity check passed and no listener confirmed a loss of speech
    content in it (``loss_review.json``). Possible signal losses found by the level measurement stay
    *open findings*: they are listed, never silently passed, but they no longer switch the player to
    the original by themselves (ADR-0034: the measurement flags far more than real content loss).
    The ASR basis is chosen separately (:data:`ASR_POLICY`).
    """
    m = ctx.manifest(iid)
    reasons = []
    studio = "original"
    record = m.stages.get("qa_reuse")
    loss = m.stages.get("loss_reuse")
    review = loss_review(ctx, iid)
    if record is None:
        reasons.append("reuse: not yet checked -- the mastered original plays meanwhile")
    elif not record.details.get("passed"):
        reasons.append(f"reuse: not released ({'; '.join(record.details.get('failures', []))}) -- the mastered original plays")
    elif loss is None or loss.status != "done":
        reasons.append("reuse: speech-attenuation check not done yet -- the mastered original plays meanwhile")
    elif review.get("confirmed_content_loss"):
        reasons.append("reuse: a listener confirmed lost speech content (qa/loss_review.json) -- the mastered original plays")
    else:
        studio = "reuse"
        d = loss.details
        open_findings = review.get("open_findings")
        reasons.append(f"reuse: time integrity passed; {d['findings_with_words']} attenuated speech segment(s) with "
                       f"{d['words_in_findings']} word(s), {d['words_missing_in_findings']} of them missing from its ASR "
                       f"({d['missing_word_share']:.1%})" + (f"; {open_findings} finding(s) not yet judged by a listener" if open_findings else "")
                       + (f"; confirmed content loss repaired from the mastered original ({', '.join(review['repaired_content_loss'])}, "
                          "repairs.json)" if review.get("repaired_content_loss") else "")
                       # v1.2: the aggregate share is a hint, not a switch -- findings are judged locally (ADR-0035 amended)
                       + (f"; {d['missing_word_share']:.1%} of the words lie in strongly attenuated speech (above the "
                          f"{qa.ATTENUATION['severe_missing_word_share']:.0%} hint)"
                          + (": the open findings need a listener" if open_findings else "")
                          if loss.details.get("severe") else ""))
    asr, asr_reason = ASR_POLICY(ctx, iid)
    return {"studio": studio, "asr": asr, "decided_by": "automatic (provisional)", "at": utc_now(), "reasons": reasons + [asr_reason]}


def loss_review(ctx: Context, iid: str) -> dict[str, Any]:
    """Listener judgements of the flagged signal-loss findings (``qa/loss_review.json``), if any."""
    path = ctx.folder(iid) / "qa" / "loss_review.json"
    if not path.is_file():
        return {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    findings = doc.get("findings", [])
    repaired = {r.get("finding") for r in (repair.read(ctx.folder(iid)) or {}).get("repairs", [])}
    return {"confirmed_content_loss": any(f.get("judgement") == "content_lost" and f["id"] not in repaired for f in findings),
            "repaired_content_loss": sorted(f["id"] for f in findings if f.get("judgement") == "content_lost" and f["id"] in repaired),
            "open_findings": sum(1 for f in findings if not f.get("judgement")),
            "unclear": sum(1 for f in findings if f.get("judgement") == "unclear"),
            "repair_pending": sorted(f["id"] for f in findings if f.get("judgement") == "content_lost" and f["id"] not in repaired)}


def _asr_policy(ctx: Context, iid: str) -> tuple[str, str]:
    return "original", ("ASR basis: original -- the unmodified acoustic evidence, on which the diarization also runs; "
                        "the RE-USE ASR is kept for comparison (qa/asr.json)")


ASR_POLICY: Callable[[Context, str], tuple[str, str]] = _asr_policy


def selection(ctx: Context, iid: str) -> dict[str, Any]:
    path = selection_path(ctx, iid)
    if path.is_file():
        chosen = json.loads(path.read_text(encoding="utf-8"))
        if not chosen.get("decided_by", "").startswith("automatic"):
            return chosen  # a person decided; never overwritten
    chosen = automatic_selection(ctx, iid)
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    if old is None or {k: old.get(k) for k in ("studio", "asr")} != {k: chosen[k] for k in ("studio", "asr")} or old.get("reasons") != chosen["reasons"]:
        write_json_atomic(path, chosen)
    return json.loads(path.read_text(encoding="utf-8"))


def set_selection(ctx: Context, iid: str, *, studio: str | None, asr: str | None, by: str) -> dict[str, Any]:
    current = selection(ctx, iid)
    if studio:
        if studio not in STUDIO_CHOICES:
            raise SystemExit(f"studio must be one of {STUDIO_CHOICES}")
        record = ctx.manifest(iid).stages.get(f"qa_{studio}")
        if record is None or not record.details.get("passed"):
            raise SystemExit(f"{iid}: {studio} has no passed time-integrity check; it cannot become the listening version")
        current["studio"] = studio
    if asr:
        if asr not in ASR_CHOICES:
            raise SystemExit(f"asr must be one of {ASR_CHOICES}")
        current["asr"] = asr
    current.update({"decided_by": by, "at": utc_now()})
    current.setdefault("reasons", []).append(f"set by {by}")
    write_json_atomic(selection_path(ctx, iid), current)
    return current


# -- transcript, exports, player -----------------------------------------------------------------

SPEAKERS_SCHEMA = "mares-narrative-speakers/v2"
EXPECTED_CHOICES = (2, 3)
REFERENCE_V1 = "reference/wsa1-v1"


def read_speakers(ctx: Context, iid: str) -> dict[str, Any] | None:
    path = ctx.folder(iid) / "speakers.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def expected_speakers(doc: dict[str, Any] | None) -> int | None:
    value = (doc or {}).get("expected_speakers")
    return value if value in EXPECTED_CHOICES else None


def manual_cluster_decisions(doc: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    out = {}
    for sid, entry in ((doc or {}).get("speakers") or {}).items():
        if entry.get("merge") == "hand" and entry.get("merged_into"):
            out[sid] = {"merged_into": entry["merged_into"]}
        elif entry.get("merge") == "hand_separate":
            out[sid] = {"separate": True}
    return out


def keep_v1_reference(folder: Path) -> None:
    """Before the first v2 transcript replaces a v1 one, keep the v1 files for comparison (once)."""
    current = folder / "transcript.json"
    target = folder / REFERENCE_V1
    if not current.is_file() or (target / "transcript.json").is_file():
        return
    if json.loads(current.read_text(encoding="utf-8")).get("schema") != "mares-narrative-transcript/v1":
        return
    target.mkdir(parents=True, exist_ok=True)
    for name in ("transcript.json", "transcript.txt", "transcript.md", "player.html"):
        if (folder / name).is_file():
            shutil.copyfile(folder / name, target / name)


REFERENCE_V11 = "reference/v1.1"


def keep_v11_reference(folder: Path) -> None:
    """Before the first transcript from a consolidated ASR replaces one built on the raw ASR (v1.1),
    keep that one and its exports for comparison (once)."""
    current = folder / "transcript.json"
    target = folder / REFERENCE_V11
    if not current.is_file() or (target / "transcript.json").is_file():
        return
    doc = json.loads(current.read_text(encoding="utf-8"))
    if doc.get("schema") != "mares-narrative-transcript/v2" or doc.get("provenance", {}).get("asr", {}).get("file") == "asr/consolidated.json":
        return
    target.mkdir(parents=True, exist_ok=True)
    for name in ("transcript.json", "transcript.txt", "transcript.md", "transcript.player.json", "speakers.json"):
        if (folder / name).is_file():
            shutil.copyfile(folder / name, target / name)


def transcript_stage(ctx: Context, iid: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    chosen = selection(ctx, iid)
    # Since v1.2 the transcript is built from the consolidated ASR (base ASR plus checked repairs,
    # ADR-0036); it waits for the consolidation rather than falling back to the raw base ASR.
    asr_rel = "asr/consolidated.json"
    asr_h = _out(m, "consolidate", asr_rel)
    if asr_h is not None and structure.read_json(ctx.folder(iid) / asr_rel)["base"]["name"] != chosen["asr"]:
        asr_h = None  # consolidated on another ASR basis; the consolidation runs again first
    diar_h = _out(m, "diarize", "diarization/dz2v2.json")
    evid_h = _out(m, "diarize", "diarization/evidence.npz")
    if None in (asr_h, diar_h):
        return
    folder = ctx.folder(iid)
    diarization = structure.read_json(folder / "diarization/dz2v2.json")
    speakers_file = folder / "speakers.json"
    existing = read_speakers(ctx, iid)
    expected = expected_speakers(existing)
    evidence = dict(np.load(folder / "diarization/evidence.npz")) if evid_h else None
    persons = continuity.consolidate(diarization, evidence, expected, manual_cluster_decisions(existing))
    proposal = structure.propose_speakers(diarization, m.meta["interviewee_label"], persons)
    merged = structure.merge_speakers(existing, proposal)
    speakers_doc = {
        "schema": SPEAKERS_SCHEMA, "interview_id": iid,
        "expected_speakers": expected, "expected_speakers_basis": (existing or {}).get("expected_speakers_basis"),
        "note": "Edit 'label' (INT, " + m.meta["interviewee_label"] + ", SPK_03, UNK) and set 'status' to 'confirmed' -- or use "
                "'python -m mares.transcription speakers <series> <id> --set/--merge/--separate/--expected/--confirm'; "
                "then run: python -m mares.transcription render <series>",
        "speakers": merged,
    }
    if existing != speakers_doc:
        write_json_atomic(speakers_file, speakers_doc)
    code = hashlib.sha256(b"".join(Path(mod.__file__).read_bytes() for mod in (attribution, continuity, structure))).hexdigest()[:16]
    params = {"structure": structure.STRUCTURE_PARAMS, "wsa": attribution.Params().id(), "continuity": continuity.PARAMS,
              "schema": "mares-narrative-transcript/v2", "asr": chosen["asr"], "asr_file": "consolidated", "code": code,
              "normalize": {"version": normalize.VERSION, "rules": [normalize.RULE], "max_gap": normalize.MAX_GAP,
                            "code": hashlib.sha256(Path(normalize.__file__).read_bytes()).hexdigest()[:16]}}
    inputs = {"asr": asr_h, "diarization": diar_h, "speakers": sha256_file(speakers_file), **({"evidence": evid_h} if evid_h else {})}

    def work(folder: Path) -> dict[str, Any]:
        keep_v1_reference(folder)
        keep_v11_reference(folder)
        if (folder / "transcript.json").is_file():  # human work may be bound to it: keep it as a base first (ADR-0038)
            keep_base_if_curated(ctx, iid, structure.read_json(folder / "transcript.json"))
        asr_doc = structure.read_json(folder / asr_rel)
        words = structure.asr_words(asr_doc)
        rules = continuity.reconstruct(words, diarization, persons, expected, structure.asr_segment_index(asr_doc))
        turns = structure.build_turns(words)
        mm = ctx.manifest(iid)
        doc = structure.assemble(
            interview_id=iid, case_id=mm.meta.get("case_id"), asset_sha256=mm.meta["asset_sha256"], duration=mm.meta["duration"],
            time_base={"definition": mm.meta["time_base"]["definition"], "unit": "seconds", "resolution": 0.001,
                       "asr_input": GPU_STAGES[f"asr_{chosen['asr']}"]["input"]},
            words=words, turns=turns, speakers=merged,
            provenance={"pipeline": PIPELINE_VERSION, "asr": {"file": asr_rel, "sha256": asr_h, "model": asr_doc["model"], "decode": asr_doc["decode"],
                                                              "versions": asr_doc["versions"], "base": asr_doc.get("base"),
                                                              "sources": asr_doc.get("sources"),
                                                              "repairs": [{k: r.get(k) for k in ("finding", "class", "start", "end", "decision", "source", "uncertainty")}
                                                                          for r in asr_doc.get("repairs", []) if r.get("decision") != "open"],
                                                              "open_findings": sum(1 for r in asr_doc.get("repairs", []) if r.get("decision") == "open")},
                        "diarization": {"file": "diarization/dz2v2.json", "sha256": diar_h, "profile": diarization.get("profile"),
                                        "pins": diarization.get("pins"), "evidence_sha256": evid_h},
                        "word_speaker_attribution": {"params_id": attribution.Params().id(), "origin": "CORAPAN WSA1 (port)"},
                        "continuity": {"method": continuity.METHOD, "params": continuity.PARAMS, "expected_speakers": expected,
                                       "clusters": persons, "rules": rules, "language_model": None},
                        "structure": structure.STRUCTURE_PARAMS, "speakers_file": {"file": "speakers.json", "sha256": inputs["speakers"]},
                        "selection": {k: chosen[k] for k in ("studio", "asr", "decided_by")}},
        )
        norm = normalize.apply_to_transcript(doc)  # mares-normalize: confirmed spellings only, raw ASR untouched
        validate(doc)
        write_json_atomic(folder / "transcript.json", doc)
        metrics = continuity.structure_metrics(doc)
        return {"words": len(doc["words"]), "turns": len(doc["turns"]), "rules": rules, "expected_speakers": expected,
                "normalization": norm["counts"],
                "untimed_words": sum(1 for w in words if not w["timed"]), "metrics": metrics,
                "unassigned_share": metrics["unresolved_share"]}

    _local(ctx, iid, "transcript", params, inputs, ["transcript.json"], work, force)


def _apply_repairs(ctx: Context, iid: str, folder: Path, rel: str, doc: dict[str, Any]) -> dict[str, Any]:
    """Write ``audio_studio.flac`` as the studio version with the confirmed passages from the donor (ADR-0035)."""
    rate = audio.probe(folder / rel)["sample_rate"]
    studio = audio.decode(folder / rel, rate=rate, channels=1).ravel()
    donor = audio.decode(folder / repair.DONORS[doc["donor"]], rate=rate, channels=1).ravel()
    exclusive = structure.read_json(folder / "diarization/dz2v2.json")["exclusive"]
    findings = {f["id"]: f for f in json.loads(loss_review_path(ctx, iid).read_text(encoding="utf-8"))["findings"]} \
        if loss_review_path(ctx, iid).is_file() else {}
    repairs = repair.regions(doc["repairs"], len(studio) / rate)
    levels = {}
    for r in repairs:
        clusters = {findings.get(f, {}).get("cluster") for f in r["findings"]}
        speaker = clusters.pop() if len(clusters) == 1 else None  # joined findings of several speakers: all speakers
        levels[r["id"]] = repair.level_gain_db(studio, donor, rate, exclusive, speaker, (r["start"] + r["end"]) / 2)
    result = repair.splice(studio, donor, rate, repairs, {k: v["gain_db"] for k, v in levels.items()})
    audio.write_flac(folder / "audio_studio.flac", result, rate)
    written = audio.decode(folder / "audio_studio.flac", rate=rate, channels=1).ravel()
    if len(written) != len(studio):
        raise RuntimeError(f"repaired master changed length: {len(written)} vs {len(studio)} samples")
    changed = repair.outside_unchanged(studio, written, rate, repairs)
    if changed:
        raise RuntimeError(f"repaired master differs from the studio version outside the repairs in {changed} samples")
    by_id = {r["id"]: r for r in doc["repairs"]}
    return {"donor": doc["donor"], "method": repair.METHOD, "samples": len(written), "outside_changed_samples": changed,
            "repairs": [{k: by_id[m].get(k) for k in ("id", "finding", "start", "end", "fade_in", "fade_out", "decided_by")}
                        for r in repairs for m in r["members"]],
            "regions": [{k: r[k] for k in ("id", "start", "end", "fade_in", "fade_out", "members")} | {"level": levels[r["id"]]} for r in repairs]}


def playback_stage(ctx: Context, iid: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    chosen = selection(ctx, iid)
    rel = f"enhancement/{chosen['studio']}_studio.flac"
    h = _out(m, f"master_{chosen['studio']}", rel)
    if h is None:
        return
    folder = ctx.folder(iid)
    repairs = repair.read(folder)
    if repairs is not None and (repairs.get("studio") != chosen["studio"] or not repairs.get("repairs")):
        repairs = None  # repairs belong to one studio version; the fallback is played unrepaired
    params: dict[str, Any] = {**PLAYBACK_PARAMS, "studio": chosen["studio"]}
    inputs = {"studio": h}
    if repairs is not None:
        donor = _out(m, "master_original", repair.DONORS[repairs["donor"]])
        if donor is None:
            return
        params["repairs"] = {"method": repair.METHOD, "file": repairs["repairs"], "donor": repairs["donor"]}
        inputs |= {"donor": donor, "diarization": _out(m, "diarize", "diarization/dz2v2.json") or ""}

    def work(folder: Path) -> dict[str, Any]:
        repaired = None
        if repairs is not None:
            ctx.manifest(iid).set_aside(["audio_studio.flac", "audio_playback.mp3"])  # the unrepaired versions are kept
            repaired = _apply_repairs(ctx, iid, folder, rel, repairs)
        else:
            tmp = folder / "audio_studio.flac.partial"
            shutil.copyfile(folder / rel, tmp)
            tmp.replace(folder / "audio_studio.flac")
        mp3_tmp = folder / "audio_playback.partial.mp3"
        audio.run([audio.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(folder / "audio_studio.flac"),
                   "-ac", "1", "-c:a", "libmp3lame", "-b:a", "128k", "-write_xing", "1", str(mp3_tmp)])
        mp3_tmp.replace(folder / "audio_playback.mp3")
        # The MP3 must decode onto the same time base: encoder delay/padding are declared in the
        # LAME header, which FFmpeg and browsers honour. Measured, not assumed.
        ref = qa.load_analysis(folder / "audio_studio.flac")
        dec = qa.load_analysis(folder / "audio_playback.mp3")
        t = qa.timing(ref, dec)
        if abs(t["global"]["lag_ms"]) > 2.0 or abs(len(dec) - len(ref)) > 16000 * 0.03:
            raise RuntimeError(f"MP3 is not on the studio time base: lag {t['global']['lag_ms']} ms, length diff {len(dec) - len(ref)} samples")
        return {"studio": chosen["studio"], "repaired": repaired, "loudness": audio.loudness(folder / "audio_studio.flac"),
                "mp3_vs_flac": {"global_lag_ms": t["global"]["lag_ms"], "length_diff_16k": len(dec) - len(ref),
                                "max_abs_window_lag_ms": t["windows"]["max_abs_lag_ms"]}}

    _local(ctx, iid, "playback", params, inputs, ["audio_studio.flac", "audio_playback.mp3"], work, force)


UNIVERSAL_PLAYER = "MARES_Player.html"


def universal_player_path(ctx: Context) -> Path:
    """One data-free player for every series: next to the series folders (``<store>/../MARES_Player.html``)."""
    return ctx.store.parent / UNIVERSAL_PLAYER


def write_universal_player(ctx: Context) -> Path:
    from . import player

    target = universal_player_path(ctx)
    page = player.render_universal_player()
    if not target.is_file() or target.read_text(encoding="utf-8") != page:
        write_text_atomic(target, page)
    return target


# -- human curation (ADR-0037, ADR-0038) ---------------------------------------------------------

def _auto_model(ctx: Context, iid: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from . import curation

    path = ctx.folder(iid) / "transcript.json"
    if not path.is_file():
        raise SystemExit(f"{iid}: no transcript yet")
    auto = structure.read_json(path)
    return auto, curation.model_from_transcript(auto)


def curation_store(ctx: Context, iid: str) -> "revisions.Store":
    return revisions.Store(ctx.folder(iid), iid)


def base_player_data(ctx: Context, iid: str, doc: dict[str, Any]) -> dict[str, Any]:
    """Player data (v2) of an automatic transcript: the base the editor applies revisions to."""
    from . import curation, player

    return player.build_player_data(doc, txt=export.to_txt(doc), base=curation.digest(curation.model_from_transcript(doc)),
                                    review=review_items(ctx, iid, doc))


def keep_base(ctx: Context, iid: str, doc: dict[str, Any]) -> str:
    """Keep an automatic transcript (canonical and as player data) in ``curation/bases/``; returns its digest."""
    return curation_store(ctx, iid).write_base(transcript=doc, player_data=base_player_data(ctx, iid, doc))


def keep_base_if_curated(ctx: Context, iid: str, doc: dict[str, Any]) -> None:
    """Before a new automatic transcript replaces ``doc``: keep ``doc`` if human work is or may be bound to it."""
    from . import curation

    folder = ctx.folder(iid)
    if (folder / revisions.DIR / revisions.REVISIONS).is_dir() or (folder / curation.FILE).is_file():
        keep_base(ctx, iid, doc)


def migrate_legacy_corrections(ctx: Context, iid: str, by: str) -> dict[str, Any] | None:
    """Take a v1.2 ``transcript.corrections.json`` of the interview folder into the revisions (once)."""
    from . import curation

    legacy = ctx.folder(iid) / curation.FILE
    if not legacy.is_file():
        return None
    auto, _model = _auto_model(ctx, iid)
    return revisions.migrate_legacy(curation_store(ctx, iid), legacy, base_transcript=auto,
                                    base_player=base_player_data(ctx, iid, auto), by=by, at=utc_now())


def _legacy_unmigrated(store: "revisions.Store", state: "revisions.State") -> str | None:
    from . import curation

    legacy = store.folder / curation.FILE
    if not legacy.is_file():
        return None
    sha = sha256_file(legacy)
    known = {(r.get("source") or {}).get("sha256") for r in state.revisions.values()}
    return None if sha in known else f"{curation.FILE} (sha256 {sha[:12]}) is not in the revisions yet"


def carry_over(ctx: Context, iid: str, state: "revisions.State", auto: dict[str, Any]) -> "revisions.State":
    """If the head revision is bound to an older automatic base, carry it over -- only when the new base is the
    documented normalisation of the old one (proven); otherwise stop (ADR-0038 §2)."""
    from . import curation

    head = state.head
    new_digest = curation.digest(curation.model_from_transcript(auto))
    if head is None or head["base"]["digest"] == new_digest:
        return state
    store = curation_store(ctx, iid)
    old_model = store.base_model(head["base"]["digest"])
    if old_model is None:
        raise RuntimeError(f"{iid}: the automatic base of revision {head['revision']} is not kept; see 'curate status'")
    applied = (auto.get("provenance", {}).get("normalization") or {}).get("applied", [])
    try:
        ops, log = revisions.rebase(old_model, curation.model_from_transcript(auto), head["operations"], applied,
                                    interview_id=iid, old_digest=head["base"]["digest"], new_digest=new_digest)
    except revisions.RevisionError as e:
        raise RuntimeError(f"{iid}: the automatic transcript changed and the curation cannot be carried over by itself "
                           f"({e}); see 'curate status' and 'curate rebase'") from None
    keep_base(ctx, iid, auto)
    store.commit(by=revisions.SYSTEM, kind="rebase", operations=ops, base_digest=new_digest, saved_at=utc_now(),
                 expected_head=head["revision"], source=log, note="carried over to the normalised automatic transcript")
    return store.scan()


def curation_status(ctx: Context, iid: str) -> dict[str, Any]:
    """State of the human curation of one interview: head, history, competing states, damaged files, draft."""
    from . import curation

    store = curation_store(ctx, iid)
    state = store.scan()
    auto, model = _auto_model(ctx, iid)
    current = curation.digest(model)
    out: dict[str, Any] = {"interview": iid, "revisions": len(state.revisions), "heads": state.heads,
                           "divergent": state.divergent, "damaged": state.damaged, "problems": state.problems,
                           "legacy": _legacy_unmigrated(store, state), "automatic_base": current}
    head = state.head
    if head is not None:
        hmodel = store.base_model(head["base"]["digest"])
        result = None
        if hmodel is not None:
            curated, result = curation.apply(hmodel, revisions.as_corrections(head))
            out["reviews"], out["interview_review"] = curated["review"], curated["interview_review"]
        out.update({"head": head["revision"], "by": head["by"], "saved_at": head["saved_at"], "kind": head["kind"],
                    "operations": len(head["operations"]), "base": head["base"]["digest"],
                    "base_is_current": head["base"]["digest"] == current, "base_kept": hmodel is not None,
                    "conflicts": result["conflicts"] if result else None,
                    "history": state.chain(head["revision"])})
    if state.draft is not None:
        d = state.draft
        out["draft"] = {"parent": (d.get("parent") or {}).get("revision") if isinstance(d.get("parent"), dict) else d.get("parent"),
                        "by": d.get("by"), "saved_at": d.get("saved_at"), "operations": len(d["operations"]),
                        "continues_head": ((d.get("parent") or {}).get("revision") if isinstance(d.get("parent"), dict) else d.get("parent"))
                        == (head["revision"] if head else None),
                        "differs_from_head": head is None or d["operations"] != head["operations"]}
    elif state.draft_problem:
        out["draft"] = {"problem": state.draft_problem}
    return out


def _next_op_ids(existing: list[dict[str, Any]], ops: list[dict[str, Any]], by: str) -> list[dict[str, Any]]:
    taken = {op["id"] for op in existing}
    out, n = [], len(existing)
    for op in ops:
        n += 1
        while f"c{n:04d}" in taken:
            n += 1
        taken.add(f"c{n:04d}")
        out.append({"id": f"c{n:04d}", "by": by, "at": utc_now(), **op})
    return out


def append_operations(ctx: Context, iid: str, ops: list[dict[str, Any]], by: str) -> dict[str, Any]:
    """Add operations as a new revision on top of the current head (the CLI's way of editing)."""
    store = curation_store(ctx, iid)
    state = store.scan()
    if _legacy_unmigrated(store, state):
        migrate_legacy_corrections(ctx, iid, by)
        state = store.scan()
    auto, _model = _auto_model(ctx, iid)
    state = carry_over(ctx, iid, state, auto)
    head = state.head
    if state.divergent:
        raise SystemExit(f"{iid}: competing curation states {', '.join(state.heads)}; resolve first (curate resolve)")
    digest = head["base"]["digest"] if head else keep_base(ctx, iid, auto)
    existing = list(head["operations"]) if head else []
    store.commit(by=by, kind="edit", operations=existing + _next_op_ids(existing, ops, by), base_digest=digest,
                 saved_at=utc_now(), expected_head=head["revision"] if head else None)
    return curation_status(ctx, iid)


def import_corrections(ctx: Context, iid: str, source: Path, by: str) -> dict[str, Any]:
    """Take a file from outside into the curation without overwriting anything.

    * a revision (``mares-curation-revision/v1``, e.g. downloaded from the player in Firefox): checked and
      added unchanged; if its previous revision is not the head, it is kept as a competing state;
    * a v1.2 corrections file: kept in ``received/`` and migrated (a separate root if revisions exist).
    """
    from . import curation

    doc = json.loads(Path(source).read_text(encoding="utf-8"))
    store = curation_store(ctx, iid)
    if isinstance(doc, dict) and doc.get("schema") == revisions.SCHEMA:
        problems = revisions.check(doc, interview_id=iid)
        if problems:
            raise SystemExit(f"{Path(source).name}: " + "; ".join(problems))
        if store.base_model(doc["base"]["digest"]) is None:
            auto, model = _auto_model(ctx, iid)
            if curation.digest(model) != doc["base"]["digest"]:
                raise SystemExit(f"{Path(source).name}: its automatic base is not kept here; nothing was imported")
            keep_base(ctx, iid, auto)
        store.write_revision(doc)
        return curation_status(ctx, iid)
    curation.validate(doc)
    if doc["interview_id"] != iid:
        raise SystemExit(f"the corrections belong to {doc['interview_id']!r}, not to {iid!r}")
    auto, _model = _auto_model(ctx, iid)
    revisions.migrate_legacy(store, Path(source), base_transcript=auto, base_player=base_player_data(ctx, iid, auto), by=by, at=utc_now())
    return curation_status(ctx, iid)


def restore_revision(ctx: Context, iid: str, revision: str, by: str) -> dict[str, Any]:
    """Make an earlier revision the current state again -- as a new revision; the later history stays."""
    store = curation_store(ctx, iid)
    state = store.scan()
    if revision not in state.revisions:
        raise SystemExit(f"{iid}: no revision {revision}")
    if state.divergent:
        raise SystemExit(f"{iid}: competing states {', '.join(state.heads)}; use 'curate resolve'")
    old = state.revisions[revision]
    store.commit(by=by, kind="restore", operations=old["operations"], base_digest=old["base"]["digest"], saved_at=utc_now(),
                 expected_head=state.heads[0] if state.heads else None, source={"revision": revision})
    return curation_status(ctx, iid)


def resolve_states(ctx: Context, iid: str, chosen: str, by: str) -> dict[str, Any]:
    """End competing states: continue with ``chosen``; the other heads stay kept and are listed as resolved."""
    store = curation_store(ctx, iid)
    state = store.scan()
    if chosen not in state.heads or not state.divergent:
        raise SystemExit(f"{iid}: {chosen} is not one of the competing states ({', '.join(state.heads) or 'none'})")
    doc = state.revisions[chosen]
    store.commit(by=by, kind="resolve", operations=doc["operations"], base_digest=doc["base"]["digest"], saved_at=utc_now(),
                 parent=chosen, resolves=[h for h in state.heads if h != chosen])
    return curation_status(ctx, iid)


def rebase_by_hand(ctx: Context, iid: str, by: str, drop_conflicts: bool = False) -> dict[str, Any]:
    """Carry the head over to a new automatic base that is *not* a proven transformation of the old one: every
    operation is checked on the new base; one that does not fit is listed and only dropped with ``drop_conflicts``."""
    from . import curation

    store = curation_store(ctx, iid)
    state = store.scan()
    head = state.head
    if head is None:
        raise SystemExit(f"{iid}: no single current revision")
    auto, model = _auto_model(ctx, iid)
    digest = curation.digest(model)
    if head["base"]["digest"] == digest:
        raise SystemExit(f"{iid}: the curation is already bound to the current automatic transcript")
    try:
        carry_over(ctx, iid, state, auto)
        return curation_status(ctx, iid)
    except RuntimeError:
        pass
    _m, result = curation.apply(model, {"schema": curation.SCHEMA, "interview_id": iid, "base": {"digest": digest}, "operations": head["operations"]})
    if result["conflicts"] and not drop_conflicts:
        lines = "\n".join(f"  {c['id']} {c['op']}: {c['reason']}" for c in result["conflicts"])
        raise SystemExit(f"{iid}: {len(result['conflicts'])} operation(s) do not fit the new automatic transcript:\n{lines}\n"
                         "nothing was written; repeat with --drop-conflicts to leave them out (they stay in the earlier revision)")
    keep = [op for op in head["operations"] if op["id"] in set(result["applied"])]
    keep_base(ctx, iid, auto)
    store.commit(by=by, kind="rebase", operations=keep, base_digest=digest, saved_at=utc_now(), expected_head=head["revision"],
                 source={"from_base": head["base"]["digest"], "to_base": digest, "transform": "checked by hand",
                         "dropped": result["conflicts"]})
    return curation_status(ctx, iid)


def sync_curation(ctx: Context, iid: str, other: Path) -> dict[str, Any]:
    """Exchange revisions and bases with a working copy of the interview (e.g. a package being edited)."""
    other = Path(other)
    if not other.is_dir():
        raise SystemExit(f"{other} is not a folder")
    return revisions.sync(curation_store(ctx, iid), revisions.Store(other, iid))


# what review_items() produces; part of the render input so that a new kind reaches existing player data
REVIEW_ITEMS_VERSION = "2"


def review_items(ctx: Context, iid: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Places to check, for the editor's review list: kinds and times only, no text."""
    folder = ctx.folder(iid)
    items: list[dict[str, Any]] = []
    for r in doc.get("provenance", {}).get("asr", {}).get("repairs") or []:
        if r.get("start") is not None:
            items.append({"id": f"asr:{r['finding']}", "kind": "asr_repaired", "s": r["start"], "e": r["end"]})
    completeness_report = folder / "qa/asr_completeness.json"
    if completeness_report.is_file():
        for f in json.loads(completeness_report.read_text(encoding="utf-8")).get("remaining", []):
            if f["class"] in ("urgent", "minor"):
                items.append({"id": f"asr:{f['id']}", "kind": "asr_open", "s": f["start"], "e": f["end"]})
    for r in (repair.read(folder) or {}).get("repairs", []):
        items.append({"id": f"audio:{r['id']}", "kind": "audio_repair", "s": r["start"], "e": r["end"]})
    path = loss_review_path(ctx, iid)
    if path.is_file():
        for f in json.loads(path.read_text(encoding="utf-8"))["findings"]:
            if not f.get("judgement") or f.get("judgement") == "unclear":
                items.append({"id": f"audio:{f['id']}", "kind": "audio_open", "s": f["start"], "e": f["end"]})
    # spellings the normalisation left as they are (e.g. the two halves with different speakers): a person decides
    words = {w["id"]: w for w in doc.get("words", [])}
    for sk in (doc.get("provenance", {}).get("normalization") or {}).get("skipped", []):
        w = words.get(sk["id"])
        if w is not None and w["timed"]:
            items.append({"id": f"norm:{sk['id']}", "kind": "norm_skipped", "s": w["start"], "e": w["end"]})
    return sorted(items, key=lambda x: (x["s"], x["id"]))


def _curation_fingerprint(folder: Path) -> str:
    """Changes whenever a revision appears or the draft-independent state changes (render input)."""
    from . import curation

    names = sorted(p.name for p in (folder / revisions.DIR / revisions.REVISIONS).glob("*.json")) \
        if (folder / revisions.DIR / revisions.REVISIONS).is_dir() else []
    legacy = folder / curation.FILE
    return hashlib.sha256(json.dumps([names, sha256_file(legacy) if legacy.is_file() else None]).encode()).hexdigest()[:16]


def render_stage(ctx: Context, iid: str, force: bool = False, legacy_player: bool = False) -> None:
    from . import curation, normalize, player

    m = ctx.manifest(iid)
    t_h = _out(m, "transcript", "transcript.json")
    if t_h is None:
        return
    folder = ctx.folder(iid)
    template = hashlib.sha256(player.load_template().encode("utf-8")).hexdigest()[:16] if legacy_player else None
    code = hashlib.sha256(b"".join(Path(mod.__file__).read_bytes() for mod in (export, player, curation, revisions, normalize))).hexdigest()[:16]
    outputs = ["transcript.txt", "transcript.md", "transcript.player.json"] + (["player.html"] if legacy_player else [])
    inputs = {"transcript": t_h, "curation": _curation_fingerprint(folder)}
    if (folder / revisions.DIR / revisions.REVISIONS).is_dir() or (folder / curation.FILE).is_file():
        outputs.append(curation.CURATED)
    review_sources = [p for p in (folder / "qa/asr_completeness.json", folder / repair.FILE, loss_review_path(ctx, iid)) if p.is_file()]
    inputs["review"] = hashlib.sha256(b"".join(p.read_bytes() for p in review_sources)).hexdigest()[:16]
    inputs["review_items"] = REVIEW_ITEMS_VERSION

    def work(folder: Path) -> dict[str, Any]:
        auto = structure.read_json(folder / "transcript.json")
        base = curation.digest(curation.model_from_transcript(auto))
        store = curation_store(ctx, iid)
        state = store.scan()
        if _legacy_unmigrated(store, state):
            if state.revisions:
                raise RuntimeError(f"{iid}: {curation.FILE} lies next to revisions and is not migrated; "
                                   "take it in with 'curate import' (it becomes a competing state) -- nothing is guessed")
            migrate_legacy_corrections(ctx, iid, revisions.SYSTEM)
            state = store.scan()
        if state.problems or state.divergent:
            raise RuntimeError(f"{iid}: the curation needs a decision ({'; '.join(state.problems) or 'competing states ' + ', '.join(state.heads)}); "
                               "see 'curate status'")
        state = carry_over(ctx, iid, state, auto)
        head = state.head
        doc, curated = auto, None
        if head is not None:
            keep_base(ctx, iid, auto)
            model, result = curation.apply(curation.model_from_transcript(auto), revisions.as_corrections(head))
            if result["conflicts"]:
                raise RuntimeError(f"{iid}: {len(result['conflicts'])} correction(s) of {head['revision']} do not fit; see 'curate status'")
            sha = head["integrity"]["payload_sha256"]
            doc = curation.to_transcript(auto, model, revisions.as_corrections(head), result, sha)
            doc["provenance"]["curation"].update({"file": f"{revisions.DIR}/{revisions.REVISIONS}/{head['revision']}.json",
                                                  "schema": revisions.SCHEMA, "revision": head["revision"]})
            validate(doc)
            write_json_atomic(folder / curation.CURATED, doc)
            curated = {"revision": head["revision"], "applied": len(result["applied"])}
        else:
            aside = [n for n in (curation.CURATED,) if (folder / n).is_file()]
            if aside:
                ctx.manifest(iid).set_aside(aside)
        if (folder / curation.AUTO_PLAYER).is_file():  # v1.2 file; the base now lies in curation/bases/
            ctx.manifest(iid).set_aside([curation.AUTO_PLAYER])
        txt, md = export.to_txt(doc), export.to_markdown(doc)
        problems = export.consistency(doc, txt, md)
        if problems:
            raise RuntimeError("TXT/Markdown inconsistent: " + "; ".join(problems[:5]))
        write_text_atomic(folder / "transcript.txt", txt)
        write_text_atomic(folder / "transcript.md", md)
        player.write_player_json(folder / "transcript.player.json", doc, txt, base=base, review=review_items(ctx, iid, doc),
                                 revision=head["revision"] if head else None)
        if legacy_player:
            player.write_player(folder / "player.html", doc, txt)
        elif (folder / "player.html").is_file():  # an embedded player of an older transcript: kept, not deleted
            ctx.manifest(iid).set_aside(["player.html"])
        return {"turns": len(doc["turns"]), "txt_bytes": len(txt.encode("utf-8")), "legacy_player": legacy_player, "curation": curated}

    _local(ctx, iid, "render", {"template": template, "code": code, "outputs": outputs}, inputs, outputs, work, force)


# -- packages for working and passing on ----------------------------------------------------------

PACKAGE_FILES = ("audio_playback.mp3", "transcript.player.json")


def export_package(ctx: Context, interview_ids: list[str], target: Path, *, curation_files: bool = True, update: bool = False) -> dict[str, Any]:
    """Copy the listening version and player data of the named interviews plus the universal player into
    ``target``; with ``curation_files`` also each interview's ``curation/`` revisions and the bases they use,
    so the editor continues there (ADR-0038). No raw data, reports or provenance.

    A new package needs a new or empty ``target``. ``update`` refreshes an existing package: derived files
    that changed are replaced after the old ones are moved to ``superseded/<time>/`` in the package; revisions
    and bases are only added. A package holding revisions the store does not know is refused -- run
    ``curate sync`` first, so no human work is lost.
    """
    if not interview_ids:
        raise SystemExit("name the interviews to export (--interview ID ...)")
    target = Path(target)
    if target.exists() and any(target.iterdir()) and not update:
        raise SystemExit(f"{target} is not empty; choose a new or empty folder, or --update an existing package")
    plan: list[tuple[Path, Path, str, bool]] = []  # source, relative target, sha, immutable
    for iid in interview_ids:
        m = ctx.manifest(iid)
        for stage, rel in (("playback", "audio_playback.mp3"), ("render", "transcript.player.json")):
            h = _out(m, stage, rel)
            if h is None or sha256_file(ctx.folder(iid) / rel) != h:
                raise SystemExit(f"{iid}: {rel} is not current (run 'render' first)")
            plan.append((ctx.folder(iid) / rel, Path(iid) / rel, h, False))
        if curation_files:
            store = curation_store(ctx, iid)
            state = store.scan()
            if update and (target / iid).is_dir():
                theirs = revisions.Store(target / iid, iid).scan()
                unknown = sorted(set(theirs.revisions) - set(state.revisions))
                if unknown:
                    raise SystemExit(f"{iid}: the package holds revisions the store does not know ({', '.join(unknown)}); "
                                     f"run 'curate <series> {iid} sync --with <package>/{iid}' first")
            digests = {r["base"]["digest"] for r in state.revisions.values()}
            for rid in sorted(state.revisions):
                path = store.root / revisions.REVISIONS / f"{rid}.json"
                plan.append((path, Path(iid) / revisions.DIR / revisions.REVISIONS / path.name, sha256_file(path), True))
            for d in sorted(digests):
                path = store.root / revisions.BASES / f"{d}.player.json"
                if path.is_file():
                    plan.append((path, Path(iid) / revisions.DIR / revisions.BASES / path.name, sha256_file(path), True))
    player_path = write_universal_player(ctx)
    plan.append((player_path, Path(UNIVERSAL_PLAYER), sha256_file(player_path), False))
    target.mkdir(parents=True, exist_ok=True)
    written, replaced, kept = [], [], []
    stamp = utc_now().replace(":", "").replace("-", "")
    for src, rel, h, immutable in plan:
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if sha256_file(dst) == h:
                kept.append(rel.as_posix())
                continue
            if immutable or not update:
                raise SystemExit(f"{dst} exists with other content; nothing is overwritten")
            aside = target / "superseded" / stamp / rel
            aside.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(aside))
            replaced.append(rel.as_posix())
        shutil.copyfile(src, dst)
        if sha256_file(dst) != h:
            raise RuntimeError(f"copy of {rel.as_posix()} does not match its source")
        written.append({"file": rel.as_posix(), "sha256": h})
    return {"target": str(target), "files": written, "replaced": replaced, "unchanged": kept}


# -- driver --------------------------------------------------------------------------------------

def local_pass(ctx: Context, iid: str, force: set[str] = frozenset()) -> None:
    for variant in VARIANTS:  # a variant without a model output (e.g. Resemble for new interviews) is skipped
        master_stage(ctx, iid, variant, "master" in force)
    master_stage(ctx, iid, "original", "master" in force)
    asr_input_stage(ctx, iid, "reuse", "master" in force)
    for variant in VARIANTS:
        qa_stage(ctx, iid, variant, "qa" in force)
    qa_original_master(ctx, iid, "qa" in force)
    qa_asr_stage(ctx, iid, "qa" in force)
    completeness_stage(ctx, iid, "completeness" in force)
    consolidate_stage(ctx, iid, "completeness" in force)
    loss_stage(ctx, iid, "reuse", "qa" in force)
    transcript_stage(ctx, iid, "transcript" in force)
    playback_stage(ctx, iid, "playback" in force)
    render_stage(ctx, iid, "render" in force)


def asr_variant_allowed(ctx: Context, iid: str, variant: str) -> bool:
    """A studio version is transcribed only when its time-integrity check passed (same time axis)."""
    record = ctx.manifest(iid).stages.get(f"qa_{variant}")
    return bool(record and record.details.get("passed"))


def run(name: str, *, only: list[str] | None = None, roots: Roots | None = None, force: set[str] = frozenset(), wait: bool = True,
        with_resemble: bool = False) -> int:
    ctx = intake(name, roots)
    interviews = ctx.interviews(only)
    for interview in interviews:
        prepare(ctx, interview, "prepare" in force)
    problems = collect_gpu(ctx, wait=wait)
    first = ["enhance_reuse", "asr_original", "diarize", "vad"] + (["enhance_resemble"] if with_resemble else [])
    submit_gpu(ctx, first, interviews, force=bool(force & {"gpu"}))
    problems += collect_gpu(ctx, wait=wait)
    for interview in interviews:
        local_pass(ctx, interview.id, force)
    second = ["asr_reuse"] + (["asr_resemble"] if with_resemble else [])
    for stage in second:
        variant = stage.removeprefix("asr_")
        allowed = [i for i in interviews if asr_variant_allowed(ctx, i.id, variant)]
        for i in interviews:
            if i not in allowed:
                checked = ctx.manifest(i.id).stages.get(f"qa_{variant}")
                why = "failed its time-integrity check" if checked else "is not checked yet"
                say(f"{i.id}: {stage} not submitted -- the {variant} version {why}")
        submit_gpu(ctx, [stage], allowed, force=bool(force & {"gpu"}))
    problems += collect_gpu(ctx, wait=wait)
    for interview in interviews:
        local_pass(ctx, interview.id, force)
    # ASR repair: the completeness stage has planned the clips; re-decode, then consolidate (ADR-0036).
    # One re-decode per plan -- a finding that stays open after it is reported, not decoded again.
    submit_gpu(ctx, ["asr_repair"], interviews, force=bool(force & {"gpu"}))
    problems += collect_gpu(ctx, wait=wait)
    for interview in interviews:
        local_pass(ctx, interview.id, force)
    if _pending(ctx):
        say("GPU jobs still pending; run again to continue")
    for p in problems:
        say(f"problem: {p}")
    return 1 if problems else 0


def status(name: str, roots: Roots | None = None) -> None:
    ctx = Context.open(name, roots)
    say(ctx.location.describe())
    order = ["prepare", *GPU_STAGES, "master_reuse", "master_original", "master_resemble", "asr_input_reuse", "qa_reuse",
             "qa_original", "qa_resemble", "qa_asr", "loss_reuse", "completeness", "consolidate", "transcript", "playback", "render"]
    for interview in ctx.intake.interviews:
        m = ctx.manifest(interview.id)
        cells = []
        for stage in order:
            record = m.stages.get(stage)
            cells.append(f"{stage}={'-' if record is None else record.status}")
        say(f"{interview.id}: " + " ".join(cells))
        if selection_path(ctx, interview.id).is_file():
            chosen = json.loads(selection_path(ctx, interview.id).read_text(encoding="utf-8"))
            say(f"  selection: studio={chosen['studio']} asr={chosen['asr']} ({chosen['decided_by']})")
    for job in _pending(ctx):
        say(f"pending GPU job {job['job_id']}: {job['stage']} for {', '.join(job['interviews'])}")
