/*
 * Unit test for eg_bg.c (background model + gate). Host build:
 *   make test
 * 1. eg_bg_sample_nnpa() on an NNPA-scrambled frame == eg_bg_sample_image().
 * 2. The frame sequence of tools/gen_bg_golden.py gives exactly the numbers
 *    the Python copy (tools/eg_bg.py) gave: same states, events, global
 *    statistics, per-box decisions and background after every frame.
 * On the board (no host compiler needed): make all board=EVBTINY mode=bgtest,
 * load to SRAM, read EG_BGTEST PASSED/FAILED on the UART (test/bg_board_main.c).
 */
#include <stdio.h>
#include <string.h>
#include "eg_bg.h"
#include "bg_golden.h"

#define W EG_IMG_W
#define H EG_IMG_H

#ifdef EG_BG_ON_BOARD             /* compiled as C++ by the SDK runtime */
extern "C" void printf_flush(void);
#define FLUSH() printf_flush()
#else
#define FLUSH() ((void)0)
#endif

static int fails = 0;
#define CHECK(cond, ...) do { if (!(cond)) { printf("FAIL %s:%d: ", __FILE__, __LINE__); \
  printf(__VA_ARGS__); printf("\n"); FLUSH(); fails++; } } while (0)

static int clip(int v) { return v < 0 ? 0 : (v > 255 ? 255 : v); }

/* Same generator as tools/gen_bg_golden.py */
static void make_frame(int kind, uint8_t *img) {
  int x, y;
  for (y = 0; y < H; y++)
    for (x = 0; x < W; x++) {
      int sx = x;
      int v;
      if (kind == K_SHIFT) sx = x < 2 ? 0 : x - 2;   /* np.roll by 2, first columns repeat */
      v = 40 + ((sx / 24 + y / 20) % 2) * 100 + sx / 4 + (sx * y / 97) % 31;
      v = clip(v);
      if (kind == K_LAMP || kind == K_LAMP_PERSON) v = clip(v * 3 / 2 + 20);
      if ((kind == K_PERSON || kind == K_LAMP_PERSON) && y >= 30 && y < 100 && x >= 62 && x < 78)
        v = 30 + ((x + y) % 9) * 2;
      if (kind == K_DARK) v = v / 3;
      if (kind == K_WHITE) v = 250 - (x + y) % 3;
      img[y * W + x] = (uint8_t)v;
    }
}

static uint8_t g_img[W * H];            /* shared by both tests (board SRAM is small) */
static uint32_t g_words[W * H / 4];

/* Inverse of tools/nnpa_image.py descramble_nnpa_image(): image -> NNPA memory,
 * as the little-endian 32-bit words the CPU reads */
static void scramble(const uint8_t *img, uint32_t *words) {
  int x, y;
  memset(words, 0, W * H);
  for (y = 0; y < H; y++)
    for (x = 0; x < W; x++) {
      int mr = y * ((W + 1) / 2) + x / 2;
      int bank = (y + x) % 2;
      int idx = (mr >> 3) * 16 + bank * 8 + (mr & 7);
      words[idx >> 2] |= (uint32_t)img[y * W + x] << (8 * (idx & 3));
    }
}

static void test_sampling(void) {
  uint8_t *img = g_img;
  static eg_bg_t a, b;
  eg_bg_config_t cfg;
  int i, k;
  eg_bg_default_config(&cfg);
  eg_bg_init(&a, &cfg);
  eg_bg_init(&b, &cfg);
  for (k = 0; k < 3; k++) {
    uint32_t seed = 12345u + (uint32_t)k;
    for (i = 0; i < W * H; i++) { seed = seed * 1103515245u + 12345u; img[i] = (uint8_t)(seed >> 24); }
    if (k == 1) make_frame(K_PERSON, img);
    scramble(img, g_words);
    eg_bg_sample_nnpa(&a, g_words);
    eg_bg_sample_image(&b, img);
    for (i = 0; i < EG_BG_CELLS && a.cur[i] == b.cur[i]; i++) {}
    CHECK(i == EG_BG_CELLS, "NNPA sampling differs from image sampling (frame %d, cell %d)", k, i);
  }
}

