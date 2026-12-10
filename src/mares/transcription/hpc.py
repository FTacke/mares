"""GPU stages on MaRC3a: job bundles, transfer, Slurm submission, retrieval.

A *bundle* is one Slurm job for one stage over one or more interviews. It is built locally in
``WORKSPACE/runs/<RUN-ID>/<stage>/`` (inputs named by interview id -- never by the original file
name --, the stage script, ``jobs.json``, ``job.sbatch``), copied to ``<HPC>/runs/<RUN-ID>/<stage>/``,
submitted, and its outputs are copied back and verified against the ``.done`` hashes the job wrote.

Rules:

* the remote work area is the declared remote root ``HPC`` (``MARES_HPC_ROOT``); no host or path in
  code;
* jobs run offline (``HF_HUB_OFFLINE=1``) from pinned weights installed once by
  ``remote/setup_marc3a.sh`` on the login node; a job never downloads;
* job logs carry counts and timings only, never transcript text;
* nothing on the cluster is deleted automatically. Research audio stays in the run folder until a
  person removes it (``hpc clean-run`` names exactly one run folder).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from mares.core.hashing import sha256_file
from mares.core.roots import RemoteRoot

# A100 (40 GB, Ampere): every MARES model needs well below 40 GB; the 80 GB nodes are
# contended by the corpus pipelines of the same account (ADR-0033).
GPU = "a100"
STAGES = {
    "asr": {
        "script": "transcribe_whisper.py",
        "time": "00:59:00",
        "partition": "short_gpu",
        "container": "containers/corapan-gpu-2026-09-10.sif",
        "python": "python3",
        "args": "--model $BASE/models/hf/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
    },
    "asr_repair": {
        "script": "redecode_whisper.py",
        "time": "00:30:00",
        "partition": "short_gpu",
        "container": "containers/corapan-gpu-2026-09-10.sif",
        "python": "python3",
        "args": "--model $BASE/models/hf/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
    },
    "vad": {
        "script": "vad_silero.py",
        "time": "00:20:00",
        "partition": "short_gpu",
        "container": "containers/corapan-gpu-2026-09-10.sif",
        "python": "python3",
        "args": "",
    },
    "diarize": {
        "script": "diarize_dz2v2.py",
        "time": "00:59:00",
        "partition": "short_gpu",
        "container": "containers/py310.sif",
        "python": "$DZ2/envs/dz2/bin/python",
        "args": "--hub $BASE/models/hf/hub",
    },
    "enhance_resemble": {
        "script": "enhance_resemble.py",
        "time": "03:00:00",
        "partition": "normal_gpu",
        "container": "containers/py310.sif",
        "python": "$BASE/envs/resemble/bin/python",
        "args": "--run-dir $BASE/models/resemble/enhancer_stage2",
    },
    "enhance_reuse": {
        "script": "enhance_reuse.py",
        "time": "00:59:00",
        "partition": "short_gpu",
        "container": "containers/py310.sif",
        "python": "$BASE/envs/reuse/bin/python",
        "args": "--snapshot $BASE/models/hf/hub/models--nvidia--NVIDIA-NemotronLabs-RE-USE-laughter/snapshots/1b1521dd659608e1e063ada83e0acfe1da473a8b",
    },
}

SBATCH = """#!/bin/bash
#SBATCH --job-name=mares-{stage}
#SBATCH --partition={partition}
#SBATCH --nodes=1
#SBATCH --gres=gpu:{gpu}:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=40G
#SBATCH --time={time}
#SBATCH --output={rundir}/slurm-%j.log
# MARES narrative pipeline, stage {stage}. Generated; see src/mares/transcription/hpc.py.
set -euo pipefail
BASE={base}
RUN={rundir}
DZ2=$(cat "$BASE/envs/dz2.original_path" 2>/dev/null || echo /nonexistent)
cd "$RUN"
for attempt in 1 2 3 4; do nvidia-modprobe -u -c=0 && break; sleep $((attempt * 3)); done
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader > gpu.txt || true
date -u +%Y-%m-%dT%H:%M:%SZ > started.txt
BINDS="--bind $BASE:$BASE"
if [ "{stage}" = "diarize" ]; then
    BINDS="$BINDS --bind $BASE/envs/dz2:$DZ2/envs/dz2:ro --bind $BASE/src/diarizen:$DZ2/src/diarizen:ro"
