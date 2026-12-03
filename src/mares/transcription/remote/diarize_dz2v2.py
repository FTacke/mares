"""DiariZen DZ2V2 FB060/PF020 diarization of one or more recordings on a GPU node (MaRC3a, Apptainer).

Self-contained on purpose: this file is copied to the cluster alone and runs in the pinned ``dz2``
environment of CORAPAN (python 3.10, torch 2.1.1+cu121, numpy 1.26.4, scipy 1.15.3, pyannote.core 5.0.0,
DiariZen @ 844f5555 with its vendored pyannote-audio 3.1.1 fork). It imports nothing from ``mares``.

It reproduces CORAPAN's production profile ``DIARIZEN_DZ2V2_FB060_PF020`` (CORAPAN commit
d217cdde77be8bf7392261128a196b293e2b59a4) in one process:

1. pin check BEFORE any inference: sha256 of every pinned model file and ``refs/main`` of both HF
   snapshots (CORAPAN ``config/diarization_providers/diarizen_dz2v2_fb060_pf020_v1.json``); a
   mismatch exits with code 2 and nothing is inferred;
2. the DZ2-v1 GPU pass exactly as CORAPAN ``scripts/hpc/diar_eval_v1_run_dz2.py`` (sha256 fbc7df8f...)
   runs it: ``DiariZenPipeline.from_pretrained`` offline, config.toml unchanged, FP32, the lossless
   16 kHz PCM_16 WAV re-encode of the decoded FLAC, and the pipeline's ``speaker_count``,
   ``get_embeddings``, ``clustering`` and ``reconstruct`` wrapped to RECORD their results;
3. the frozen post-processing FB060_PF020 on CPU, exactly as CORAPAN
   ``scripts/hpc/diarizen_production_replay_v1.py`` applies ``scripts/dz2v2_replay_core.py``
   (sha256 494f383f15d264708e2153c28b70659b652db3109b0c19bde6f89534d10bf319): VBx re-clustering of the
   recorded embeddings with Fb 0.6 and the presence floor 0.2 on the speaker count; the replay reads the
   same float32 arrays CORAPAN stores in ``evidence.npz``;
4. the projection CORAPAN's production foundation applies (``production_foundation.py`` with
   ``neutral_foundation.normalize_segments`` / ``canonical_speaker_labels``): seconds -> integer ms
   (``int(round(x * 1000))``), rows clipped to [0, ceil(samples * 1000 / 16000)] ms, same-speaker
   overlapping or abutting rows merged (both views), labels ``SPEAKER_NN`` by first onset (regular
   view first, then exclusive; ties by native label). Output times are those ms / 1000.

    python diarize_dz2v2.py --input X.flac --output X.diarization.json --evidence X.evidence.npz --hub HUB
    python diarize_dz2v2.py --jobs jobs.json --hub HUB      # [{"input":..., "output":..., "evidence":...,
                                                            #   "sha256": optional expected input sha256}]

Outputs are written atomically (tmp + rename); ``<output>.done`` (written last) holds the sha256 of the
output JSON. A recording whose ``.done`` matches its output is skipped (resume). Exit codes: 0 all done,
2 pin mismatch (no inference), 3 at least one recording failed (the others are still processed),
4 usage error. Log lines name recordings only by job index, never by file name.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

# offline before anything can import huggingface_hub
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["HF_DATASETS_OFFLINE"] = "1"

import numpy as np  # noqa: E402

SCHEMA = "mares-diarization/v1"
PROFILE = "DIARIZEN_DZ2V2_FB060_PF020"
SAMPLE_RATE = 16000

# --- pins (CORAPAN config/diarization_providers/diarizen_dz2v2_fb060_pf020_v1.json, sha256 of that file
# --- not bound here; values copied verbatim) -------------------------------------------------------------
SEGMENTATION = {
    "repo": "BUT-FIT/diarizen-wavlm-large-s80-md-v2",
    "revision": "027b3e221b9d81dce2be794084f1dbd3ba2da403",
    "files_sha256": {
        "config.toml": "6eb3dab9c3892efc4a271ef5f88b5453e6e96789961084a15e88ca352de98503",
        "pytorch_model.bin": "689a10f0cbde6345b4bf9b1670cf3196488634b34e5b07bea0fe40d508e1196b",
        "plda/plda.npz": "9b77bcd840692710dd3496f62ecfeed8d8e5f002fd991b785079b244eab7d255",
        "plda/xvec_transform.npz": "325f1ce8e48f7e55e9c8aa47e05d2766b7c48c4b25b8de8dd751e7a4cc5fbe8f",
        "plda/LICENSE": "8ba6f549e4e75f193576ab72b1ecea62d4f9ac557d7cdb4bf968efafcad77931",
    },
}
EMBEDDING = {
    "repo": "pyannote/wespeaker-voxceleb-resnet34-LM",
    "revision": "837717ddb9ff5507820346191109dc79c958d614",
    "files_sha256": {
        "pytorch_model.bin": "366edf44f4c80889a3eb7a9d7bdf02c4aede3127f7dd15e274dcdb826b143c56",
        "config.yaml": "6ff718cff3c5d7a4493537ab7f4780cad7e3d32453f59099b4076aefa07a9974",
    },
}
DIARIZEN_COMMIT = "844f5555b0a98acd0931511fc641a8c5b8ba92c7"
CORAPAN_COMMIT = "d217cdde77be8bf7392261128a196b293e2b59a4"
CORAPAN_REPLAY_CORE_SHA256 = "494f383f15d264708e2153c28b70659b652db3109b0c19bde6f89534d10bf319"
CORAPAN_RUNNER_SHA256 = "fbc7df8fd43ad2c22b26d7da5bac10273fd130e611f2c8601f63c9834a5f0da7"
# CORAPAN config/dz2v2_variants_round2.json, entry FB060_PF020 (all other fields: Variant defaults)
VARIANT_FIELDS = {"name": "FB060_PF020", "Fb": 0.6, "count_rule": "presence_floor", "count_vote": 0.2}
RECLUSTER = True
BINARIZE = {"onset": 0.5, "offset": 0.5, "min_duration_on": 0.0, "min_duration_off": 0.0}
VBX_INIT_SMOOTHING = 7.0


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot_dir(hub: Path, pin: dict) -> Path:
    return hub / ("models--" + pin["repo"].replace("/", "--")) / "snapshots" / pin["revision"]


def pin_problems(hub: Path) -> list[str]:
    """Every pinned file must hash to its pin and refs/main must name the pinned revision (the
    pipeline loads ``main`` offline, so another ref would load another snapshot)."""
    problems = []
    for pin in (SEGMENTATION, EMBEDDING):
        snap = snapshot_dir(hub, pin)
        for rel, want in pin["files_sha256"].items():
            path = snap / rel
            got = sha256_file(path) if path.is_file() else "MISSING"
            if got != want:
                problems.append(f"{pin['repo']}@{pin['revision'][:8]}/{rel}: sha256 {got[:12]} != pinned {want[:12]}")
        ref = snap.parent.parent / "refs" / "main"
        got_ref = ref.read_text(encoding="utf-8").strip() if ref.is_file() else "MISSING"
        if got_ref != pin["revision"]:
            problems.append(f"{pin['repo']}: refs/main {got_ref[:12]} != pinned revision {pin['revision'][:12]}")
    return problems


# ==========================================================================================================
# Port of CORAPAN scripts/dz2v2_replay_core.py (sha256 494f383f15d264708e2153c28b70659b652db3109b0c19bde6f89534d10bf319,
# commit d217cdde77be8bf7392261128a196b293e2b59a4), itself a port of DiariZen @ 844f5555 (MIT, (c) 2024 BUT Speech@FIT),
# its vendored pyannote-audio 3.1.1 fork (MIT, (c) 2020 CNRS) and diarizen.clustering.VBx (Apache-2.0, Brno University
# of Technology). Function bodies are copied unchanged. Left out because the profile does not use them: the "vote_ge"
# count rule (speaker_count_vote), the "soft_local_tau" variant branch, Bundle / load_bundle (the arrays are passed in
# memory instead of being read from a CORAPAN native bundle directory).
# ==========================================================================================================

from pyannote.core import SlidingWindow, SlidingWindowFeature  # noqa: E402
from scipy.cluster.hierarchy import fcluster, linkage  # noqa: E402
from scipy.linalg import eigh  # noqa: E402
from scipy.optimize import linear_sum_assignment  # noqa: E402
from scipy.spatial.distance import cdist  # noqa: E402
from scipy.special import logsumexp, softmax  # noqa: E402


@dataclass(frozen=True)
class Variant:
    name: str = "DZ2_V1_REPLAY"
    ahc_threshold: float = 0.6
    Fa: float = 0.07
    Fb: float = 0.8
    lda_dim: int = 128
    max_iters: int = 20
    min_frames_ratio: float = 0.1
    count_rule: str = "round_mean"
    count_vote: float = 0.5
    max_speakers: int = 20
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


def aggregate(scores: SlidingWindowFeature, frames: SlidingWindow, warm_up=(0.0, 0.0), epsilon=1e-12, hamming=False,
              missing=np.nan, skip_average=False) -> SlidingWindowFeature:
    num_chunks, num_frames_per_chunk, num_classes = scores.data.shape
    chunks = scores.sliding_window
    frames = SlidingWindow(start=chunks.start, duration=frames.duration, step=frames.step)
    masks = 1 - np.isnan(scores)
    scores.data = np.nan_to_num(scores.data, copy=True, nan=0.0)
    hamming_window = np.hamming(num_frames_per_chunk).reshape(-1, 1) if hamming else np.ones((num_frames_per_chunk, 1))
    warm_up_window = np.ones((num_frames_per_chunk, 1))
    warm_up_left = round(warm_up[0] / scores.sliding_window.duration * num_frames_per_chunk)
    warm_up_window[:warm_up_left] = epsilon
    warm_up_right = round(warm_up[1] / scores.sliding_window.duration * num_frames_per_chunk)
    warm_up_window[num_frames_per_chunk - warm_up_right:] = epsilon
    num_frames = frames.closest_frame(scores.sliding_window.start + scores.sliding_window.duration
                                      + (num_chunks - 1) * scores.sliding_window.step + 0.5 * frames.duration) + 1
    aggregated_output = np.zeros((num_frames, num_classes), dtype=np.float32)
    overlapping_chunk_count = np.zeros((num_frames, num_classes), dtype=np.float32)
    aggregated_mask = np.zeros((num_frames, num_classes), dtype=np.float32)
    for (chunk, score), (_, mask) in zip(scores, masks):
        start_frame = frames.closest_frame(chunk.start + 0.5 * frames.duration)
        aggregated_output[start_frame:start_frame + num_frames_per_chunk] += score * mask * hamming_window * warm_up_window
        overlapping_chunk_count[start_frame:start_frame + num_frames_per_chunk] += mask * hamming_window * warm_up_window
        aggregated_mask[start_frame:start_frame + num_frames_per_chunk] = np.maximum(
            aggregated_mask[start_frame:start_frame + num_frames_per_chunk], mask)
    average = aggregated_output if skip_average else aggregated_output / np.maximum(overlapping_chunk_count, epsilon)
    average[aggregated_mask == 0.0] = missing
    return SlidingWindowFeature(average, frames)


def speaker_count(binarized: SlidingWindowFeature, frames: SlidingWindow) -> SlidingWindowFeature:
    """pipeline speaker_count with warm_up (0, 0) (trim is then the identity)"""
    count = aggregate(SlidingWindowFeature(np.sum(binarized.data, axis=-1, keepdims=True), binarized.sliding_window), frames,
                      hamming=False, missing=0.0, skip_average=False)
    count.data = np.rint(count.data).astype(np.uint8)
    return count


def to_diarization(segmentations: SlidingWindowFeature, count: SlidingWindowFeature):
    activations = aggregate(segmentations, count.sliding_window, hamming=False, missing=0.0, skip_average=True)
    _, num_speakers = activations.data.shape
    max_speakers_per_frame = np.max(count.data)
    if num_speakers < max_speakers_per_frame:
        activations.data = np.pad(activations.data, ((0, 0), (0, max_speakers_per_frame - num_speakers)))
    extent = activations.extent & count.extent
    activations = activations.crop(extent, return_data=False)
    count = count.crop(extent, return_data=False)
    sorted_speakers = np.argsort(-activations, axis=-1)
    binary = np.zeros_like(activations.data)
    # vectorised form of: for t: for i in range(count[t]): binary[t, sorted_speakers[t, i]] = 1
    c = np.asarray(count.data).reshape(-1)[: len(binary)].astype(np.int64)
    ranks = np.arange(binary.shape[1])[None, :]
    take = ranks < c[:, None]
    rows = np.repeat(np.arange(len(binary)), take.sum(axis=1))
    binary[rows, sorted_speakers[:len(binary)][take]] = 1.0
    return SlidingWindowFeature(binary, activations.sliding_window), activations


def reconstruct(segmentations: SlidingWindowFeature, hard_clusters: np.ndarray, count: SlidingWindowFeature):
    num_chunks, num_frames, _ = segmentations.data.shape
    num_clusters = np.max(hard_clusters) + 1
    clustered = np.nan * np.zeros((num_chunks, num_frames, num_clusters))
    for c, (cluster, (chunk, segmentation)) in enumerate(zip(hard_clusters, segmentations)):
        for k in np.unique(cluster):
            if k == -2:
                continue
            clustered[c, :, k] = np.max(segmentation[:, cluster == k], axis=1)
    return to_diarization(SlidingWindowFeature(clustered, segmentations.sliding_window), count)


def binarize(scores: SlidingWindowFeature, onset=0.5, offset=0.5) -> list[tuple[float, float, int]]:
    """utils.signal.Binarize.__call__ (pad 0, min durations 0): rows (start_s, end_s, class index)"""
    num_frames, num_classes = scores.data.shape
    frames = scores.sliding_window
    # SlidingWindow.__getitem__(i).middle = .5 * (start_i + (start_i + duration)), start_i = start + i * step
    st = frames.start + np.arange(num_frames, dtype=np.float64) * frames.step
    timestamps = 0.5 * (st + (st + frames.duration))
    out = []
    if onset == offset and np.all((scores.data == 0) | (scores.data == 1)):
        # binary scores: the state machine reduces to runs of (y > onset)
        act = scores.data > onset
        for k in range(num_classes):
            a_ = act[:, k]
            if not a_.any():
                continue
            d = np.diff(a_.astype(np.int8))
            starts = list(np.where(d == 1)[0] + 1)
            ends = list(np.where(d == -1)[0] + 1)
            if a_[0]:
                starts = [0] + starts
            for s_i, e_i in zip(starts, ends):
                out.append((float(timestamps[s_i]), float(timestamps[e_i]), k))
            if len(starts) > len(ends):
                out.append((float(timestamps[starts[-1]]), float(timestamps[-1]), k))
        return sorted(out)
    for k, k_scores in enumerate(scores.data.T):
        start = timestamps[0]
        is_active = k_scores[0] > onset
        t = timestamps[0]
        for t, y in zip(timestamps[1:], k_scores[1:]):
            if is_active:
                if y < offset:
                    out.append((float(start), float(t), k))
                    start = t
                    is_active = False
            else:
                if y > onset:
                    start = t
                    is_active = True
        if is_active:
            out.append((float(start), float(t), k))
    return sorted(out)


def _l2(x):
    return x / np.linalg.norm(x, axis=1, ord=2)[:, None] if x.ndim == 2 else x / np.linalg.norm(x)


_VBX_CACHE: dict = {}


def vbx_setup(tf_dir: Path):
    key = str(tf_dir)
    if key in _VBX_CACHE:
        return _VBX_CACHE[key]
    x = np.load(Path(tf_dir) / "xvec_transform.npz")
    mean1, mean2, lda = x["mean1"], x["mean2"], x["lda"]
    p = np.load(Path(tf_dir) / "plda.npz")
    plda_mu, plda_tr, plda_psi = p["mu"], p["tr"], p["psi"]
    W = np.linalg.inv(plda_tr.T.dot(plda_tr))
    B = np.linalg.inv((plda_tr.T / plda_psi).dot(plda_tr))
    acvar, wccn = eigh(B, W)
    plda_psi = acvar[::-1]
    plda_tr = wccn.T[::-1]
    xvec_tf = lambda v: np.sqrt(lda.shape[1]) * _l2(lda.T.dot(np.sqrt(lda.shape[0]) * _l2(v - mean1).T).T - mean2)  # noqa: E731
    plda_tf = lambda x0, lda_dim=lda.shape[1]: (x0 - plda_mu).dot(plda_tr.T)[:, :lda_dim]  # noqa: E731
    _VBX_CACHE[key] = (xvec_tf, plda_tf, plda_psi)
    return _VBX_CACHE[key]


def _vbx(X, Phi, loopProb, Fa, Fb, pi, gamma, maxIters, epsilon=1e-4):
    D = X.shape[1]
    if type(pi) is int:
        pi = np.ones(pi) / pi
    G = -0.5 * (np.sum(X ** 2, axis=1, keepdims=True) + D * np.log(2 * np.pi))
    V = np.sqrt(Phi)
    rho = X * V
    Li = []
    for ii in range(maxIters):
        invL = 1.0 / (1 + Fa / Fb * gamma.sum(axis=0, keepdims=True).T * Phi)
        alpha = Fa / Fb * invL * gamma.T.dot(rho)
        log_p_ = Fa * (rho.dot(alpha.T) - 0.5 * (invL + alpha ** 2).dot(Phi) + G)
        # loopProb <= 0 (the pipeline's value): GMM update
        eps = 1e-8
        lpi = np.log(pi + eps)
        log_p_x = logsumexp(log_p_ + lpi, axis=-1)
        log_pX_ = np.sum(log_p_x, axis=0)
        gamma = np.exp(log_p_ + lpi - log_p_x[:, None])
        pi = np.sum(gamma, axis=0)
        pi = pi / pi.sum()
        ELBO = log_pX_ + Fb * 0.5 * np.sum(np.log(invL) - invL - alpha ** 2 + 1)
        Li.append([ELBO])
        if ii > 0 and ELBO - Li[-2][0] < epsilon:
            break
    return gamma, pi


def cluster_vbx(ahc_init, fea, Phi, Fa, Fb, maxIters=20, init_smoothing=7.0):
    qinit = np.zeros((len(ahc_init), ahc_init.max() + 1))
    qinit[range(len(ahc_init)), ahc_init.astype(int)] = 1.0
    qinit = qinit if init_smoothing < 0 else softmax(qinit * init_smoothing, axis=1)
    return _vbx(fea, Phi, loopProb=0.0, Fa=Fa, Fb=Fb, pi=qinit.shape[1], gamma=qinit, maxIters=maxIters)


def filter_embeddings(embeddings, seg_data, min_frames_ratio=0.1):
    active = np.sum(seg_data, axis=1) > 0
    valid = ~np.any(np.isnan(embeddings), axis=2)
    min_frames = round(min_frames_ratio * seg_data.shape[1])

    def by_frames(mf):
        single = (np.sum(seg_data, axis=2, keepdims=True) == 1)
        return np.sum(seg_data * single, axis=1) >= mf
    chunk_idx, speaker_idx = np.where(active * valid * by_frames(min_frames))
    if len(chunk_idx) < 2:
        chunk_idx, speaker_idx = np.where(active * valid * by_frames(0))
    return embeddings[chunk_idx, speaker_idx], chunk_idx, speaker_idx


def constrained_argmax(soft):
    soft = np.nan_to_num(soft, nan=np.nanmin(soft))
    num_chunks, num_speakers, _ = soft.shape
    hard = -2 * np.ones((num_chunks, num_speakers), dtype=np.int8)
    for c, cost in enumerate(soft):
        speakers, clusters = linear_sum_assignment(cost, maximize=True)
        for s, k in zip(speakers, clusters):
            hard[c, s] = k
    return hard


def vbx_clustering(embeddings: np.ndarray, seg_data: np.ndarray, v: Variant, plda_dir: Path):
    train, _, _ = filter_embeddings(embeddings, seg_data, v.min_frames_ratio)
    if train.shape[0] < 2:
        num_chunks, num_speakers, _ = embeddings.shape
        return np.zeros((num_chunks, num_speakers), dtype=np.int8), np.ones((num_chunks, num_speakers, 1)), np.mean(train, axis=0, keepdims=True)
    normed = train / np.linalg.norm(train, axis=1, keepdims=True)
    dendrogram = linkage(normed, method="centroid", metric="euclidean")
    ahc = fcluster(dendrogram, v.ahc_threshold, criterion="distance") - 1
    _, ahc = np.unique(ahc, return_inverse=True)
    x_tf, plda_tf, plda_psi = vbx_setup(plda_dir)
    fea = plda_tf(x_tf(train), lda_dim=v.lda_dim)
    Phi = plda_psi[:v.lda_dim]
    q, sp = cluster_vbx(ahc, fea, Phi, Fa=v.Fa, Fb=v.Fb, maxIters=v.max_iters)
    num_chunks, num_speakers, dim = embeddings.shape
    centroids = q[:, sp > 1e-7].T @ train.reshape(-1, dim)
    e2k = cdist(embeddings.reshape(num_chunks * num_speakers, dim), centroids, metric="cosine").reshape(num_chunks, num_speakers, -1)
    soft = 2 - e2k
    hard = constrained_argmax(soft)
    _, hard = np.unique(hard, return_inverse=True)
    hard = hard.reshape(num_chunks, num_speakers)
    return hard, soft, centroids


def run_variant(ev: dict, chunks: SlidingWindow, frames: SlidingWindow, v: Variant, plda_dir: Path, *,
                recluster: bool = True) -> dict:
    """CORAPAN ``run_variant(b, v, plda_dir, recluster)`` with ``b.ev`` / ``b.chunks`` / ``b.frames`` passed directly;
    the soft_local_tau and vote_ge branches are left out (not part of this profile)."""
    seg_data = ev["segmentations"].astype(np.float64)
    seg_cluster_input = seg_data          # clustering always sees the pipeline's segmentation
    if v.extra.get("soft_local_tau") is not None:
        raise ValueError("soft_local_tau is not supported by this port")
    if v.count_rule == "round_mean":
        count = speaker_count(SlidingWindowFeature(seg_data.copy(), chunks), frames)
    elif v.count_rule == "presence_floor":
        # pipeline count, plus: a frame where >= count_vote of the overlapping chunks hear ANY local speaker counts at least 1
        count = speaker_count(SlidingWindowFeature(seg_data.copy(), chunks), frames)
        anyact = (seg_data.max(axis=2) > 0).astype(np.float64)[..., None]
        share = aggregate(SlidingWindowFeature(anyact, chunks), frames, missing=0.0, skip_average=False)
        n = min(len(share.data), len(count.data))
        floor = (share.data[:n, 0] >= v.count_vote - 1e-9) & (count.data[:n, 0] == 0)
        count.data[:n, 0][floor] = 1
    else:
        raise ValueError(v.count_rule)
    if recluster:
        hard, _, _ = vbx_clustering(ev["embeddings"].astype(np.float32), seg_cluster_input, v, plda_dir)
        hard = hard.astype(np.int64)
    else:
        hard = ev["hard_clusters"].astype(np.int64)
    count.data = np.minimum(count.data, v.max_speakers).astype(np.int8)
    inactive = np.sum(seg_cluster_input, axis=1) == 0
    hard = hard.copy()
    hard[inactive] = -2
    disc, act = reconstruct(SlidingWindowFeature(seg_data.copy(), chunks), hard, count)
    c1 = SlidingWindowFeature(np.minimum(count.data, 1).astype(np.int8), count.sliding_window)
    exc, _ = reconstruct(SlidingWindowFeature(seg_data.copy(), chunks), hard, c1)
    return {"hard": hard, "count": count, "discrete": disc, "activations": act, "exclusive_discrete": exc,
            "regular": binarize(disc), "exclusive": binarize(exc)}


# ==========================================================================================================
# Projection: CORAPAN src/corapan_playground/diarization/neutral_foundation.py (seconds_to_ms, normalize_segments,
# canonical_speaker_labels) as production_foundation.build_production_foundation applies it to the replay rows.
# ==========================================================================================================

def seconds_to_ms(value: float) -> int:
    if not math.isfinite(float(value)):
        raise ValueError(f"non-finite time {value!r}")
    return int(round(float(value) * 1000))


def normalize_segments(rows, *, covered_end_ms: int) -> list[tuple[int, int, str]]:
    """Clip to [0, covered_end_ms], drop empty rows, merge overlapping or abutting rows of the same speaker."""
    kept = []
    for start, end, speaker in rows:
        start, end, speaker = int(start), int(end), str(speaker)
        if start < 0:
            start = 0
        if end > covered_end_ms:
            if start >= covered_end_ms:
                continue
            end = covered_end_ms
        if end <= start:
            continue
        kept.append((start, end, speaker))
    by_speaker: dict = {}
    for start, end, speaker in sorted(kept, key=lambda r: (r[2], r[0], r[1])):
        spans = by_speaker.setdefault(speaker, [])
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], end))
        else:
            spans.append((start, end))
    kept = [(s, e, spk) for spk, spans in by_speaker.items() for s, e in spans]
    kept.sort(key=lambda r: (r[0], r[1], r[2]))
    return kept


def canonical_speaker_labels(regular, exclusive=()) -> dict:
    """Native label -> SPEAKER_NN, numbered by first onset in the regular view (then exclusive), ties by label."""
    first: dict = {}
    for view_rank, rows in ((0, regular), (1, exclusive)):
        for start, _end, speaker in rows:
            key = (view_rank, int(start))
            if speaker not in first or key < first[speaker]:
                first[speaker] = key
    ordered = sorted(first, key=lambda spk: (first[spk], spk))
    width = max(2, len(str(max(0, len(ordered) - 1))))
    return {spk: f"SPEAKER_{index:0{width}d}" for index, spk in enumerate(ordered)}


def project(replay: dict, samples: int) -> tuple[list, list, list]:
    covered_end_ms = math.ceil(samples * 1000 / SAMPLE_RATE)
    regular = normalize_segments([(seconds_to_ms(a), seconds_to_ms(b), str(k)) for a, b, k in replay["regular"]],
                                 covered_end_ms=covered_end_ms)
    exclusive = normalize_segments([(seconds_to_ms(a), seconds_to_ms(b), str(k)) for a, b, k in replay["exclusive"]],
                                   covered_end_ms=covered_end_ms)
    labels = canonical_speaker_labels(regular, exclusive)
    as_s = lambda rows: [[round(s / 1000.0, 3), round(e / 1000.0, 3), labels[k]] for s, e, k in rows]  # noqa: E731
    return sorted(labels.values()), as_s(regular), as_s(exclusive)


# ==========================================================================================================
# GPU pass (CORAPAN scripts/hpc/diar_eval_v1_run_dz2.py + diar_eval_v1_common.decode_lossless)
# ==========================================================================================================

def decode_lossless(path: Path):
    import soundfile as sf

    info = sf.info(str(path))
    if info.samplerate != SAMPLE_RATE or info.channels != 1:
        raise ValueError(f"input is not 16 kHz mono ({info.samplerate} Hz, {info.channels} ch)")
    if info.subtype != "PCM_16":
        raise ValueError(f"input is not 16-bit PCM ({info.subtype})")
    pcm, sr = sf.read(str(path), dtype="int16", always_2d=False)
    wave = pcm.astype(np.float32) / 32768.0
    return wave, int(len(pcm)), hashlib.md5(pcm.astype("<i2").tobytes()).hexdigest()


class GpuPass:
    def __init__(self, hub: Path):
        from diarizen.pipelines.inference import DiariZenPipeline

        self.rec: dict = {}
        pipe = DiariZenPipeline.from_pretrained(SEGMENTATION["repo"], cache_dir=str(hub))

        def wrap(name):
            original = getattr(pipe, name)

            def wrapped(*a, **k):
                t0 = time.perf_counter()
                out = original(*a, **k)
                self.rec.setdefault("timings", {})[name + "_s"] = round(time.perf_counter() - t0, 3)
                self.rec[name] = (a, k, out)
                return out
            setattr(pipe, name, wrapped)
        for name in ("speaker_count", "get_embeddings", "clustering", "reconstruct"):
            wrap(name)
        self.pipe = pipe

    def infer(self, wave: np.ndarray) -> tuple[dict, dict, dict]:
        """-> (arrays as CORAPAN stores them in evidence.npz, sliding windows, timings)"""
        import soundfile as sf

        pipe, rec = self.pipe, self.rec
        rec.clear()
        _cuda_sync()
        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory() as tmp:  # the pipeline reads a path; lossless re-encode of the verified PCM
            wav_path = str(Path(tmp) / "in.wav")
            sf.write(wav_path, (wave * 32768.0).round().astype(np.int16), SAMPLE_RATE, subtype="PCM_16")
            pipe(wav_path, sess_name="recording")
        _cuda_sync()
        t1 = time.perf_counter()
        seg_args, _, (discrete, *rest) = rec["reconstruct"]
        segmentations, hard_clusters, count = seg_args[:3]
        count1 = copy.deepcopy(count)
        count1.data = np.minimum(count1.data, 1).astype(np.int8)
        excl_discrete = pipe.__class__.reconstruct(pipe, segmentations, hard_clusters, count1)
        excl_discrete = excl_discrete[0] if isinstance(excl_discrete, tuple) else excl_discrete
        emb = rec["get_embeddings"][2]
        hard, soft, centroids = rec["clustering"][2]
        cnt = rec["speaker_count"][2]
        sw = discrete.sliding_window
        arrays = {"segmentations": np.asarray(segmentations.data, dtype=np.float32),
                  "embeddings": np.asarray(emb, dtype=np.float32), "hard_clusters": np.asarray(hard_clusters, dtype=np.int16),
                  "soft_clusters": np.asarray(soft, dtype=np.float32) if soft is not None else np.zeros(0, np.float32),
                  "centroids": np.asarray(centroids, dtype=np.float32) if centroids is not None else np.zeros(0, np.float32),
                  "count": np.asarray(cnt.data, dtype=np.int8),
                  "discrete_diarization": np.asarray(discrete.data, dtype=np.int8),
                  "exclusive_discrete_diarization": np.asarray(excl_discrete.data, dtype=np.int8)}
        if rest and hasattr(rest[0], "data"):
            arrays["reconstruct_second_output"] = np.asarray(rest[0].data, dtype=np.float32)
        seg_sw = segmentations.sliding_window
        windows = {"chunk": {"start_s": float(seg_sw.start), "duration_s": float(seg_sw.duration), "step_s": float(seg_sw.step)},
                   "count_frame": {"start_s": float(cnt.sliding_window.start), "duration_s": float(cnt.sliding_window.duration),
                                   "step_s": float(cnt.sliding_window.step)},
                   "diarization_frame": {"start_s": float(sw.start), "duration_s": float(sw.duration), "step_s": float(sw.step)}}
        timings = {"pipeline_call_s": round(t1 - t0, 3), **rec.get("timings", {})}
        return arrays, windows, timings


def _cuda_sync() -> None:
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.synchronize()
    except Exception:  # noqa: BLE001
        pass


def replay(arrays: dict, windows: dict, plda_dir: Path) -> dict:
    """CORAPAN load_bundle builds chunks with start 0.0 and frames from the stored count window; so does this."""
    chunks = SlidingWindow(start=0.0, duration=windows["chunk"]["duration_s"], step=windows["chunk"]["step_s"])
    cf = windows["count_frame"]
    frames = SlidingWindow(start=cf["start_s"], duration=cf["duration_s"], step=cf["step_s"])
    v = Variant(**VARIANT_FIELDS)
    recluster = bool(v.extra.get("recluster", RECLUSTER))
    return run_variant(arrays, chunks, frames, v, plda_dir, recluster=recluster)


# ==========================================================================================================
# driver
# ==========================================================================================================

def versions() -> dict:
    out: dict = {"python": sys.version.split()[0], "numpy": np.__version__}
    for name in ("scipy", "torch", "torchaudio", "soundfile", "pyannote.core"):
        try:
            module = __import__(name, fromlist=["__version__"])
            out[name] = getattr(module, "__version__", None)
        except Exception:  # noqa: BLE001
            out[name] = None
    from importlib import metadata
    for dist in ("diarizen", "pyannote.audio"):
        try:
            out[dist + "_dist"] = metadata.version(dist)
        except Exception:  # noqa: BLE001
            out[dist + "_dist"] = None
    out["diarizen_commit"] = _diarizen_commit()
    try:
        import torch
        out["cuda"] = torch.version.cuda
        out["cudnn"] = torch.backends.cudnn.version()
        out["allow_tf32_matmul"] = bool(torch.backends.cuda.matmul.allow_tf32)
        out["allow_tf32_cudnn"] = bool(torch.backends.cudnn.allow_tf32)
        out["gpu"] = torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
    except Exception:  # noqa: BLE001
        pass
    return out


def _diarizen_commit() -> str | None:
    """HEAD of the editable DiariZen checkout (plain file read, no git call); None if not found."""
    try:
        import diarizen
        repo = Path(diarizen.__file__).resolve().parent.parent
        head = (repo / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = repo / ".git" / head[5:]
            return ref.read_text(encoding="utf-8").strip() if ref.is_file() else None
        return head
    except Exception:  # noqa: BLE001
        return None


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def write_npz_atomic(path: Path, arrays: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    with tmp.open("wb") as handle:  # a file object: numpy does not append ".npz"
        np.savez_compressed(handle, **arrays)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def done_path(output: Path) -> Path:
    return output.with_name(output.name + ".done")


def is_done(job: dict) -> bool:
    output, done = Path(job["output"]), done_path(Path(job["output"]))
    if not (output.is_file() and done.is_file() and Path(job["evidence"]).is_file()):
        return False
    return done.read_text(encoding="utf-8").strip() == sha256_file(output)


def parameters(pipe) -> dict:
    v = Variant(**VARIANT_FIELDS)
    return {"gpu_pass": {"config_toml": "unchanged", "precision": "FP32",
                         "max_speakers_effective": getattr(pipe, "max_speakers", None),
                         "min_speakers": getattr(pipe, "min_speakers", None),
                         "input": "16 kHz mono PCM_16 WAV re-encoded losslessly from the decoded FLAC (temporary file)"},
            "post_processing": {"variant": v.as_dict(), "recluster": RECLUSTER, "vbx_init_smoothing": VBX_INIT_SMOOTHING,
                                "vbx_loop_prob": 0.0,
                                "presence_floor": v.count_vote if v.count_rule == "presence_floor" else None,
                                "binarize": dict(BINARIZE)},
            "projection": {"time_unit_internal": "ms", "rounding": "int(round(seconds * 1000)), half-to-even",
                           "clip": "[0, ceil(samples * 1000 / 16000)] ms", "merge_same_speaker": "overlapping or abutting, both views",
                           "labels": "SPEAKER_NN by first onset (regular, then exclusive; ties by native label)",
                           "exclusive_method": "NATIVE_EXCLUSIVE/v1 (reconstruct with count clipped to 1)"}}


def run_job(index: int, total: int, job: dict, gpu: GpuPass, hub: Path, base: dict) -> None:
    t_start = time.perf_counter()
    audio = Path(job["input"])
    audio_sha = sha256_file(audio)
    if job.get("sha256") and job["sha256"] != audio_sha:
        raise ValueError(f"input sha256 {audio_sha[:12]} != expected {str(job['sha256'])[:12]}")
    wave, samples, pcm_md5 = decode_lossless(audio)
    arrays, windows, gpu_timings = gpu.infer(wave)
    t_gpu = gpu_timings["pipeline_call_s"]
    t_replay0 = time.perf_counter()
    r = replay(arrays, windows, snapshot_dir(hub, SEGMENTATION) / "plda")
    replay_s = time.perf_counter() - t_replay0
    speakers, regular, exclusive = project(r, samples)
    evidence = Path(job["evidence"])
    # the recorded arrays exactly as CORAPAN stores them, plus the three sliding windows (start, duration, step) that
    # CORAPAN keeps in native.json, so the npz alone suffices for a CPU replay
    window_arrays = {"window_" + name: np.array([w["start_s"], w["duration_s"], w["step_s"]], dtype=np.float64)
                     for name, w in windows.items()}
    write_npz_atomic(evidence, {**arrays, **window_arrays})
    total_s = time.perf_counter() - t_start
    doc = {
        "schema": SCHEMA,
        "profile": PROFILE,
        "pins": {"segmentation": f"{SEGMENTATION['repo']}@{SEGMENTATION['revision']}",
                 "embedding": f"{EMBEDDING['repo']}@{EMBEDDING['revision']}",
                 "code": f"BUTSpeechFIT/DiariZen@{DIARIZEN_COMMIT}",
                 "files_sha256": {"segmentation": SEGMENTATION["files_sha256"], "embedding": EMBEDDING["files_sha256"]},
                 "origin": {"corapan_commit": CORAPAN_COMMIT, "corapan_replay_core_sha256": CORAPAN_REPLAY_CORE_SHA256,
                            "corapan_runner_sha256": CORAPAN_RUNNER_SHA256},
                 "script_sha256": base["script_sha256"]},
        "parameters": base["parameters"],
        "audio": {"sha256": audio_sha, "sample_rate": SAMPLE_RATE, "samples": samples,
                  "duration": round(samples / SAMPLE_RATE, 6), "pcm_md5": pcm_md5},
        "speakers": speakers,
        "regular": regular,
        "exclusive": exclusive,
        "replay": {"clusters": int(len(set(r["hard"].ravel().tolist()) - {-2})),
                   "hard_clusters_sha256": hashlib.sha256(np.ascontiguousarray(r["hard"].astype(np.int16)).tobytes()).hexdigest(),
                   "count_sha256": hashlib.sha256(np.ascontiguousarray(r["count"].data.astype(np.int8)).tobytes()).hexdigest(),
                   "count_frames_ge1": int((r["count"].data >= 1).sum()),
                   "native_rows": {"regular": len(r["regular"]), "exclusive": len(r["exclusive"])}},
        "evidence": {"file": evidence.name, "sha256": sha256_file(evidence), "windows": windows,
                     "arrays": {k: {"shape": list(v.shape), "dtype": str(v.dtype)}
                                for k, v in {**arrays, **window_arrays}.items()}},
        "timing": {"gpu_seconds": t_gpu, "replay_seconds": round(replay_s, 3), "total_seconds": round(total_s, 3),
                   "model_load_seconds": base["model_load_seconds"], "gpu_detail": gpu_timings},
        "versions": base["versions"],
        "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    output = Path(job["output"])
    payload = (json.dumps(doc, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    write_atomic(output, payload)
    write_atomic(done_path(output), (hashlib.sha256(payload).hexdigest() + "\n").encode("ascii"))
    print(f"[dz2v2] OK {index}/{total} {samples / SAMPLE_RATE / 3600:.2f} h gpu={t_gpu:.1f}s total={total_s:.1f}s "
          f"speakers={len(speakers)} regular={len(regular)} exclusive={len(exclusive)}", flush=True)


def load_jobs(args) -> list[dict]:
    if args.jobs:
        jobs = json.loads(Path(args.jobs).read_text(encoding="utf-8"))
        if not isinstance(jobs, list) or not all(isinstance(j, dict) and {"input", "output", "evidence"} <= set(j) for j in jobs):
            raise SystemExit("jobs file: expected a list of {input, output, evidence[, sha256]}")
        return jobs
    if not (args.input and args.output and args.evidence):
        raise SystemExit("either --jobs or all of --input, --output, --evidence")
    job = {"input": args.input, "output": args.output, "evidence": args.evidence}
    if args.expect_sha256:
        job["sha256"] = args.expect_sha256
    return [job]


def write_report(path, jobs: list, base: dict, status: int, t0: float) -> None:
    if not path:
        return
    results = [{"output": Path(job["output"]).name, "done": is_done(job)} for job in jobs]
    report = {"profile": "DIARIZEN_DZ2V2_FB060_PF020", **base, "results": results, "status": status,
              "wall_seconds": round(time.perf_counter() - t0, 1)}
    write_atomic(Path(path), json.dumps(report, indent=2, default=str).encode("utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="DiariZen DZ2V2 FB060/PF020 diarization (CORAPAN production profile)")
    ap.add_argument("--input")
    ap.add_argument("--output")
    ap.add_argument("--evidence")
    ap.add_argument("--expect-sha256", help="expected sha256 of --input (optional)")
    ap.add_argument("--jobs", help="JSON list of {input, output, evidence[, sha256]}")
    ap.add_argument("--hub", required=True, help="HF hub cache directory holding the pinned snapshots")
    ap.add_argument("--report", help="write a JSON run report here (no file paths in it)")
    try:
        args = ap.parse_args(argv)
        jobs = load_jobs(args)
    except SystemExit as error:
        if error.code not in (0, None):
            print(f"[dz2v2] usage: {error.code}", file=sys.stderr)
            return 4
        raise
    hub = Path(args.hub)
    t0 = time.perf_counter()
    problems = pin_problems(hub)
    if problems:
        print("[dz2v2] PIN VERIFICATION FAILED, no inference:", file=sys.stderr)
        for line in problems:
            print("  " + line, file=sys.stderr)
        return 2
    print(f"[dz2v2] pins verified in {time.perf_counter() - t0:.1f}s; {len(jobs)} job(s)", flush=True)
    todo = [(i, job) for i, job in enumerate(jobs, 1) if not is_done(job)]
    for i, job in enumerate(jobs, 1):
        if (i, job) not in todo:
            print(f"[dz2v2] SKIP {i}/{len(jobs)} (done)", flush=True)
    if not todo:
        write_report(args.report, jobs, {}, 0, t0)
        return 0
    t_load = time.perf_counter()
    gpu = GpuPass(hub)
    base = {"model_load_seconds": round(time.perf_counter() - t_load, 3), "versions": versions(),
            "parameters": parameters(gpu.pipe), "script_sha256": sha256_file(Path(__file__))}
    status = 0
    for i, job in todo:
        try:
            run_job(i, len(jobs), job, gpu, hub, base)
        except Exception as error:  # noqa: BLE001 -- per recording; the run continues
            status = 3
            message = str(error)
            for key in ("input", "output", "evidence"):  # no file names in logs
                message = message.replace(str(job[key]), f"<{key}>")
            print(f"[dz2v2] FAIL {i}/{len(jobs)}: {type(error).__name__}: {message}", file=sys.stderr, flush=True)
    write_report(args.report, jobs, base, status, t0)
    print(f"[dz2v2] END status={status} wall={time.perf_counter() - t0:.1f}s", flush=True)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
