/*
 * EdgeGuard post-processing for ColibryNPU (RISC-V side).
 *
 * Pipeline per frame:
 *   NNPA output grid (uint8, 30 x 40 x 5)
 *     -> objectness threshold (done in the quantized domain, no float per cell)
 *     -> box decoding (integer pixels)
 *     -> NMS
 *     -> tracking (greedy IoU / centroid matching, unique IDs)
 *     -> virtual line crossing count (both directions, once per crossing)
 *
 * The module has no hardware dependency, so it can be unit-tested on a PC
 * (see test_postproc.c) and compiled unchanged for the board.
 */
#ifndef EDGEGUARD_POSTPROC_H
#define EDGEGUARD_POSTPROC_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------------- */
/* Model contract (must match training/gpu/models.py and model_params.h)   */
/* ------------------------------------------------------------------------- */
#define EG_IMG_W          160
#define EG_IMG_H          120
#define EG_GRID_W          40
#define EG_GRID_H          30
#define EG_VALUES_PER_CELL  5   /* objectness, x off, y off, width, height */

/* Output memory layouts the firmware can read. Use the calibration tool
 * (tools/calibrate_ofmap_layout.py) to find the right one for your .nnpa. */
#define EG_LAYOUT_HWC        0  /* [row][col][ch], dense                   */
#define EG_LAYOUT_CHW        1  /* [ch][row][col], dense                   */
#define EG_LAYOUT_HWC_PAD8   2  /* [row][col][8]: channels padded to 8     */
#define EG_LAYOUT_HWC_PAD16  3  /* [row][col][16]: channels padded to 16   */

#define EG_MAX_CANDIDATES   48
#define EG_MAX_DETECTIONS   16
#define EG_MAX_TRACKS       16

typedef struct {
  int16_t x0, y0, x1, y1;   /* pixels, inclusive-exclusive */
  uint8_t score;            /* sigmoid(objectness) * 255   */
} eg_box_t;

typedef enum { EG_LINE_VERTICAL = 0, EG_LINE_HORIZONTAL = 1 } eg_line_orient_t;

typedef struct {
  /* Quantization of the model output tensor (from the .tflite) */
  float   out_scale;
  int32_t out_zero_point;
  uint8_t layout;              /* EG_LAYOUT_* */

  /* Detection */
  float   score_threshold;     /* e.g. 0.60 */
  uint8_t nms_iou_pct;         /* e.g. 50   */
  uint8_t contain_pct;         /* drop a box >70 % inside a stronger one; 0 = off */
  int16_t min_box_h_px;        /* reject tiny boxes, e.g. 12 */

  /* Tracking */
  uint8_t match_iou_pct;       /* min IoU to match a track, e.g. 20 */
  int16_t match_max_dist_px;   /* fallback centroid distance, e.g. 30 */
  uint8_t min_hits;            /* frames before a track is confirmed */
  uint8_t max_missed;          /* frames before a track is dropped */

  uint8_t size_gate_x10;       /* refuse a match whose box HEIGHT changes more than
                                  this/10 times (20 = 2x); 0 = off. Width is not
                                  used: a walker's width swings 22..111 px */

  /* Static-object filter: a track whose centre stays inside a window of
   * tol = max(static_move_px, static_pct % of box width) for static_frames
   * matched frames is "static" (laptop, shelf, poster). Static tracks are not
   * visible, never count a crossing, survive up to static_frames missed
   * frames, and stay static while their centre is within tol of the window
   * centre, so a box flickering between sizes stays static.
   * static_frames = 0 disables the filter. */
  uint8_t static_frames;       /* e.g. 10 (5 s at 2 fps) */
  int16_t static_move_px;      /* minimum tolerance, e.g. 3 */
  uint8_t static_pct;          /* tolerance relative to box width, e.g. 50 */

  /* Virtual line */
  eg_line_orient_t line_orient;
  int16_t line_pos_px;         /* x for vertical line, y for horizontal */
  int16_t line_hysteresis_px;  /* dead band around the line */
  uint8_t side_confirm;        /* matched frames on a side before it counts as the
                                  track's side (before and after a crossing) */
  int16_t min_travel_px;       /* a crossing needs the centre this far from where
                                  the track was born (blocks box flicker on the line) */
  uint8_t invert_direction;    /* 0: moving to +x (image right) = in; 1: = out */
  int16_t moved_px;            /* a track whose centre got this far from its birth
                                  point (x or y) has 'moved' (a person, not a static
                                  false box); the background keeps protecting it
                                  when it stands still. 0 = never */
} eg_config_t;

