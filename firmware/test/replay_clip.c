/*
 * Replay of a recorded clip through the firmware's own post-processing:
 * edgeguard_postproc.c (decode, NMS, nested boxes, tracking, line crossing) and
 * eg_bg.c (background gate), unchanged, with the settings of main.c
 * (app_config.h), frame by frame in the same order as main.c postprocess_and_report().
 * Used by tools/clip_replay.py to compare models on the clips (any model: its
 * output scale / zero point and score threshold are arguments).
 *
 *   replay_clip <frames.bin> <fps> <threshold> <out_scale> <out_zero_point> [idle_fps idle_after_ms]
 *
 * fps = the rate the clip was recorded at (every frame present). With idle_fps,
 * the low-power adaptive frame rate (main.c adapt_fps(), lp>=4) is simulated:
 * the board looks at one recorded frame in fps/idle_fps while nobody is in
 * view, and at every frame (fps = EG_LP_ACTIVE_FPS) from the first detection
 * until idle_after_ms of nothing. Frames the board would not have taken print
 * the counts unchanged.
 *
 * frames.bin:
 *   one background image (160x120 bytes): learned first, as after
 *   "Calibrate background" (the board had a background when the clip started);
 *   then per board frame: 1 flag byte (0 = frame, 1 = skipped: cut frame on the
 *   board, or no image recorded), 160x120 image bytes, 30x40x5 output bytes
 *   (TFLite order, HWC).
 * Prints one line per board frame: in out visible n_dets
 */
#include <stdio.h>
#include <stdlib.h>
#include "edgeguard_postproc.h"
#include "eg_bg.h"
#include "app_config.h"

static uint32_t fps;
static eg_state_t eg;
static eg_bg_t bgm;

static uint32_t frames_for_ms(uint32_t ms, uint32_t max) {   /* = main.c */
  uint32_t n = (ms * fps + 500) / 1000;
  if (n < 1) n = 1;
  if (n > max) n = max;
  return n;
}

static void apply_fps(void) {                                 /* = main.c apply_fps() */
  eg.cfg.static_frames = EG_STATIC_MS ? (uint8_t)frames_for_ms(EG_STATIC_MS, 255) : 0;
  eg.cfg.max_missed = (uint8_t)frames_for_ms(EG_MAX_MISSED_MS, 255);
  eg.cfg.side_confirm = (uint8_t)frames_for_ms(EG_SIDE_CONFIRM_MS, 255);
  {
    uint32_t tau = frames_for_ms(EG_BG_TAU_MS, 65535), sh = 0;
    while ((1u << (sh + 1)) <= tau) sh++;
    bgm.cfg.alpha_shift = (uint8_t)sh;
    bgm.cfg.boot_frames = (uint16_t)frames_for_ms(EG_BG_BOOT_MS, 65535);
    bgm.cfg.learn_frames = (uint16_t)frames_for_ms(EG_BG_LEARN_MS, 65535);
    bgm.cfg.hold_frames = (uint16_t)frames_for_ms(EG_BG_HOLD_MS, 65535);
  }
}

