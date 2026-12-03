"""NVIDIA NemotronLabs RE-USE-laughter, chunked inference as in the official ``inference_chunk.py``.

Runs on a MaRC3a GPU node inside the ``reuse`` environment, offline, from the pinned snapshot of
``nvidia/NVIDIA-NemotronLabs-RE-USE-laughter``. Stand-alone: imports nothing from MARES.

The chunk loop is the official one (model card: use it for files longer than 30 s; the model was
trained on clips under 10 s): Hann-windowed chunks of ``chunk_size_in_seconds`` at fixed hops of
``hop_length_portion`` x chunk, the last chunk right-aligned to the end of the file, overlap-add
divided by the window sum. Positions are fixed -- nothing is shifted by correlation. Deviations
from the official script, none of which touch the signal path:

* weights and config are read from the local pinned snapshot (no download in the job);
* one mono file per job entry; output FLAC 24 bit at the input rate (48 kHz), as the official
  script writes FLAC at the input rate;
* a static gain is applied only if the peak would clip FLAC, and recorded.

Usage: python enhance_reuse.py --jobs jobs.json --snapshot <snapshot dir> --report report.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

RECIPE = "recipes/USEMamba_30x1_lr_00002_norm_05_vq_065_nfft_320_hop_40_NRIR_012_pha_0005_com_04_early_001.yaml"
CHUNK_SIZE_IN_SECONDS = 5.0  # official inference_chunk.sh
HOP_LENGTH_PORTION = 0.5  # official inference_chunk.sh


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def make_even(value):
    value = int(round(value))
    return value if value % 2 == 0 else value + 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", required=True)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--report", required=True)
    ns = parser.parse_args()

    snapshot = Path(ns.snapshot)
    sys.path.insert(0, str(snapshot))
    os.chdir(snapshot)  # the model package resolves its own files relative to the snapshot

    import numpy as np
    import soundfile as sf
    import torch
    import torch.nn as nn
    from models.generator_SEMamba_time_d4 import SEMamba
    from models.stfts import mag_phase_istft, mag_phase_stft
    from utils.util import load_config, pad_or_trim_to_match

    if not torch.cuda.is_available():
        raise SystemExit("no CUDA device")
    device = torch.device("cuda")
    relu = nn.ReLU()
    cfg = load_config(str(snapshot / RECIPE))
    n_fft, hop_size, win_size = cfg["stft_cfg"]["n_fft"], cfg["stft_cfg"]["hop_size"], cfg["stft_cfg"]["win_size"]
    compress_factor = cfg["model_cfg"]["compress_factor"]
    sampling_rate = cfg["stft_cfg"]["sampling_rate"]
    started = time.time()
    model = SEMamba.from_pretrained(str(snapshot), cfg=cfg).to(device)
    model.eval()

    results = []
    with torch.no_grad():
        for job in json.loads(Path(ns.jobs).read_text()):
            path_in, path_out = Path(job["input"]), Path(job["output"])
            done = path_out.with_name(path_out.name + ".done")
            if done.is_file() and path_out.is_file() and done.read_text().strip() == sha256(path_out):
                results.append({"output": path_out.name, "skipped": "done"})
                continue
            audio, noisy_sr = sf.read(str(path_in), dtype="float32", always_2d=True)
            if audio.shape[1] != 1:
                raise SystemExit(f"{path_in.name}: expected mono input")
            gpu_start = time.time()
            Noisy_wav = torch.FloatTensor(audio.T.copy()).to(device)  # [1, T]
            n_fft_scaled = make_even(n_fft * noisy_sr // sampling_rate)
            hop_size_scaled = make_even(hop_size * noisy_sr // sampling_rate)
            win_size_scaled = make_even(win_size * noisy_sr // sampling_rate)

            # --- official chunk loop (inference_chunk.py), unchanged in substance ---
            chunk_size = int(CHUNK_SIZE_IN_SECONDS * noisy_sr)
            hop_length = int(HOP_LENGTH_PORTION * chunk_size)
            window = torch.clamp(torch.hann_window(chunk_size).to(device), min=1e-7)
            audio_enhanced = torch.zeros_like(Noisy_wav).to(device)
            window_sum = torch.zeros_like(Noisy_wav).to(device)
            num_chunks = max(1, math.ceil((Noisy_wav.shape[1] - chunk_size) / hop_length) + 1)
            for c in range(Noisy_wav.shape[0]):
                noisy_wav = Noisy_wav[c : c + 1, :]
                for i in range(num_chunks):
                    if i < num_chunks - 1:
                        noisy_wav_chunk = noisy_wav[:, i * hop_length : i * hop_length + chunk_size]
                    else:
                        noisy_wav_chunk = noisy_wav[:, -chunk_size:]
                    noisy_mag, noisy_pha, _ = mag_phase_stft(
                        noisy_wav_chunk, n_fft=n_fft_scaled, hop_size=hop_size_scaled, win_size=win_size_scaled,
                        compress_factor=compress_factor, center=True, addeps=False,
                    )
                    amp_g, pha_g, _ = model(noisy_mag, noisy_pha)
                    mag = torch.expm1(relu(amp_g))
                    zero_portion = torch.sum(mag == 0, 1) / mag.shape[1]
                    amp_g[:, :, (zero_portion > 0.5)[0]] = 0
                    audio_g = mag_phase_istft(amp_g, pha_g, n_fft_scaled, hop_size_scaled, win_size_scaled, compress_factor)
                    audio_g = pad_or_trim_to_match(noisy_wav_chunk.detach(), audio_g, pad_value=1e-8)
                    if i < num_chunks - 1:
                        audio_enhanced[c : c + 1, i * hop_length : i * hop_length + chunk_size] += audio_g * window[0 : audio_g.shape[1]]
                        window_sum[c : c + 1, i * hop_length : i * hop_length + chunk_size] += window[0 : audio_g.shape[1]]
                    else:
                        audio_enhanced[c : c + 1, -chunk_size:] += audio_g * window[0 : audio_g.shape[1]]
                        window_sum[c : c + 1, -chunk_size:] += window[0 : audio_g.shape[1]]
            audio_enhanced = audio_enhanced / window_sum
            # --- end of official loop ---
            torch.cuda.synchronize()
            gpu_seconds = time.time() - gpu_start
            enhanced = audio_enhanced[0].cpu().numpy()
            if enhanced.shape[0] != audio.shape[0]:
                raise RuntimeError("output length differs from input length")
            peak = float(np.abs(enhanced).max())
            gain = 1.0 if peak < 0.999 else 0.999 / peak
            path_out.parent.mkdir(parents=True, exist_ok=True)
            tmp = path_out.with_name(path_out.name + ".partial")
            sf.write(str(tmp), enhanced * gain, noisy_sr, format="FLAC", subtype="PCM_24")
            os.replace(tmp, path_out)
            digest = sha256(path_out)
            done.write_text(digest + "\n")
            results.append({
                "input_sha256": sha256(path_in), "input_rate": noisy_sr, "input_frames": int(audio.shape[0]),
                "output": path_out.name, "output_sha256": digest, "output_rate": noisy_sr,
                "output_frames": int(enhanced.shape[0]), "chunks": num_chunks, "peak": round(peak, 5),
                "static_gain": round(gain, 6), "gpu_seconds": round(gpu_seconds, 1),
            })
            print(f"reuse: {path_out.name} {enhanced.shape[0]} frames, {num_chunks} chunks, {gpu_seconds:.1f} s", flush=True)

    from importlib.metadata import version

    report = {
        "model": "nvidia/NVIDIA-NemotronLabs-RE-USE-laughter",
        "snapshot": snapshot.name,
        "parameters": {"recipe": RECIPE, "chunk_size_in_seconds": CHUNK_SIZE_IN_SECONDS,
                       "hop_length_portion": HOP_LENGTH_PORTION, "bwe": None,
                       "stitching": "official Hann overlap-add at fixed positions, last chunk right-aligned"},
        "versions": {"torch": torch.__version__, "cuda": torch.version.cuda, "mamba_ssm": version("mamba_ssm"),
                     "causal_conv1d": version("causal_conv1d"), "python": sys.version.split()[0]},
        "device": torch.cuda.get_device_name(0), "results": results, "wall_seconds": round(time.time() - started, 1),
    }
    Path(ns.report).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
