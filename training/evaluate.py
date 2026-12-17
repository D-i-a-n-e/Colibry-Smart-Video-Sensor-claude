#!/usr/bin/env python3
"""Evaluate the EdgeGuard detector as it runs on the board.

The quantized model (the one compiled for the NNPA: the Aidge network of a run,
or a uint8 TFLite model, see training/model_runner.py) is run on the PC, and its
raw outputs go through the firmware's own C post-processing
(firmware/edgeguard_postproc.c via firmware/test/eval_detect.c, with the settings
of firmware/app_config.h). The numbers are therefore those of the board, except for
the camera itself.

Test set: dataset/ (111 images 160x120 with one box per person, never used for
training). Metrics, for several detection thresholds:
  1. counting per image: exact count, count within +-1, mean absolute error,
     people counted / true, and the confusion matrix true x predicted count;
  2. detection: precision, recall, F1 at IoU >= 0.5, false boxes per image;
  3. optional, --coco: detection on the COCO 160x120 validation images.

    .venv-gpu/bin/python training/evaluate.py                     # deployed model (model_params.h)
    uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite
    .venv-gpu/bin/python training/evaluate.py --model aidge:results/archs/eg_s --coco ~/edgeguard_data/processed

Needs a C compiler (cc), like `make -C firmware test`.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
warnings.filterwarnings("ignore")

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware"
DATASET = ROOT / "dataset"
IMG_W, IMG_H = 160, 120
MIN_GT_H = 16   # px: smaller people are not required (the detector's smallest training size)

sys.path.insert(0, str(ROOT / "training"))
from model_runner import TFLiteDetector, deployed_model_spec, load_detector, model_path  # noqa: E402


# ---------------------------------------------------------------- data
def load_yolo(root: Path, split: str = ""):
    """images/<split>/*.png + labels/<split>/*.txt -> (names, uint8 [N,120,160], boxes in px)."""
    names, imgs, boxes = [], [], []
    for p in sorted((root / "images" / split).glob("*.png")):
        img = Image.open(p).convert("L")
        if img.size != (IMG_W, IMG_H):
            sys.exit(f"{p}: {img.size}, expected 160x120")
        lab = root / "labels" / split / f"{p.stem}.txt"
        b = []
        for line in lab.read_text().splitlines() if lab.exists() else []:
            if line.strip():
                cx, cy, w, h = map(float, line.split()[1:5])
                b.append(((cx - w / 2) * IMG_W, (cy - h / 2) * IMG_H, (cx + w / 2) * IMG_W, (cy + h / 2) * IMG_H))
        names.append(p.name)
        imgs.append(np.asarray(img, np.uint8))
        boxes.append(b)
    if not names:
        sys.exit(f"no images in {root / 'images' / split}")
    return names, np.stack(imgs), boxes


# ---------------------------------------------------------------- model + firmware
def run_tflite(model: Path, images: np.ndarray) -> np.ndarray:
    """images uint8 [N,120,160] -> raw uint8 output grids [N,30,40,5]."""
    return TFLiteDetector(model).predict_uint8(images)


def output_quantization(model: Path):
    det = TFLiteDetector(model)
    return det.output_scale, det.output_zero_point


def build_helper(tmp: Path, scale: float, zp: int) -> Path:
    """Firmware post-processing for this model's output quantization."""
    exe = tmp / "eval_detect"
    cmd = ["cc", "-O2", f"-I{FW}", f"-DEG_EVAL_SCALE={scale!r}f", f"-DEG_EVAL_ZP={zp}",
           str(FW / "test" / "eval_detect.c"), str(FW / "edgeguard_postproc.c"), "-lm", "-o", str(exe)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit("Cannot build the firmware post-processing (needs cc):\n" + r.stderr)
    return exe


def firmware_detections(exe: Path, grids: np.ndarray, tmp: Path, thr: float, contain=None):
    """Boxes per frame: list of (x0, y0, x1, y1, score 0..1) in pixels."""
    f = tmp / f"grids_{id(grids)}.bin"
    if not f.exists():
        f.write_bytes(np.ascontiguousarray(grids, np.uint8).tobytes())
    args = [str(exe), str(f), str(thr)] + ([str(contain)] if contain is not None else [])
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout.splitlines()
    dets = []
    for line in out:
        v = [int(x) for x in line.split()]
        dets.append([(v[i], v[i + 1], v[i + 2], v[i + 3], v[i + 4] / 255) for i in range(1, 1 + 5 * v[0], 5)])
    return dets


def fw_settings():
    cfg = (FW / "app_config.h").read_text()
    get = lambda k: cfg.split(f"#define {k}")[1].split()[0].rstrip("f")  # noqa: E731
    return dict(thr=float(get("EG_SCORE_THRESHOLD")), nms=int(get("EG_NMS_IOU_PCT")),
                contain=int(get("EG_CONTAIN_PCT")), min_h=int(get("EG_MIN_BOX_H_PX")))


# ---------------------------------------------------------------- metrics
def count_metrics(pred, true):
    pred, true = np.asarray(pred), np.asarray(true)
    return dict(images=int(len(true)), exact=round(float((pred == true).mean()), 3),
                within_1=round(float((abs(pred - true) <= 1).mean()), 3),
                mae=round(float(abs(pred - true).mean()), 3),
                counted=int(pred.sum()), true=int(true.sum()))


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-9)


def detection_metrics(dets_all, gts_all, min_gt_h=MIN_GT_H):
    """Greedy one-to-one matching at IoU >= 0.5, highest score first. People smaller
    than min_gt_h px are not required, and a box on one is not a false box."""
    tp = fp = fn = 0
    for dets, gts in zip(dets_all, gts_all):
        req = [g for g in gts if g[3] - g[1] >= min_gt_h]
        opt = [g for g in gts if g[3] - g[1] < min_gt_h]
        used = set()
        for d in sorted(dets, key=lambda d: -d[4]):
            best, bi = 0.0, -1
            for i, g in enumerate(req):
                if i not in used and iou(d, g) > best:
                    best, bi = iou(d, g), i
            if bi >= 0 and best >= 0.5:
                tp += 1
                used.add(bi)
            elif not any(iou(d, g) >= 0.5 for g in opt):
                fp += 1
        fn += len(req) - len(used)
    p, r = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    return dict(tp=tp, fp=fp, fn=fn, precision=round(p, 3), recall=round(r, 3),
                f1=round(2 * p * r / max(p + r, 1e-12), 3), fp_per_image=round(fp / max(len(gts_all), 1), 3))


def table(rows, cols):
    w = [max(len(str(c)), *(len(str(r[c])) for r in rows)) for c in cols]
    print("  " + "  ".join(str(c).rjust(n) for c, n in zip(cols, w)))
    for r in rows:
        print("  " + "  ".join(str(r[c]).rjust(n) for c, n in zip(cols, w)))


def rel(p: Path) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=None,
                    help="model specification (default: the deployed model of firmware/model_params.h): "
                         "path.tflite or aidge:<run folder>")
    ap.add_argument("--dataset", type=Path, default=DATASET, help="test set (images/, labels/)")
    ap.add_argument("--coco", type=Path, default=None, help="COCO 160x120 folder (images/val, labels/val)")
    ap.add_argument("--thresholds", default="0.3,0.4,0.5,0.6,0.7",
                    help="detection thresholds to compare (the firmware uses EG_SCORE_THRESHOLD)")
    ap.add_argument("--contain", type=int, default=None,
                    help="nested-box filter in %% (default: EG_CONTAIN_PCT of app_config.h; 0 = off)")
    ap.add_argument("--out", type=Path, default=None, help="JSON report (default: results/eval_<model>.json)")
    args = ap.parse_args()

    fw = fw_settings()
    contain = fw["contain"] if args.contain is None else args.contain
    thresholds = sorted({float(t) for t in args.thresholds.split(",")} | {fw["thr"]})
    spec = args.model or deployed_model_spec()
    det = load_detector(spec)
    scale, zp = det.output_scale, det.output_zero_point

    report = {"model": spec, "route": det.route, "output_quantization": [scale, zp],
              "test_set": rel(args.dataset),
              "postprocessing": dict(fw, contain=contain, code="firmware/edgeguard_postproc.c")}
    print(f"Model {spec} ({det.route} route), output scale {scale:.6g}, zero point {zp}")
    print(f"Post-processing: firmware C code (threshold {fw['thr']} on the board, NMS {fw['nms']} %, "
          f"nested-box filter {contain} %)")

    names, imgs, gts = load_yolo(args.dataset)
    true = np.array([len(g) for g in gts])
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        exe = build_helper(tmp, scale, zp)
        grids = det.predict_uint8(imgs)
        per_thr = {thr: firmware_detections(exe, grids, tmp, thr, contain) for thr in thresholds}

        rows = [{"threshold": thr, **count_metrics([len(d) for d in per_thr[thr]], true)} for thr in thresholds]
        report["counting"] = rows
        print(f"\n1. Counting people per image ({len(true)} images, {int(true.sum())} people)")
        table(rows, ["threshold", "images", "exact", "within_1", "mae", "counted", "true"])

        pred = np.array([len(d) for d in per_thr[fw["thr"]]])
        k = int(max(true.max(), pred.max())) + 1
        conf = np.zeros((k, k), int)
        for t, p in zip(true, pred):
            conf[t, p] += 1
        report["confusion_matrix_firmware_threshold"] = {"rows_true_cols_predicted": conf.tolist()}
        print(f"\n   Confusion matrix at the firmware threshold {fw['thr']} (rows: true count, columns: predicted)")
        print("        " + " ".join(f"{j:>4}" for j in range(k)))
        for i in range(k):
            print(f"   {i:>4} " + " ".join(f"{conf[i, j]:>4}" for j in range(k)))

        rows = [{"threshold": thr, **detection_metrics(per_thr[thr], gts)} for thr in thresholds]
        report["detection"] = rows
        small = sum(1 for g in gts for b in g if b[3] - b[1] < MIN_GT_H)
        print(f"\n2. Detection (IoU >= 0.5; {small} people under {MIN_GT_H} px tall are optional)")
        table(rows, ["threshold", "tp", "fp", "fn", "precision", "recall", "f1", "fp_per_image"])
        report["per_image_firmware_threshold"] = [
            {"file": n, "true": int(t), "predicted": int(p)} for n, t, p in zip(names, true, pred)]

        if args.coco:
            _, cimgs, cgts = load_yolo(args.coco, "val")
            cgrids = det.predict_uint8(cimgs)
            rows = []
            for thr in thresholds:
                d = firmware_detections(exe, cgrids, tmp, thr, contain)
                rows.append({"threshold": thr, **detection_metrics(d, cgts),
                             "empty_images_with_boxes": f"{sum(1 for x, g in zip(d, cgts) if x and not g)}"
                                                        f"/{sum(1 for g in cgts if not g)}"})
            report["detection_coco_val"] = rows
            print(f"\n3. Detection on COCO 160x120 validation ({len(cimgs)} images, IoU >= 0.5)")
            table(rows, ["threshold", "tp", "fp", "fn", "precision", "recall", "f1", "fp_per_image",
                         "empty_images_with_boxes"])
        else:
            print("\n3. COCO validation: skipped (--coco <folder from build_coco_160x120.py>)")

    stem = model_path(spec).name + "_aidge" if det.route == "aidge" else model_path(spec).stem
    out = args.out or ROOT / "results" / f"eval_{stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    print(f"\nReport: {rel(out)}")


if __name__ == "__main__":
    main()
