#!/usr/bin/env python3
"""Rebuild the EdgeGuard person-detection dataset from COCO 2017, at the
camera format: 160x120 grayscale, YOLO labels (class 0 = person).

Needs internet (about 250 MB of annotations + 4,400 images). Only adds files
under ~/edgeguard_data (or --out); changes nothing else.

    uv run python training/build_coco_160x120.py
    uv run python training/build_coco_160x120.py --full --out ~/edgeguard_data/full   # GPU training (~42,000 images)

Output:
  ~/edgeguard_data/processed/images/{train,val}/*.png
  ~/edgeguard_data/processed/labels/{train,val}/*.txt   (empty file = no person)
  ~/edgeguard_data/edgeguard_coco_160x120.tgz            (everything, for transfer)
  ~/edgeguard_data/build.log                             (progress)

Selection rules (keep the labels clean for a tiny detector):
  - images with 1..6 people, every person box at least MIN_H px tall after resize
  - skip images with crowd annotations or with small, ambiguous people
  - plus person-free images as negatives
  - default: 3,000 + 1,000 train, 300 + 100 val; --full: every eligible image with
    people (about 31,000 train / 1,300 val) + 10,000 / 400 person-free images
  - centre-crop to 4:3, resize to 160x120, grayscale
"""
import io
import json
import random
import sys
import tarfile
import argparse
import shutil
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

# Official COCO 2017 files, over HTTPS (the S3 bucket behind images.cocodataset.org)
COCO = "https://s3.amazonaws.com/images.cocodataset.org"
OUT = Path.home() / "edgeguard_data"
PROC = OUT / "processed"
ANN_ZIP = OUT / "annotations_trainval2017.zip"
W, H = 160, 120
MIN_H = 24          # px, smallest person kept (= training script MIN_PERSON_HEIGHT_PX)
AMBIG_H = 8         # people between AMBIG_H and MIN_H make the image ambiguous -> skip
MAX_PEOPLE = 6
COUNTS = {"train": (3000, 1000), "val": (300, 100)}   # (with people, without)
THREADS = 16
random.seed(2026)


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(OUT / "build.log", "a") as f:
        f.write(line + "\n")


def crop_box(iw, ih):
    """Centre crop to 4:3. Returns (x0, y0, cw, ch)."""
    if iw * 3 > ih * 4:          # too wide
        cw, ch = ih * 4 / 3, ih
    else:                         # too tall
        cw, ch = iw, iw * 3 / 4
    return (iw - cw) / 2, (ih - ch) / 2, cw, ch


def select(split):
    name = f"annotations/person_keypoints_{split}2017.json"
    log(f"{split}: reading {name} from the annotation zip (can take 1-2 minutes) ...")
    with zipfile.ZipFile(ANN_ZIP) as z:
        data = json.loads(z.read(name))
    images = {im["id"]: im for im in data["images"]}
    anns = {}
    for a in data["annotations"]:
        anns.setdefault(a["image_id"], []).append(a)
    log(f"{split}: {len(images)} images, {len(anns)} with person annotations")

    positives, negatives = [], []
    for iid, im in images.items():
        a = anns.get(iid, [])
        if not a:
            negatives.append((im, []))
            continue
        if any(x.get("iscrowd") for x in a) or len(a) > MAX_PEOPLE:
            continue
        x0, y0, cw, ch = crop_box(im["width"], im["height"])
        sx, sy = W / cw, H / ch
        boxes, ok = [], True
        for x in a:
            bx, by, bw, bh = x["bbox"]
            l, t = max(bx, x0), max(by, y0)
            r, b = min(bx + bw, x0 + cw), min(by + bh, y0 + ch)
            if r <= l or b <= t:
                continue                          # outside the crop
            vis = (r - l) * (b - t) / max(bw * bh, 1e-6)
            ph = (b - t) * sy
            if vis < 0.6 or ph < MIN_H:           # cut or small person
                if ph >= AMBIG_H:
                    ok = False                    # would be an unlabelled person
                    break
                continue
            boxes.append(((l - x0 + r - x0) / 2 * sx / W, (t - y0 + b - y0) / 2 * sy / H,
                          (r - l) * sx / W, (b - t) * sy / H))
        if ok and boxes:
            positives.append((im, boxes))
    random.shuffle(positives)
    random.shuffle(negatives)
    npos, nneg = COUNTS[split]
    log(f"{split}: eligible {len(positives)} with people, {len(negatives)} without")
    return positives[:npos] + negatives[:nneg]