static void test_golden(void) {
  uint8_t *img = g_img;
  static eg_bg_t bg;
  static eg_state_t st;
  eg_bg_config_t cfg;
  uint32_t chk = 0;
  int f, i;
  eg_bg_default_config(&cfg);
  cfg.fg_pct = 20;                              /* as tools/gen_bg_golden.py CFG */
  cfg.alpha_shift = 2; cfg.boot_frames = 1; cfg.learn_frames = 2; cfg.hold_frames = 2;
  eg_bg_init(&bg, &cfg);
  for (f = 0; f < BG_GOLDEN_N; f++) {
    eg_box_t dets[EG_MAX_DETECTIONS];
    uint8_t sup, n = (uint8_t)bg_golden[f].nbox, kept;
    for (i = 0; i < n; i++) {
      dets[i].x0 = bg_golden[f].box[i][0]; dets[i].y0 = bg_golden[f].box[i][1];
      dets[i].x1 = bg_golden[f].box[i][2]; dets[i].y1 = bg_golden[f].box[i][3];
      dets[i].score = 200;
    }
    make_frame(bg_golden[f].kind, img);
    eg_bg_sample_image(&bg, img);
    sup = eg_bg_frame(&bg, dets, n);
    kept = eg_bg_gate(&bg, dets, n);
    memset(&st, 0, sizeof(st));                 /* kept boxes = moving tracks (protected) */
    for (i = 0; i < kept; i++) {
      st.dets[i] = dets[i];
      st.tracks[i].active = 1;
      st.tracks[i].box = dets[i];
    }
    st.n_dets = kept;
    eg_bg_update(&bg, &st);
    for (i = 0; i < EG_BG_CELLS; i++) chk = chk * 31u + (uint32_t)bg.bg[i] * (uint32_t)(i + 1);

    CHECK(sup == bg_golden[f].sup, "frame %d suppress %d != %d", f, sup, bg_golden[f].sup);
    CHECK(bg.state == bg_golden[f].state, "frame %d state %d != %d", f, bg.state, bg_golden[f].state);
    CHECK(bg.event == bg_golden[f].event, "frame %d event %d != %d", f, bg.event, bg_golden[f].event);
    CHECK(bg.changed_pct == bg_golden[f].chg, "frame %d changed %d != %d", f, bg.changed_pct, bg_golden[f].chg);
    CHECK(bg.g_ncc == bg_golden[f].gncc, "frame %d g_ncc %d != %d", f, bg.g_ncc, bg_golden[f].gncc);
    CHECK(bg.free_pct == bg_golden[f].freep, "frame %d free %d != %d", f, bg.free_pct, bg_golden[f].freep);
    CHECK(kept == bg_golden[f].nkept, "frame %d kept %d != %d", f, kept, bg_golden[f].nkept);
    if (n > 0) CHECK(bg.in_fg[0] == bg_golden[f].fg0, "frame %d box0 fg %d != %d", f, bg.in_fg[0], bg_golden[f].fg0);
    if (n > 1) CHECK(bg.in_fg[1] == bg_golden[f].fg1, "frame %d box1 fg %d != %d", f, bg.in_fg[1], bg_golden[f].fg1);
  }
  CHECK(chk == BG_GOLDEN_CHECKSUM, "background checksum 0x%08x != 0x%08x", (unsigned)chk, (unsigned)BG_GOLDEN_CHECKSUM);
}

int test_bg_run(void) {
  fails = 0;
  test_sampling();
  test_golden();
  if (fails) { printf("test_bg: %d FAILED\n", fails); FLUSH(); return 1; }
  printf("test_bg: all passed (NNPA sampling, %d golden frames == tools/eg_bg.py)\n", BG_GOLDEN_N);
  FLUSH();
  return 0;
}

#ifndef EG_BG_ON_BOARD
int main(void) { return test_bg_run(); }
#endif
