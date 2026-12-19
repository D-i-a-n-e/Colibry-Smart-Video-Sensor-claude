/*
 * EdgeGuard post-processing for ColibryNPU. See edgeguard_postproc.h.
 *
 * Only eg_init() uses floating point (256 expf calls to build a lookup
 * table). The per-frame path is integer-only, which keeps it fast on the
 * RISC-V core and reduces energy per frame.
 */
#include "edgeguard_postproc.h"
#include <string.h>

#define CELL_W_PX (EG_IMG_W / EG_GRID_W)   /* 4 */
#define CELL_H_PX (EG_IMG_H / EG_GRID_H)   /* 4 */

/* exp() without libm: range reduction to [-ln2/2, ln2/2] + Taylor series.
 * Only used at init to build the sigmoid table; relative error < 1e-6. */
static float eg_expf(float x) {
  const float ln2 = 0.69314718f;
  int n = (int)(x / ln2 + (x >= 0 ? 0.5f : -0.5f));
  float r = x - (float)n * ln2;
  float term = 1.0f, sum = 1.0f;
  int k;
  for (k = 1; k <= 8; k++) { term *= r / (float)k; sum += term; }
  while (n > 0) { sum *= 2.0f; n--; }
  while (n < 0) { sum *= 0.5f; n++; }
  return sum;
}

void eg_default_config(eg_config_t *cfg) {
  cfg->out_scale          = 0.1f;   /* overwrite from model_params.h */
  cfg->out_zero_point     = 0;
  cfg->layout             = EG_LAYOUT_HWC;
  cfg->score_threshold    = 0.60f;
  cfg->nms_iou_pct        = 50;
  cfg->contain_pct        = 70;
  cfg->min_box_h_px       = 12;
  cfg->match_iou_pct      = 20;
  cfg->match_max_dist_px  = 30;
  cfg->min_hits           = 2;
  cfg->max_missed         = 3;
  cfg->size_gate_x10      = 20;
  cfg->static_frames      = 10;
  cfg->static_move_px     = 3;
  cfg->static_pct         = 50;
  cfg->line_orient        = EG_LINE_VERTICAL;
  cfg->line_pos_px        = EG_IMG_W / 2;
  cfg->line_hysteresis_px = 8;
  cfg->side_confirm       = 1;
  cfg->min_travel_px      = 30;
  cfg->moved_px           = 24;
  cfg->invert_direction   = 0;
}

void eg_reset(eg_state_t *st) {
  memset(st->tracks, 0, sizeof(st->tracks));
  st->n_dets = 0;
  st->no_new_tracks = 0;
  st->next_id = 1;
  st->count_in = 0;
  st->count_out = 0;
  st->crossings_this_frame = 0;
  st->frame_index = 0;
}

void eg_reset_counts(eg_state_t *st) {
  st->count_in = 0;
  st->count_out = 0;
}

void eg_init(eg_state_t *st, const eg_config_t *cfg) {
  int q;
  st->cfg = *cfg;

  for (q = 0; q < 256; q++) {
    float x = (float)(q - cfg->out_zero_point) * cfg->out_scale;
    float s;
    if (x > 30.0f) x = 30.0f;
    if (x < -30.0f) x = -30.0f;
    s = 1.0f / (1.0f + eg_expf(-x));
    st->sigmoid_lut[q] = (uint8_t)(s * 255.0f + 0.5f);
  }

  eg_set_score_threshold(st, cfg->score_threshold);
  eg_reset(st);
}

/* Smallest raw value whose sigmoid passes the threshold. The output scale
 * is positive, so sigmoid(dequant(q)) increases with q. Tracks are kept. */
void eg_set_score_threshold(eg_state_t *st, float score_threshold) {
  uint8_t thr = (uint8_t)(score_threshold * 255.0f + 0.5f);
  int q;
  st->cfg.score_threshold = score_threshold;
  st->obj_q_threshold = 255;
  for (q = 0; q < 256; q++) {
    if (st->sigmoid_lut[q] >= thr) { st->obj_q_threshold = (uint8_t)q; break; }
  }
}

uint32_t eg_ofmap_offset(const eg_state_t *st, int row, int col, int ch) {
  switch (st->cfg.layout) {
    case EG_LAYOUT_CHW:
      return (uint32_t)((ch * EG_GRID_H + row) * EG_GRID_W + col);
    case EG_LAYOUT_HWC_PAD8:
      return (uint32_t)((row * EG_GRID_W + col) * 8 + ch);
    case EG_LAYOUT_HWC_PAD16:
      return (uint32_t)((row * EG_GRID_W + col) * 16 + ch);
    case EG_LAYOUT_HWC:
    default:
      return (uint32_t)((row * EG_GRID_W + col) * EG_VALUES_PER_CELL + ch);
  }
}