def fetch(job):
    split, im, boxes = job
    stem = Path(im["file_name"]).stem
    img_path = PROC / "images" / split / f"{stem}.png"
    lab_path = PROC / "labels" / split / f"{stem}.txt"
    if img_path.exists() and lab_path.exists():
        return True
    url = f"{COCO}/{split}2017/{im['file_name']}"
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                raw = r.read()
            img = Image.open(io.BytesIO(raw)).convert("L")
            x0, y0, cw, ch = crop_box(img.width, img.height)
            img = img.crop((round(x0), round(y0), round(x0 + cw), round(y0 + ch))).resize((W, H), Image.BILINEAR)
            img.save(img_path)
            lab_path.write_text("".join(f"0 {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}\n" for cx, cy, bw, bh in boxes))
            return True
        except Exception as exc:  # network hiccup
            err = exc
            time.sleep(2 * (attempt + 1))
    log(f"FAILED {url}: {err}")
    return False


def main():
    global OUT, PROC, ANN_ZIP
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=OUT, help="output folder (default ~/edgeguard_data)")
    ap.add_argument("--full", action="store_true",
                    help="all eligible images with people + 10,000/400 without (GPU training)")
    ap.add_argument("--threads", type=int, default=THREADS, help="parallel downloads")
    args = ap.parse_args()
    if args.full:
        COUNTS.update(train=(10 ** 9, 10000), val=(10 ** 9, 400))
    OUT, PROC, ANN_ZIP = args.out, args.out / "processed", args.out / "annotations_trainval2017.zip"
    OUT.mkdir(parents=True, exist_ok=True)
    for split in COUNTS:
        (PROC / "images" / split).mkdir(parents=True, exist_ok=True)
        (PROC / "labels" / split).mkdir(parents=True, exist_ok=True)
    log(f"started, python {sys.version.split()[0]}, annotations: {ANN_ZIP}")
    if not ANN_ZIP.exists():
        log(f"downloading the COCO 2017 annotations (about 250 MB) to {ANN_ZIP} ...")
        tmp = ANN_ZIP.with_suffix(".part")
        with urllib.request.urlopen(f"{COCO}/annotations/annotations_trainval2017.zip", timeout=60) as r, \
                open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        tmp.rename(ANN_ZIP)

    jobs = []
    for split in COUNTS:
        jobs += [(split, im, boxes) for im, boxes in select(split)]
    log(f"downloading {len(jobs)} images with {THREADS} threads ...")
    done = ok = 0
    with ThreadPoolExecutor(args.threads) as pool:
        for res in pool.map(fetch, jobs):
            done += 1
            ok += res
            if done % 1000 == 0 or (len(jobs) < 10000 and done % 200 == 0):
                log(f"  {done}/{len(jobs)} ({ok} ok)")
    log(f"downloads finished: {ok}/{len(jobs)} ok")

    for split in COUNTS:
        imgs = list((PROC / "images" / split).glob("*.png"))
        boxes = sum(len(p.read_text().splitlines()) for p in (PROC / "labels" / split).glob("*.txt"))
        empty = sum(1 for p in (PROC / "labels" / split).glob("*.txt") if not p.read_text().strip())
        log(f"{split}: {len(imgs)} images, {boxes} person boxes, {empty} empty images")

    tgz = OUT / "edgeguard_coco_160x120.tgz"
    with tarfile.open(tgz, "w:gz") as tar:
        tar.add(PROC, arcname="processed")
    log(f"packed {tgz} ({tgz.stat().st_size / 1e6:.1f} MB)")
    log("BUILD DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
