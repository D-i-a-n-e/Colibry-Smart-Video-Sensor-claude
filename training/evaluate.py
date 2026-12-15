#!/usr/bin/env python3
"""Evaluate the EdgeGuard detector as it runs on the board.

The uint8 .tflite model (the one compiled for the NNPA) is run on the PC, and its
raw outputs go through the firmware's own C post-processing
(firmware/edgeguard_postproc.c via firmware/test/eval_detect.c, with the settings
of firmware/app_config.h). The numbers are therefore those of the board, except for
the camera itself.

Metrics
  1. Counting, on our 111 scene images (dataset/*.zip, folder N_person = N people):
     exact count, count within +-1, mean absolute error, people counted / true,
     on the held-out scenes (never used for training) and on all images,
     plus the confusion matrix true count x predicted count.
  2. Detection, on the 39 images whose boxes were checked by hand
     (dataset/own_verified_labels.json): precision, recall, F1 at IoU >= 0.5.
  3. Detection on a COCO 160x120 validation set (--coco, built by
     build_coco_160x120.py): precision, recall, F1, false boxes per image.

    uv run python training/evaluate.py
    uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite --coco ~/edgeguard_data/processed

Needs a C compiler (cc), like `make -C firmware test`.
"""
import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import warnings
import zipfile
from pathlib import Path

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
warnings.filterwarnings("ignore")

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware"
IMG_W, IMG_H = 160, 120
HELDOUT_SCENES = ("007", "009", "013", "014")


# ---------------------------------------------------------------- model + firmware
def run_tflite(model: Path, images: np.ndarray) -> np.ndarray:
    """images uint8 [N,120,160] -> raw uint8 output grids [N,30,40,5]."""
    import tensorflow as tf
    it = tf.lite.Interpreter(model_path=str(model))
    it.allocate_tensors()
    inp, out = it.get_input_details()[0], it.get_output_details()[0]
    if inp["dtype"] != np.uint8 or out["dtype"] != np.uint8:
        sys.exit(f"{model}: input and output must be uint8 (use training/export_detector_int8.py)")
    res = []
    for img in images:
        it.set_tensor(inp["index"], img[None, :, :, None])
        it.invoke()
        res.append(it.get_tensor(out["index"])[0].copy())
    return np.stack(res)


def check_model_params(model: Path):
    """The C code dequantizes with firmware/model_params.h: it must match the model."""
    import tensorflow as tf
    it = tf.lite.Interpreter(model_path=str(model))
    scale, zp = it.get_output_details()[0]["quantization"]
    text = (FW / "model_params.h").read_text()
    fw_scale = float(text.split("EG_OUT_SCALE")[1].split()[0].rstrip("f"))
    fw_zp = int(text.split("EG_OUT_ZERO_POINT")[1].split()[0])
    if abs(fw_scale - scale) > 1e-6 * max(1.0, scale) or fw_zp != zp:
        sys.exit(f"firmware/model_params.h (scale {fw_scale}, zero point {fw_zp}) does not match "
                 f"{model.name} (scale {scale}, zero point {zp}).\n"
                 f"Run: uv run python training/gen_model_params.py {model} --layout HWC_PAD8")