int main(int argc, char **argv) {
  static uint8_t img[EG_IMG_H * EG_IMG_W];
  static uint8_t grid[EG_GRID_H * EG_GRID_W * EG_VALUES_PER_CELL];
  eg_config_t cfg;
  eg_bg_config_t bcfg;
  FILE *f;
  int flag;
  uint32_t i, rec_fps, idle_fps = 0, idle_after_ms = 0, quiet = 0, phase = 0;

  if (argc < 6) {
    fprintf(stderr, "usage: %s frames.bin fps threshold out_scale out_zero_point\n", argv[0]);
    return 1;
  }
  fps = rec_fps = (uint32_t)atoi(argv[2]);
  if (argc > 7) {
    idle_fps = (uint32_t)atoi(argv[6]);
    idle_after_ms = (uint32_t)atoi(argv[7]);
    if (idle_fps == 0 || rec_fps % idle_fps) {
      fprintf(stderr, "the recording rate must be a multiple of idle_fps\n");
      return 1;
    }
  }

  eg_default_config(&cfg);                 /* = main.c */
  cfg.out_scale = (float)atof(argv[4]);
  cfg.out_zero_point = (uint8_t)atoi(argv[5]);
  cfg.layout = EG_LAYOUT_HWC;              /* TFLite output, not NNPA memory */
  cfg.score_threshold = (float)atof(argv[3]);
  cfg.nms_iou_pct = EG_NMS_IOU_PCT;
  cfg.contain_pct = EG_CONTAIN_PCT;
  cfg.min_box_h_px = EG_MIN_BOX_H_PX;
  cfg.match_iou_pct = EG_MATCH_IOU_PCT;
  cfg.match_max_dist_px = EG_MATCH_MAX_DIST_PX;
  cfg.min_hits = EG_MIN_HITS;
  cfg.size_gate_x10 = EG_SIZE_GATE_X10;
  cfg.static_move_px = EG_STATIC_MOVE_PX;
  cfg.static_pct = EG_STATIC_PCT;
  cfg.min_travel_px = EG_MIN_TRAVEL_PX;
  cfg.moved_px = EG_BG_MOVED_PX;
  cfg.invert_direction = EG_COUNT_INVERT;
  cfg.line_orient = EG_LINE_ORIENT;
  cfg.line_pos_px = EG_LINE_POS_PX;
  cfg.line_hysteresis_px = EG_LINE_HYSTERESIS_PX;
  eg_init(&eg, &cfg);

  eg_bg_default_config(&bcfg);
  bcfg.fg_level = EG_BG_FG_LEVEL;
  bcfg.fg_pct = EG_BG_FG_PCT;
  bcfg.shift = EG_BG_SHIFT_CELLS;
  bcfg.flat_std = EG_BG_FLAT_STD;
  bcfg.change_level = EG_BG_CHANGE_LEVEL;
  bcfg.light_pct = EG_BG_LIGHT_PCT;
  bcfg.light_ncc = EG_BG_LIGHT_NCC;
  bcfg.light_all_pct = EG_BG_LIGHT_ALL_PCT;
  bcfg.margin = EG_BG_MARGIN_CELLS;
  bcfg.hold_margin = EG_BG_HOLD_MARGIN_CELLS;
  eg_bg_init(&bgm, &bcfg);
  apply_fps();

  f = fopen(argv[1], "rb");
  if (!f) { perror(argv[1]); return 1; }
  if (fread(img, 1, sizeof(img), f) != sizeof(img)) { fprintf(stderr, "no background\n"); return 1; }
  eg_bg_calibrate(&bgm);                   /* learn it, room empty */
  for (i = 0; i < bgm.cfg.learn_frames && bgm.state != EG_BG_READY; i++) {
    eg_bg_sample_image(&bgm, img);
    eg_bg_frame(&bgm, NULL, 0);
  }
  if (idle_fps) {                          /* the room is empty: start at the idle rate */
    fps = idle_fps;
    apply_fps();
  }

  while ((flag = fgetc(f)) != EOF) {
    if (fread(img, 1, sizeof(img), f) != sizeof(img) || fread(grid, 1, sizeof(grid), f) != sizeof(grid)) break;
    if (idle_fps && fps != rec_fps && (phase++ % (rec_fps / idle_fps)) != 0) {
      /* idle rate: the board does not take this frame */
      printf("%u %u %u 0\n", (unsigned)eg.count_in, (unsigned)eg.count_out, eg_visible_people(&eg));
      continue;
    }
    if (flag) {                            /* = main.c skip_frame */
      eg_process_skipped(&eg);
      printf("%u %u %u 0\n", (unsigned)eg.count_in, (unsigned)eg.count_out, eg_visible_people(&eg));
      continue;
    }
    eg_bg_sample_image(&bgm, img);         /* = postprocess_and_report() with EG_BG_ENABLE */
    eg_detect(&eg, grid);
    eg.no_new_tracks = eg_bg_frame(&bgm, eg.dets, eg.n_dets);
    eg.n_dets = eg_bg_gate(&bgm, eg.dets, eg.n_dets);
    eg_track(&eg);
    eg.no_new_tracks = 0;
    eg_bg_update(&bgm, &eg);
    if (idle_fps) {                        /* = main.c adapt_fps() */
      uint8_t t, busy = eg.n_dets > 0;
      for (t = 0; t < EG_MAX_TRACKS && !busy; t++)
        busy = eg.tracks[t].active && !eg.tracks[t].is_static;
      busy |= bgm.state != EG_BG_READY;
      if (busy) {
        quiet = 0;
        if (fps != rec_fps) { fps = rec_fps; apply_fps(); }
      } else if (fps != idle_fps && ++quiet >= frames_for_ms(idle_after_ms, 1000)) {
        quiet = 0;
        fps = idle_fps;
        apply_fps();
        phase = 1;                         /* next idle frame: 1 s from now */
      }
    }
    printf("%u %u %u %u\n", (unsigned)eg.count_in, (unsigned)eg.count_out, eg_visible_people(&eg),
           (unsigned)eg.n_dets);
  }
  fclose(f);
  return 0;
}
