"""Targeted re-decoding of short passages with faster-whisper (MARES ASR repair, ADR-0036).

Runs on a MaRC3a GPU node in the same image and from the same pinned snapshot as
``transcribe_whisper.py``. Stand-alone: imports nothing from MARES.

Each job names one 16 kHz mono FLAC of an interview and a list of *clips* (start/end in seconds
on the interview's time base). Every clip is cut from the decoded samples and transcribed on its
own -- at most one 30 s Whisper window, so the long-form seek that can drop the rest of a window
does not apply. Decoding: the regular profile (``language="es"``, ``beam_size=3``,
``word_timestamps=True``, ``vad_filter=False``) plus ``condition_on_previous_text=False``, so no
text of a neighbouring passage steers the result. Times are written both local to the clip and
absolute (clip start added); nothing is resampled.

The model directory, its pinned sha256 and the decoding options come from the job file, so the
same script serves large-v3-turbo and, if a fallback is ever needed, large-v3.

Usage: python redecode_whisper.py --jobs jobs.json --report report.json --model <snapshot dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def seed_for(key: str) -> int:
    return int.from_bytes(hashlib.sha256(f"mares-asr-repair-seed/v1|{key}".encode()).digest()[:4], "big") & 0x7FFFFFFF


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--report", required=True)
    ns = parser.parse_args()

    import torch  # noqa: F401  (loads the CUDA libraries CTranslate2 needs)
    import ctranslate2
    import faster_whisper
    import soundfile as sf
    from faster_whisper import WhisperModel

    jobs = json.loads(Path(ns.jobs).read_text())
    model_dir = Path(ns.model)
    pinned = {j["model"]["model_bin_sha256"] for j in jobs}
    if len(pinned) != 1 or sha256(model_dir / "model.bin") != pinned.pop():
        print("model.bin does not match the pinned sha256", file=sys.stderr)
        raise SystemExit(2)
    started = time.time()
    model = WhisperModel(str(model_dir), device="cuda", compute_type="float16")
    load_seconds = time.time() - started
    results = []
    for job in jobs:
        path_in, path_out = Path(job["input"]), Path(job["output"])
        done = path_out.with_name(path_out.name + ".done")
        if done.is_file() and path_out.is_file() and done.read_text().strip() == sha256(path_out):
            results.append({"output": path_out.name, "skipped": "done"})
            continue
        audio, rate = sf.read(str(path_in), dtype="float32", always_2d=True)
        if rate != 16000 or audio.shape[1] != 1:
            raise SystemExit(f"{path_in.name}: expected 16 kHz mono, got {rate} Hz x {audio.shape[1]}")
        samples = audio[:, 0]
        decode = dict(job["decode"])
        clips_out = []
        t0 = time.time()
        for clip in job["clips"]:
            a, b = int(round(clip["start"] * rate)), int(round(clip["end"] * rate))
            piece = samples[max(0, a):min(len(samples), b)]
            seed = seed_for(f"{job['key']}|{clip['id']}|{job['config_id']}")
            ctranslate2.set_random_seed(seed)
            segments, info = model.transcribe(piece, **decode)
            offset = max(0, a) / rate
            segs = []
            for seg in segments:
                segs.append({
                    "start": round(seg.start + offset, 3), "end": round(seg.end + offset, 3),
                    "local_start": round(seg.start, 3), "local_end": round(seg.end, 3), "text": seg.text,
                    "avg_logprob": round(seg.avg_logprob, 6), "no_speech_prob": round(seg.no_speech_prob, 6),
                    "compression_ratio": round(seg.compression_ratio, 6), "temperature": seg.temperature,
                    "words": [{"start": round(w.start + offset, 3), "end": round(w.end + offset, 3),
                               "local_start": round(w.start, 3), "local_end": round(w.end, 3), "word": w.word,
                               "probability": round(w.probability, 6)} for w in (seg.words or [])],
                })
            clips_out.append({"id": clip["id"], "start": round(offset, 3), "end": round(offset + len(piece) / rate, 3),
                              "seed": seed, "language_probability": round(info.language_probability, 4), "segments": segs})
        doc = {
            "schema": "mares-asr-repair/v1", "config_id": job["config_id"], "model": job["model"],
            "compute": {"device": "cuda", "compute_type": "float16"}, "decode": decode,
            "versions": {"faster_whisper": faster_whisper.__version__, "ctranslate2": ctranslate2.__version__,
                         "python": sys.version.split()[0]},
            "audio": {"sha256": sha256(path_in), "sample_rate": rate, "samples": int(len(samples))},
            "decode_seconds": round(time.time() - t0, 1), "clips": clips_out,
        }
        tmp = path_out.with_name(path_out.name + ".partial")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path_out)
        digest = sha256(path_out)
        done.write_text(digest + "\n")
        n_words = sum(len(s["words"]) for c in clips_out for s in c["segments"])
        print(f"repair: {path_out.name} {len(clips_out)} clips, {n_words} words, {doc['decode_seconds']:.1f} s", flush=True)  # counts only
        results.append({"output": path_out.name, "output_sha256": digest, "clips": len(clips_out), "words": n_words,
                        "decode_seconds": doc["decode_seconds"]})
    report = {"load_seconds": round(load_seconds, 1), "results": results, "wall_seconds": round(time.time() - started, 1)}
    try:
        import torch

        report["device"] = torch.cuda.get_device_name(0)
    except Exception:
        report["device"] = os.environ.get("CUDA_VISIBLE_DEVICES", "cuda")
    Path(ns.report).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
