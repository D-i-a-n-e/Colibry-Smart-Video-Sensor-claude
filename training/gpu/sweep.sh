#!/usr/bin/env bash
# Train and compare several architectures, one queue per GPU.
#
#   training/gpu/sweep.sh                              # all architectures, GPU 0
#   GPUS="0 1" training/gpu/sweep.sh eg_v2 eg_s eg_m    # two GPUs in parallel
#   EPOCHS=150 DATA=~/edgeguard_data/full/processed training/gpu/sweep.sh
#   SKIP_AIDGE=1 training/gpu/sweep.sh                 # training only (no Aidge on this machine)
#
# Each run: runs/<arch>/ (train.py), then the Aidge flow (aidge_flow.py, CPU),
# then results/compare_archs.md for all runs. Logs: runs/<arch>/train.out.
set -euo pipefail
cd "$(dirname "$0")/../.."

ARCHS=("$@")
[ ${#ARCHS[@]} -eq 0 ] && ARCHS=(eg_xs eg_v2 eg_s eg_m ir_s eg_l ir_m bike)
read -r -a GPU_LIST <<< "${GPUS:-0}"
EPOCHS=${EPOCHS:-150}
DATA=${DATA:-$HOME/edgeguard_data/full/processed}
PY=${PY:-python}
WORKERS=${WORKERS:-8}

queue() {   # queue <gpu> <arch>...
    local gpu=$1; shift
    for arch in "$@"; do
        mkdir -p "runs/$arch"
        echo "[GPU $gpu] training $arch ($EPOCHS epochs) -> runs/$arch/train.out"
        CUDA_VISIBLE_DEVICES=$gpu $PY training/gpu/train.py --arch "$arch" --data "$DATA" \
            --epochs "$EPOCHS" --workers "$WORKERS" > "runs/$arch/train.out" 2>&1 || { echo "[GPU $gpu] $arch FAILED (see runs/$arch/train.out)"; continue; }
        if [ -z "${SKIP_AIDGE:-}" ]; then
            echo "[GPU $gpu] Aidge flow for $arch -> runs/$arch/aidge.out"
            $PY training/gpu/aidge_flow.py "runs/$arch" --data "$DATA" > "runs/$arch/aidge.out" 2>&1 \
                || echo "[GPU $gpu] Aidge flow for $arch failed (see runs/$arch/aidge.out)"
        fi
        tail -n 3 "runs/$arch/train.out"
    done
}

n=${#GPU_LIST[@]}
for ((g = 0; g < n; g++)); do
    mine=()
    for ((i = g; i < ${#ARCHS[@]}; i += n)); do mine+=("${ARCHS[$i]}"); done
    [ ${#mine[@]} -gt 0 ] && queue "${GPU_LIST[$g]}" "${mine[@]}" &
done
wait
$PY training/gpu/compare_archs.py
