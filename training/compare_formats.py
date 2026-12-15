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
  uint8 per-tensor     full integer, per-tensor scales (what the NNPA supports),
                       calibrated here on the same images as per-channel
  uint8 delivered      model/edgeguard_v2_uint8.tflite, the one compiled for the NNPA

For each: file size, counting per image on our scenes (held-out and all), detection on
the hand-checked boxes, and agreement with float32 (same count, objectness difference).

    uv run python training/compare_formats.py
    uv run python training/compare_formats.py --keras runs/v3/edgeguard_detector.keras --uint8 model/edgeguard_v3_uint8.tflite

The full-integer variants made here are calibrated on our images of the scenes that
are not held out (no test image is used); the delivered uint8 model is used as is.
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
def fw_config():
    cfg = (EV.FW / "app_config.h").read_text()
    get = lambda k: cfg.split(f"#define {k}")[1].split()[0].rstrip("f")  # noqa: E731
    return dict(thr=float(get("EG_SCORE_THRESHOLD")), nms=int(get("EG_NMS_IOU_PCT")),
                contain=int(get("EG_CONTAIN_PCT")), min_h=int(get("EG_MIN_BOX_H_PX")))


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
    ap.add_argument("--keras", type=Path, default=ROOT / "model" / "edgeguard_v2.keras")
    ap.add_argument("--uint8", type=Path, default=ROOT / "model" / "edgeguard_v2_uint8.tflite",
                    help="the uint8 per-tensor model compiled for the NNPA")
    ap.add_argument("--own", type=Path, default=EV.ROOT / "dataset" /
                    "OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip")
    ap.add_argument("--labels", type=Path, default=ROOT / "dataset" / "own_verified_labels.json")
    ap.add_argument("--heldout", default=",".join(EV.HELDOUT_SCENES))
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "compare_formats.json")
    args = ap.parse_args()

    import tf_keras as keras
    c = fw_config()
    heldout = set(args.heldout.split(","))
    names, imgs, true, scenes = EV.load_own(args.own)
    ho = np.array([s in heldout for s in scenes])
    calib = imgs[~ho]

    # 0. the Python copy of the post-processing must equal the firmware C code
    EV.check_model_params(args.uint8)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        grids = EV.run_tflite(args.uint8, imgs)
        c_dets = EV.firmware_detections(EV.build_helper(tmp), grids, tmp, c["thr"], c["contain"])
    q_logits = run_tflite_logits(args.uint8.read_bytes(), imgs)
    same = sum(c_d == postprocess(l, c) for c_d, l in zip(c_dets, q_logits))
    print(f"Check: Python post-processing == firmware C code on {same}/{len(imgs)} images")
    if same != len(imgs):
        sys.exit("The Python copy differs from edgeguard_postproc.c: fix compare_formats.postprocess().")

    lab = [e for e in json.loads(args.labels.read_text())["images"] if e["file"] in names]
    idx = {n: i for i, n in enumerate(names)}

    model = keras.models.load_model(str(args.keras), compile=False)
    formats = [("float32 Keras", None), ("float32 TFLite", "float32"), ("float16 TFLite", "float16"),
               ("int8 dynamic range", "dynamic"), ("uint8 per-channel", "per_channel"),
               ("uint8 per-tensor", "per_tensor"), ("uint8 per-tensor, delivered (NNPA)", "delivered")]
    rows, ref = [], None
    for name, kind in formats:
        print(f"  {name} ...", flush=True)
        if kind is None:
            logits = model.predict(imgs[..., None].astype(np.float32) / 255, batch_size=32, verbose=0)
            size = args.keras.stat().st_size
        else:
            content = args.uint8.read_bytes() if kind == "delivered" else convert(model, kind, calib)
            logits = run_tflite_logits(content, imgs)
            size = len(content)
        dets = [postprocess(l, c) for l in logits]
        pred = np.array([len(d) for d in dets])
        prob = 1 / (1 + np.exp(-np.clip(logits[..., 0], -30, 30)))
        if ref is None:
            ref = (pred, prob)
        hm = EV.count_metrics(pred[ho], true[ho])
        am = EV.count_metrics(pred, true)
        part = lambda keep: [e for e in lab if keep(e["scene"] in heldout)]  # noqa: E731
        dm = {}
        for key, keep in (("ho", lambda h: h), ("all", lambda h: True)):
            p = part(keep)
            gts = [[(b[0] * 160, b[1] * 120, b[2] * 160, b[3] * 120) for b in e["boxes_xyxy_normalized"]] for e in p]
            dm[key] = EV.detection_metrics([dets[idx[e["file"]]] for e in p], gts)
        rows.append({
            "format": name, "size_kB": round(size / 1024, 1),
            "nnpa": "yes" if kind == "delivered" else "no",
            "heldout_exact": hm["exact"], "heldout_within_1": hm["within_1"], "heldout_mae": hm["mae"],
            "all_exact": am["exact"], "all_within_1": am["within_1"], "all_mae": am["mae"],
            "det_f1_heldout": dm["ho"]["f1"], "det_f1_all": dm["all"]["f1"],
            "det_precision_all": dm["all"]["precision"], "det_recall_all": dm["all"]["recall"],
            "same_count_as_float32": round(float((pred == ref[0]).mean()), 3),
            "objectness_mean_abs_diff": round(float(np.abs(prob - ref[1]).mean()), 4),
            "objectness_max_abs_diff": round(float(np.abs(prob - ref[1]).max()), 3),
        })

    print(f"\nPost-processing: firmware settings (threshold {c['thr']}, NMS {c['nms']} %, nested-box filter "
          f"{c['contain']} %). Held-out scenes {', '.join(sorted(heldout))}: {int(ho.sum())} images; all: {len(imgs)}.")
    print("\nCounting per image (exact / within +-1 / mean absolute error)")
    EV.table(rows, ["format", "size_kB", "nnpa", "heldout_exact", "heldout_within_1", "heldout_mae",
                    "all_exact", "all_within_1", "all_mae"])
    print("\nDetection on the hand-checked boxes (IoU >= 0.5) and agreement with float32 Keras")
    EV.table(rows, ["format", "det_f1_heldout", "det_f1_all", "det_precision_all", "det_recall_all",
                    "same_count_as_float32", "objectness_mean_abs_diff", "objectness_max_abs_diff"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"postprocessing": c, "heldout_scenes": sorted(heldout), "formats": rows}, indent=1))
    print(f"\nReport: {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}")


if __name__ == "__main__":
    main()