uint8_t eg_iou_pct(const eg_box_t *a, const eg_box_t *b) {
  int32_t ix0 = a->x0 > b->x0 ? a->x0 : b->x0;
  int32_t iy0 = a->y0 > b->y0 ? a->y0 : b->y0;
  int32_t ix1 = a->x1 < b->x1 ? a->x1 : b->x1;
  int32_t iy1 = a->y1 < b->y1 ? a->y1 : b->y1;
  int32_t inter, area_a, area_b, uni;
  if (ix1 <= ix0 || iy1 <= iy0) return 0;
  inter  = (ix1 - ix0) * (iy1 - iy0);
  area_a = (a->x1 - a->x0) * (a->y1 - a->y0);
  area_b = (b->x1 - b->x0) * (b->y1 - b->y0);
  uni = area_a + area_b - inter;
  if (uni <= 0) return 0;
  return (uint8_t)((inter * 100) / uni);
}

/* Exact test "IoU > pct/100" without rounding (matches TensorFlow NMS). */
static int iou_exceeds(const eg_box_t *a, const eg_box_t *b, uint8_t pct) {
  int32_t ix0 = a->x0 > b->x0 ? a->x0 : b->x0;
  int32_t iy0 = a->y0 > b->y0 ? a->y0 : b->y0;
  int32_t ix1 = a->x1 < b->x1 ? a->x1 : b->x1;
  int32_t iy1 = a->y1 < b->y1 ? a->y1 : b->y1;
  int32_t inter, uni;
  if (ix1 <= ix0 || iy1 <= iy0) return 0;
  inter = (ix1 - ix0) * (iy1 - iy0);
  uni = (a->x1 - a->x0) * (a->y1 - a->y0) + (b->x1 - b->x0) * (b->y1 - b->y0) - inter;
  return uni > 0 && inter * 100 > (int32_t)pct * uni;
}

/* "a" lies mostly inside "b" (or the reverse): intersection covers more than
 * pct % of the smaller box. Catches nested duplicates (a head-to-waist box
 * inside a full-body box) that have IoU below the NMS threshold. */
static int mostly_contained(const eg_box_t *a, const eg_box_t *b, uint8_t pct) {
  int32_t ix0 = a->x0 > b->x0 ? a->x0 : b->x0;
  int32_t iy0 = a->y0 > b->y0 ? a->y0 : b->y0;
  int32_t ix1 = a->x1 < b->x1 ? a->x1 : b->x1;
  int32_t iy1 = a->y1 < b->y1 ? a->y1 : b->y1;
  int32_t inter, area_a, area_b, smaller;
  if (ix1 <= ix0 || iy1 <= iy0) return 0;
  inter = (ix1 - ix0) * (iy1 - iy0);
  area_a = (a->x1 - a->x0) * (a->y1 - a->y0);
  area_b = (b->x1 - b->x0) * (b->y1 - b->y0);
  smaller = area_a < area_b ? area_a : area_b;
  return smaller > 0 && inter * 100 > (int32_t)pct * smaller;
}

static int16_t clamp16(int32_t v, int32_t lo, int32_t hi) {
  if (v < lo) return (int16_t)lo;
  if (v > hi) return (int16_t)hi;
  return (int16_t)v;
}

/* Step 1+2: threshold and decode into a bounded candidate list (keeps the
 * highest scores when there are more than EG_MAX_CANDIDATES). */
static uint8_t collect_candidates(eg_state_t *st, const volatile uint8_t *ofmap,
                                  eg_box_t *cand) {
  uint8_t n = 0;
  int r, c;
  for (r = 0; r < EG_GRID_H; r++) {
    for (c = 0; c < EG_GRID_W; c++) {
      uint8_t q_obj = ofmap[eg_ofmap_offset(st, r, c, 0)];
      eg_box_t b;
      int32_t cx, cy, w, h;
      if (q_obj < st->obj_q_threshold) continue;

      cx = c * CELL_W_PX + (st->sigmoid_lut[ofmap[eg_ofmap_offset(st, r, c, 1)]] * CELL_W_PX + 127) / 255;
      cy = r * CELL_H_PX + (st->sigmoid_lut[ofmap[eg_ofmap_offset(st, r, c, 2)]] * CELL_H_PX + 127) / 255;
      w  = (st->sigmoid_lut[ofmap[eg_ofmap_offset(st, r, c, 3)]] * EG_IMG_W + 127) / 255;
      h  = (st->sigmoid_lut[ofmap[eg_ofmap_offset(st, r, c, 4)]] * EG_IMG_H + 127) / 255;
      if (h < st->cfg.min_box_h_px || w < 2) continue;

      b.x0 = clamp16(cx - w / 2, 0, EG_IMG_W);
      b.y0 = clamp16(cy - h / 2, 0, EG_IMG_H);
      b.x1 = clamp16(cx + (w + 1) / 2, 0, EG_IMG_W);
      b.y1 = clamp16(cy + (h + 1) / 2, 0, EG_IMG_H);
      b.score = st->sigmoid_lut[q_obj];

      if (n < EG_MAX_CANDIDATES) {
        cand[n++] = b;
      } else {
        /* Replace the weakest candidate if this one is stronger. */
        uint8_t i, weakest = 0;
        for (i = 1; i < n; i++) if (cand[i].score < cand[weakest].score) weakest = i;
        if (b.score > cand[weakest].score) cand[weakest] = b;
      }
    }
  }
  return n;
}

