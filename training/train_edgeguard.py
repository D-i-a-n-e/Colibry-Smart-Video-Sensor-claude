#!/usr/bin/env python3
"""Train the EdgeGuard person detector (160x120 grayscale -> 40x30x5 grid).

Builds on scripts/model/train_colibry_person_detector.py (same data format,
same decoder and evaluation code, so results are comparable) and fixes what
the phase-5 audit pointed at:

  1. Ignore zone: cells next to a person's centre cell are neither positive nor
     negative. The phase-5 loss picked exactly those cells as "hard negatives",
     teaching the model to fire around people -> 35-48 false boxes per image.
  2. Small people: people 8..MIN_POS_H px tall are ignored (not negatives), and
     positives start at 16 px, matching the far-away walkers in the own dataset.
  3. Augmentation: horizontal flip, brightness/contrast/gamma, and zoom-out /
     2x2 mosaic, which shrink people to the sizes seen in the target scenes.
  4. Enough training: cosine learning-rate schedule over many epochs (phase 5
     ran 5 epochs).

    uv run python training/train_edgeguard.py --dataset ~/edgeguard_data/processed --own dataset --out runs/coco --epochs 60
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import tensorflow as tf
import tf_keras as keras
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from edgeguard_model import build_edgeguard_model, GRID_W, GRID_H, IMAGE_W, IMAGE_H  # noqa: E402

MIN_POS_H = 16      # px: smallest person used as a positive
MIN_IGN_H = 8       # px: people between MIN_IGN_H and MIN_POS_H are ignored
ALL_NEG_WEIGHT = 0.5
GIOU_WEIGHT = 1.0


# ---------------------------------------------------------------- data
def load_dir(dataset: Path, split: str):
    imgs, boxes = [], []
    for p in sorted((dataset / "images" / split).glob("*.png")):
        imgs.append(np.asarray(Image.open(p).convert("L"), dtype=np.uint8))
        lab = dataset / "labels" / split / f"{p.stem}.txt"
        b = [tuple(map(float, l.split()[1:])) for l in lab.read_text().splitlines() if l.strip()]
        boxes.append(np.asarray(b, dtype=np.float32).reshape(-1, 4))   # cx, cy, w, h (normalized)
    return np.stack(imgs), boxes


def encode(boxes: np.ndarray) -> np.ndarray:
    """Target grid: [obj, ox, oy, w, h]; obj = 1 positive, 0 negative, -1 ignore."""
    t = np.zeros((GRID_H, GRID_W, 5), np.float32)
    order = np.argsort(-(boxes[:, 2] * boxes[:, 3])) if len(boxes) else []
    for i in order:
        cx, cy, w, h = boxes[i]
        hp = h * IMAGE_H
        col = min(int(cx * GRID_W), GRID_W - 1)
        row = min(int(cy * GRID_H), GRID_H - 1)
        if hp < MIN_IGN_H:
            continue
        r0, r1, c0, c1 = max(row - 1, 0), min(row + 2, GRID_H), max(col - 1, 0), min(col + 2, GRID_W)
        neighbours = t[r0:r1, c0:c1, 0]
        neighbours[neighbours == 0] = -1          # ignore zone around every person
        if hp < MIN_POS_H:
            t[row, col, 0] = -1
            continue
        if t[row, col, 0] == 1:                   # cell taken by a larger person
            continue
        t[row, col] = (1.0, cx * GRID_W - col, cy * GRID_H - row, w, h)
    return t


def augment(img: np.ndarray, boxes: np.ndarray, pool, rng):
    img = img.astype(np.float32)
    b = boxes.copy()
    r = rng.random()
    if r < 0.30:                                   # zoom-out onto another image
        s = rng.uniform(0.35, 0.85)
        nw, nh = int(IMAGE_W * s), int(IMAGE_H * s)
        small = np.asarray(Image.fromarray(img.astype(np.uint8)).resize((nw, nh), Image.BILINEAR), np.float32)
        bg_img, bg_boxes = pool(rng)
        canvas = bg_img.astype(np.float32).copy()
        x0, y0 = rng.integers(0, IMAGE_W - nw + 1), rng.integers(0, IMAGE_H - nh + 1)
        # keep background people that are not covered by the pasted image
        keep = []
        for cx, cy, w, h in bg_boxes:
            px, py = cx * IMAGE_W, cy * IMAGE_H
            if not (x0 <= px <= x0 + nw and y0 <= py <= y0 + nh):
                keep.append((cx, cy, w, h))
        canvas[y0:y0 + nh, x0:x0 + nw] = small
        img = canvas
        moved = [((x0 + cx * nw) / IMAGE_W, (y0 + cy * nh) / IMAGE_H, w * s, h * s) for cx, cy, w, h in b]
        b = np.asarray(keep + moved, np.float32).reshape(-1, 4)
    elif r < 0.50:                                 # 2x2 mosaic, people at half size
        canvas = np.zeros((IMAGE_H, IMAGE_W), np.float32)
        allb = []
        for q in range(4):
            qi, qb = (img, b) if q == 0 else pool(rng)
            qx, qy = (q % 2) * IMAGE_W // 2, (q // 2) * IMAGE_H // 2
            canvas[qy:qy + IMAGE_H // 2, qx:qx + IMAGE_W // 2] = np.asarray(
                Image.fromarray(qi.astype(np.uint8)).resize((IMAGE_W // 2, IMAGE_H // 2), Image.BILINEAR), np.float32)
            allb += [((qx + cx * IMAGE_W / 2) / IMAGE_W, (qy + cy * IMAGE_H / 2) / IMAGE_H, w / 2, h / 2) for cx, cy, w, h in qb]
        img, b = canvas, np.asarray(allb, np.float32).reshape(-1, 4)
    if rng.random() < 0.5:                         # horizontal flip
        img = img[:, ::-1]
        if len(b):
            b[:, 0] = 1.0 - b[:, 0]
    # photometric: contrast, brightness, gamma, noise
    img = (img - 128) * rng.uniform(0.6, 1.4) + 128 + rng.uniform(-40, 40)
    img = np.clip(img, 0, 255)
    img = 255.0 * (img / 255.0) ** rng.uniform(0.7, 1.4)
    if rng.random() < 0.3:
        img = img + rng.normal(0, rng.uniform(2, 8), img.shape)
    return np.clip(img, 0, 255).astype(np.uint8), b


class Batches(keras.utils.Sequence):
    def __init__(self, imgs, boxes, batch, aug, seed=0):
        self.imgs, self.boxes, self.batch, self.aug = imgs, boxes, batch, aug
        self.rng = np.random.default_rng(seed)
        self.idx = np.arange(len(imgs))
        self.on_epoch_end()

    def __len__(self):
        return math.ceil(len(self.imgs) / self.batch)

    def on_epoch_end(self):
        if self.aug:
            self.rng.shuffle(self.idx)

    def _pool(self, rng):
        j = rng.integers(0, len(self.imgs))
        return self.imgs[j], self.boxes[j]

    def __getitem__(self, k):
        ids = self.idx[k * self.batch:(k + 1) * self.batch]
        xs, ys = [], []
        for i in ids:
            img, b = self.imgs[i], self.boxes[i]
            if self.aug:
                img, b = augment(img, b, self._pool, self.rng)
            xs.append(img.astype(np.float32)[..., None] / 255.0)
            ys.append(encode(b))
        return np.stack(xs), np.stack(ys)


# ---------------------------------------------------------------- loss
def detection_loss(y_true, y_pred):
    obj = y_true[..., 0]
    pos = tf.cast(obj > 0.5, tf.float32)
    neg = tf.cast(tf.abs(obj) < 0.5, tf.float32)
    logits = y_pred[..., 0]
    bce = tf.nn.sigmoid_cross_entropy_with_logits(labels=pos, logits=logits)

    pos_cnt = tf.reduce_sum(pos, axis=[1, 2])
    has_pos = tf.cast(pos_cnt > 0, tf.float32)
    pos_img = tf.reduce_sum(bce * pos, axis=[1, 2]) / tf.maximum(pos_cnt, 1.0)
    pos_loss = tf.reduce_sum(pos_img * has_pos) / tf.maximum(tf.reduce_sum(has_pos), 1.0)

    # hard negatives: top-k background cells per image (outside ignore zones)
    neg_bce = tf.reshape(bce * neg - (1.0 - neg) * 1e3, [tf.shape(bce)[0], -1])
    k = 64
    top = tf.math.top_k(neg_bce, k=k, sorted=False).values
    hard_neg = tf.reduce_mean(tf.maximum(top, 0.0))
    all_neg = tf.reduce_sum(bce * neg) / tf.maximum(tf.reduce_sum(neg), 1.0)
    obj_loss = pos_loss + hard_neg + ALL_NEG_WEIGHT * 20.0 * all_neg

    tv = y_true[..., 1:5]
    pv = tf.sigmoid(y_pred[..., 1:5])
    rows = tf.cast(tf.range(GRID_H)[None, :, None], tf.float32)
    cols = tf.cast(tf.range(GRID_W)[None, None, :], tf.float32)

    def corners(v):
        x = (cols + v[..., 0]) / GRID_W
        y = (rows + v[..., 1]) / GRID_H
        return x - v[..., 2] / 2, y - v[..., 3] / 2, x + v[..., 2] / 2, y + v[..., 3] / 2

    tx1, ty1, tx2, ty2 = corners(tv)
    px1, py1, px2, py2 = corners(pv)
    inter = tf.maximum(tf.minimum(tx2, px2) - tf.maximum(tx1, px1), 0) * tf.maximum(tf.minimum(ty2, py2) - tf.maximum(ty1, py1), 0)
    union = (tx2 - tx1) * (ty2 - ty1) + (px2 - px1) * (py2 - py1) - inter
    iou = inter / (union + 1e-7)
    enc = (tf.maximum(tx2, px2) - tf.minimum(tx1, px1)) * (tf.maximum(ty2, py2) - tf.minimum(ty1, py1))
    giou = iou - (enc - union) / (enc + 1e-7)
    n = tf.maximum(tf.reduce_sum(pos), 1.0)
    giou_loss = tf.reduce_sum((1 - giou) * pos) / n
    err = tf.abs(pv - tv)
    huber = tf.where(err <= 0.1, 0.5 * err ** 2, 0.1 * (err - 0.05))
    coord = tf.reduce_sum(huber * pos[..., None]) / (n * 4)
    return obj_loss + GIOU_WEIGHT * giou_loss + coord


# ---------------------------------------------------------------- evaluation
def decode(raw, score_floor=0.05, nms_iou=0.5):
    """Same maths as decode_predictions() in the phase-5 training script."""
    rows, cols = np.meshgrid(np.arange(GRID_H, dtype=np.float32), np.arange(GRID_W, dtype=np.float32), indexing="ij")
    v = 1 / (1 + np.exp(-np.clip(raw[..., 1:5], -30, 30)))
    s = 1 / (1 + np.exp(-np.clip(raw[..., 0], -30, 30)))
    cx, cy = (cols + v[..., 0]) / GRID_W, (rows + v[..., 1]) / GRID_H
    w, h = v[..., 2], v[..., 3]
    boxes = np.stack([np.clip(cx - w / 2, 0, 1), np.clip(cy - h / 2, 0, 1),
                      np.clip(cx + w / 2, 0, 1), np.clip(cy + h / 2, 0, 1)], -1).reshape(-1, 4)
    s = s.reshape(-1)
    keep = s >= score_floor
    boxes, s = boxes[keep], s[keep]
    if not len(s):
        return []
    sel = tf.image.non_max_suppression(boxes[:, [1, 0, 3, 2]], s, 100, nms_iou, score_floor).numpy()
    return [(boxes[i], float(s[i])) for i in sel]


def iou_xyxy(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter + 1e-9)


def evaluate(dets_all, gts_all, thr, min_gt_h=MIN_POS_H):
    """Greedy one-to-one matching at IoU >= 0.5 (same as phase-5 evaluate_predictions).
    GT people under min_gt_h px are not required, and detections on them are not
    counted as false positives."""
    tp = fp = fn = neg = neg_hit = 0
    for dets, gt in zip(dets_all, gts_all):
        gx = [(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, h * IMAGE_H) for cx, cy, w, h in gt]
        req = [g for g in gx if g[4] >= min_gt_h]
        opt = [g for g in gx if g[4] < min_gt_h]
        chosen = [d for d in dets if d[1] >= thr]
        if not gx:
            neg += 1
            neg_hit += bool(chosen)
        used = set()
        for box, _ in chosen:
            best, bi = 0, -1
            for i, g in enumerate(req):
                if i not in used and iou_xyxy(box, g) > best:
                    best, bi = iou_xyxy(box, g), i
            if bi >= 0 and best >= 0.5:
                tp += 1
                used.add(bi)
            elif not any(iou_xyxy(box, g) >= 0.5 for g in opt):
                fp += 1
        fn += len(req) - len(used)
    p, r = tp / max(tp + fp, 1), tp / max(tp + fn, 1)
    return dict(threshold=thr, tp=tp, fp=fp, fn=fn, precision=round(p, 4), recall=round(r, 4),
                f1=round(2 * p * r / max(p + r, 1e-12), 4),
                fp_per_image=round(fp / max(len(gts_all), 1), 3),
                empty_images_with_detections=f"{neg_hit}/{neg}")


def count_accuracy(model, own_dir: Path, thresholds):
    """Test set (dataset/: images/ + YOLO labels/): true count = number of boxes.
    Report only: these images are never used for training or model selection."""
    files = sorted((own_dir / "images").glob("*.png"))
    truth = np.array([sum(1 for l in (own_dir / "labels" / f"{p.stem}.txt").read_text().splitlines() if l.strip())
                      for p in files])
    x = np.stack([np.asarray(Image.open(p).convert("L"), np.float32)[..., None] / 255 for p in files])
    raw = model.predict(x, batch_size=32, verbose=0)
    dets = [decode(r) for r in raw]
    out = []
    for thr in thresholds:
        pred = np.array([sum(s >= thr for _, s in d) for d in dets])
        out.append(dict(threshold=thr, exact=round(float((pred == truth).mean()), 4),
                        within_1=round(float((abs(pred - truth) <= 1).mean()), 4),
                        mae=round(float(abs(pred - truth).mean()), 3),
                        total_true=int(truth.sum()), total_pred=int(pred.sum())))
    return out, files, dets, truth


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", type=Path, required=True)
    ap.add_argument("--own", type=Path, default=None,
                    help="test set to report counts on, never trained on (e.g. dataset/)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--stem", type=int, default=16)
    ap.add_argument("--features", type=int, default=32)
    ap.add_argument("--blocks", type=int, default=8)
    ap.add_argument("--kernel", type=int, default=5)
    ap.add_argument("--init", type=Path, default=None, help="start from these weights (fine-tuning)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    tf.random.set_seed(0)

    xtr, btr = load_dir(args.dataset, "train")
    xva, bva = load_dir(args.dataset, "val")
    print(f"train {len(xtr)} images / {sum(len(b) for b in btr)} people; val {len(xva)} / {sum(len(b) for b in bva)}", flush=True)

    model = build_edgeguard_model(args.stem, args.features, args.blocks, args.kernel)
    if args.init:
        model.load_weights(str(args.init))
    steps = max(math.ceil(len(xtr) / args.batch) * args.epochs, 1)
    sched = keras.optimizers.schedules.CosineDecay(args.lr, steps, alpha=0.02)
    model.compile(optimizer=keras.optimizers.Adam(sched), loss=detection_loss)
    print(f"model params {model.count_params()}", flush=True)

    train_seq = Batches(xtr, btr, args.batch, aug=True, seed=1)
    val_seq = Batches(xva, bva, args.batch, aug=False)
    ckpt = args.out / "best.weights.h5"
    if args.epochs == 0:            # evaluate only: --epochs 0 --init weights.h5
        model.save_weights(str(ckpt))
    else:
      model.fit(train_seq, validation_data=val_seq, epochs=args.epochs, verbose=2,
              callbacks=[keras.callbacks.ModelCheckpoint(str(ckpt), monitor="val_loss", save_best_only=True,
                                                         save_weights_only=True),
                         keras.callbacks.CSVLogger(str(args.out / "history.csv"))])
    model.load_weights(str(ckpt))
    model.save(str(args.out / "edgeguard_detector.keras"))

    raw = model.predict(xva.astype(np.float32)[..., None] / 255, batch_size=64, verbose=0)
    dets = [decode(r) for r in raw]
    report = {"model": vars(args) | {"dataset": str(args.dataset), "out": str(args.out), "own": str(args.own),
                                     "init": str(args.init)},
              "params": model.count_params(),
              "val_coco_160x120": [evaluate(dets, bva, t) for t in (0.25, 0.35, 0.5, 0.6, 0.7, 0.8)]}
    if args.own:
        report["own_images_count"], *_ = count_accuracy(model, args.own, (0.3, 0.4, 0.5, 0.6, 0.7, 0.8))
    (args.out / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
