#!/usr/bin/env python3
"""Python copy of the firmware background model (eg_bg.c), integer-exact.

Used by tools/gen_bg_golden.py (C == Python golden test) and to tune the
background gate offline without reflashing. Every computation follows eg_bg.c step by step (same
integer types, C division, arithmetic shifts), so a replay with the board's
settings gives the board's decisions. Keep both files in step.

Model: the 160x120 frame is reduced to 40x30 cell means (4x4 pixels, the NNPA
output grid). The background is a 40x30 grid in 8.8 fixed point.
"""
import math

import numpy as np

W, H = 40, 30
CELLS = W * H

WAIT, LEARN, READY, HOLD = 0, 1, 2, 3
STATE_NAME = {WAIT: "wait", LEARN: "learn", READY: "ok", HOLD: "hold"}
FLAT = 101            # region_ncc(): background and frame both flat

# app_config.h defaults (durations already turned into frames by the caller)
DEFAULTS = dict(fg_level=16, fg_pct=8, shift=1, flat_std=4, change_level=25, light_pct=60, light_ncc=50, light_all_pct=90,
                boot_frames=40, learn_frames=8, hold_frames=12, alpha_shift=6, margin=1, hold_margin=3)


def cdiv(a, b):
    """C integer division (truncates toward zero)."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def cells_of_image(img):
    """160x120 uint8 image -> 40x30 cell means, rounded like eg_bg_sample_*()."""
    s = img.astype(np.int64).reshape(H, 4, W, 4).sum(axis=(1, 3))
    return ((s + 8) >> 4).astype(np.int64).reshape(-1)


def box_cells(box):
    """Pixel box (x0, y0, x1, y1) -> cell range, at least 3 x 3 cells (eg_bg.c box_cells)."""
    x0, y0, x1, y1 = box
    cx0, cx1 = max(0, min(W, x0 >> 2)), max(0, min(W, (x1 + 3) >> 2))
    cy0, cy1 = max(0, min(H, y0 >> 2)), max(0, min(H, (y1 + 3) >> 2))

    def grow(a, b, hi):
        while b - a < 3:
            if a > 0:
                a -= 1
            if b - a < 3 and b < hi:
                b += 1
        return a, b
    cx0, cx1 = grow(cx0, cx1, W)
    cy0, cy1 = grow(cy0, cy1, H)
    return cx0, cy0, cx1, cy1


def box_mask(boxes, m):
    """Cells of the boxes grown by m cells (eg_bg.c set_box), flat bool array."""
    mask = np.zeros((H, W), bool)
    for b in boxes:
        cx0, cy0, cx1, cy1 = box_cells(b)
        mask[max(0, cy0 - m):min(H, cy1 + m), max(0, cx0 - m):min(W, cx1 + m)] = True
    return mask.ravel()


def masked_ncc(cur, bg8, sel, flat_std):
    """region_ncc over the selected cells (eg_bg.c masked_ncc)."""
    c = cur[sel].astype(np.int64)
    b = bg8[sel].astype(np.int64)
    n = int(c.size)
    sc, sb = int(c.sum()), int(b.sum())
    vc = n * int((c * c).sum()) - sc * sc
    vb = n * int((b * b).sum()) - sb * sb
    cov = n * int((c * b).sum()) - sc * sb
    flat = flat_std * flat_std * n * n
    if vb < flat:
        return FLAT if vc < flat else 0
    if vc < flat:
        return 0
    den = math.isqrt(vc) * math.isqrt(vb)
    r = cdiv(cov * 100, den)
    return max(-100, min(100, r))


def region_ncc(cur, bg8, rect, flat_std):
    """Zero-mean normalised correlation (percent, -100..100) of frame and
    background over a cell rectangle; FLAT if both are flat; 0 if only the
    frame is flat (something uniform covers a textured background)."""
    cx0, cy0, cx1, cy1 = rect
    c = cur.reshape(H, W)[cy0:cy1, cx0:cx1].astype(np.int64).ravel()
    b = bg8.reshape(H, W)[cy0:cy1, cx0:cx1].astype(np.int64).ravel()
    n = int(c.size)
    sc, sb = int(c.sum()), int(b.sum())
    vc = n * int((c * c).sum()) - sc * sc
    vb = n * int((b * b).sum()) - sb * sb
    cov = n * int((c * b).sum()) - sc * sb
    flat = flat_std * flat_std * n * n
    if vb < flat:
        return FLAT if vc < flat else 0
    if vc < flat:
        return 0
    den = math.isqrt(vc) * math.isqrt(vb)
    r = cdiv(cov * 100, den)
    return max(-100, min(100, r))


def region_fg(cur, bg8, rect, level, flat_std, shift=1):
    """Percent of the rectangle's cells that differ from the background after
    a brightness fit cur ~ gain * bg + offset over the rectangle (gain clamped
    to 1/2 .. 2; gain 1 if the background is flat). A cell differs if its
    residual exceeds 'level' grey levels against the background cell AND
    against every background cell within +-shift cells (camera shake of a few
    pixels moves edges by one cell). Integer form of eg_bg.c region_fg."""
    cx0, cy0, cx1, cy1 = rect
    c = cur.reshape(H, W)[cy0:cy1, cx0:cx1].astype(np.int64).ravel()
    b = bg8.reshape(H, W)[cy0:cy1, cx0:cx1].astype(np.int64).ravel()
    n = int(c.size)
    sc, sb = int(c.sum()), int(b.sum())
    vb = n * int((b * b).sum()) - sb * sb
    cov = n * int((c * b).sum()) - sc * sb
    if vb < flat_std * flat_std * n * n:
        num, den = 1, 1
    elif 2 * cov < vb:
        num, den = 1, 2
    elif cov > 2 * vb:
        num, den = 2, 1
    else:
        num, den = cov, vb
    lim = level * n * den
    bg2 = bg8.reshape(H, W).astype(np.int64)
    fg = 0
    k = 0
    for y in range(cy0, cy1):
        for x in range(cx0, cx1):
            a = int(c[k]) * n - sc
            k += 1
            hit = True                 # differs from every background cell within +-shift
            for yy in range(max(0, y - shift), min(H, y + shift + 1)):
                for xx in range(max(0, x - shift), min(W, x + shift + 1)):
                    if abs(a * den - num * (int(bg2[yy, xx]) * n - sb)) <= lim:
                        hit = False
                        break
                if not hit:
                    break
            fg += hit
    return fg * 100 // n


class Background:
    def __init__(self, **cfg):
        self.cfg = dict(DEFAULTS, **cfg)
        self.bg = np.zeros(CELLS, np.int64)        # 8.8 fixed point
        self.cur = np.zeros(CELLS, np.int64)
        self.state, self.count, self.have_bg = WAIT, 0, False
        self.changed_pct = self.g_ncc = self.mean_cur = self.mean_bg = 0
        self.free_pct = 100
        self.event = None
        self.decisions = []                        # per box of the last gate: (box, fg %, dropped)
        self.n_light = 0
        self.mask = np.zeros(CELLS, bool)          # protected cells (people), from eg_bg_update

    # ---- eg_bg_calibrate
    def calibrate(self):
        self.state, self.count = LEARN, 0

    def bg8(self):
        return (self.bg + 128) >> 8

    # ---- eg_bg_frame: state machine + global statistics over the cells outside
    # people (last mask + this frame's boxes). True = hold: no new tracks.
    def frame(self, cur, boxes=()):
        c = self.cfg
        self.cur = np.asarray(cur, np.int64)
        self.event = None
        if self.state == WAIT:
            self.count += 1
            if self.count >= c["boot_frames"]:
                self.state, self.count = LEARN, 0
            return False
        if self.state == LEARN:
            self.count += 1
            if self.count == 1:
                self.bg = self.cur << 8
            else:
                d = (self.cur << 8) - self.bg
                self.bg = self.bg + np.array([cdiv(int(v), self.count) for v in d], np.int64)
            if self.count >= c["learn_frames"]:
                self.state, self.count, self.have_bg = READY, 0, True
                self.event = "learned"
            return False
        b8 = self.bg8()
        diff = np.abs(self.cur - b8)
        free = ~(self.mask | box_mask(list(boxes)[:16], c["margin"]))
        n_free = int(np.count_nonzero(free))
        if n_free < CELLS // 4:
            free, n_free = np.ones(CELLS, bool), CELLS
        self.free_pct = n_free * 100 // CELLS
        self.changed_pct = int(np.count_nonzero((diff > c["change_level"]) & free)) * 100 // n_free
        self.g_ncc = masked_ncc(self.cur, b8, free, c["flat_std"])
        self.mean_cur = int(self.cur.sum()) // CELLS
        self.mean_bg = int(b8.sum()) // CELLS
        if self.state == READY:
            if ((self.changed_pct >= c["light_pct"] and self.g_ncc >= c["light_ncc"]) or
                    self.changed_pct >= c["light_all_pct"]):
                self.state, self.count = HOLD, 0
                self.relearn()
                self.event = "light"
                self.n_light += 1
                return True
            return False
        # HOLD: follow the frame while auto-exposure settles (people re-lit)
        self.relearn()
        self.count += 1
        if self.count >= c["hold_frames"]:
            self.state, self.count = READY, 0
            return False
        return True

    # ---- relearn: background = frame, except protected cells (people seen
    # before the change), where the old background is re-lit with the gain /
    # offset that maps the old background onto the frame elsewhere.
    def relearn(self):
        free = ~self.mask
        b8 = self.bg8()
        n = int(np.count_nonzero(free))
        if n == CELLS or n < CELLS // 4:
            self.bg = self.cur << 8
            return
        c, b = self.cur[free], b8[free]
        sc, sb = int(c.sum()), int(b.sum())
        vb = n * int((b * b).sum()) - sb * sb
        cov = n * int((c * b).sum()) - sc * sb
        if vb <= 0:
            num, den = 1, 1
        else:
            num, den = cov, vb
            if 4 * num < den:                 # gain clamped to 1/4 .. 4
                num, den = 1, 4
            elif num > 4 * den:
                num, den = 4, 1
        out = self.cur << 8
        for i in np.nonzero(self.mask)[0]:
            # gain * (bg - mean_b) + mean_c, in 8.8: ((b*n - sb) * num / den + sc) * 256 / n
            v = cdiv((cdiv((int(b8[i]) * n - sb) * num, den) + sc) * 256, n)
            out[i] = max(0, min(255 << 8, v))
        self.bg = out

    # ---- eg_bg_gate: boxes -> boxes kept (matching the background are dropped)
    def gate(self, boxes):
        self.decisions = []
        if self.state not in (READY, HOLD):
            self.decisions = [(b, None, False) for b in boxes]
            return list(boxes)
        b8 = self.bg8()
        kept = []
        for b in boxes:
            r = region_fg(self.cur, b8, box_cells(b), self.cfg["fg_level"], self.cfg["flat_std"],
                          self.cfg["shift"])
            drop = r < self.cfg["fg_pct"]
            self.decisions.append((b, r, drop))
            if not drop:
                kept.append(b)
        return kept

    # ---- eg_bg_update: slow update outside people (tracks + kept boxes)
    def update(self, protect_boxes):
        if self.state not in (READY, HOLD):
            return
        self.mask = box_mask(protect_boxes, self.cfg["hold_margin" if self.state == HOLD else "margin"])
        if self.state == HOLD:         # relearn() follows the frame meanwhile
            return
        free = ~self.mask
        d = (self.cur << 8) - self.bg
        self.bg[free] = self.bg[free] + (d[free] >> self.cfg["alpha_shift"])


def floor_log2(n):
    """eg_bg alpha: largest s with 2**s <= n (n >= 1)."""
    s = 0
    while (1 << (s + 1)) <= n:
        s += 1
    return s


def frames_cfg(fps, boot_ms=5000, learn_ms=1000, hold_ms=1500, tau_ms=8000, **rest):
    """Durations -> frames at this frame rate, like main.c apply_fps()."""
    def fr(ms, hi=65535):
        return max(1, min(hi, (ms * fps + 500) // 1000))
    return dict(rest, boot_frames=fr(boot_ms), learn_frames=fr(learn_ms), hold_frames=fr(hold_ms),
                alpha_shift=floor_log2(fr(tau_ms)))
