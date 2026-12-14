/*
 * Host unit tests for edgeguard_postproc.c
 *   cc -O2 -Wall -Wextra -I.. ../edgeguard_postproc.c test_postproc.c -lm -o test_postproc && ./test_postproc
 *
 * Builds synthetic NNPA output grids (as the quantized detector would emit)
 * and checks decoding, NMS, tracking and line counting.
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "edgeguard_postproc.h"

#define SCALE 0.1f
#define ZP    128
#define OFMAP_BYTES (EG_GRID_H * EG_GRID_W * 16)

static int failures = 0;
#define CHECK(cond, ...) do { if (!(cond)) { failures++; printf("  FAIL: " __VA_ARGS__); printf("\n"); } } while (0)

static uint8_t q_of_prob(float p) {
  float logit;
  int q;
  if (p < 0.001f) p = 0.001f;
  if (p > 0.999f) p = 0.999f;
  logit = logf(p / (1.0f - p));
  q = (int)lroundf(logit / SCALE) + ZP;
  if (q < 0) q = 0;
  if (q > 255) q = 255;
  return (uint8_t)q;
}

static void clear_map(const eg_state_t *st, uint8_t *m) {
  int r, c;
  memset(m, 0, OFMAP_BYTES);
  for (r = 0; r < EG_GRID_H; r++)
    for (c = 0; c < EG_GRID_W; c++)
      m[eg_ofmap_offset(st, r, c, 0)] = q_of_prob(0.02f);
}

/* Place a person box centred at (cx, cy) with size (w, h), all in pixels. */
static void put_person(const eg_state_t *st, uint8_t *m, float cx, float cy,
                       float w, float h, float score) {
  int col = (int)(cx / 4.0f), row = (int)(cy / 4.0f);
  m[eg_ofmap_offset(st, row, col, 0)] = q_of_prob(score);
  m[eg_ofmap_offset(st, row, col, 1)] = q_of_prob(cx / 4.0f - col);
  m[eg_ofmap_offset(st, row, col, 2)] = q_of_prob(cy / 4.0f - row);
  m[eg_ofmap_offset(st, row, col, 3)] = q_of_prob(w / 160.0f);
  m[eg_ofmap_offset(st, row, col, 4)] = q_of_prob(h / 120.0f);
}

static void setup(eg_state_t *st, uint8_t layout) {
  eg_config_t cfg;
  eg_default_config(&cfg);
  cfg.out_scale = SCALE;
  cfg.out_zero_point = ZP;
  cfg.layout = layout;
  eg_init(st, &cfg);
}

static uint8_t map[OFMAP_BYTES];

static void test_empty(void) {
  eg_state_t st;
  printf("test_empty\n");
  setup(&st, EG_LAYOUT_HWC);
  clear_map(&st, map);
  eg_process_frame(&st, map);
  CHECK(st.n_dets == 0, "expected 0 detections, got %u", st.n_dets);
}

static void test_decode_accuracy(void) {
  eg_state_t st;
  int cx, cy;
  printf("test_decode_accuracy\n");
  setup(&st, EG_LAYOUT_HWC);
  clear_map(&st, map);
  put_person(&st, map, 61.0f, 70.0f, 24.0f, 60.0f, 0.9f);
  eg_process_frame(&st, map);
  CHECK(st.n_dets == 1, "expected 1 detection, got %u", st.n_dets);
  if (st.n_dets == 1) {
    cx = (st.dets[0].x0 + st.dets[0].x1) / 2;
    cy = (st.dets[0].y0 + st.dets[0].y1) / 2;
    CHECK(abs(cx - 61) <= 2 && abs(cy - 70) <= 2, "centre (%d,%d) vs (61,70)", cx, cy);
    CHECK(abs((st.dets[0].x1 - st.dets[0].x0) - 24) <= 2, "width %d", st.dets[0].x1 - st.dets[0].x0);
    CHECK(abs((st.dets[0].y1 - st.dets[0].y0) - 60) <= 2, "height %d", st.dets[0].y1 - st.dets[0].y0);
  }
}

static void test_nms(void) {
  eg_state_t st;
  printf("test_nms\n");
  setup(&st, EG_LAYOUT_HWC);
  clear_map(&st, map);
  /* Neighbouring cells firing for the same person */
  put_person(&st, map, 60.0f, 70.0f, 24.0f, 60.0f, 0.95f);
  put_person(&st, map, 64.5f, 70.0f, 24.0f, 60.0f, 0.80f);
  put_person(&st, map, 60.0f, 74.5f, 24.0f, 60.0f, 0.75f);
  /* A second, separate person */
  put_person(&st, map, 130.0f, 60.0f, 20.0f, 50.0f, 0.85f);
  eg_process_frame(&st, map);
  CHECK(st.n_dets == 2, "expected 2 detections after NMS, got %u", st.n_dets);
}

