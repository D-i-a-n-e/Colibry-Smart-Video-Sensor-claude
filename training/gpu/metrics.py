"""Metrics computed with the firmware post-processing.

Detections come from compare_formats.postprocess(), the Python copy of
firmware/edgeguard_postproc.c (checked equal to the C code on every image by
training/compare_formats.py), with the settings of firmware/app_config.h.
Matching and counting are those of training/evaluate.py, so every number here
is comparable with the rest of the repository.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "training"))
import evaluate as EV           # noqa: E402
import compare_formats as CF    # noqa: E402

THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8)


def gts_px(boxes_norm):
    """normalised (cx, cy, w, h) -> pixel (x0, y0, x1, y1), as evaluate.load_yolo."""
    return [[((cx - w / 2) * 160, (cy - h / 2) * 120, (cx + w / 2) * 160, (cy + h / 2) * 120)
             for cx, cy, w, h in b] for b in boxes_norm]


def fw_settings(contain=None):
    c = EV.fw_settings()
    if contain is not None:
        c["contain"] = contain
    return c


def _post_chunk(job):
    logits, c, thresholds = job
    return [[CF.postprocess(l, dict(c, thr=t)) for l in logits] for t in thresholds]


def detections(logits_hwc, thresholds, c, workers=None):
    """Firmware post-processing of every image at every threshold, on all CPU cores.
    Returns {threshold: [boxes per image]}."""
    import os
    from concurrent.futures import ProcessPoolExecutor
    workers = workers or min(os.cpu_count() or 1, 16)
    logits_hwc = np.asarray(logits_hwc, np.float32)
    # images without any cell above the lowest threshold need no post-processing
    lo = np.log(min(thresholds) / (1 - min(thresholds))) - 0.05
    busy = np.nonzero((logits_hwc[..., 0] >= lo).reshape(len(logits_hwc), -1).any(1))[0]
    res = {t: [[] for _ in range(len(logits_hwc))] for t in thresholds}
    if len(busy) == 0:
        return res
    chunks = np.array_split(busy, max(1, min(len(busy), workers * 4)))
    jobs = [(logits_hwc[ch], c, tuple(thresholds)) for ch in chunks]
    if workers > 1 and len(busy) > 32:
        with ProcessPoolExecutor(workers) as ex:
            outs = list(ex.map(_post_chunk, jobs))
    else:
        outs = [_post_chunk(j) for j in jobs]
    for ch, out in zip(chunks, outs):
        for ti, t in enumerate(thresholds):
            for k, i in enumerate(ch):
                res[t][i] = out[ti][k]
    return res


def evaluate_logits(logits_hwc, gts, thresholds=THRESHOLDS, contain=None):
    """logits [N,30,40,5]; gts: per image list of pixel boxes. One row per threshold."""
    c = fw_settings(contain)
    true = np.array([len(g) for g in gts])
    rows = []
    per_thr = detections(logits_hwc, thresholds, c)
    for thr in thresholds:
        dets = per_thr[thr]
        cm = EV.count_metrics([len(d) for d in dets], true)
        dm = EV.detection_metrics(dets, gts)
        rows.append({"threshold": thr, **dm, "exact": cm["exact"], "within_1": cm["within_1"],
                     "mae": cm["mae"], "counted": cm["counted"], "true": cm["true"]})
    return rows


def best_row(rows, key="f1"):
    return max(rows, key=lambda r: (r[key], -abs(r["threshold"] - 0.5)))


def own_test_set(path: Path):
    """dataset/ of the repository (images/ + labels/, no split): report only."""
    names, imgs, gts = EV.load_yolo(path)
    return names, imgs, gts