/* Step 3: greedy NMS, highest score first. */
static void run_nms(eg_state_t *st, eg_box_t *cand, uint8_t n) {
  uint8_t i, j;
  /* Insertion sort by score, descending (n <= 48). */
  for (i = 1; i < n; i++) {
    eg_box_t key = cand[i];
    j = i;
    while (j > 0 && cand[j - 1].score < key.score) { cand[j] = cand[j - 1]; j--; }
    cand[j] = key;
  }
  st->n_dets = 0;
  for (i = 0; i < n && st->n_dets < EG_MAX_DETECTIONS; i++) {
    uint8_t keep = 1;
    for (j = 0; j < st->n_dets; j++) {
      if (iou_exceeds(&cand[i], &st->dets[j], st->cfg.nms_iou_pct) ||
          (st->cfg.contain_pct && mostly_contained(&cand[i], &st->dets[j], st->cfg.contain_pct))) {
        keep = 0; break;
      }
    }
    if (keep) st->dets[st->n_dets++] = cand[i];
  }
}

static int8_t side_of(const eg_state_t *st, int16_t cx, int16_t cy) {
  int16_t pos = (st->cfg.line_orient == EG_LINE_VERTICAL) ? cx : cy;
  if (pos < st->cfg.line_pos_px - st->cfg.line_hysteresis_px) return -1;
  if (pos > st->cfg.line_pos_px + st->cfg.line_hysteresis_px) return +1;
  return 0;  /* inside the dead band: undecided */
}

static void set_track_box(eg_track_t *t, const eg_box_t *b) {
  t->box = *b;
  t->cx = (int16_t)((b->x0 + b->x1) / 2);
  t->cy = (int16_t)((b->y0 + b->y1) / 2);
}

static int16_t abs16(int16_t v) { return (int16_t)(v < 0 ? -v : v); }
static int16_t min16(int16_t a, int16_t b) { return a < b ? a : b; }
static int16_t max16(int16_t a, int16_t b) { return a > b ? a : b; }

/* Static-object filter (window version). The centre range of the current
 * "still streak" must stay within tol = max(static_move_px, static_pct % of
 * the box width); a larger move starts a new streak. After static_frames
 * matched frames the track is static, keeps the tolerance it had then, and
 * stays static while its centre is within that tolerance of the window centre
 * (so a box flickering between two sizes on a shelf stays static).
 * Earlier version (ea81699): anchor = first centre, tol = 3 px fixed. */
static void update_static(const eg_state_t *st, eg_track_t *t, int16_t box_w) {
  int16_t tol, x0, x1, y0, y1;
  if (st->cfg.static_frames == 0) return;
  tol = (int16_t)(((int32_t)st->cfg.static_pct * box_w) / 100);
  if (tol < st->cfg.static_move_px) tol = st->cfg.static_move_px;
  if (t->is_static) {
    if (abs16((int16_t)(t->cx - t->ax)) <= t->tol && abs16((int16_t)(t->cy - t->ay)) <= t->tol) return;
    t->is_static = 0;                   /* it moved away: dynamic again */
  }
  x0 = min16(t->mnx, t->cx); x1 = max16(t->mxx, t->cx);
  y0 = min16(t->mny, t->cy); y1 = max16(t->mxy, t->cy);
  if (x1 - x0 <= tol && y1 - y0 <= tol) {
    t->mnx = x0; t->mxx = x1; t->mny = y0; t->mxy = y1;
    if (t->still < 255) t->still++;
    if (t->still >= st->cfg.static_frames) {
      t->is_static = 1;
      t->ax = (int16_t)((x0 + x1) / 2);
      t->ay = (int16_t)((y0 + y1) / 2);
      t->tol = tol;
    }
  } else {
    t->mnx = t->mxx = t->cx;
    t->mny = t->mxy = t->cy;
    t->still = 0;
  }
}