static void test_nested_duplicate(void) {
  eg_state_t st;
  printf("test_nested_duplicate\n");
  setup(&st, EG_LAYOUT_HWC);
  clear_map(&st, map);
  put_person(&st, map, 60.0f, 70.0f, 24.0f, 70.0f, 0.95f);   /* full body          */
  put_person(&st, map, 61.0f, 58.5f, 18.0f, 36.0f, 0.80f);   /* nested upper body  */
  put_person(&st, map, 120.0f, 70.0f, 20.0f, 60.0f, 0.85f);  /* another person     */
  eg_process_frame(&st, map);
  CHECK(st.n_dets == 2, "expected 2 detections (nested box suppressed), got %u", st.n_dets);
}

static void test_below_threshold_and_tiny(void) {
  eg_state_t st;
  printf("test_below_threshold_and_tiny\n");
  setup(&st, EG_LAYOUT_HWC);
  clear_map(&st, map);
  put_person(&st, map, 60.0f, 70.0f, 24.0f, 60.0f, 0.40f);  /* score too low */
  put_person(&st, map, 120.0f, 70.0f, 6.0f, 8.0f, 0.95f);   /* too small     */
  eg_process_frame(&st, map);
  CHECK(st.n_dets == 0, "expected 0 detections, got %u", st.n_dets);
}

/* Walk a person from x0 to x1 over n frames; returns crossings counted. */
static void walk(eg_state_t *st, float x0, float x1, int n, const int *drop) {
  int f;
  for (f = 0; f < n; f++) {
    float x = x0 + (x1 - x0) * (float)f / (float)(n - 1);
    clear_map(st, map);
    if (!(drop && drop[f])) put_person(st, map, x, 70.0f, 22.0f, 60.0f, 0.9f);
    eg_process_frame(st, map);
  }
}

