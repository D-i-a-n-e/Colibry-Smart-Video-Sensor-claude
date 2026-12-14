/*
 * EdgeGuard background model and gate. See eg_bg.h. Integer arithmetic only
 * (int64 for sums of products), mirrored exactly by tools/eg_bg.py.
 */
#include "eg_bg.h"
#include <string.h>

#define BG8(bg, i) ((uint8_t)(((uint32_t)(bg)->bg[i] + 128u) >> 8))

static int mask_get(const eg_bg_t *bg, int i) { return (bg->mask[i >> 3] >> (i & 7)) & 1; }
static int bit_get(const uint8_t *m, int i) { return (m[i >> 3] >> (i & 7)) & 1; }

void eg_bg_default_config(eg_bg_config_t *c) {
  c->fg_level = 16;
  c->fg_pct = 8;
  c->shift = 1;
  c->flat_std = 4;
  c->change_level = 25;
  c->light_pct = 60;
  c->light_ncc = 50;
  c->light_all_pct = 90;
  c->margin = 1;
  c->hold_margin = 3;
  c->alpha_shift = 6;
  c->boot_frames = 40;
  c->learn_frames = 8;
  c->hold_frames = 12;
}

void eg_bg_init(eg_bg_t *bg, const eg_bg_config_t *cfg) {
  memset(bg, 0, sizeof(*bg));
  bg->cfg = *cfg;
  bg->state = EG_BG_WAIT;
  bg->free_pct = 100;
}

void eg_bg_calibrate(eg_bg_t *bg) {
  bg->state = EG_BG_LEARN;
  bg->count = 0;
}

/* ---- Sampling ----------------------------------------------------------
 * NNPA input layout (depth 1, packing level 3): image row y is 10 memory
 * words of 16 bytes; word j holds pixels 16j..16j+15 as 8 pixel pairs, bytes
 * 0..7 one pixel of pairs 0..7 and bytes 8..15 the other. A 4-pixel cell m
 * (0..3) of word j is pairs 2m, 2m+1: bytes 2m, 2m+1, 8+2m, 9+2m, whichever
 * pixel of a pair sits in which half. As 32-bit words (little-endian):
 * w0 = bytes 0-3 (cells 0,1), w1 = 4-7 (2,3), w2 = 8-11 (0,1), w3 = 12-15 (2,3). */
void eg_bg_sample_nnpa(eg_bg_t *bg, const volatile uint32_t *in) {
  uint16_t acc[EG_BG_W];
  int cy, r, j, x;
  for (cy = 0; cy < EG_BG_H; cy++) {
    memset(acc, 0, sizeof(acc));
    for (r = 0; r < 4; r++) {
      const volatile uint32_t *row = in + (uint32_t)(cy * 4 + r) * (EG_IMG_W / 4);
      for (j = 0; j < EG_IMG_W / 16; j++) {
        uint32_t w0 = row[4 * j], w1 = row[4 * j + 1], w2 = row[4 * j + 2], w3 = row[4 * j + 3];
        /* byte pairs summed into 16-bit lanes: low = bytes 0+1, high = bytes 2+3 */
        uint32_t a = (w0 & 0x00FF00FFu) + ((w0 >> 8) & 0x00FF00FFu) +
                     (w2 & 0x00FF00FFu) + ((w2 >> 8) & 0x00FF00FFu);
        uint32_t b = (w1 & 0x00FF00FFu) + ((w1 >> 8) & 0x00FF00FFu) +
                     (w3 & 0x00FF00FFu) + ((w3 >> 8) & 0x00FF00FFu);
        acc[4 * j]     = (uint16_t)(acc[4 * j]     + (a & 0xFFFFu));
        acc[4 * j + 1] = (uint16_t)(acc[4 * j + 1] + (a >> 16));
        acc[4 * j + 2] = (uint16_t)(acc[4 * j + 2] + (b & 0xFFFFu));
        acc[4 * j + 3] = (uint16_t)(acc[4 * j + 3] + (b >> 16));
      }
    }
    for (x = 0; x < EG_BG_W; x++) bg->cur[cy * EG_BG_W + x] = (uint8_t)((acc[x] + 8u) >> 4);
  }
}

