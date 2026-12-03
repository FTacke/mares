"""Resemble Enhance (full enhancement: denoiser + CFM enhancer) with position-locked stitching.

Runs on a MaRC3a GPU node inside the ``resemble`` environment. Stand-alone: imports nothing from
MARES.

Why not ``resemble_enhance.enhancer.inference.enhance``: its ``merge_chunks`` moves every chunk by
the lag of a mel-spectrogram cross-correlation against the previous chunk's overlap. On
conversational audio that correlation can lock onto the wrong peak -- the October pilot found a
whole 30 s chunk placed about 437 ms early, which shortens one pause and repeats or drops speech at
the edges. Here every chunk stays exactly where it was cut from the input:

* the input is resampled to the model rate with the same resampler call as the package;
* chunks of ``chunk_seconds`` start at fixed multiples of ``hop = chunk - overlap``;
* each chunk goes through the package's own ``inference_chunk`` (per-chunk peak normalisation,
  441-sample tail padding, trimmed back to the chunk length -- no shift);
* chunks are overlap-added at their cut positions with complementary linear fades, so the weights
  sum to 1 everywhere and no sample is moved.

The model itself is a sample-aligned vocoder pipeline; whether its output is aligned with the input
is *measured* afterwards against the original (local QA), not assumed. CFM sampling is seeded per
chunk, so a re-run on the same hardware and software reproduces the output.

Usage: python enhance_resemble.py --jobs jobs.json --run-dir <enhancer_stage2 dir>
       jobs.json: [{"input": "in.flac", "output": "out.flac"}, ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

PARAMETERS = {"nfe": 64, "solver": "midpoint", "lambd": 0.9, "tau": 0.5}
CHUNK_SECONDS = 30.0
OVERLAP_SECONDS = 1.0
SEED_BASE = 20261203
STITCHING = "fixed-position linear crossfade (no cross-correlation shift)"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def stitch(chunks, starts, chunk_length, overlap_length, total_length):
    """Overlap-add at fixed positions; fade weights of neighbouring chunks sum to one."""
    import torch

    out = torch.zeros(total_length, dtype=torch.float32)
    weight = torch.zeros(total_length, dtype=torch.float32)
    ramp = torch.linspace(0.0, 1.0, overlap_length + 2)[1:-1] if overlap_length > 0 else torch.zeros(0)
    for i, (chunk, start) in enumerate(zip(chunks, starts)):
        n = chunk.shape[-1]
        w = torch.ones(n, dtype=torch.float32)
        if i > 0 and overlap_length > 0:
            k = min(overlap_length, n)
            w[:k] = ramp[:k]
        if i < len(chunks) - 1 and overlap_length > 0:
            k = min(overlap_length, n)
            w[n - k :] = torch.minimum(w[n - k :], torch.flip(ramp, [0])[overlap_length - k :])
        out[start : start + n] += chunk.float() * w
        weight[start : start + n] += w
    if torch.any(weight <= 0):
        raise RuntimeError("stitching left samples without weight")
    return out / weight


def enhance_file(model, path_in: Path, path_out: Path, device: str) -> dict:
    import numpy as np
    import soundfile as sf
    import torch
    from resemble_enhance.inference import inference_chunk
    from torchaudio.functional import resample

    audio, rate = sf.read(str(path_in), dtype="float32", always_2d=True)
    if audio.shape[1] != 1:
        raise SystemExit(f"{path_in.name}: expected mono input")
    dwav = torch.from_numpy(audio[:, 0].copy())
    sr = model.hp.wav_rate
    # Same resampler call as resemble_enhance.inference.inference.
    dwav = resample(dwav, orig_freq=rate, new_freq=sr, lowpass_filter_width=64,
                    rolloff=0.9475937167399596, resampling_method="sinc_interp_kaiser", beta=14.769656459379492)
    chunk_length = int(sr * CHUNK_SECONDS)
    overlap_length = int(sr * OVERLAP_SECONDS)
    hop = chunk_length - overlap_length
    total = dwav.shape[-1]
    starts = list(range(0, max(total - overlap_length, 1), hop))
    chunks = []
    gpu_start = time.time()
    for i, start in enumerate(starts):
        piece = dwav[start : start + chunk_length]
        torch.manual_seed(SEED_BASE + i)
        torch.cuda.manual_seed_all(SEED_BASE + i)
        out = inference_chunk(model, piece, sr, device)
        if out.shape[-1] != piece.shape[-1]:
            raise RuntimeError(f"chunk {i}: model returned {out.shape[-1]} samples for {piece.shape[-1]}")
        chunks.append(out.cpu())
    torch.cuda.synchronize()
    gpu_seconds = time.time() - gpu_start
    enhanced = stitch(chunks, starts, chunk_length, overlap_length, total).numpy()
    peak = float(np.abs(enhanced).max())
    path_out.parent.mkdir(parents=True, exist_ok=True)
    tmp = path_out.with_name(path_out.name + ".partial")
    # FLAC holds [-1, 1); a peak above that gets one static, recorded gain instead of clipping.
    gain = 1.0 if peak < 0.999 else 0.999 / peak
    sf.write(str(tmp), enhanced * gain, sr, format="FLAC", subtype="PCM_24")
    os.replace(tmp, path_out)
    return {
        "input_sha256": sha256(path_in), "input_rate": rate, "input_frames": int(audio.shape[0]),
        "output": path_out.name, "output_sha256": sha256(path_out), "output_rate": sr,
        "output_frames": int(len(enhanced)), "chunks": len(starts), "chunk_starts_samples": starts,
        "peak": round(peak, 5), "static_gain": round(gain, 6), "gpu_seconds": round(gpu_seconds, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", required=True)
    parser.add_argument("--run-dir", required=True, help="enhancer_stage2 weights directory")
    parser.add_argument("--report", required=True)
    ns = parser.parse_args()

    from importlib.metadata import version

    import torch
    from resemble_enhance.enhancer.inference import load_enhancer
    from resemble_enhance.inference import remove_weight_norm_recursively

    if not torch.cuda.is_available():
        raise SystemExit("no CUDA device")
    torch.backends.cudnn.benchmark = False
    device = "cuda"
    started = time.time()
    model = load_enhancer(Path(ns.run_dir), device)
    model.configurate_(**PARAMETERS)
    remove_weight_norm_recursively(model)
    results = []
    for job in json.loads(Path(ns.jobs).read_text()):
        path_out = Path(job["output"])
        done = path_out.with_name(path_out.name + ".done")
        if done.is_file() and path_out.is_file() and done.read_text().strip() == sha256(path_out):
            results.append({"output": path_out.name, "skipped": "done"})
            continue
        result = enhance_file(model, Path(job["input"]), path_out, device)
        done.write_text(result["output_sha256"] + "\n")
        results.append(result)
        print(f"resemble: {path_out.name} {result['output_frames']} frames, {result['chunks']} chunks, {result['gpu_seconds']} s", flush=True)
    report = {
        "model": "ResembleAI/resemble-enhance enhancer_stage2",
        "parameters": {**PARAMETERS, "chunk_seconds": CHUNK_SECONDS, "overlap_seconds": OVERLAP_SECONDS,
                       "stitching": STITCHING, "seed_base": SEED_BASE},
        "versions": {"resemble-enhance": version("resemble-enhance"), "torch": torch.__version__,
                     "cuda": torch.version.cuda, "python": sys.version.split()[0]},
        "device": torch.cuda.get_device_name(0),
        "results": results, "wall_seconds": round(time.time() - started, 1),
    }
    Path(ns.report).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
