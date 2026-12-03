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

from . import attribution, audio, export, hpc, layout, master, qa, series, structure
from .state import Manifest, digest, utc_now, write_json_atomic, write_text_atomic
from .transcript import validate

PIPELINE_VERSION = "mares-narratives/v1"
VARIANTS = ("resemble", "reuse")
STUDIO_CHOICES = ("resemble", "reuse", "original")
ASR_CHOICES = ("original", "resemble")
VARIANT_LABEL = {"resemble": "Resemble Enhance + mastering", "reuse": "RE-USE-laughter + mastering", "original": "Original + mastering"}
PREPARE_PARAMS = {"version": "prepare/v1", "rates": [48000, 16000], "dead_channel_db": audio.DEAD_CHANNEL_DB,
                  "antiphase_correlation": audio.ANTIPHASE_CORRELATION, "resampler": "soxr precision 28"}
PLAYBACK_PARAMS = {"version": "playback/v1", "mp3": "libmp3lame CBR 128k mono", "rate": "studio rate"}
MIN_LOSS_SECONDS_BLOCK = 3.0  # more lost speech than this keeps a variant from being the automatic choice


def _script_digest(name: str) -> str:
    return hashlib.sha256(hpc.remote_script(name).encode("utf-8")).hexdigest()[:16]


GPU_STAGES: dict[str, dict[str, Any]] = {
    "enhance_resemble": {"hpc": "enhance_resemble", "input": "source/mono_48k.flac", "output": "enhancement/raw/resemble.flac"},
    "enhance_reuse": {"hpc": "enhance_reuse", "input": "source/mono_48k.flac", "output": "enhancement/raw/reuse.flac"},
    "asr_original": {"hpc": "asr", "input": "source/mono_16k.flac", "output": "asr/original.json"},
    "asr_resemble": {"hpc": "asr", "input": "enhancement/resemble_studio_16k.flac", "output": "asr/resemble.json"},
    "diarize": {"hpc": "diarize", "input": "source/mono_16k.flac", "output": "diarization/dz2v2.json", "evidence": "diarization/evidence.npz"},
}


def gpu_params(stage: str) -> dict[str, Any]:
    spec = hpc.STAGES[GPU_STAGES[stage]["hpc"]]
    return {"script": spec["script"], "script_digest": _script_digest(spec["script"]), "container": spec["container"],
            "python": spec["python"], "args": spec["args"], "gpu": hpc.GPU}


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
        current, why = m.check(stage, digest(gpu_params(stage)), inputs)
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
            items.append(item)
        bundle = hpc.build(spec["hpc"], run_id, local_root / stage, items, remote)
        job_id = hpc.submit(bundle, transport, after=(after or {}).get(stage))
        say(f"{stage}: Slurm job {job_id} for {', '.join(i.id for i in due)}")
        pending.append({"stage": stage, "run_id": run_id, "local": str(bundle.local.relative_to(layout.workspace_dir(ctx.roots))),
                        "hpc_stage": spec["hpc"], "interviews": [i.id for i in due], "job_id": job_id,
                        "inputs": {i.id: sha256_file(ctx.folder(i.id) / spec["input"]) for i in due},
                        "params_digest": digest(gpu_params(stage)), "submitted": utc_now()})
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
                ctx.manifest(iid).record_failure(job["stage"], job["params_digest"], job["submitted"], f"Slurm {state}")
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
            m.record(job["stage"], job["params_digest"], {"input": job["inputs"][iid]}, targets, started=job["submitted"], details=details)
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
    a, b = _out(m, "asr_original", "asr/original.json"), _out(m, "asr_resemble", "asr/resemble.json")
    if a is None:
        return

    def work(folder: Path) -> dict[str, Any]:
        original = structure.read_json(folder / "asr/original.json")
        report = {"original": qa.asr_sanity(original)}
        if b is not None:
            other = structure.read_json(folder / "asr/resemble.json")
            report["resemble"] = qa.asr_sanity(other)
            report["original_vs_resemble"] = qa.compare_asr(original, other)
        write_json_atomic(folder / "qa/asr.json", report)
        return {"words_original": report["original"]["words"], "words_resemble": report.get("resemble", {}).get("words")}

    _local(ctx, iid, "qa_asr", {"version": "qa-asr/v1"}, {"original": a, **({"resemble": b} if b else {})}, ["qa/asr.json"], work, force)


# -- selection -----------------------------------------------------------------------------------

def selection_path(ctx: Context, iid: str) -> Path:
    return ctx.folder(iid) / "selection.json"


