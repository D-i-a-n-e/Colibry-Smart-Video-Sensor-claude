#!/usr/bin/env python3
"""Compare the EdgeGuard detector in float32 and in quantized formats.

The trained Keras model (float32) is converted to several TFLite formats, and every
format is run on the same images with the same post-processing: a Python copy of the
firmware's C code (decode, threshold, NMS, nested-box filter, with the settings of
firmware/app_config.h), checked against the C code itself on the uint8 model.

Formats
  float32 Keras        reference (training framework)
  float32 TFLite       no quantization
  float16 TFLite       weights in float16, computations in float32
  int8 dynamic range   weights in int8, activations in float32
  uint8 per-channel    full integer, TensorFlow default: NOT supported by the NNPA
  uint8 per-tensor     full integer, per-tensor scales, uint8 in/out: the model compiled
                       for the NNPA (--uint8, made by export_detector_int8.py)

For each: size, counting per image and detection on the test set (dataset/), and
agreement with float32 (same count, objectness difference).

    uv run python training/compare_formats.py

Both full-integer variants are calibrated on the same 300 COCO training images
(export_detector_int8.py), never on test images.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import evaluate as EV  # noqa: E402  (also quiets TensorFlow)

import numpy as np  # noqa: E402

ROOT = EV.ROOT
GRID_H, GRID_W = 30, 40
CELL = 4
MAX_CAND, MAX_DETS = 48, 16


# ---------------------------------------------------------------- firmware post-processing (Python copy)
def s255(logits):
    """sigmoid * 255 rounded, as the firmware's lookup table."""
    x = np.clip(logits.astype(np.float32), -30, 30)
    return np.floor(255.0 / (1.0 + np.exp(-x)) + 0.5).astype(np.int32)


def _inter(a, b):
    ix0, iy0, ix1, iy1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return 0 if ix1 <= ix0 or iy1 <= iy0 else (ix1 - ix0) * (iy1 - iy0)


def _area(a):
    return (a[2] - a[0]) * (a[3] - a[1])