fi
mkdir -p "$RUN/jobhome"
ENVS="--env HF_HUB_OFFLINE=1 --env TRANSFORMERS_OFFLINE=1 --env HF_DATASETS_OFFLINE=1 --env HF_HOME=$BASE/models/hf"
ENVS="$ENVS --env HF_HUB_CACHE=$BASE/models/hf/hub --env PYTHONUNBUFFERED=1 --env PYTHONNOUSERSITE=1"
ENVS="$ENVS --env TRITON_CACHE_DIR=$RUN/jobhome/triton --env NUMBA_CACHE_DIR=$RUN/jobhome/numba --env MPLCONFIGDIR=$RUN/jobhome/mpl"
apptainer exec --nv --cleanenv --home "$RUN/jobhome" $BINDS $ENVS "$BASE/{container}" {python} "$RUN/{script}" --jobs "$RUN/jobs.json" --report "$RUN/report.json" {args}
date -u +%Y-%m-%dT%H:%M:%SZ > finished.txt
"""


class HpcError(RuntimeError):
    pass


def ssh_tool(name: str) -> str:
    """``ssh``/``scp``. On Windows the system OpenSSH client, which holds the known host keys and
    reads Windows key paths; an MSYS client earlier on ``PATH`` (Git Bash) would not."""
    if os.name == "nt":
        system = Path(os.environ.get("SystemRoot", "")) / "System32" / "OpenSSH" / f"{name}.exe"
        if system.is_file():
            return str(system)
    found = shutil.which(name)
    if found is None:
        raise HpcError(f"{name} is not available")
    return found


def remote_script(name: str) -> str:
    return resources.files("mares.transcription").joinpath("remote", name).read_text(encoding="utf-8")


@dataclass
class Transport:
    remote: RemoteRoot

    def _ssh(self) -> list[str]:
        return [ssh_tool("ssh"), *self.remote.ssh_options(), "-p", str(self.remote.port), self.remote.destination]

    def _scp(self) -> list[str]:
        return [ssh_tool("scp"), *self.remote.ssh_options(), "-P", str(self.remote.port), "-q"]

    def run(self, command: str, *, timeout: int = 600) -> str:
        result = subprocess.run([*self._ssh(), command], capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            raise HpcError(f"remote command failed (exit {result.returncode}): {result.stderr.strip()[-300:]}")
        return result.stdout

    def upload(self, local: Path, remote_dir: str, *, timeout: int = 7200) -> None:
        self.run(f"mkdir -p '{remote_dir}' && chmod 700 '{remote_dir}'")
        files = sorted(p for p in local.iterdir() if p.is_file())
        result = subprocess.run([*self._scp(), *map(str, files), f"{self.remote.destination}:{remote_dir}/"],
                                capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            raise HpcError(f"upload failed (exit {result.returncode}): {result.stderr.strip()[-300:]}")

    def download(self, remote_files: list[str], local_dir: Path, *, timeout: int = 7200) -> None:
        local_dir.mkdir(parents=True, exist_ok=True)
        sources = [f"{self.remote.destination}:{path}" for path in remote_files]
        result = subprocess.run([*self._scp(), *sources, str(local_dir)], capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            raise HpcError(f"download failed (exit {result.returncode}): {result.stderr.strip()[-300:]}")

    def sha256(self, remote_files: list[str]) -> dict[str, str]:
        out = self.run("sha256sum " + " ".join(f"'{f}'" for f in remote_files))
        return {line.split()[1].rsplit("/", 1)[-1]: line.split()[0] for line in out.splitlines() if line.strip()}


@dataclass
class Bundle:
    """One stage job: ``items`` are {"key", "input" (local Path), "input_name", "output_name"}."""

    stage: str
    run_id: str
    local: Path
    items: list[dict[str, Any]]

    @property
    def remote_rel(self) -> str:
        return f"runs/{self.run_id}/{self.stage}"

    def state_file(self) -> Path:
        return self.local / "bundle.json"

    def save_state(self, **fields: Any) -> dict[str, Any]:
        state = self.load_state()
        state.update(fields)
        state.update({"stage": self.stage, "run_id": self.run_id,
                      "items": [{k: (str(v) if isinstance(v, Path) else v) for k, v in item.items() if k not in ("input", "job")}
                                for item in self.items]})
        self.state_file().write_text(json.dumps(state, indent=2), encoding="utf-8")
        return state

    def load_state(self) -> dict[str, Any]:
        return json.loads(self.state_file().read_text(encoding="utf-8")) if self.state_file().is_file() else {}


def build(stage: str, run_id: str, local_root: Path, items: list[dict[str, Any]], remote: RemoteRoot) -> Bundle:
    if stage not in STAGES:
        raise HpcError(f"unknown GPU stage {stage!r}")
    spec = STAGES[stage]
    local = local_root / stage
    upload = local / "upload"
    upload.mkdir(parents=True, exist_ok=True)
    rundir = f"{remote.path}/runs/{run_id}/{stage}"
    jobs = []
    for item in items:
        target = upload / item["input_name"]
        if not target.is_file() or sha256_file(target) != sha256_file(item["input"]):
            shutil.copyfile(item["input"], target)
        jobs.append({"key": item["key"], "input": f"{rundir}/{item['input_name']}", "output": f"{rundir}/{item['output_name']}",
                     **({"evidence": f"{rundir}/{item['evidence_name']}"} if item.get("evidence_name") else {}),
                     **item.get("job", {})})  # stage-specific job fields (e.g. the clips of an ASR repair)
    (upload / "jobs.json").write_text(json.dumps(jobs, indent=2), encoding="utf-8")
    (upload / spec["script"]).write_text(remote_script(spec["script"]), encoding="utf-8", newline="\n")
    sbatch = SBATCH.format(stage=stage, partition=spec["partition"], gpu=GPU, time=spec["time"], rundir=rundir,
                           base=remote.path, container=spec["container"], python=spec["python"], script=spec["script"],
                           args=spec["args"])
    (upload / "job.sbatch").write_text(sbatch, encoding="utf-8", newline="\n")
    bundle = Bundle(stage, run_id, local, items)
    bundle.save_state(remote_dir=rundir, built=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return bundle


def submit(bundle: Bundle, transport: Transport, *, after: str | None = None) -> str:
    """Upload, verify and submit. ``after``: a Slurm job id this job may only start after (afterok)."""
    state = bundle.load_state()
    if state.get("job_id"):
        return state["job_id"]
    upload = bundle.local / "upload"
    rundir = state["remote_dir"]
    transport.upload(upload, rundir)
    local_hashes = {p.name: sha256_file(p) for p in upload.iterdir() if p.is_file()}
    remote_hashes = transport.sha256([f"{rundir}/{name}" for name in local_hashes])
    if remote_hashes != local_hashes:
        raise HpcError(f"{bundle.stage}: uploaded files do not match their local hashes")
    dependency = f"--dependency=afterok:{after} " if after else ""
    if after and not re.fullmatch(r"\d+", after):
        raise HpcError("a dependency is a numeric Slurm job id")
    out = transport.run(f"cd '{rundir}' && sbatch --parsable {dependency}job.sbatch")
    job_id = out.strip().split(";")[0]
    if not re.fullmatch(r"\d+", job_id):
        raise HpcError(f"unexpected sbatch answer: {out.strip()[:80]}")
    bundle.save_state(job_id=job_id, submitted=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return job_id


def job_state(bundle: Bundle, transport: Transport) -> str:
    job_id = bundle.load_state().get("job_id")
    if not job_id:
        return "NOT_SUBMITTED"
    out = transport.run(f"sacct -j {job_id} -X -n -P -o State 2>/dev/null | head -1; squeue -h -j {job_id} -o %T 2>/dev/null; true")
    states = [line.strip() for line in out.splitlines() if line.strip()]
    return states[0].split()[0] if states else "UNKNOWN"


def wait(bundle: Bundle, transport: Transport, *, poll: int = 30, timeout: int = 6 * 3600) -> str:
    deadline = time.time() + timeout
    failures = 0
    while time.time() < deadline:
        try:
            state = job_state(bundle, transport)
            failures = 0
        except HpcError:  # a dropped SSH connection while polling is not a job failure
            failures += 1
            if failures >= 10:
                raise
            time.sleep(poll)
            continue
        if state not in ("PENDING", "RUNNING", "CONFIGURING", "COMPLETING", "REQUEUED", "UNKNOWN"):
            return state
        time.sleep(poll)
    raise HpcError(f"{bundle.stage}: job did not finish within {timeout} s")


def fetch(bundle: Bundle, transport: Transport) -> dict[str, Any]:
    """Copy outputs and the job report back; every output must match its ``.done`` hash."""
    state = bundle.load_state()
    rundir = state["remote_dir"]
    out_dir = bundle.local / "outputs"
    wanted = [f"{rundir}/report.json", f"{rundir}/gpu.txt", f"{rundir}/started.txt", f"{rundir}/finished.txt"]
    for item in bundle.items:
        wanted += [f"{rundir}/{item['output_name']}", f"{rundir}/{item['output_name']}.done"]
        if item.get("evidence_name"):
            wanted.append(f"{rundir}/{item['evidence_name']}")
    transport.download(wanted, out_dir)
    for item in bundle.items:
        output = out_dir / item["output_name"]
        expected = (out_dir / (item["output_name"] + ".done")).read_text().strip()
        if sha256_file(output) != expected:
            raise HpcError(f"{bundle.stage}: {item['output_name']} does not match the hash the job recorded")
    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    report["gpu"] = (out_dir / "gpu.txt").read_text().strip()
    report["slurm"] = {"job_id": state.get("job_id"), "started": (out_dir / "started.txt").read_text().strip(),
                       "finished": (out_dir / "finished.txt").read_text().strip()}
    bundle.save_state(fetched=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return report


def job_log_tail(bundle: Bundle, transport: Transport, lines: int = 30) -> str:
    state = bundle.load_state()
    job_id = state.get("job_id")
    return transport.run(f"tail -n {lines} '{state['remote_dir']}/slurm-{job_id}.log' 2>/dev/null || true")