def automatic_selection(ctx: Context, iid: str) -> dict[str, Any]:
    m = ctx.manifest(iid)
    reasons = []
    studio = "original"
    for variant in VARIANTS:  # resemble first: the confirmed listening baseline
        record = m.stages.get(f"qa_{variant}")
        if record is None:
            reasons.append(f"{variant}: not yet checked")
            continue
        passed, lost = record.details.get("passed"), record.details.get("lost_seconds_studio", 0.0)
        if not passed:
            reasons.append(f"{variant}: not released ({'; '.join(record.details.get('failures', []))})")
            continue
        if lost > MIN_LOSS_SECONDS_BLOCK:
            reasons.append(f"{variant}: {lost:.1f} s of speech possibly lost against the original -- listen before use")
            continue
        studio = variant
        reasons.append(f"{variant}: time integrity passed, {lost:.1f} s flagged as possible signal loss")
        break
    return {
        "studio": studio, "asr": "original", "decided_by": "automatic (provisional)", "at": utc_now(),
        "reasons": reasons + ["ASR basis: original -- no human reference transcript exists, the original is the unmodified "
                              "acoustic evidence and the basis of the diarization; the Resemble ASR is kept for comparison"],
    }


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

def transcript_stage(ctx: Context, iid: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    chosen = selection(ctx, iid)
    asr_rel = f"asr/{chosen['asr']}.json"
    asr_h = _out(m, f"asr_{chosen['asr']}", asr_rel)
    diar_h = _out(m, "diarize", "diarization/dz2v2.json")
    if None in (asr_h, diar_h):
        return
    folder = ctx.folder(iid)
    diarization = structure.read_json(folder / "diarization/dz2v2.json")
    speakers_file = folder / "speakers.json"
    existing = json.loads(speakers_file.read_text(encoding="utf-8")) if speakers_file.is_file() else None
    proposal = structure.propose_speakers(diarization, m.meta["interviewee_label"])
    merged = structure.merge_speakers(existing, proposal)
    speakers_doc = {"schema": "mares-narrative-speakers/v1", "interview_id": iid,
                    "note": "Edit 'label' (INT, " + m.meta["interviewee_label"] + ", SPK_03, UNK) and set 'status' to 'confirmed'; "
                            "then run: python -m mares.transcription render <series>",
                    "speakers": merged}
    if existing != speakers_doc:
        write_json_atomic(speakers_file, speakers_doc)
    params = {"structure": structure.STRUCTURE_PARAMS, "wsa": attribution.Params().id(), "schema": "mares-narrative-transcript/v1", "asr": chosen["asr"]}
    inputs = {"asr": asr_h, "diarization": diar_h, "speakers": sha256_file(speakers_file)}

    def work(folder: Path) -> dict[str, Any]:
        asr_doc = structure.read_json(folder / asr_rel)
        words = structure.asr_words(asr_doc)
        decisions = structure.attribute_words(words, diarization)
        turns = structure.build_turns(words)
        mm = ctx.manifest(iid)
        doc = structure.assemble(
            interview_id=iid, case_id=mm.meta.get("case_id"), asset_sha256=mm.meta["asset_sha256"], duration=mm.meta["duration"],
            time_base={"definition": mm.meta["time_base"]["definition"], "unit": "seconds", "resolution": 0.001,
                       "asr_input": "source/mono_16k.flac" if chosen["asr"] == "original" else "enhancement/resemble_studio_16k.flac"},
            words=words, turns=turns, speakers=merged,
            provenance={"pipeline": PIPELINE_VERSION, "asr": {"file": asr_rel, "sha256": asr_h, "model": asr_doc["model"], "decode": asr_doc["decode"],
                                                              "versions": asr_doc["versions"]},
                        "diarization": {"file": "diarization/dz2v2.json", "sha256": diar_h, "profile": diarization.get("profile"),
                                        "pins": diarization.get("pins")},
                        "word_speaker_attribution": {"params_id": attribution.Params().id(), "origin": "CORAPAN WSA1 (port)"},
                        "structure": structure.STRUCTURE_PARAMS, "speakers_file": {"file": "speakers.json", "sha256": inputs["speakers"]},
                        "selection": {k: chosen[k] for k in ("studio", "asr", "decided_by")}},
        )
        validate(doc)
        write_json_atomic(folder / "transcript.json", doc)
        return {"words": len(words), "turns": len(turns), "decisions": decisions,
                "untimed_words": sum(1 for w in words if not w["timed"]),
                "unassigned_share": round(decisions.get(attribution.UNASSIGNED, 0) / max(len(words), 1), 4)}

    _local(ctx, iid, "transcript", params, inputs, ["transcript.json"], work, force)


def playback_stage(ctx: Context, iid: str, force: bool = False) -> None:
    m = ctx.manifest(iid)
    chosen = selection(ctx, iid)
    rel = f"enhancement/{chosen['studio']}_studio.flac"
    h = _out(m, f"master_{chosen['studio']}", rel)
    if h is None:
        return

    def work(folder: Path) -> dict[str, Any]:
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
        return {"studio": chosen["studio"], "mp3_vs_flac": {"global_lag_ms": t["global"]["lag_ms"], "length_diff_16k": len(dec) - len(ref),
                                                           "max_abs_window_lag_ms": t["windows"]["max_abs_lag_ms"]}}

    _local(ctx, iid, "playback", {**PLAYBACK_PARAMS, "studio": chosen["studio"]}, {"studio": h}, ["audio_studio.flac", "audio_playback.mp3"], work, force)


def render_stage(ctx: Context, iid: str, force: bool = False) -> None:
    from . import player

    m = ctx.manifest(iid)
    t_h = _out(m, "transcript", "transcript.json")
    if t_h is None:
        return
    template = hashlib.sha256(player.load_template().encode("utf-8")).hexdigest()[:16]
    code = hashlib.sha256((Path(export.__file__).read_bytes() + Path(player.__file__).read_bytes())).hexdigest()[:16]

    def work(folder: Path) -> dict[str, Any]:
        doc = structure.read_json(folder / "transcript.json")
        txt, md = export.to_txt(doc), export.to_markdown(doc)
        problems = export.consistency(doc, txt, md)
        if problems:
            raise RuntimeError("TXT/Markdown inconsistent: " + "; ".join(problems[:5]))
        write_text_atomic(folder / "transcript.txt", txt)
        write_text_atomic(folder / "transcript.md", md)
        player.write_player(folder / "player.html", doc, txt)
        return {"turns": len(doc["turns"]), "txt_bytes": len(txt.encode("utf-8"))}

    _local(ctx, iid, "render", {"template": template, "code": code}, {"transcript": t_h}, ["transcript.txt", "transcript.md", "player.html"], work, force)


# -- driver --------------------------------------------------------------------------------------

def local_pass(ctx: Context, iid: str, force: set[str] = frozenset()) -> None:
    for variant in VARIANTS:
        master_stage(ctx, iid, variant, "master" in force)
    master_stage(ctx, iid, "original", "master" in force)
    for variant in VARIANTS:
        qa_stage(ctx, iid, variant, "qa" in force)
    qa_original_master(ctx, iid, "qa" in force)
    qa_asr_stage(ctx, iid, "qa" in force)
    transcript_stage(ctx, iid, "transcript" in force)
    playback_stage(ctx, iid, "playback" in force)
    render_stage(ctx, iid, "render" in force)


def asr_resemble_allowed(ctx: Context, iid: str) -> bool:
    record = ctx.manifest(iid).stages.get("qa_resemble")
    return bool(record and record.details.get("passed"))


def run(name: str, *, only: list[str] | None = None, roots: Roots | None = None, force: set[str] = frozenset(), wait: bool = True) -> int:
    ctx = intake(name, roots)
    interviews = ctx.interviews(only)
    for interview in interviews:
        prepare(ctx, interview, "prepare" in force)
    problems = collect_gpu(ctx, wait=wait)
    first = ["enhance_resemble", "enhance_reuse", "asr_original", "diarize"]
    submit_gpu(ctx, first, interviews, force=bool(force & {"gpu"}))
    problems += collect_gpu(ctx, wait=wait)
    for interview in interviews:
        local_pass(ctx, interview.id, force)
    allowed = [i for i in interviews if asr_resemble_allowed(ctx, i.id)]
    for i in interviews:
        if i not in allowed:
            checked = ctx.manifest(i.id).stages.get("qa_resemble")
            why = "failed its time-integrity check" if checked else "is not checked yet (needs asr_original)"
            say(f"{i.id}: asr_resemble not submitted -- the Resemble version {why}")
    submit_gpu(ctx, ["asr_resemble"], allowed, force=bool(force & {"gpu"}))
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
    order = ["prepare", *GPU_STAGES, "master_resemble", "master_reuse", "master_original", "qa_resemble", "qa_reuse",
             "qa_original", "qa_asr", "transcript", "playback", "render"]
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
