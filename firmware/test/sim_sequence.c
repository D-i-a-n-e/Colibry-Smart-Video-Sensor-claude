/*
 * Run the firmware post-processing (edgeguard_postproc.c, unchanged) over a
 * sequence of raw NNPA/TFLite uint8 output grids, exactly as main.c does per frame.
 *
 *   sim_sequence <scale> <zero_point> <threshold> <line_x> frame0.bin frame1.bin ...
 *
 * Prints, per frame:  F <idx> in=<n> out=<n> visible=<n> crossed=<n>
 * followed by one line per active track: T <id> <x0> <y0> <x1> <y1> <hits> <missed> <side>
 */
#include <stdio.h>
#include <stdlib.h>
#include "edgeguard_postproc.h"

int main(int argc, char **argv) {
  static uint8_t buf[EG_GRID_H * EG_GRID_W * EG_VALUES_PER_CELL];
  eg_config_t cfg;
  eg_state_t st;
  int i, t;
  if (argc < 6) {
    fprintf(stderr, "usage: %s scale zp threshold line_x frames...\n", argv[0]);
    return 1;
  }
  eg_default_config(&cfg);
  cfg.out_scale = (float)atof(argv[1]);
  cfg.out_zero_point = atoi(argv[2]);
  cfg.score_threshold = (float)atof(argv[3]);
  cfg.line_pos_px = (int16_t)atoi(argv[4]);
  eg_init(&st, &cfg);
  for (i = 5; i < argc; i++) {
    FILE *f = fopen(argv[i], "rb");
    uint8_t crossed;
    if (!f || fread(buf, 1, sizeof(buf), f) != sizeof(buf)) { fprintf(stderr, "bad %s\n", argv[i]); return 1; }
    fclose(f);
    crossed = eg_process_frame(&st, buf);
    printf("F %d in=%u out=%u visible=%u crossed=%u\n", i - 5, (unsigned)st.count_in,
           (unsigned)st.count_out, eg_visible_people(&st), crossed);
    for (t = 0; t < EG_MAX_TRACKS; t++) {
      const eg_track_t *k = &st.tracks[t];
      if (k->active && k->missed == 0)
        printf("T %u %d %d %d %d %u %u %d\n", k->id, k->box.x0, k->box.y0, k->box.x1, k->box.y1,
               k->hits, k->missed, k->side);
    }
  }
  return 0;
}