typedef struct {
  uint16_t id;
  eg_box_t box;
  int16_t  cx, cy;
  int16_t  vx, vy;             /* pixels per frame (constant-velocity model) */
  uint8_t  hits;
  uint8_t  missed;
  int8_t   side;               /* -1, +1, or 0 = not yet known */
  uint8_t  active;
  int16_t  ax, ay;             /* static filter: window centre once static */
  int16_t  mnx, mxx, mny, mxy; /* centre range of the current still streak */
  int16_t  tol;                /* tolerance frozen when the track became static */
  uint8_t  still;              /* matched frames in the current still streak */
  uint8_t  is_static;
  int16_t  bx;                 /* centre x (or y) where the track was born */
  int16_t  ox, oy;             /* centre where the track was born */
  uint8_t  moved;              /* centre once moved_px from (ox, oy); never cleared */
  int8_t   cand;               /* side seen in the latest frames ... */
  uint8_t  cand_n;             /* ... and for how many matched frames */
} eg_track_t;

typedef struct {
  eg_config_t cfg;

  /* Precomputed tables */
  uint8_t sigmoid_lut[256];    /* raw uint8 -> sigmoid(dequant) * 255 */
  uint8_t obj_q_threshold;     /* raw objectness >= this passes      */

  /* Per-frame results */
  eg_box_t dets[EG_MAX_DETECTIONS];
  uint8_t  n_dets;
  uint8_t  no_new_tracks;      /* set by the caller for one frame: detections only
                                  continue existing tracks (illumination hold) */

  /* Tracking state */
  eg_track_t tracks[EG_MAX_TRACKS];
  uint16_t next_id;

  /* Counting state */
  uint32_t count_in;           /* crossings -1 -> +1 (+1 -> -1 if invert_direction) */
  uint32_t count_out;          /* crossings +1 -> -1 (-1 -> +1 if invert_direction) */
  uint8_t  crossings_this_frame;
  uint32_t frame_index;
} eg_state_t;

/* Fill cfg with sensible defaults (vertical line in the middle of the image). */
void eg_default_config(eg_config_t *cfg);

/* Initialize state and precompute lookup tables. Call once at boot. */
void eg_init(eg_state_t *st, const eg_config_t *cfg);

/* Reset tracks and counters (keeps config/tables). */
void eg_reset(eg_state_t *st);

/* Change the detection score threshold at run time (tracks are kept). */
void eg_set_score_threshold(eg_state_t *st, float score_threshold);

/* Zero the in/out counters only (tracks are kept). */
void eg_reset_counts(eg_state_t *st);

/* Byte offset of (row, col, ch) inside the NNPA output buffer for the
 * configured layout. */
uint32_t eg_ofmap_offset(const eg_state_t *st, int row, int col, int ch);

/* Run detection + tracking + counting on one NNPA output buffer.
 * Returns the number of new line crossings counted in this frame.
 * Same as eg_detect() followed by eg_track(). */
uint8_t eg_process_frame(eg_state_t *st, const volatile uint8_t *ofmap);

/* Detection only: threshold, decode, NMS -> st->dets / st->n_dets. Boxes may
 * be removed from st->dets (e.g. by the background gate) before eg_track(). */
void eg_detect(eg_state_t *st, const volatile uint8_t *ofmap);

/* Tracking + counting on st->dets; advances frame_index. Returns crossings. */
uint8_t eg_track(eg_state_t *st);

/* A frame whose input may be incomplete (camera readout overlapped): no
 * detections, tracks age by one frame as if nothing was detected. */
uint8_t eg_process_skipped(eg_state_t *st);

/* Number of confirmed, non-static tracks currently visible. */
uint8_t eg_visible_people(const eg_state_t *st);

/* Integer IoU in percent (0..100); exposed for tests. */
uint8_t eg_iou_pct(const eg_box_t *a, const eg_box_t *b);

#ifdef __cplusplus
}
#endif

#endif /* EDGEGUARD_POSTPROC_H */
