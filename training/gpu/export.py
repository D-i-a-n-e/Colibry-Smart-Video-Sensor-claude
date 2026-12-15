#!/usr/bin/env python3
"""Export a trained run for the next steps (called at the end of train.py).

    uv run python training/gpu/export.py runs/eg_m [--data ~/edgeguard_data/full/processed]

Writes into the run folder:
  <arch>.onnx         BatchNorm folded, padding folded, only Conv / Relu / Add
                      (nnpa-compiler, Aidge ONNX import, Netron for the report)
  <arch>_deploy.npz   folded weights + spec + 8 reference inputs/outputs, read by
                      to_tflite.py (TensorFlow only, no PyTorch needed there)
  calib.npz           300 training images (uint8) for post-training quantization:
                      the same set for Aidge (aidge_flow.py) and TFLite (to_tflite.py)
and checks that the folded model computes the same thing as the trained one.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import models as M          # noqa: E402

N_CALIB = 300


def load_run(run: Path):
    ck = torch.load(run / "best.pt", map_location="cpu", weights_only=False)
    model = M.build(ck["spec"])
    model.load_state_dict(ck["model"])
    return ck, model.eval()


def export_run(run: Path, train_imgs: np.ndarray, seed=0):
    from nnpa_cost import export_onnx, run_compiler
    ck, model = load_run(run)
    arch = ck["arch"]
    dep = M.fold(model)

    rng = np.random.default_rng(seed)
    calib = train_imgs[rng.choice(len(train_imgs), min(N_CALIB, len(train_imgs)), replace=False)]
    np.savez_compressed(run / "calib.npz", images=calib)

    ref_in = calib[:8]
    with torch.no_grad():
        x = M.normalize(torch.from_numpy(ref_in)[:, None])
        y_train = model(x).numpy()
        y_dep = dep(x).numpy()
    diff = float(np.abs(y_train - y_dep).max())
    print(f"BatchNorm folding: max output difference {diff:.2e}")
    if diff > 1e-3 * max(1.0, float(np.abs(y_train).max())):
        raise RuntimeError("folded model differs from the trained model")

    onnx_path = run / f"{arch}.onnx"
    ops = export_onnx(dep, onnx_path)
    print(f"wrote {onnx_path} (operators: {', '.join(ops)})")

    layers = M.deploy_layers(dep)
    arrays = {f"w{i}": w for i, (_, w, _) in enumerate(layers)}
    arrays.update({f"b{i}": b for i, (_, _, b) in enumerate(layers)})
    np.savez_compressed(run / f"{arch}_deploy.npz", spec=json.dumps(ck["spec"]), arch=arch,
                        ref_in=ref_in, ref_out=y_dep, **arrays)
    print(f"wrote {run / f'{arch}_deploy.npz'} and {run / 'calib.npz'}")

    cost = run_compiler(onnx_path)
    if "cycles" in cost:
        print(f"NNPA (float ONNX, compiler estimate): {cost['cycles']} cycles, {cost.get('uJ')} uJ per inference, "
              f"fits: {cost.get('fits')}")
        (run / "nnpa_cost.json").write_text(json.dumps(cost, indent=1))
    else:
        print(f"NNPA cost skipped: {cost.get('error', cost)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path)
    ap.add_argument("--data", type=Path, nargs="+",
                    default=[Path.home() / "edgeguard_data" / "full" / "processed"])
    args = ap.parse_args()
    from data import load_split
    imgs, _ = load_split(args.data, "train")
    export_run(args.run, imgs)


if __name__ == "__main__":
    main()