void eg_bg_sample_image(eg_bg_t *bg, const uint8_t *img) {
  int cy, cx, r, k;
  for (cy = 0; cy < EG_BG_H; cy++) {
    for (cx = 0; cx < EG_BG_W; cx++) {
      uint32_t s = 0;
      for (r = 0; r < 4; r++)
        for (k = 0; k < 4; k++) s += img[(cy * 4 + r) * EG_IMG_W + cx * 4 + k];
      bg->cur[cy * EG_BG_W + cx] = (uint8_t)((s + 8u) >> 4);
    }
  }
}

/* ---- Region statistics -------------------------------------------------- */
static uint32_t isqrt64(uint64_t v) {          /* floor(sqrt(v)) */
  uint64_t r = 0, bit = (uint64_t)1 << 62;
  while (bit > v) bit >>= 2;
  while (bit) {
    if (v >= r + bit) { v -= r + bit; r = (r >> 1) + bit; }
    else r >>= 1;
    bit >>= 2;
  }
  return (uint32_t)r;
}

typedef struct { int64_t n, sc, sb, scc, sbb, scb; } sums_t;

static void region_sums(const eg_bg_t *bg, int cx0, int cy0, int cx1, int cy1, sums_t *s) {
  int x, y;
  memset(s, 0, sizeof(*s));
  for (y = cy0; y < cy1; y++) {
    for (x = cx0; x < cx1; x++) {
      int i = y * EG_BG_W + x;
      int64_t c = bg->cur[i], b = BG8(bg, i);
      s->n++; s->sc += c; s->sb += b; s->scc += c * c; s->sbb += b * b; s->scb += c * b;
    }
  }
}

int16_t eg_bg_region_ncc(const eg_bg_t *bg, int cx0, int cy0, int cx1, int cy1) {
  sums_t s;
  int64_t vc, vb, cov, flat, den, r;
  region_sums(bg, cx0, cy0, cx1, cy1, &s);
  vc = s.n * s.scc - s.sc * s.sc;
  vb = s.n * s.sbb - s.sb * s.sb;
  cov = s.n * s.scb - s.sc * s.sb;
  flat = (int64_t)bg->cfg.flat_std * bg->cfg.flat_std * s.n * s.n;
  if (vb < flat) return vc < flat ? EG_BG_FLAT : 0;
  if (vc < flat) return 0;
  den = (int64_t)isqrt64((uint64_t)vc) * (int64_t)isqrt64((uint64_t)vb);
  r = cov * 100 / den;
  if (r > 100) r = 100;
  if (r < -100) r = -100;
  return (int16_t)r;
}

/* Percent of cells that differ from the background after the fit
 * frame ~ gain * background + offset over the region (gain clamped to
 * 1/2 .. 2; 1 if the background is flat). Residual of cell i, times n*den:
 *   (c_i*n - sc)*den - num*(b_i*n - sb),  gain = num/den.
 * A cell differs only if it differs from every background cell within
 * +-shift cells (camera shake). */
