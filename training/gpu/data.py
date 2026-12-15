"""Training data: 160x120 grey images + YOLO labels, augmentation, grid targets.

Folder format (made by training/build_coco_160x120.py):
    <root>/images/<split>/*.png   160x120 grey
    <root>/labels/<split>/*.txt   "0 cx cy w h" per person, normalised; empty = nobody

The encoding and the augmentation are those of training/train_edgeguard.py
(the Keras model on the board), so results stay comparable; added here:
sensor-like degradations (blur, down/up-sampling, noise, vignetting) that bring
COCO photos closer to the PAG7920LT camera.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

try:                    # torch is only needed for training (not for to_tflite.py)
    import torch
    _Dataset = torch.utils.data.Dataset
except ImportError:     # pragma: no cover
    torch, _Dataset = None, object

IMAGE_H, IMAGE_W = 120, 160
GRID_H, GRID_W = 30, 40
MIN_POS_H = 16      # px: smallest person used as a positive
MIN_IGN_H = 8       # px: people between MIN_IGN_H and MIN_POS_H are ignored


# ---------------------------------------------------------------- loading
def load_split(roots, split):
    """All images of <root>/images/<split> for every root -> uint8 [N,120,160], boxes list.

    The decoded arrays are cached next to the first root (.cache_<split>_<hash>.npz),
    so the next runs start in seconds instead of minutes."""
    files = []
    for r in roots:
        files += sorted((Path(r) / "images" / split).glob("*.png"))
    if not files:
        sys.exit(f"no images in {[str(Path(r) / 'images' / split) for r in roots]}")
    key = hashlib.md5("\n".join(str(f) for f in files).encode()).hexdigest()[:10]
    cache = Path(roots[0]) / f".cache_{split}_{key}.npz"
    if cache.exists():
        z = np.load(cache, allow_pickle=True)
        return z["imgs"], list(z["boxes"])
    imgs, boxes = np.zeros((len(files), IMAGE_H, IMAGE_W), np.uint8), []
    for i, p in enumerate(files):
        im = Image.open(p).convert("L")
        if im.size != (IMAGE_W, IMAGE_H):
            sys.exit(f"{p}: {im.size}, expected 160x120")
        imgs[i] = np.asarray(im)
        lab = p.parents[2] / "labels" / split / f"{p.stem}.txt"
        b = [tuple(map(float, l.split()[1:5])) for l in lab.read_text().splitlines() if l.strip()] \
            if lab.exists() else []
        boxes.append(np.asarray(b, np.float32).reshape(-1, 4))
        if i % 5000 == 0:
            print(f"  loading {split}: {i}/{len(files)}", flush=True)
    obj = np.empty(len(boxes), object)
    obj[:] = boxes
    try:                                  # atomic: several runs may start together
        tmp = cache.with_name(f"{cache.stem}.{os.getpid()}.tmp.npz")
        np.savez(tmp, imgs=imgs, boxes=obj)
        os.replace(tmp, cache)
    except OSError:
        pass
    return imgs, boxes


def load_val(roots, n=500, seed=0):
    """COCO validation subset used to compare FP32 / Aidge / TFLite on the same images:
    uint8 images and pixel boxes. n = 0 -> all."""
    roots = [Path(r) for r in roots]
    if not any((r / "images" / "val").exists() for r in roots):
        raise FileNotFoundError(f"no images/val in {[str(r) for r in roots]}")
    x, b = load_split(roots, "val")
    if n:
        idx = np.random.default_rng(seed).permutation(len(x))[:n]
        x, b = x[idx], [b[i] for i in idx]
    gts = [[((cx - w / 2) * IMAGE_W, (cy - h / 2) * IMAGE_H, (cx + w / 2) * IMAGE_W, (cy + h / 2) * IMAGE_H)
            for cx, cy, w, h in bb] for bb in b]
    return x, gts


# ---------------------------------------------------------------- targets
def encode(boxes: np.ndarray) -> np.ndarray:
    """Target grid [30,40,5]: obj = 1 positive, 0 negative, -1 ignored; then ox, oy, w, h."""
    t = np.zeros((GRID_H, GRID_W, 5), np.float32)
    order = np.argsort(-(boxes[:, 2] * boxes[:, 3])) if len(boxes) else []
    for i in order:
        cx, cy, w, h = boxes[i]
        hp = h * IMAGE_H
        col = min(max(int(cx * GRID_W), 0), GRID_W - 1)
        row = min(max(int(cy * GRID_H), 0), GRID_H - 1)
        if hp < MIN_IGN_H:
            continue
        r0, r1, c0, c1 = max(row - 1, 0), min(row + 2, GRID_H), max(col - 1, 0), min(col + 2, GRID_W)
        nb = t[r0:r1, c0:c1, 0]
        nb[nb == 0] = -1                      # ignore zone around every person
        if hp < MIN_POS_H:
            t[row, col, 0] = -1
            continue
        if t[row, col, 0] == 1:               # cell taken by a larger person
            continue
        t[row, col] = (1.0, cx * GRID_W - col, cy * GRID_H - row, w, h)
    return t


# ---------------------------------------------------------------- augmentation
def _resize(img, w, h):
    return np.asarray(Image.fromarray(img.astype(np.uint8)).resize((w, h), Image.BILINEAR), np.float32)


def augment(img, boxes, pool, rng, strength=1.0):
    img = img.astype(np.float32)
    b = boxes.copy()
    r = rng.random()
    if r < 0.30:                                   # zoom-out onto another image
        s = rng.uniform(0.35, 0.85)
        nw, nh = int(IMAGE_W * s), int(IMAGE_H * s)
        small = _resize(img, nw, nh)
        bg_img, bg_boxes = pool(rng)
        canvas = bg_img.astype(np.float32).copy()
        x0, y0 = rng.integers(0, IMAGE_W - nw + 1), rng.integers(0, IMAGE_H - nh + 1)
        keep = [tuple(x) for x in bg_boxes
                if not (x0 <= x[0] * IMAGE_W <= x0 + nw and y0 <= x[1] * IMAGE_H <= y0 + nh)]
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
            canvas[qy:qy + IMAGE_H // 2, qx:qx + IMAGE_W // 2] = _resize(qi, IMAGE_W // 2, IMAGE_H // 2)
            allb += [((qx + cx * IMAGE_W / 2) / IMAGE_W, (qy + cy * IMAGE_H / 2) / IMAGE_H, w / 2, h / 2)
                     for cx, cy, w, h in qb]
        img, b = canvas, np.asarray(allb, np.float32).reshape(-1, 4)
    elif r < 0.65:                                 # zoom-in crop (bigger people)
        s = rng.uniform(0.6, 0.9)
        cw, ch = int(IMAGE_W * s), int(IMAGE_H * s)
        x0, y0 = rng.integers(0, IMAGE_W - cw + 1), rng.integers(0, IMAGE_H - ch + 1)
        img = _resize(img[y0:y0 + ch, x0:x0 + cw], IMAGE_W, IMAGE_H)
        nb = []
        for cx, cy, w, h in b:                     # clip boxes; drop the mostly cut ones
            l, t_, rr, bb = (cx - w / 2) * IMAGE_W, (cy - h / 2) * IMAGE_H, (cx + w / 2) * IMAGE_W, (cy + h / 2) * IMAGE_H
            L, T, R, B = max(l, x0), max(t_, y0), min(rr, x0 + cw), min(bb, y0 + ch)
            if R <= L or B <= T:
                continue
            vis = (R - L) * (B - T) / max((rr - l) * (bb - t_), 1e-6)
            box = ((L + R) / 2 - x0) / cw, ((T + B) / 2 - y0) / ch, (R - L) / cw, (B - T) / ch
            if vis >= 0.6:
                nb.append(box)
            else:                                  # a cut person: neither positive nor negative
                nb.append((box[0], box[1], box[2], min(box[3], (MIN_POS_H - 1) / IMAGE_H)))
        b = np.asarray(nb, np.float32).reshape(-1, 4)
    if rng.random() < 0.5:                         # horizontal flip
        img = img[:, ::-1]
        if len(b):
            b[:, 0] = 1.0 - b[:, 0]
    # photometric: contrast, brightness, gamma
    img = (img - 128) * rng.uniform(1 - 0.4 * strength, 1 + 0.4 * strength) + 128 + rng.uniform(-40, 40) * strength
    img = np.clip(img, 0, 255)
    img = 255.0 * (img / 255.0) ** rng.uniform(0.7, 1.4)
    # sensor-like degradations
    if rng.random() < 0.25 * strength:             # optics / focus blur
        img = np.asarray(Image.fromarray(img.astype(np.uint8)).filter(
            ImageFilter.GaussianBlur(rng.uniform(0.4, 1.2))), np.float32)
    if rng.random() < 0.15 * strength:             # lower effective resolution
        f = rng.uniform(0.5, 0.8)
        img = _resize(_resize(img, int(IMAGE_W * f), int(IMAGE_H * f)), IMAGE_W, IMAGE_H)
    if rng.random() < 0.2 * strength:              # vignetting
        yy, xx = np.mgrid[0:IMAGE_H, 0:IMAGE_W]
        d = ((xx - IMAGE_W / 2) / (IMAGE_W / 2)) ** 2 + ((yy - IMAGE_H / 2) / (IMAGE_H / 2)) ** 2
        img = img * (1 - rng.uniform(0.1, 0.35) * d / 2)
    if rng.random() < 0.35 * strength:             # sensor noise
        img = img + rng.normal(0, rng.uniform(2, 8), img.shape)
    return np.clip(img, 0, 255).astype(np.uint8), b


class DetectionSet(_Dataset):
    """Returns (uint8 image [1,120,160], target [30,40,5])."""

    def __init__(self, imgs, boxes, aug, seed=0, strength=1.0):
        self.imgs, self.boxes, self.aug, self.seed, self.strength = imgs, boxes, aug, seed, strength
        self.epoch = 0

    def __len__(self):
        return len(self.imgs)

    def _pool(self, rng):
        j = rng.integers(0, len(self.imgs))
        return self.imgs[j], self.boxes[j]

    def __getitem__(self, i):
        img, b = self.imgs[i], self.boxes[i]
        if self.aug:
            rng = np.random.default_rng((self.seed, self.epoch, i))
            img, b = augment(img, b, self._pool, rng, self.strength)
        return torch.from_numpy(np.ascontiguousarray(img)[None]), torch.from_numpy(encode(b))