def build_helper(tmp: Path) -> Path:
    exe = tmp / "eval_detect"
    cmd = ["cc", "-O2", f"-I{FW}", str(FW / "test" / "eval_detect.c"), str(FW / "edgeguard_postproc.c"),
           "-lm", "-o", str(exe)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit("Cannot build the firmware post-processing (needs cc):\n" + r.stderr)
    return exe


def firmware_detections(exe: Path, grids: np.ndarray, tmp: Path, thr: float, contain):
    """Boxes per frame: list of (x0, y0, x1, y1, score 0..1) in pixels."""
    f = tmp / "grids.bin"
    if not f.exists():
        f.write_bytes(np.ascontiguousarray(grids, np.uint8).tobytes())
    args = [str(exe), str(f), str(thr)] + ([str(contain)] if contain is not None else [])
    out = subprocess.run(args, capture_output=True, text=True, check=True).stdout.splitlines()
    dets = []
    for line in out:
        v = [int(x) for x in line.split()]
        dets.append([(v[i], v[i + 1], v[i + 2], v[i + 3], v[i + 4] / 255) for i in range(1, 1 + 5 * v[0], 5)])
    return dets


# ---------------------------------------------------------------- data
def load_own(zip_path: Path):
    """Scene images from the dataset zip: (names, images, true counts, scenes)."""
    names, imgs, counts, scenes = [], [], [], []
    with zipfile.ZipFile(zip_path) as z:
        for n in sorted(z.namelist()):
            p = Path(n)
            if p.suffix != ".png" or not p.parent.name.endswith("_person"):
                continue
            img = Image.open(io.BytesIO(z.read(n))).convert("L")
            if img.size != (IMG_W, IMG_H):
                img = img.resize((IMG_W, IMG_H))
            names.append(f"{p.parent.name}/{p.name}")
            imgs.append(np.asarray(img, np.uint8))
            counts.append(int(p.parent.name.split("_")[0]))
            scenes.append(p.stem.split("_")[1])
    return names, np.stack(imgs), np.array(counts), scenes


def load_coco_val(root: Path):
    imgs, gts = [], []
    for p in sorted((root / "images" / "val").glob("*.png")):
        imgs.append(np.asarray(Image.open(p).convert("L"), np.uint8))
        lab = root / "labels" / "val" / f"{p.stem}.txt"
        boxes = []
        for line in lab.read_text().splitlines() if lab.exists() else []:
            if line.strip():
                cx, cy, w, h = map(float, line.split()[1:5])
                boxes.append(((cx - w / 2) * IMG_W, (cy - h / 2) * IMG_H, (cx + w / 2) * IMG_W, (cy + h / 2) * IMG_H))
        gts.append(boxes)
    return np.stack(imgs), gts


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


def detection_metrics(dets_all, gts_all, min_gt_h=16):
    """Greedy one-to-one matching at IoU >= 0.5 (as in train_edgeguard.py). People
    smaller than min_gt_h px are not required, and a box on one is not a false box."""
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


# ---------------------------------------------------------------- report
def table(rows, cols):
    w = [max(len(str(c)), *(len(str(r[c])) for r in rows)) for c in cols]
    print("  " + "  ".join(str(c).rjust(n) for c, n in zip(cols, w)))
    for r in rows:
        print("  " + "  ".join(str(r[c]).rjust(n) for c, n in zip(cols, w)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", type=Path, default=ROOT / "model" / "edgeguard_v2_uint8.tflite")
    ap.add_argument("--own", type=Path,
                    default=ROOT / "dataset" / "OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip")
    ap.add_argument("--labels", type=Path, default=ROOT / "dataset" / "own_verified_labels.json")
    ap.add_argument("--coco", type=Path, default=None, help="COCO 160x120 folder (images/val, labels/val)")
    ap.add_argument("--thresholds", default="0.4,0.45,0.5,0.55,0.6,0.65",
                    help="detection thresholds to compare (the firmware uses EG_SCORE_THRESHOLD)")
    ap.add_argument("--contain", type=int, default=None,
                    help="nested-box filter in %% (default: EG_CONTAIN_PCT of app_config.h; 0 = off)")
    ap.add_argument("--heldout", default=",".join(HELDOUT_SCENES), help="scenes never used for training")
    ap.add_argument("--out", type=Path, default=None, help="JSON report (default: results/eval_<model>.json)")
    args = ap.parse_args()

    cfg = (FW / "app_config.h").read_text()
    fw_thr = float(cfg.split("#define EG_SCORE_THRESHOLD")[1].split()[0].rstrip("f"))
    fw_contain = int(cfg.split("#define EG_CONTAIN_PCT")[1].split()[0])
    contain = fw_contain if args.contain is None else args.contain
    thresholds = sorted({float(t) for t in args.thresholds.split(",")} | {fw_thr})
    heldout = set(args.heldout.split(","))
    check_model_params(args.model)

    report = {"model": str(args.model.relative_to(ROOT) if args.model.is_relative_to(ROOT) else args.model),
              "postprocessing": f"firmware C code, nested-box filter {contain} %, NMS IoU from app_config.h",
              "firmware_threshold": fw_thr}
    print(f"Model {report['model']}  ({args.model.stat().st_size} bytes .tflite", end="")
    nnpa = Path(str(args.model) + ".nnpa")
    print(f", {nnpa.stat().st_size} bytes .nnpa)" if nnpa.exists() else ", not compiled)")
    print(f"Post-processing: firmware C code (threshold {fw_thr} on the board, nested-box filter {contain} %)")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        exe = build_helper(tmp)

        # 1. counting on our scenes
        names, imgs, true, scenes = load_own(args.own)
        grids = run_tflite(args.model, imgs)
        own_dir = tmp / "own"
        own_dir.mkdir()
        rows, per_thr = [], {}
        for thr in thresholds:
            dets = firmware_detections(exe, grids, own_dir, thr, contain)
            pred = np.array([len(d) for d in dets])
            per_thr[thr] = (dets, pred)
            ho = np.array([s in heldout for s in scenes])
            rows.append({"threshold": thr, "set": "held-out scenes", **count_metrics(pred[ho], true[ho])})
            rows.append({"threshold": thr, "set": "all 111 images", **count_metrics(pred, true)})
        report["counting"] = rows
        print(f"\n1. Counting people per image ({len(true)} images; held-out scenes "
              f"{', '.join(sorted(heldout))}: {int(np.isin(scenes, list(heldout)).sum())} images)")
        table(rows, ["threshold", "set", "images", "exact", "within_1", "mae", "counted", "true"])

        dets, pred = per_thr[fw_thr]
        k = int(max(true.max(), pred.max())) + 1
        conf = np.zeros((k, k), int)
        for t, p in zip(true, pred):
            conf[t, p] += 1
        report["confusion_matrix_firmware_threshold"] = {"rows_true_cols_predicted": conf.tolist()}
        print(f"\n   Confusion matrix at the firmware threshold {fw_thr} (rows: true count, columns: predicted)")
        print("        " + " ".join(f"{j:>4}" for j in range(k)))
        for i in range(k):
            print(f"   {i:>4} " + " ".join(f"{conf[i, j]:>4}" for j in range(k)))
        report["per_image_firmware_threshold"] = [
            {"file": n, "true": int(t), "predicted": int(p)} for n, t, p in zip(names, true, pred)]

        # 2. detection on the hand-checked boxes
        lab = json.loads(args.labels.read_text())["images"]
        idx = {n: i for i, n in enumerate(names)}
        lab = [e for e in lab if e["file"] in idx]
        rows = []
        for name, keep in (("held-out scenes", lambda e: e["scene"] in heldout),
                           ("other (used in training)", lambda e: e["scene"] not in heldout)):
            part = [e for e in lab if keep(e)]
            gts = [[(b[0] * IMG_W, b[1] * IMG_H, b[2] * IMG_W, b[3] * IMG_H) for b in e["boxes_xyxy_normalized"]]
                   for e in part]
            for thr in thresholds:
                dets = [per_thr[thr][0][idx[e["file"]]] for e in part]
                rows.append({"threshold": thr, "set": name, "images": len(part), "people": sum(map(len, gts)),
                             **detection_metrics(dets, gts)})
        rows.sort(key=lambda r: r["threshold"])
        report["detection_own_verified"] = rows
        print(f"\n2. Detection on the {len(lab)} images with hand-checked boxes (IoU >= 0.5).")
        print("   The boxes are drafts of an earlier model kept after a visual check, so they favour")
        print("   boxes the model finds; the scenes not held out were used to fine-tune edgeguard_v2.")
        table(rows, ["threshold", "set", "images", "people", "tp", "fp", "fn", "precision", "recall", "f1",
                     "fp_per_image"])

        # 3. detection on COCO validation
        if args.coco:
            cimgs, cgts = load_coco_val(args.coco)
            cdir = tmp / "coco"
            cdir.mkdir()
            cgrids = run_tflite(args.model, cimgs)
            rows = [{"threshold": thr, **detection_metrics(firmware_detections(exe, cgrids, cdir, thr, contain), cgts),
                     "empty_images_with_boxes": f"{sum(1 for d, g in zip(firmware_detections(exe, cgrids, cdir, thr, contain), cgts) if d and not g)}/{sum(1 for g in cgts if not g)}"}
                    for thr in thresholds]
            report["detection_coco_val"] = rows
            print(f"\n3. Detection on COCO 160x120 validation ({len(cimgs)} images, IoU >= 0.5)")
            table(rows, ["threshold", "tp", "fp", "fn", "precision", "recall", "f1", "fp_per_image",
                         "empty_images_with_boxes"])
        else:
            print("\n3. COCO validation: skipped (--coco <folder from build_coco_160x120.py>)")

    out = args.out or ROOT / "results" / f"eval_{args.model.stem}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    print(f"\nReport: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")


if __name__ == "__main__":
    main()
