#!/bin/bash
# MARES narrative pipeline: one-time set-up of the MARES work area on MaRC3a.
#
# Runs on the LOGIN node (network allowed; never sees research audio). Idempotent: a part that is
# ready (marker in $BASE/.ready/<part>) is skipped; MARES_FORCE=1 redoes it.
#
#   BASE    MARES work area on the cluster (argument 1, e.g. "$HOME/mares")
#   CORAPAN the CORAPAN cluster tree, READ ONLY (argument 2, e.g. "$HOME/corapan"); pinned
#           containers, weights and the DiariZen environment are COPIED from there once, so MARES
#           never depends on, or writes into, CORAPAN at run time.
#
# Usage: setup_marc3a.sh BASE CORAPAN [copy] [resemble] [reuse]
set -euo pipefail
BASE=${1:?BASE}; CORAPAN=${2:?CORAPAN}; shift 2
K="$CORAPAN/rw_v1/kmirror"
D="$K/diar_eval_v1"
mkdir -p "$BASE"/{containers,envs,models/hf/hub,models/resemble,src,runs,logs,.ready}
chmod 700 "$BASE"

RESEMBLE_VERSION=0.0.1
REUSE_REPO=nvidia/NVIDIA-NemotronLabs-RE-USE-laughter
REUSE_REVISION=1b1521dd659608e1e063ada83e0acfe1da473a8b
MAMBA_WHEEL=https://github.com/state-spaces/mamba/releases/download/v2.2.2/mamba_ssm-2.2.2+cu122torch2.4cxx11abiFALSE-cp310-cp310-linux_x86_64.whl
CONV_WHEEL=https://github.com/Dao-AILab/causal-conv1d/releases/download/v1.4.0/causal_conv1d-1.4.0+cu122torch2.4cxx11abiFALSE-cp310-cp310-linux_x86_64.whl

in_py310() { apptainer exec --cleanenv --bind "$BASE" --env HOME="$HOME" "$BASE/containers/py310.sif" "$@"; }

part_copy() {
    # Containers: the GPU image with faster-whisper 1.1.1 (CORAPAN ASR) and python:3.10-bookworm.
    cp -n "$(readlink -f "$K/containers/corapan-gpu-2026-09-10.sif")" "$BASE/containers/corapan-gpu-2026-09-10.sif"
    cp -n "$D/containers/py310.sif" "$BASE/containers/py310.sif"
    cp -n "$D/containers/SHA256SUMS" "$BASE/containers/SHA256SUMS.diar_eval_v1"
    (cd "$BASE/containers" && grep ' py310.sif$' SHA256SUMS.diar_eval_v1 | sha256sum -c -)
    # Model snapshots (HF cache layout, relative symlinks are kept by cp -a).
    for repo in models--mobiuslabsgmbh--faster-whisper-large-v3-turbo; do
        [ -e "$BASE/models/hf/hub/$repo" ] || cp -a "$(readlink -f "$K/models/huggingface/hub/$repo")" "$BASE/models/hf/hub/$repo"
    done
    for repo in models--BUT-FIT--diarizen-wavlm-large-s80-md-v2 models--pyannote--wespeaker-voxceleb-resnet34-LM models--Wespeaker--wespeaker-voxceleb-resnet34-LM; do
        [ -e "$BASE/models/hf/hub/$repo" ] || cp -a "$(readlink -f "$D/models/hf/hub/$repo")" "$BASE/models/hf/hub/$repo"
    done
    # DiariZen environment and source. The venv holds absolute paths of its original location, so
    # jobs bind these copies AT THAT PATH inside the container (read only); the original is not used.
    [ -e "$BASE/envs/dz2" ] || cp -a "$(readlink -f "$D/envs/dz2")" "$BASE/envs/dz2"
    cp -n "$D/envs/dz2.lock.txt" "$BASE/envs/dz2.lock.txt"
    [ -e "$BASE/src/diarizen" ] || cp -a "$(readlink -f "$D/src/diarizen")" "$BASE/src/diarizen"
    echo "$D" > "$BASE/envs/dz2.original_path"
}

part_resemble() {
    in_py310 python3 -m venv "$BASE/envs/resemble"
    in_py310 "$BASE/envs/resemble/bin/pip" install -q --upgrade pip
    in_py310 "$BASE/envs/resemble/bin/pip" install -q --index-url https://download.pytorch.org/whl/cu121 \
        "torch==2.1.1" "torchaudio==2.1.1" "torchvision==0.16.1"
    in_py310 "$BASE/envs/resemble/bin/pip" install -q "resemble-enhance==$RESEMBLE_VERSION" "soundfile==0.12.1" \
        --extra-index-url https://download.pytorch.org/whl/cu121
    in_py310 "$BASE/envs/resemble/bin/pip" freeze > "$BASE/envs/resemble.lock.txt"
    W="$BASE/models/resemble/enhancer_stage2"
    URL=https://huggingface.co/ResembleAI/resemble-enhance/resolve/main/enhancer_stage2
    for f in hparams.yaml ds/G/latest ds/G/default/mp_rank_00_model_states.pt; do
        [ -s "$W/$f" ] || { mkdir -p "$(dirname "$W/$f")"; curl -fsSL -o "$W/$f.partial" "$URL/$f" && mv "$W/$f.partial" "$W/$f"; }
    done
    (cd "$W" && sha256sum hparams.yaml ds/G/latest ds/G/default/mp_rank_00_model_states.pt > SHA256SUMS)
}

part_reuse() {
    in_py310 python3 -m venv "$BASE/envs/reuse"
    in_py310 "$BASE/envs/reuse/bin/pip" install -q --upgrade pip
    in_py310 "$BASE/envs/reuse/bin/pip" install -q --index-url https://download.pytorch.org/whl/cu121 \
        "torch==2.4.0" "torchaudio==2.4.0"
    in_py310 "$BASE/envs/reuse/bin/pip" install -q "$CONV_WHEEL" "$MAMBA_WHEEL" \
        "librosa==0.10.2.post1" "einops" "pyyaml" "huggingface_hub==0.30.2" "soundfile==0.12.1" "numpy<2"
    in_py310 "$BASE/envs/reuse/bin/pip" freeze > "$BASE/envs/reuse.lock.txt"
    in_py310 env HF_HOME="$BASE/models/hf" "$BASE/envs/reuse/bin/python" -c \
        "from huggingface_hub import snapshot_download; print(snapshot_download('$REUSE_REPO', revision='$REUSE_REVISION', cache_dir='$BASE/models/hf/hub'))"
}

[ $# -gt 0 ] || set -- copy resemble reuse
for part in "$@"; do
    if [ -e "$BASE/.ready/$part" ] && [ "${MARES_FORCE:-0}" != 1 ]; then echo "MARES setup $part: ready, skipped"; continue; fi
    echo "MARES setup $part ..."
    "part_$part"
    date -u +%Y-%m-%dT%H:%M:%SZ > "$BASE/.ready/$part"
    echo "MARES setup $part: done"
done

# Check: nothing in BASE may point into the CORAPAN tree.
