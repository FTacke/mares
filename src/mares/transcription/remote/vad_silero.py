"""Silero VAD over a whole interview (speech evidence for the ASR completeness check, ADR-0036).

Runs on a MaRC3a node in the image of the ASR stage and uses the Silero VAD (ONNX) that
faster-whisper ships (``faster_whisper.vad``) -- no further model, nothing downloaded. Parameters
are set for detection, not for cutting audio: short pauses split speech, little padding. The audio
is not changed and nothing is removed; only speech intervals (seconds) are written.

Usage: python vad_silero.py --jobs jobs.json --report report.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

OPTIONS = {"threshold": 0.5, "min_speech_duration_ms": 100, "min_silence_duration_ms": 300, "speech_pad_ms": 100}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", required=True)
    parser.add_argument("--report", required=True)
    ns = parser.parse_args()

    import faster_whisper
    import soundfile as sf
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    started = time.time()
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
        t0 = time.time()
        stamps = get_speech_timestamps(audio[:, 0], VadOptions(**OPTIONS))
        speech = [[round(s["start"] / rate, 3), round(s["end"] / rate, 3)] for s in stamps]
        doc = {"schema": "mares-vad/v1", "method": "silero (faster_whisper.vad)", "options": OPTIONS,
               "versions": {"faster_whisper": faster_whisper.__version__, "python": sys.version.split()[0]},
               "audio": {"sha256": sha256(path_in), "sample_rate": rate, "samples": int(audio.shape[0])},
               "seconds": round(time.time() - t0, 1), "speech": speech}
        tmp = path_out.with_name(path_out.name + ".partial")
        tmp.write_text(json.dumps(doc), encoding="utf-8")
        os.replace(tmp, path_out)
        digest = sha256(path_out)
        done.write_text(digest + "\n")
        total = sum(b - a for a, b in speech)
        print(f"vad: {path_out.name} {len(speech)} intervals, {total:.0f} s speech", flush=True)
        results.append({"output": path_out.name, "output_sha256": digest, "intervals": len(speech), "speech_seconds": round(total, 1)})
    Path(ns.report).write_text(json.dumps({"options": OPTIONS, "results": results, "wall_seconds": round(time.time() - started, 1)}, indent=2))


if __name__ == "__main__":
    main()
