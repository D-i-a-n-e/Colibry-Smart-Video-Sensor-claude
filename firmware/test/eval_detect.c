/*
 * Detections of the firmware (edgeguard_postproc.c, unchanged) for a batch of
 * raw uint8 model outputs, with the same settings as main.c (app_config.h,
 * model_params.h). Used by training/evaluate.py, so the PC metrics are those
 * of the board's post-processing (decode, NMS, nested-box filter).
 *
 *   eval_detect <frames.bin> [threshold] [contain_pct]
 * (built with -DEG_EVAL_SCALE=..f -DEG_EVAL_ZP=.. for a model other than model_params.h)
 *
 * frames.bin: N grids of 30x40x5 bytes in TFLite order (HWC, no padding).
 * Prints one line per frame: <n> then x0 y0 x1 y1 score(0..255) per box.
 */
#include <stdio.h>
#include <stdlib.h>
#include "edgeguard_postproc.h"
#include "app_config.h"
#include "model_params.h"

int main(int argc, char **argv) {
  static uint8_t grid[EG_GRID_H * EG_GRID_W * EG_VALUES_PER_CELL];
  static eg_state_t st;
  eg_config_t cfg;
  FILE *f;
  int i;
  if (argc < 2) {
    fprintf(stderr, "usage: %s frames.bin [threshold] [contain_pct]\n", argv[0]);
    return 1;
  }
  eg_default_config(&cfg);
#ifdef EG_EVAL_SCALE                     /* evaluate another model than model_params.h */
  cfg.out_scale = EG_EVAL_SCALE;
  cfg.out_zero_point = EG_EVAL_ZP;
#else
  cfg.out_scale = EG_OUT_SCALE;
  cfg.out_zero_point = EG_OUT_ZERO_POINT;
#endif
  cfg.layout = EG_LAYOUT_HWC;              /* TFLite output, not NNPA memory */
  cfg.score_threshold = argc > 2 ? (float)atof(argv[2]) : EG_SCORE_THRESHOLD;
  cfg.nms_iou_pct = EG_NMS_IOU_PCT;
  cfg.contain_pct = argc > 3 ? (uint8_t)atoi(argv[3]) : EG_CONTAIN_PCT;
  cfg.min_box_h_px = EG_MIN_BOX_H_PX;
  eg_init(&st, &cfg);

  f = fopen(argv[1], "rb");
  if (!f) { perror(argv[1]); return 1; }
  while (fread(grid, 1, sizeof(grid), f) == sizeof(grid)) {
    eg_detect(&st, grid);
    printf("%u", (unsigned)st.n_dets);
    for (i = 0; i < st.n_dets; i++) {
      const eg_box_t *b = &st.dets[i];
      printf(" %d %d %d %d %u", b->x0, b->y0, b->x1, b->y1, (unsigned)b->score);
    }
    printf("\n");
  }
  fclose(f);
  return 0;
}