static void test_cross_both_directions(void) {
  eg_state_t st;
  printf("test_cross_both_directions\n");
  setup(&st, EG_LAYOUT_HWC);
  walk(&st, 20.0f, 140.0f, 10, NULL);
  CHECK(st.count_in == 1 && st.count_out == 0, "left->right: in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
  /* Leave the scene, then come back the other way */
  clear_map(&st, map);
  { int i; for (i = 0; i < 6; i++) eg_process_frame(&st, map); }
  walk(&st, 140.0f, 20.0f, 10, NULL);
  CHECK(st.count_in == 1 && st.count_out == 1, "right->left: in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
}

static void test_two_people_opposite(void) {
  eg_state_t st;
  int f;
  printf("test_two_people_opposite\n");
  setup(&st, EG_LAYOUT_HWC);
  for (f = 0; f < 10; f++) {
    float a = 20.0f + 12.0f * f;   /* walking right, upper part of image */
    float b = 140.0f - 12.0f * f;  /* walking left, lower part of image  */
    clear_map(&st, map);
    put_person(&st, map, a, 40.0f, 18.0f, 40.0f, 0.9f);
    put_person(&st, map, b, 95.0f, 18.0f, 40.0f, 0.9f);
    eg_process_frame(&st, map);
  }
  CHECK(st.count_in == 1 && st.count_out == 1, "in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
}

static void test_jitter_no_count(void) {
  eg_state_t st;
  int f;
  printf("test_jitter_no_count\n");
  setup(&st, EG_LAYOUT_HWC);
  for (f = 0; f < 20; f++) {
    float x = 80.0f + ((f % 2) ? 4.0f : -4.0f);  /* inside the +/-6 px dead band */
    clear_map(&st, map);
    put_person(&st, map, x, 70.0f, 22.0f, 60.0f, 0.9f);
    eg_process_frame(&st, map);
  }
  CHECK(st.count_in == 0 && st.count_out == 0, "in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
}

static void test_fast_walker(void) {
  eg_state_t st;
  eg_config_t cfg;
  printf("test_fast_walker\n");
  /* Only 3 frames: 50 -> 80 -> 110 px, one frame per side: counted with the
   * default side_confirm 1 (the open-room walk test needs this at 2 fps). */
  setup(&st, EG_LAYOUT_HWC);
  walk(&st, 50.0f, 110.0f, 3, NULL);
  CHECK(st.count_in == 1, "fast walker not counted: in=%u", (unsigned)st.count_in);
  /* With side_confirm 2 the same walker is not counted. */
  cfg = st.cfg;
  cfg.side_confirm = 2;
  eg_init(&st, &cfg);
  walk(&st, 50.0f, 110.0f, 3, NULL);
  CHECK(st.count_in == 0, "3-frame walker counted with side_confirm 2: in=%u", (unsigned)st.count_in);
}

static void test_invert_direction(void) {
  eg_state_t st;
  eg_config_t cfg;
  printf("test_invert_direction\n");
  setup(&st, EG_LAYOUT_HWC);
  cfg = st.cfg;
  cfg.invert_direction = 1;
  eg_init(&st, &cfg);
  walk(&st, 20.0f, 140.0f, 10, NULL);          /* image left -> right */
  CHECK(st.count_in == 0 && st.count_out == 1, "inverted: in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
}

/* A box that flips between two sizes straddling the line (70 <-> 90 px,
 * beyond the +/-8 dead band) must not count: each short track it makes never
 * travels min_travel_px. Without that rule it counted 15 times in 30 frames. */
static void test_flicker_near_line(void) {
  eg_state_t st;
  int f;
  printf("test_flicker_near_line\n");
  setup(&st, EG_LAYOUT_HWC);
  for (f = 0; f < 30; f++) {
    clear_map(&st, map);
    if (f % 2) put_person(&st, map, 70.0f, 70.0f, 40.0f, 70.0f, 0.7f);
    else       put_person(&st, map, 90.0f, 70.0f, 52.0f, 76.0f, 0.7f);
    eg_process_frame(&st, map);
  }
  CHECK(st.count_in == 0 && st.count_out == 0, "flicker counted: in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
}

static void test_dropouts_keep_id(void) {
  eg_state_t st;
  int drop[10] = {0, 0, 0, 1, 1, 0, 0, 0, 0, 0};
  printf("test_dropouts_keep_id\n");
  setup(&st, EG_LAYOUT_HWC);
  walk(&st, 20.0f, 140.0f, 10, drop);
  CHECK(st.count_in == 1, "in=%u (expected 1)", (unsigned)st.count_in);
  CHECK(st.next_id == 2, "expected a single track id, next_id=%u", st.next_id);
}

static void test_layouts(void) {
  static const uint8_t layouts[] = {EG_LAYOUT_CHW, EG_LAYOUT_HWC_PAD8, EG_LAYOUT_HWC_PAD16};
  unsigned i;
  printf("test_layouts\n");
  for (i = 0; i < sizeof(layouts); i++) {
    eg_state_t st;
    setup(&st, layouts[i]);
    walk(&st, 20.0f, 140.0f, 10, NULL);
    CHECK(st.count_in == 1, "layout %u: in=%u", layouts[i], (unsigned)st.count_in);
  }
}

static void test_visible_count(void) {
  eg_state_t st;
  int f;
  printf("test_visible_count\n");
  setup(&st, EG_LAYOUT_HWC);
  for (f = 0; f < 3; f++) {
    clear_map(&st, map);
    put_person(&st, map, 30.0f, 70.0f, 18.0f, 50.0f, 0.9f);
    put_person(&st, map, 80.0f, 70.0f, 18.0f, 50.0f, 0.9f);
    put_person(&st, map, 130.0f, 70.0f, 18.0f, 50.0f, 0.9f);
    eg_process_frame(&st, map);
  }
  CHECK(eg_visible_people(&st) == 3, "visible=%u", eg_visible_people(&st));
}

/* Static-object filter: a laptop-like box that never moves stops being
 * "visible" after static_frames and cannot count; a person walking past it is
 * still counted; once the object starts moving it is dynamic again. */
static void test_static_object(void) {
  eg_state_t st;
  int f;
  printf("test_static_object\n");
  setup(&st, EG_LAYOUT_HWC);
  for (f = 0; f < 15; f++) {
    clear_map(&st, map);
    put_person(&st, map, 18.0f + (f % 2), 90.0f, 26.0f, 46.0f, 0.88f);   /* 1 px jitter */
    eg_process_frame(&st, map);
  }
  CHECK(eg_visible_people(&st) == 0, "static object still visible: %u", eg_visible_people(&st));
  for (f = 0; f < 10; f++) {                                            /* walker passes */
    clear_map(&st, map);
    put_person(&st, map, 18.0f, 90.0f, 26.0f, 46.0f, 0.88f);
    put_person(&st, map, 20.0f + 13.0f * f, 50.0f, 22.0f, 60.0f, 0.9f);
    eg_process_frame(&st, map);
  }
  CHECK(st.count_in == 1 && st.count_out == 0, "walker past static object: in=%u out=%u",
        (unsigned)st.count_in, (unsigned)st.count_out);
  for (f = 0; f < 8; f++) {                                             /* object moves off */
    clear_map(&st, map);
    put_person(&st, map, 18.0f + 16.0f * f, 90.0f, 26.0f, 46.0f, 0.88f);
    eg_process_frame(&st, map);
  }
  CHECK(st.count_in == 2, "object that started moving not counted: in=%u", (unsigned)st.count_in);
}

int main(void) {
  test_empty();
  test_decode_accuracy();
  test_nms();
  test_nested_duplicate();
  test_below_threshold_and_tiny();
  test_cross_both_directions();
  test_two_people_opposite();
  test_jitter_no_count();
  test_fast_walker();
  test_dropouts_keep_id();
  test_layouts();
  test_visible_count();
  test_static_object();
  test_flicker_near_line();
  test_invert_direction();
  if (failures) { printf("\n%d check(s) FAILED\n", failures); return 1; }
  printf("\nAll tests passed\n");
  return 0;
}