uint8_t eg_bg_region_fg(const eg_bg_t *bg, int cx0, int cy0, int cx1, int cy1) {
  sums_t s;
  int64_t vb, cov, num, den, lim;
  int x, y, xx, yy, fg = 0;
  int sh = bg->cfg.shift;
  region_sums(bg, cx0, cy0, cx1, cy1, &s);
  vb = s.n * s.sbb - s.sb * s.sb;
  cov = s.n * s.scb - s.sc * s.sb;
  if (vb < (int64_t)bg->cfg.flat_std * bg->cfg.flat_std * s.n * s.n) { num = 1; den = 1; }
  else if (2 * cov < vb) { num = 1; den = 2; }
  else if (cov > 2 * vb) { num = 2; den = 1; }
  else { num = cov; den = vb; }
  lim = (int64_t)bg->cfg.fg_level * s.n * den;
  for (y = cy0; y < cy1; y++) {
    for (x = cx0; x < cx1; x++) {
      int64_t a = ((int64_t)bg->cur[y * EG_BG_W + x] * s.n - s.sc) * den;
      int hit = 1;
      int y0 = y - sh < 0 ? 0 : y - sh, y1 = y + sh + 1 > EG_BG_H ? EG_BG_H : y + sh + 1;
      int x0 = x - sh < 0 ? 0 : x - sh, x1 = x + sh + 1 > EG_BG_W ? EG_BG_W : x + sh + 1;
      for (yy = y0; yy < y1 && hit; yy++) {
        for (xx = x0; xx < x1; xx++) {
          int64_t r = a - num * ((int64_t)BG8(bg, yy * EG_BG_W + xx) * s.n - s.sb);
          if (r < 0) r = -r;
          if (r <= lim) { hit = 0; break; }
        }
      }
      fg += hit;
    }
  }
  return (uint8_t)(fg * 100 / s.n);
}

static void grow(int *a, int *b, int hi) {
  while (*b - *a < 3) {
    if (*a > 0) (*a)--;
    if (*b - *a < 3 && *b < hi) (*b)++;
  }
}