/* Size gate: a detection whose HEIGHT differs from the track's box by more
 * than size_gate_x10/10 times is a different object. Width is not compared:
 * one walker's box width swings 22..111 px between frames (walk 212845), and
 * the 04707c9 width gate split real walkers into new tracks. */
static int size_jump(const eg_state_t *st, const eg_track_t *t, const eg_box_t *b) {
  int32_t g = st->cfg.size_gate_x10;
  int32_t th = t->box.y1 - t->box.y0, dh = b->y1 - b->y0;
  if (g == 0) return 0;
  if (th < 1) th = 1;
  if (dh < 1) dh = 1;
  return th * 10 > g * dh || dh * 10 > g * th;
}

/* Where the track should be now: last position moved by its velocity for
 * every frame since it was last seen. */
static void predict_track(const eg_track_t *t, int16_t *px, int16_t *py, eg_box_t *pbox) {
  int16_t steps = (int16_t)(t->missed + 1);
  int16_t dx = (int16_t)(t->vx * steps), dy = (int16_t)(t->vy * steps);
  *px = (int16_t)(t->cx + dx);
  *py = (int16_t)(t->cy + dy);
  *pbox = t->box;
  pbox->x0 = (int16_t)(pbox->x0 + dx); pbox->x1 = (int16_t)(pbox->x1 + dx);
  pbox->y0 = (int16_t)(pbox->y0 + dy); pbox->y1 = (int16_t)(pbox->y1 + dy);
}

