"""faster-whisper large-v3-turbo, configured as CORAPAN's frozen self-hosted ASR (D187).

Runs on a MaRC3a GPU node inside the ``corapan-gpu-2026-09-10.sif`` image (faster-whisper 1.1.1,
CTranslate2 4.8.x, CUDA 12.8), offline, from the pinned snapshot
``mobiuslabsgmbh/faster-whisper-large-v3-turbo@0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf``.
Stand-alone: imports nothing from MARES.

Decoding is exactly CORAPAN ``corapan-kisski-selfhosted-asr/v2``: ``transcribe()`` receives only
``language="es"``, ``beam_size=3``, ``word_timestamps=True``, ``vad_filter=False``; everything else
(temperature fallback, ``condition_on_previous_text``, thresholds) is the library default; no
prompt, no hotwords. FP16 on CUDA. Input: 16 kHz mono FLAC, read once with soundfile; anything else
is refused (no resampling here). The decode seed follows CORAPAN's rule so a re-run is
comparable.

Usage: python transcribe_whisper.py --jobs jobs.json --model <snapshot dir> --report report.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

DECODE = {"language": "es", "beam_size": 3, "word_timestamps": True, "vad_filter": False}
MODEL = {"repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
         "model_bin_sha256": "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"}
COMPUTE = {"device": "cuda", "compute_type": "float16"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def seed_for(key: str, attempt: int = 1) -> int:
    return int.from_bytes(hashlib.sha256(f"corapan-asr-decode-seed/v1|{key}|attempt={attempt}".encode()).digest()[:4], "big") & 0x7FFFFFFF


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--report", required=True)
    ns = parser.parse_args()

    # torch first: it loads the CUDA libraries its wheels ship (libcublas.so.12 among them), which
    # CTranslate2 then finds. The decoding configuration is unaffected.
    import torch  # noqa: F401
    import ctranslate2
    import faster_whisper
    import numpy as np
    import soundfile as sf
    from faster_whisper import WhisperModel

    model_dir = Path(ns.model)
    if sha256(model_dir / "model.bin") != MODEL["model_bin_sha256"]:
        print("model.bin does not match the pinned sha256", file=sys.stderr)
        raise SystemExit(2)
    started = time.time()
    model = WhisperModel(str(model_dir), **COMPUTE)
    load_seconds = time.time() - started
    results = []
    for job in json.loads(Path(ns.jobs).read_text()):
        path_in, path_out = Path(job["input"]), Path(job["output"])
        done = path_out.with_name(path_out.name + ".done")
        if done.is_file() and path_out.is_file() and done.read_text().strip() == sha256(path_out):
            results.append({"output": path_out.name, "skipped": "done"})
            continue
        audio, rate = sf.read(str(path_in), dtype="float32", always_2d=True)
        if rate != 16000 or audio.shape[1] != 1:
            raise SystemExit(f"{path_in.name}: expected 16 kHz mono, got {rate} Hz x {audio.shape[1]}")
        samples = audio[:, 0]
        input_sha = sha256(path_in)
        seed = seed_for(job.get("key", input_sha))
        ctranslate2.set_random_seed(seed)
        t0 = time.time()
        segments, info = model.transcribe(samples, **DECODE)
        out_segments = []
        for seg in segments:
            out_segments.append({
                "id": seg.id, "start": round(seg.start, 3), "end": round(seg.end, 3), "text": seg.text,
                "avg_logprob": round(seg.avg_logprob, 6), "no_speech_prob": round(seg.no_speech_prob, 6),
                "compression_ratio": round(seg.compression_ratio, 6), "temperature": seg.temperature,
                "words": [{"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word,
                           "probability": round(w.probability, 6)} for w in (seg.words or [])],
            })
        decode_seconds = time.time() - t0
        doc = {
            "schema": "mares-asr-whisper/v1",
            "model": MODEL, "compute": COMPUTE, "decode": DECODE, "seed": seed,
            "versions": {"faster_whisper": faster_whisper.__version__, "ctranslate2": ctranslate2.__version__,
                         "python": sys.version.split()[0]},
            "audio": {"sha256": input_sha, "sample_rate": rate, "samples": int(len(samples)), "duration": round(len(samples) / rate, 3)},
            "info": {"language": info.language, "language_probability": round(info.language_probability, 4),
                     "duration": round(info.duration, 3)},
            "decode_seconds": round(decode_seconds, 1),
            "segments": out_segments,
        }
        tmp = path_out.with_name(path_out.name + ".partial")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path_out)
        digest = sha256(path_out)
        done.write_text(digest + "\n")
        n_words = sum(len(s["words"]) for s in out_segments)
        # Counts only: no text goes to the job log.
        print(f"asr: {path_out.name} {len(out_segments)} segments, {n_words} words, {decode_seconds:.1f} s", flush=True)
        results.append({"output": path_out.name, "output_sha256": digest, "segments": len(out_segments),
                        "words": n_words, "decode_seconds": round(decode_seconds, 1)})
    report = {"model": MODEL, "compute": COMPUTE, "decode": DECODE, "load_seconds": round(load_seconds, 1),
              "results": results, "wall_seconds": round(time.time() - started, 1)}
    try:
        import torch

        report["device"] = torch.cuda.get_device_name(0)
    except Exception:  # torch is not required for decoding
        report["device"] = os.environ.get("CUDA_VISIBLE_DEVICES", "cuda")
    Path(ns.report).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