static int clampi(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

void eg_bg_box_cells(const eg_box_t *b, int *cx0, int *cy0, int *cx1, int *cy1) {
  *cx0 = clampi(b->x0 >> 2, 0, EG_BG_W);
  *cx1 = clampi((b->x1 + 3) >> 2, 0, EG_BG_W);
  *cy0 = clampi(b->y0 >> 2, 0, EG_BG_H);
  *cy1 = clampi((b->y1 + 3) >> 2, 0, EG_BG_H);
  grow(cx0, cx1, EG_BG_W);
  grow(cy0, cy1, EG_BG_H);
}

/* Mark the cells of a box (+ margin) in a bitset */
static void set_box(uint8_t *bits, const eg_box_t *b, int m) {
  int cx0, cy0, cx1, cy1, x, y;
  eg_bg_box_cells(b, &cx0, &cy0, &cx1, &cy1);
  cx0 = clampi(cx0 - m, 0, EG_BG_W); cx1 = clampi(cx1 + m, 0, EG_BG_W);
  cy0 = clampi(cy0 - m, 0, EG_BG_H); cy1 = clampi(cy1 + m, 0, EG_BG_H);
  for (y = cy0; y < cy1; y++)
    for (x = cx0; x < cx1; x++) {
      int i = y * EG_BG_W + x;
      bits[i >> 3] |= (uint8_t)(1u << (i & 7));
    }
}

/* Correlation (percent) of frame and background over the cells not in 'excl'
 * (all cells if excl is NULL); EG_BG_FLAT if both are flat. */
static int16_t masked_ncc(const eg_bg_t *bg, const uint8_t *excl) {
  int64_t n = 0, sc = 0, sb = 0, scc = 0, sbb = 0, scb = 0, vc, vb, cov, flat, den, r;
  int i;
  for (i = 0; i < EG_BG_CELLS; i++) {
    if (excl && bit_get(excl, i)) continue;
    {
      int64_t c = bg->cur[i], b = BG8(bg, i);
      n++; sc += c; sb += b; scc += c * c; sbb += b * b; scb += c * b;
    }
  }
  vc = n * scc - sc * sc;
  vb = n * sbb - sb * sb;
  cov = n * scb - sc * sb;
  flat = (int64_t)bg->cfg.flat_std * bg->cfg.flat_std * n * n;
  if (vb < flat) return vc < flat ? EG_BG_FLAT : 0;
  if (vc < flat) return 0;
  den = (int64_t)isqrt64((uint64_t)vc) * (int64_t)isqrt64((uint64_t)vb);
  r = cov * 100 / den;
  if (r > 100) r = 100;
  if (r < -100) r = -100;
  return (int16_t)r;
}

/* ---- Relearn after an illumination change -------------------------------
 * Background = frame, except protected cells (people seen before the
 * change): there the old background is re-lit with the gain / offset that
 * maps the old background onto the frame over the free cells (gain clamped
 * to 1/4 .. 4), so a person sitting through a lamp switch is not absorbed. */
static void relearn(eg_bg_t *bg) {
  int64_t n = 0, sc = 0, sb = 0, sbb = 0, scb = 0, vb, cov, num, den;
  int i;
  for (i = 0; i < EG_BG_CELLS; i++) {
    if (!mask_get(bg, i)) {
      int64_t c = bg->cur[i], b = BG8(bg, i);
      n++; sc += c; sb += b; sbb += b * b; scb += c * b;
    }
  }
  if (n == EG_BG_CELLS || n < EG_BG_CELLS / 4) {
    for (i = 0; i < EG_BG_CELLS; i++) bg->bg[i] = (uint16_t)(bg->cur[i] << 8);
    return;
  }
  vb = n * sbb - sb * sb;
  cov = n * scb - sc * sb;
  if (vb <= 0) { num = 1; den = 1; }
  else {
    num = cov; den = vb;
    if (4 * num < den) { num = 1; den = 4; }
    else if (num > 4 * den) { num = 4; den = 1; }
  }
  for (i = 0; i < EG_BG_CELLS; i++) {
    if (mask_get(bg, i)) {
      int64_t v = (((int64_t)BG8(bg, i) * n - sb) * num / den + sc) * 256 / n;
      if (v < 0) v = 0;
      if (v > (255 << 8)) v = 255 << 8;
      bg->bg[i] = (uint16_t)v;
    } else {
      bg->bg[i] = (uint16_t)(bg->cur[i] << 8);
    }
  }
}

/* ---- Per-frame state machine ------------------------------------------- */
uint8_t eg_bg_frame(eg_bg_t *bg, const eg_box_t *dets, uint8_t n) {
  const eg_bg_config_t *c = &bg->cfg;
  uint32_t i, changed = 0, scur = 0, sbg = 0, n_free = 0;
  const uint8_t *excl;
  bg->event = EG_BG_EV_NONE;

  if (bg->state == EG_BG_WAIT) {
    if (++bg->count >= c->boot_frames) { bg->state = EG_BG_LEARN; bg->count = 0; }
    return 0;
  }
  if (bg->state == EG_BG_LEARN) {
    bg->count++;
    for (i = 0; i < EG_BG_CELLS; i++) {
      if (bg->count == 1) bg->bg[i] = (uint16_t)(bg->cur[i] << 8);
      else {
        int32_t d = ((int32_t)bg->cur[i] << 8) - (int32_t)bg->bg[i];
        bg->bg[i] = (uint16_t)((int32_t)bg->bg[i] + d / (int32_t)bg->count);
      }
    }
    if (bg->count >= c->learn_frames) {
      bg->state = EG_BG_READY; bg->count = 0; bg->have_bg = 1;
      bg->event = EG_BG_EV_LEARNED; bg->n_learned++;
    }
    return 0;
  }

  /* Global test over the cells outside people: last frame's protected cells
   * and this frame's boxes (+margin). A person close to the camera covers
   * most of the frame and is not a light change. Too few free cells: all. */
  memcpy(bg->excl, bg->mask, sizeof(bg->excl));
  if (n > EG_MAX_DETECTIONS) n = EG_MAX_DETECTIONS;
  for (i = 0; i < n; i++) set_box(bg->excl, &dets[i], c->margin);
  for (i = 0; i < EG_BG_CELLS; i++) n_free += !bit_get(bg->excl, (int)i);
  excl = n_free >= EG_BG_CELLS / 4 ? bg->excl : 0;
  if (!excl) n_free = EG_BG_CELLS;
  for (i = 0; i < EG_BG_CELLS; i++) {
    int d = (int)bg->cur[i] - (int)BG8(bg, i);
    if (d < 0) d = -d;
    if ((!excl || !bit_get(excl, (int)i)) && d > c->change_level) changed++;
    scur += bg->cur[i];
    sbg += BG8(bg, i);
  }
  bg->free_pct = (uint8_t)(n_free * 100 / EG_BG_CELLS);
  bg->changed_pct = (uint8_t)(changed * 100 / n_free);
  bg->g_ncc = (int8_t)masked_ncc(bg, excl);
  bg->mean_cur = (uint8_t)(scur / EG_BG_CELLS);
  bg->mean_bg = (uint8_t)(sbg / EG_BG_CELLS);

  if (bg->state == EG_BG_READY) {
    if ((bg->changed_pct >= c->light_pct && bg->g_ncc >= c->light_ncc) ||
        bg->changed_pct >= c->light_all_pct) {
      bg->state = EG_BG_HOLD; bg->count = 0;
      relearn(bg);
      bg->event = EG_BG_EV_LIGHT; bg->n_light++;
      return 1;
    }
    return 0;
  }
  /* HOLD: follow the frame while auto-exposure settles (people re-lit) */
  relearn(bg);
  if (++bg->count >= c->hold_frames) { bg->state = EG_BG_READY; bg->count = 0; return 0; }
  return 1;
}

/* ---- Gate ---------------------------------------------------------------- */
uint8_t eg_bg_gate(eg_bg_t *bg, eg_box_t *dets, uint8_t n) {
  uint8_t i, k = 0;
  if (n > EG_MAX_DETECTIONS) n = EG_MAX_DETECTIONS;
  bg->n_in = n;
  for (i = 0; i < n; i++) {
    uint8_t fg = EG_BG_FG_UNKNOWN, drop = 0;
    bg->in_box[i] = dets[i];
    if (bg->state == EG_BG_READY || bg->state == EG_BG_HOLD) {
      int cx0, cy0, cx1, cy1;
      eg_bg_box_cells(&dets[i], &cx0, &cy0, &cx1, &cy1);
      fg = eg_bg_region_fg(bg, cx0, cy0, cx1, cy1);
      drop = fg < bg->cfg.fg_pct;
    }
    bg->in_fg[i] = fg;
    bg->in_drop[i] = drop;
    if (drop) bg->n_dropped++;
    else dets[k++] = dets[i];
  }
  return k;
}

/* ---- Slow update ---------------------------------------------------------- */
void eg_bg_update(eg_bg_t *bg, const eg_state_t *st) {
  int i, m;
  if (bg->state != EG_BG_READY && bg->state != EG_BG_HOLD) return;
  m = bg->state == EG_BG_HOLD ? bg->cfg.hold_margin : bg->cfg.margin;
  memset(bg->mask, 0, sizeof(bg->mask));
  /* People: tracks that move or have moved. A track static since it appeared
   * is a false box: not protected, the slow update absorbs it. Every
   * detection has a track (new ones start this frame), except during a hold
   * (no new tracks): then the kept boxes are protected directly. */
  for (i = 0; i < EG_MAX_TRACKS; i++) {
    const eg_track_t *t = &st->tracks[i];
    if (t->active && (!t->is_static || t->moved)) set_box(bg->mask, &t->box, m);
  }
  if (bg->state == EG_BG_HOLD) {
    for (i = 0; i < st->n_dets; i++) set_box(bg->mask, &st->dets[i], m);
    return;                               /* relearn() follows the frame meanwhile */
  }
  for (i = 0; i < EG_BG_CELLS; i++) {
    if (!mask_get(bg, i)) {
      int32_t d = ((int32_t)bg->cur[i] << 8) - (int32_t)bg->bg[i];
      bg->bg[i] = (uint16_t)((int32_t)bg->bg[i] + (d >> bg->cfg.alpha_shift));
    }
  }
}
