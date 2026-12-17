#!/usr/bin/env python3
"""Trained run -> uint8 per-tensor TFLite (+ .nnpa): the route the firmware tools use.

Runs in the repository's main environment (TensorFlow, no PyTorch, no GPU):

    uv run python training/gpu/to_tflite.py runs/eg_m --compile

  1. rebuilds the network in Keras from <arch>_deploy.npz (BatchNorm already
     folded), balances the channels between consecutive layers (cross-layer
     equalization, exact: the output does not change) so that the NNPA's single
     8-bit scale per layer suits every channel, and checks it against the
     PyTorch reference outputs stored in the .npz;
  2. converts it to TFLite with asymmetric uint8 per-tensor quantization (what
     the challenge asks for), uint8 input and output, calibrated on calib.npz
     (the same 300 images as Aidge);
  3. checks the TFLite model fed with raw camera bytes, as the NNPA is;
  4. --compile: nnpa-compiler -> <arch>_uint8.tflite.nnpa;
  5. measures on the own test set and COCO validation with the firmware
     post-processing -> <run>/tflite.json (read by compare_archs.py).

Then, to put it on the board: copy the .tflite/.nnpa to model/ and follow the
README (evaluate.py, calibrate_ofmap_layout.py, gen_model_params.py, flash).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
import numpy as np  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))


def keras_model(spec, weights):
    """Keras twin of models.Detector (folded). weights: list of (w, b) in spec order."""
    import tf_keras as keras
    L = keras.layers
    it = iter(weights)

    def layer(l, x):
        w, b = next(it)
        if l["op"] == "conv":
            y = L.Conv2D(l["cout"], l["k"], l["s"], padding="same", use_bias=True,
                         activation="relu" if l["relu"] else None)
            y.build(x.shape)
            y.set_weights([w.transpose(2, 3, 1, 0), b])          # [out,in,kh,kw] -> [kh,kw,in,out]
        else:
            y = L.DepthwiseConv2D(l["k"], l["s"], padding="same", use_bias=True,
                                  activation="relu" if l["relu"] else None)
            y.build(x.shape)
            y.set_weights([w.transpose(2, 3, 0, 1), b])          # [c,1,kh,kw] -> [kh,kw,c,1]
        return y(x)

    def seq(spec, x):
        for l in spec:
            if l["op"] == "res":
                x = L.ReLU()(L.Add()([x, seq(l["body"], x)]))
            else:
                x = layer(l, x)
        return x

    inp = keras.Input((120, 160, 1), name="input")
    return keras.Model(inp, seq(spec, inp))


def _flat(spec, out):
    for l in spec:
        if l["op"] == "res":
            _flat(l["body"], out)
        else:
            out.append(l)
    return out


def _pairs(spec, idx, out):
    """(i, j) weight indices of consecutive layers A -> ReLU -> B in the same sequence."""
    prev = None
    for l in spec:
        if l["op"] == "res":
            _pairs(l["body"], idx, out)
            prev = None                       # the Add output is not a single layer's output
            continue
        i = idx[0]
        idx[0] += 1
        if prev is not None and prev[1]["relu"]:
            out.append((prev[0], i))
        prev = (i, l)
    return out


def equalize(spec, weights, iterations=4):
    """Cross-layer equalization (Nagel et al., 2019), the step Aidge's PTQ also applies.

    For A -> ReLU -> B, output channel c of A is divided by s_c and input channel c of B
    multiplied by s_c: ReLU(x / s) = ReLU(x) / s for s > 0, so the network computes exactly
    the same thing, but every channel now has a similar weight range. This matters with
    per-tensor quantization (the NNPA's) after BatchNorm folding, which leaves some
    channels with tiny weights that a single 8-bit scale per layer cannot represent."""
    layers = _flat(spec, [])
    w = [(a.astype(np.float64).copy(), b.astype(np.float64).copy()) for a, b in weights]
    pairs = _pairs(spec, [0], [])
    for _ in range(iterations):
        for i, j in pairs:
            (wa, ba), (wb, bb) = w[i], w[j]
            ra = np.abs(wa).reshape(wa.shape[0], -1).max(1)              # per output channel of A
            if layers[j]["op"] == "dw":
                rb = np.abs(wb).reshape(wb.shape[0], -1).max(1)          # depthwise: channel c
            else:
                rb = np.abs(wb).transpose(1, 0, 2, 3).reshape(wb.shape[1], -1).max(1)
            s = np.sqrt(np.maximum(ra, 1e-12) / np.maximum(rb, 1e-12))
            s = np.where((ra < 1e-12) | (rb < 1e-12), 1.0, s)
            wa /= s.reshape(-1, 1, 1, 1)
            ba /= s
            if layers[j]["op"] == "dw":
                wb *= s.reshape(-1, 1, 1, 1)
            else:
                wb *= s.reshape(1, -1, 1, 1)
    return [(a.astype(np.float32), b.astype(np.float32)) for a, b in w], len(pairs)


def to_tflite(model, calib_u8):
    import tensorflow as tf
    for l in model.layers:                                    # the NNPA has per-tensor weights only
        l._experimental_disable_per_channel = True
    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.representative_dataset = lambda: (
        [(im[None, :, :, None].astype(np.float32) / 127.5 - 1.0)] for im in calib_u8)
    conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    conv.inference_input_type = tf.uint8
    conv.inference_output_type = tf.uint8
    conv._experimental_disable_per_channel = True
    return conv.convert()


def tflite_logits(path, imgs_u8):
    """Raw camera bytes in (as on the board), dequantized logits [N,30,40,5] out."""
    import tensorflow as tf
    it = tf.lite.Interpreter(model_path=str(path))
    it.allocate_tensors()
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    sc, zp = o["quantization"]
    out = []
    for im in imgs_u8:
        it.set_tensor(i["index"], im[None, :, :, None])
        it.invoke()
        out.append((it.get_tensor(o["index"])[0].astype(np.float32) - zp) * sc)
    return np.stack(out), i["quantization"], o["quantization"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path)
    ap.add_argument("--compile", action="store_true", help="run nnpa-compiler on the TFLite model")
    ap.add_argument("--data", type=Path, nargs="+",
                    default=[Path.home() / "edgeguard_data" / "full" / "processed"],
                    help="dataset with the COCO validation split (skipped if missing)")
    ap.add_argument("--coco-val", type=int, default=500, help="COCO val images (same subset as aidge_flow.py; 0 = all, -1 = none)")
    ap.add_argument("--test", type=Path, default=ROOT / "dataset")
    ap.add_argument("--no-cle", action="store_true",
                    help="skip cross-layer equalization (only to measure its effect)")
    args = ap.parse_args()

    import metrics as MT
    npz = next(args.run.glob("*_deploy.npz"), None)
    if npz is None:
        sys.exit(f"no *_deploy.npz in {args.run}: run train.py (or export.py) first")
    z = np.load(npz, allow_pickle=False)
    arch, spec = str(z["arch"]), json.loads(str(z["spec"]))
    n = len([k for k in z.files if k.startswith("w")])
    weights = [(z[f"w{i}"], z[f"b{i}"]) for i in range(n)]

    # 1. Keras twin == PyTorch (after cross-layer equalization, same function)
    if not args.no_cle:
        weights, npairs = equalize(spec, weights)
        print(f"[0/5] cross-layer equalization on {npairs} layer pairs")
    model = keras_model(spec, weights)
    ref_in, ref_out = z["ref_in"], z["ref_out"]                       # uint8 [8,120,160], [8,5,30,40]
    k_out = model.predict(ref_in[..., None].astype(np.float32) / 127.5 - 1.0, verbose=0)
    d = float(np.abs(k_out.transpose(0, 3, 1, 2) - ref_out).max())
    print(f"[1/5] Keras twin vs PyTorch: max difference {d:.2e}")
    if d > 1e-3 * max(1.0, float(np.abs(ref_out).max())):
        sys.exit("The Keras model does not match the PyTorch model.")

    # 2. uint8 per-tensor TFLite
    calib = np.load(args.run / "calib.npz")["images"]
    out = args.run / f"{arch}_uint8.tflite"
    out.write_bytes(to_tflite(model, calib))
    print(f"[2/5] wrote {out} ({out.stat().st_size} bytes), calibrated on {len(calib)} images")

    # 3. raw bytes in, as the board
    q_out, iq, oq = tflite_logits(out, ref_in)
    pq = 1 / (1 + np.exp(-q_out[..., 0]))
    pf = 1 / (1 + np.exp(-ref_out[:, 0]))
    print(f"[3/5] TFLite fed raw camera bytes (input scale {iq[0]:.5f}, zero point {iq[1]}): "
          f"objectness mean |diff| vs float {np.abs(pq - pf).mean():.4f}; output scale {oq[0]:.6f}, zp {oq[1]}")

    # 4. NNPA
    report = {"arch": arch, "tflite": str(out), "bytes": out.stat().st_size,
              "input_quantization": [float(iq[0]), int(iq[1])], "output_quantization": [float(oq[0]), int(oq[1])]}
    if args.compile:
        from nnpa_cost import run_compiler
        res = run_compiler(out.resolve())
        report["nnpa"] = res
        print(f"[4/5] nnpa-compiler: {res.get('cycles')} cycles, {res.get('uJ')} uJ, "
              f"{res.get('config_bytes')} bytes, fits {res.get('fits')}" +
              (f"  ERRORS {res['errors']}" if res.get("errors") else ""))
    else:
        print("[4/5] nnpa-compiler skipped (--compile)")

    # 5. metrics
    thr = json.loads((args.run / "metrics.json").read_text()).get("chosen_threshold", 0.5) \
        if (args.run / "metrics.json").exists() else 0.5
    report["threshold"] = thr
    report["results"] = {}
    if args.test and (args.test / "images").exists():
        _, imgs, gts = MT.own_test_set(args.test)
        report["results"]["test"] = MT.evaluate_logits(tflite_logits(out, imgs)[0], gts, (thr,))[0]
    if args.coco_val >= 0:
        try:
            from data import load_val
            xva, gva = load_val(args.data, args.coco_val)
            report["results"]["coco_val"] = MT.evaluate_logits(tflite_logits(out, xva)[0], gva, (thr,))[0]
        except FileNotFoundError as e:
            print(f"      COCO validation skipped: {e}")
    for s, r in report["results"].items():
        print(f"[5/5] {s}: F1 {r['f1']} (precision {r['precision']}, recall {r['recall']}), "
              f"exact count {r['exact']}, within 1 {r['within_1']}, MAE {r['mae']} at threshold {thr}")
    (args.run / "tflite.json").write_text(json.dumps(report, indent=1))
    print(f"wrote {args.run / 'tflite.json'}")
    print(f"\nTo use it on the board:\n  cp {out} model/\n" +
          (f"  cp {out}.nnpa model/\n" if args.compile else "") +
          "  then follow docs/getting_started.md, section 'Deploying a new model'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
