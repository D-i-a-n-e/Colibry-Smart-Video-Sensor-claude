/*
 * EdgeGuard background model and gate (RISC-V side, no hardware dependency).
 *
 * The camera frame (160x120) is reduced to 40x30 cell means (4x4 pixels, the
 * NNPA output grid). A background of the empty scene is learned at boot (after
 * auto-exposure settles) and on demand (EG_CMD_CALIB_BG), stored as 40x30
 * values in 8.8 fixed point (2.4 KB).
 *
 * Per frame:
 *   eg_bg_sample_nnpa()  frame -> cell means (before the NNPA reuses its input)
 *   eg_bg_frame()        state machine + global change test over the cells
 *                        outside people (detections, tracks). A change of most
 *                        of them that keeps the scene's structure is an
 *                        illumination change: the background is re-learned
 *                        (people's cells re-lit, not copied) and no new track
 *                        may start for hold_frames; tracked people go on.
 *   eg_bg_gate()         drops detection boxes whose region matches the
 *                        background after a brightness (gain/offset) fit
 *   eg_bg_update()       slow update of the background outside people
 *                        (active tracks and kept boxes), so a person who
 *                        stands still is not absorbed
 *
 * tools/eg_bg.py is an integer-exact Python copy used for the golden test
 * (tools/gen_bg_golden.py, test/test_bg.c). Keep both in step.
 */
#ifndef EDGEGUARD_BG_H
#define EDGEGUARD_BG_H

#include <stdint.h>
#include "edgeguard_postproc.h"

#ifdef __cplusplus
extern "C" {
#endif

#define EG_BG_W      EG_GRID_W                 /* 40 */
#define EG_BG_H      EG_GRID_H                 /* 30 */
#define EG_BG_CELLS  (EG_BG_W * EG_BG_H)       /* 1200 */

enum { EG_BG_WAIT = 0, EG_BG_LEARN = 1, EG_BG_READY = 2, EG_BG_HOLD = 3 };
enum { EG_BG_EV_NONE = 0, EG_BG_EV_LEARNED = 1, EG_BG_EV_LIGHT = 2 };

#define EG_BG_FLAT       101   /* region_ncc(): frame and background both flat */
#define EG_BG_FG_UNKNOWN 255   /* gate: box not tested (no background yet / hold) */

typedef struct {
  uint8_t  fg_level;      /* a cell differs if its residual after the fit exceeds this (grey levels) */
  uint8_t  fg_pct;        /* a box with fewer differing cells than this % matches the background */
  uint8_t  shift;         /* compare with background cells within +-shift cells (camera shake) */
  uint8_t  flat_std;      /* region std below this (grey levels) = flat */
  uint8_t  change_level;  /* global test: cell |frame - background| above this = changed */
  uint8_t  light_pct;     /* illumination change: >= this % of cells changed ... */
  int8_t   light_ncc;     /* ... and whole-frame correlation >= this % (same structure) */
  uint8_t  light_all_pct; /* or >= this % of the free cells changed, whatever the correlation
                             (saturated frame, camera knocked) */
  uint8_t  margin;        /* cells around a protected box that are not updated either */
  uint8_t  hold_margin;   /* same during an illumination hold (people move while it lasts) */
  uint8_t  alpha_shift;   /* slow update: bg += (frame - bg) / 2^alpha_shift per frame */
  uint16_t boot_frames;   /* frames before the boot learning starts (auto-exposure) */
  uint16_t learn_frames;  /* frames averaged into a new background */
  uint16_t hold_frames;   /* frames without new tracks after an illumination change */
} eg_bg_config_t;

typedef struct {
  eg_bg_config_t cfg;
  uint8_t  cur[EG_BG_CELLS];          /* cell means of the latest frame */
  uint16_t bg[EG_BG_CELLS];           /* background, 8.8 fixed point */
  uint8_t  mask[(EG_BG_CELLS + 7) / 8];  /* protected cells (people), bit per cell */
  uint8_t  excl[(EG_BG_CELLS + 7) / 8];  /* global test: mask + this frame's boxes */
  uint8_t  state;                     /* EG_BG_WAIT .. EG_BG_HOLD */
  uint8_t  have_bg;
  uint8_t  event;                     /* EG_BG_EV_* of the latest eg_bg_frame() */
  uint16_t count;                     /* frames in the current state */

  /* Latest frame (for the EG_BG diagnostic line) */
  uint8_t  changed_pct;               /* over the cells outside people (free_pct of all) */
  uint8_t  free_pct;
  int8_t   g_ncc;
  uint8_t  mean_cur, mean_bg;
  uint8_t  n_in;                      /* boxes given to the last eg_bg_gate() */
  eg_box_t in_box[EG_MAX_DETECTIONS];
  uint8_t  in_fg[EG_MAX_DETECTIONS];  /* % differing cells, or EG_BG_FG_UNKNOWN */
  uint8_t  in_drop[EG_MAX_DETECTIONS];

  /* Since boot */
  uint32_t n_light, n_dropped, n_learned;
} eg_bg_t;

void eg_bg_default_config(eg_bg_config_t *cfg);
void eg_bg_init(eg_bg_t *bg, const eg_bg_config_t *cfg);   /* state WAIT: boot learning */
void eg_bg_calibrate(eg_bg_t *bg);                         /* learn a new background now */

/* Frame -> cell means. NNPA input memory (image row r in bytes r*160..,
 * pixels interleaved, see tools/nnpa_image.py descramble), read as 32-bit words. */
void eg_bg_sample_nnpa(eg_bg_t *bg, const volatile uint32_t *nnpa_in);
/* Same from a plain 160x120 image (host tests, replay). */
void eg_bg_sample_image(eg_bg_t *bg, const uint8_t *img);

/* Once per valid frame, after sampling, with this frame's detections (their
 * cells are left out of the global test). Returns 1 during an illumination
 * hold: no new track may start this frame (eg_state_t.no_new_tracks). */
uint8_t eg_bg_frame(eg_bg_t *bg, const eg_box_t *dets, uint8_t n);

/* Remove the boxes that match the background (in place, order kept).
 * Returns the number kept. Without a background every box is kept. */
uint8_t eg_bg_gate(eg_bg_t *bg, eg_box_t *dets, uint8_t n);

/* After tracking: protect the tracks that move or have moved (eg_track_t.moved),
 * slow-update the rest. During a hold: protect those and the kept boxes
 * (no new tracks then), with hold_margin, no update. */
void eg_bg_update(eg_bg_t *bg, const eg_state_t *st);

/* Exposed for tests */
int16_t eg_bg_region_ncc(const eg_bg_t *bg, int cx0, int cy0, int cx1, int cy1);
uint8_t eg_bg_region_fg(const eg_bg_t *bg, int cx0, int cy0, int cx1, int cy1);
void    eg_bg_box_cells(const eg_box_t *b, int *cx0, int *cy0, int *cx1, int *cy1);

#ifdef __cplusplus
}
#endif

#endif /* EDGEGUARD_BG_H */