/* Step 4+5: associate detections to tracks, then count line crossings. */
static uint8_t update_tracks(eg_state_t *st) {
  uint8_t det_used[EG_MAX_DETECTIONS];
  uint8_t trk_used[EG_MAX_TRACKS];
  uint8_t d, t, crossings = 0;
  int32_t max_d2 = (int32_t)st->cfg.match_max_dist_px * st->cfg.match_max_dist_px;

  memset(det_used, 0, sizeof(det_used));
  memset(trk_used, 0, sizeof(trk_used));

  /* Detections are already sorted by score, so strong boxes pick first. */
  for (d = 0; d < st->n_dets; d++) {
    const eg_box_t *db = &st->dets[d];
    int16_t dcx = (int16_t)((db->x0 + db->x1) / 2);
    int16_t dcy = (int16_t)((db->y0 + db->y1) / 2);
    int best = -1;
    uint8_t best_iou = 0;
    int32_t best_d2 = max_d2 + 1;

    for (t = 0; t < EG_MAX_TRACKS; t++) {
      uint8_t iou;
      int16_t px, py;
      eg_box_t pbox;
      if (!st->tracks[t].active || trk_used[t]) continue;
      if (size_jump(st, &st->tracks[t], db)) continue;
      predict_track(&st->tracks[t], &px, &py, &pbox);
      iou = eg_iou_pct(db, &pbox);
      if (iou >= st->cfg.match_iou_pct && iou > best_iou) { best = t; best_iou = iou; }
    }
    if (best < 0) {
      /* Fallback: nearest predicted centroid (fast motion at low FPS). */
      for (t = 0; t < EG_MAX_TRACKS; t++) {
        int32_t dx, dy, d2;
        int16_t px, py;
        eg_box_t pbox;
        if (!st->tracks[t].active || trk_used[t]) continue;
        if (size_jump(st, &st->tracks[t], db)) continue;
        predict_track(&st->tracks[t], &px, &py, &pbox);
        dx = dcx - px;
        dy = dcy - py;
        d2 = dx * dx + dy * dy;
        if (d2 <= max_d2 && d2 < best_d2) { best = t; best_d2 = d2; }
      }
    }
    if (best >= 0) {
      eg_track_t *tr = &st->tracks[best];
      int8_t s;
      int16_t steps = (int16_t)(tr->missed + 1);
      int16_t mvx = (int16_t)((dcx - tr->cx) / steps);
      int16_t mvy = (int16_t)((dcy - tr->cy) / steps);
      trk_used[best] = 1;
      det_used[d] = 1;
      /* Velocity: average of previous estimate and latest measurement. */
      if (tr->hits <= 1) { tr->vx = mvx; tr->vy = mvy; }
      else { tr->vx = (int16_t)((tr->vx + mvx) / 2); tr->vy = (int16_t)((tr->vy + mvy) / 2); }
      set_track_box(tr, db);
      if (tr->hits < 255) tr->hits++;
      tr->missed = 0;
      if (st->cfg.moved_px && (abs16((int16_t)(tr->cx - tr->ox)) >= st->cfg.moved_px ||
                               abs16((int16_t)(tr->cy - tr->oy)) >= st->cfg.moved_px))
        tr->moved = 1;
      update_static(st, tr, (int16_t)(db->x1 - db->x0));

      /* A side only counts after side_confirm matched frames on it, both
       * before and after the line (frames in the dead band don't break the
       * run). Earlier version: one frame, dead band +/-6 px. */
      s = side_of(st, tr->cx, tr->cy);
      if (s != 0) {
        if (s == tr->cand) { if (tr->cand_n < 255) tr->cand_n++; }
        else { tr->cand = s; tr->cand_n = 1; }
      }
      if (s != 0 && tr->cand_n >= st->cfg.side_confirm) {
        int16_t pos = (st->cfg.line_orient == EG_LINE_VERTICAL) ? tr->cx : tr->cy;
        int16_t travel = abs16((int16_t)(pos - tr->bx));
        if (tr->side == 0) {
          tr->side = s;                       /* first decided side */
        } else if (s != tr->side && tr->hits >= st->cfg.min_hits &&
                   travel >= st->cfg.min_travel_px) {
          /* Confirmed track changed side: one crossing, counted once.
           * A static object never counts (it cannot really cross). A track
           * that has not travelled min_travel_px yet keeps its old side, so
           * it still counts once it has (box flicker on the line never does). */
          if (!tr->is_static) {
            if ((s > 0) != (st->cfg.invert_direction != 0)) st->count_in++; else st->count_out++;
            crossings++;
          }
          tr->side = s;
        }
        /* Unconfirmed track: keep its birth side so a fast walker who
         * crosses before confirmation is still counted afterwards. */
      }
    }
  }

  /* Age unmatched tracks. */
  for (t = 0; t < EG_MAX_TRACKS; t++) {
    if (!st->tracks[t].active || trk_used[t]) continue;
    st->tracks[t].missed++;
    if (st->tracks[t].missed > (st->tracks[t].is_static ? st->cfg.static_frames : st->cfg.max_missed))
      st->tracks[t].active = 0;
  }

  /* Start new tracks for unmatched detections. */
  for (d = 0; d < st->n_dets; d++) {
    if (det_used[d] || st->no_new_tracks) continue;
    for (t = 0; t < EG_MAX_TRACKS; t++) {
      if (!st->tracks[t].active) {
        eg_track_t *tr = &st->tracks[t];
        memset(tr, 0, sizeof(*tr));
        tr->active = 1;
        tr->id = st->next_id++;
        if (st->next_id == 0) st->next_id = 1;
        set_track_box(tr, &st->dets[d]);
        tr->ax = tr->cx; tr->ay = tr->cy;
        tr->bx = (st->cfg.line_orient == EG_LINE_VERTICAL) ? tr->cx : tr->cy;
        tr->ox = tr->cx; tr->oy = tr->cy;
        tr->mnx = tr->mxx = tr->cx;
        tr->mny = tr->mxy = tr->cy;
        tr->hits = 1;
        tr->cand = side_of(st, tr->cx, tr->cy);
        tr->cand_n = tr->cand ? 1 : 0;
        tr->side = (st->cfg.side_confirm <= 1) ? tr->cand : 0;
        break;
      }
    }
  }
  return crossings;
}

void eg_detect(eg_state_t *st, const volatile uint8_t *ofmap) {
  eg_box_t cand[EG_MAX_CANDIDATES];
  uint8_t n = collect_candidates(st, ofmap, cand);
  run_nms(st, cand, n);
}

uint8_t eg_track(eg_state_t *st) {
  st->crossings_this_frame = update_tracks(st);
  st->frame_index++;
  return st->crossings_this_frame;
}

uint8_t eg_process_frame(eg_state_t *st, const volatile uint8_t *ofmap) {
  eg_detect(st, ofmap);
  return eg_track(st);
}

uint8_t eg_process_skipped(eg_state_t *st) {
  st->n_dets = 0;
  st->crossings_this_frame = update_tracks(st);
  st->frame_index++;
  return st->crossings_this_frame;
}

uint8_t eg_visible_people(const eg_state_t *st) {
  uint8_t t, n = 0;
  for (t = 0; t < EG_MAX_TRACKS; t++) {
    if (st->tracks[t].active && st->tracks[t].missed == 0 && !st->tracks[t].is_static &&
        st->tracks[t].hits >= st->cfg.min_hits) n++;
  }
  return n;
}