def postprocess(logits, c):
    """logits [30,40,5] float -> boxes (x0, y0, x1, y1, score 0..1), like eg_detect()."""
    s = s255(logits)
    thr = int(c["thr"] * 255 + 0.5)
    cand = []
    for r, col in zip(*np.nonzero(s[..., 0] >= thr)):
        v = s[r, col]
        cx = col * CELL + (v[1] * CELL + 127) // 255
        cy = r * CELL + (v[2] * CELL + 127) // 255
        w = (v[3] * 160 + 127) // 255
        h = (v[4] * 120 + 127) // 255
        if h < c["min_h"] or w < 2:
            continue
        b = (min(max(cx - w // 2, 0), 160), min(max(cy - h // 2, 0), 120),
             min(max(cx + (w + 1) // 2, 0), 160), min(max(cy + (h + 1) // 2, 0), 120), int(v[0]))
        if len(cand) < MAX_CAND:
            cand.append(b)
        else:
            k = min(range(len(cand)), key=lambda i: (cand[i][4], i))
            if b[4] > cand[k][4]:
                cand[k] = b
    cand.sort(key=lambda b: -b[4])          # stable, like the firmware's insertion sort
    dets = []
    for b in cand:
        if len(dets) >= MAX_DETS:
            break
        drop = False
        for d in dets:
            i = _inter(b, d)
            if i and (i * 100 > c["nms"] * (_area(b) + _area(d) - i) or
                      (c["contain"] and i * 100 > c["contain"] * min(_area(b), _area(d)))):
                drop = True
                break
        if not drop:
            dets.append(b)
    return [(b[0], b[1], b[2], b[3], b[4] / 255) for b in dets]


# ---------------------------------------------------------------- formats
def convert(keras_model, kind, calib):
    import tensorflow as tf
    conv = tf.lite.TFLiteConverter.from_keras_model(keras_model)
    if kind == "float16":
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
        conv.target_spec.supported_types = [tf.float16]
    elif kind == "dynamic":
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
    elif kind in ("per_channel", "per_tensor"):
        conv.optimizations = [tf.lite.Optimize.DEFAULT]
        conv.representative_dataset = lambda: ([im[None, :, :, None].astype(np.float32) / 255] for im in calib)
        conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
        conv.inference_input_type = tf.uint8
        conv.inference_output_type = tf.uint8
        if kind == "per_tensor":
            conv._experimental_disable_per_channel = True
    return conv.convert()


def run_tflite_logits(content, images):
    """Float logits [N,30,40,5] for any TFLite model (uint8 outputs are dequantized)."""
    import tensorflow as tf
    it = tf.lite.Interpreter(model_content=content)
    it.allocate_tensors()
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    res = []
    for img in images:
        x = img[None, :, :, None]
        it.set_tensor(i["index"], x if i["dtype"] == np.uint8 else x.astype(np.float32) / 255)
        it.invoke()
        y = it.get_tensor(o["index"])[0]
        if o["dtype"] == np.uint8:
            sc, zp = o["quantization"]
            y = (y.astype(np.float32) - zp) * sc
        res.append(y.astype(np.float32))
    return np.stack(res)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keras", type=Path, default=ROOT / "model" / "legacy" / "edgeguard_coco.keras")
    ap.add_argument("--uint8", type=Path, default=ROOT / "model" / "legacy" / "edgeguard_coco_uint8.tflite",
                    help="the uint8 per-tensor model compiled for the NNPA (made by export_detector_int8.py)")
    ap.add_argument("--dataset", type=Path, default=EV.DATASET, help="test set (images/, labels/)")
    ap.add_argument("--calib", type=Path, default=Path.home() / "edgeguard_data" / "processed" / "images" / "train",
                    help="calibration images for the per-channel variant: the same as export_detector_int8.py")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "legacy" / "compare_formats.json")
    args = ap.parse_args()

    import tf_keras as keras
    from export_detector_int8 import representative_images
    c = EV.fw_settings()
    names, imgs, gts = EV.load_yolo(args.dataset)
    true = np.array([len(g) for g in gts])
    calib = [x[0][0, :, :, 0] * 255 for x in representative_images([args.calib], 300)]

    # 0. the Python copy of the post-processing must equal the firmware C code
    scale, zp = EV.output_quantization(args.uint8)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        grids = EV.run_tflite(args.uint8, imgs)
        c_dets = EV.firmware_detections(EV.build_helper(tmp, scale, zp), grids, tmp, c["thr"], c["contain"])
    q_logits = run_tflite_logits(args.uint8.read_bytes(), imgs)
    same = sum(c_d == postprocess(l, c) for c_d, l in zip(c_dets, q_logits))
    print(f"Check: Python post-processing == firmware C code on {same}/{len(imgs)} images")
    if same != len(imgs):
        sys.exit("The Python copy differs from edgeguard_postproc.c: fix compare_formats.postprocess().")

    model = keras.models.load_model(str(args.keras), compile=False)
    formats = [("float32 Keras", None), ("float32 TFLite", "float32"), ("float16 TFLite", "float16"),
               ("int8 dynamic range", "dynamic"), ("uint8 per-channel", "per_channel"),
               ("uint8 per-tensor (NNPA)", "delivered")]
    rows, ref = [], None
    for name, kind in formats:
        print(f"  {name} ...", flush=True)
        if kind is None:
            logits = model.predict(imgs[..., None].astype(np.float32) / 255, batch_size=32, verbose=0)
            size = sum(w.size for w in model.get_weights()) * 4
        else:
            content = args.uint8.read_bytes() if kind == "delivered" else convert(model, kind, calib)
            logits = run_tflite_logits(content, imgs)
            size = len(content)
        dets = [postprocess(l, c) for l in logits]
        pred = np.array([len(d) for d in dets])
        prob = 1 / (1 + np.exp(-np.clip(logits[..., 0], -30, 30)))
        if ref is None:
            ref = (pred, prob)
        cm = EV.count_metrics(pred, true)
        dm = EV.detection_metrics(dets, gts)
        rows.append({
            "format": name, "size_kB": round(size / 1024, 1), "nnpa": "yes" if kind == "delivered" else "no",
            "exact": cm["exact"], "within_1": cm["within_1"], "mae": cm["mae"], "counted": cm["counted"],
            "precision": dm["precision"], "recall": dm["recall"], "f1": dm["f1"],
            "same_count_as_float32": round(float((pred == ref[0]).mean()), 3),
            "objectness_mean_abs_diff": round(float(np.abs(prob - ref[1]).mean()), 4),
            "objectness_max_abs_diff": round(float(np.abs(prob - ref[1]).max()), 3),
        })

    print(f"\nTest set: {len(imgs)} images, {int(true.sum())} people. Post-processing: firmware settings "
          f"(threshold {c['thr']}, NMS {c['nms']} %, nested-box filter {c['contain']} %). "
          f"Size of float32 Keras = its weights.")
    print("\nCounting per image and detection (IoU >= 0.5)")
    EV.table(rows, ["format", "size_kB", "nnpa", "exact", "within_1", "mae", "counted", "precision", "recall", "f1"])
    print("\nAgreement with float32 Keras")
    EV.table(rows, ["format", "same_count_as_float32", "objectness_mean_abs_diff", "objectness_max_abs_diff"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"test_set": EV.rel(args.dataset), "true_people": int(true.sum()),
                                    "postprocessing": c, "formats": rows}, indent=1))
    print(f"\nReport: {EV.rel(args.out)}")


if __name__ == "__main__":
    main()
