#!/usr/bin/env python3
"""Write the calibration set used by the Colibry compiler's post-training quantization.

The NNPA compiler rejects the uint8 TFLite written by the trainer (Keras 3
emits a SHAPE op for Flatten). The working path is the legacy HDF5 model from
export_legacy_keras_for_colibry.py, quantized by the compiler itself:

    nnpa-compiler own_count_cnn_legacy.h5 --apply_ptq --calibration-npz calibration.npz ...

This script stores dataset frames preprocessed exactly as during training
(40x30 grayscale, float32 in [0, 1], shape (N, 30, 40, 1)).
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from train_own_count_cnn import DEFAULT_ARCHIVE, load_archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-samples", type=int, default=64)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    images, *_ = load_archive(args.archive)
    rng = np.random.default_rng(args.seed)
    count = min(args.max_samples, len(images))
    selected = images[rng.choice(len(images), size=count, replace=False)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.output, x=selected.astype(np.float32))
    print(f"Wrote {count} calibration frames {selected.shape[1:]} to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
