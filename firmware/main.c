/*
 * EdgeGuard — person detection, tracking and line counting on ColibryNPU
 * (Colibry Tiny Evalboard + PAG7920LT camera + nRF52832 BLE).
 *
 * Firmware flow (ASYGN Phase 2 mission book, section 8):
 *   1. Acquisition + inference : camera -> CAMIF -> ISP -> NNPA input, NNPA runs
 *   2. Filtering               : confidence threshold + NMS          (RISC-V)
 *   3. Tracking                : unique ID per person                (RISC-V)
 *   4. Counting                : virtual line crossings, both ways   (RISC-V)
 *   5. Communication           : UART log, USER LED blink, BLE beacon
 *
 * The camera/NNPA/BLE sequence follows the SDK example 40_video_numbers_ble,
 * which is the vendor's known-working camera -> NNPA -> BLE path. The PC image
 * streaming handshake (SCU_CORE_MSG_0) is kept so the vendor script
 * stream_img_spi.py works with this firmware.
 */
#include <stdio.h>
#include "chip.h"
#include "colibry_drivers.h"
#include "colibry_board.hpp"

#include "app_config.h"
#include "edgeguard_postproc.h"
#include "eg_bg.h"
#include "model_params.h"

/* Low-power steps (app_config.h): EG_LP(n) is true from step n on. */
#define EG_LP(n) (EG_MODE == EG_MODE_RUN && EG_LOW_POWER >= (n))
#if EG_LP(1) && !EG_LP_UART
#define EG_QUIET 1                  /* printf compiled out: no formatting, no strings */
#undef printf                       /* the SDK's stdio.h maps printf to its own */
#define printf(...) ((void)0)
#undef printf_flush
#define printf_flush() ((void)0)
#else
#define EG_QUIET 0
#endif
#if EG_LP(2)
#define EG_TICK_MS EG_LP_TICK_MS
#else
#define EG_TICK_MS EG_SLEEP_WAKE_MS
#endif
#define EG_LP_TIMING (EG_LOW_POWER > 0 && !EG_QUIET)   /* EG_LP lines in lp_uart builds */

#if EG_MODE != EG_MODE_RUN          /* the background gate only runs with the tracker */
#undef EG_BG_ENABLE
#define EG_BG_ENABLE 0
#endif

/* SCU_CORE_MSG_0 handshake values (must match the PC streaming scripts).
 * 5 -> 10 is the vendor protocol (stream_img_spi.py): the
 *   board WAITS until the PC has read the frame from NNPA memory (~1.5 s).
 * 6 -> 11 is the EdgeGuard preview protocol (tools/live_web.py): the
 *   board copies the frame to an SRAM buffer (~1 ms), writes its address to
 *   SCU_CORE_MSG_2 and the number of the 'F' line that follows to
 *   SCU_CORE_MSG_3, sets 11 and carries on. The PC reads the copy while the
 *   board runs; the board refills the buffer only after the PC writes 6 again. */
enum app_messages {MSG_NO_STREAMING = 0,
                   MSG_READ_REGISTER = 3,
                   MSG_WAIT_IMAGE_READY = 5,
                   MSG_WAIT_IMAGE_COPY = 6,
                   MSG_IMAGE_READY_FOR_DL = 10,
                   MSG_IMAGE_COPIED = 11};

/* SCU_CORE_MSG_1: commands from the PC over SPIS (tools/eg_cmd.py, tools/uart_log.py). The
 * firmware clears the register after acting on it. */
#define EG_CMD_RESET_COUNTS  0xEC0DE001u
#define EG_CMD_SET_FPS       0xEC0DF000u   /* | fps (1..30): camera frame rate */
#define EG_CMD_CALIB_BG      0xEC0DE002u   /* learn the background now (room empty) */

extern const int __sram_user_start;
extern const int __sram_buffer_size;
const int sram_buffers_size = (int)&__sram_buffer_size;

volatile uint8_t image_received = 0;
volatile uint8_t nnpa_inference_done = 0;
volatile uint8_t camera_img_start_dio = CAM_PDWN_IRQ_DIO;
/* Rising edges of the camera's exposure pin (GPIO1 'LED expo', high while the
 * sensor exposes; the frame is read out after it falls). Counted in the port
 * IRQ so the main loop knows whether the next frame is already under way. */
volatile uint32_t eg_pin_rises = 0;
/* RTC ticks (EG_TICK_MS): wake the PLL-off sleep if no exposure edge
 * comes, so a stalled camera pin cannot keep the chip asleep forever. */
volatile uint32_t eg_rtc_ticks = 0;
static uint32_t st_wake_to = 0;     /* sleeps ended by the RTC backstop */
#if EG_TICK_MS > 0
/* Own RTC handler (replaces the SDK's weak one). The SDK handler never
 * clears RTC_INT_STATUS (sticky flags, write 1 to clear), so after a while
 * no new compare event reaches the CPU, the compare value is passed without
 * a reload, and the ticks stop for good: rtc= stuck at 34 (walk session
 * 20261207_board_A) and 96 (stage B log), which also disabled the sleep
 * backstop. Here: clear, count, reload from the previous compare value.
 * Note: the nRF's LF clock output toggles on each 32 kHz tick, so the RTC
 * counts at 16384 Hz while the SDK assumes 32768: every RTC time is 2x the
 * nominal one (EG_TICK_MS 250 -> 0.5 s). EG_LF_HZ corrects our own uses. */
static uint32_t rtc_reload = 0;

/* Count a tick if the compare event is pending, or if the counter passed the
 * compare value without one (an event lost while another IRQ was serviced:
 * its sticky flag then blocks every later edge - the likely SDK stall, and
 * seen once with the clearing handler alone, lp5 bench 2026-12-07). Called
 * from the IRQ and once per frame with interrupts masked. */
static void rtc_service(void) {
  uint32_t st = colibryRTC->regmap->rtc_int_status.word;
  uint32_t now = colibryRTC->rtc_cnt_val_get();
  uint32_t comp = colibryRTC->rtc_comp_a_get();
  if ((st & 1u) || (rtc_reload && (int32_t)(now - comp) >= 0)) {
    uint32_t next = comp + rtc_reload;
    if ((int32_t)(next - now) <= 0) next = now + rtc_reload;   /* late: no burst of ticks */
    colibryRTC->rtc_comp_a_set(next);
    colibryRTC->rtc_int_clear(st | 1u);
    eg_rtc_ticks++;
  } else if (st) {
    colibryRTC->rtc_int_clear(st);
  }
}

irq_handler_t rtc_irq_handler(void) {
  rtc_service();
}

static void rtc_poll(void) {
  asm volatile("csrci mstatus, 8");  /* MIE off: no race with the IRQ */
  rtc_service();
  asm volatile("csrsi mstatus, 8");
}

static void rtc_tick_start(uint32_t ms) {
  rtc_reload = (EG_LF_HZ * ms) / 1000;
  colibryRTC->rtc_int_clear(0xF);
  colibryRTC->rtc_comp_a_set(colibryRTC->rtc_cnt_val_get() + rtc_reload);
  colibryRTC->rtc_int_en_set(colibryRTC->rtc_int_en_get() | 1u);
  colibryRTC->rtc_cnt_enable_set(1);
}
#endif

ColibryBoard colibryBoard;
static eg_state_t eg;
#if EG_BG_ENABLE
static eg_bg_t bgm;                 /* background model (eg_bg.c) */
static uint8_t bg_sampled;          /* bgm.cur holds the current, uncut frame */
#endif
static uint8_t eg_fps = EG_VIDEO_FPS;
static uint32_t eg_heartbeat_frames = 1;

#if !EG_LP(2)
/* Preview copy for the PC (protocol 6 -> 11), 16-byte aligned like NNPA words */
static uint32_t eg_preview[EG_IMG_W * EG_IMG_H / 4] __attribute__((aligned(16)));
#endif

#if EG_LP_TIMING
/* Awake-time profile from the 32 kHz RTC counter (runs in sleep), summed
 * over EG_LP lines: frame readout wait, inference, rest of the awake time. */
static uint32_t lpt_land, lpt_inf0, lpt_inf1, lpt_wake;
static uint32_t lps_n, lps_read, lps_inf, lps_post, lps_t0;
#define RTC_NOW() (colibryRTC->rtc_cnt_val_get())
#endif

/* Input-path health, cumulative since boot (printed on EG_FRAME lines) */
static uint32_t st_cam_missed, st_skipped, st_ovf, st_size_err, st_late;

/////////////////////////////////////////////////////////////////////////////
//  IRQ handlers
/////////////////////////////////////////////////////////////////////////////
volatile uint32_t eg_irq_dma = 0, eg_irq_nnpa = 0, eg_irq_port = 0, eg_dma_bits = 0;

irq_handler_t dma_irq_handler(void) {
  // Clear EVERY pending DMA channel, not only the SPIS one. The vendor example
  // also clears the image-RX channel (1); an uncleared channel re-enters this
  // handler forever and freezes the CPU as soon as the first frame arrives.
  uint32_t st = DMA_reg->dma_int_status.word;
  eg_irq_dma++;
  eg_dma_bits |= st;
  DMA_reg->dma_int_clear.word = st;
  if (st & (1 << EG_SPIS_DMA_CHANNEL)) {
    spis_burst_finalize();
  }
}

irq_handler_t i2cm_irq_handler(void) {
}

irq_handler_t nnpa_irq_handler(void) {
  eg_irq_nnpa++;
  if (NNPA_reg->nnpa_int_status.fields.evt_data_loaded) {
    image_received = 1;
    NNPA_reg->nnpa_int_clear.word = EVT_DATA_LOADED_MASK;
  }
  else if (NNPA_reg->nnpa_int_status.fields.evt_exec_end) {
    nnpa_inference_done = 1;
    NNPA_reg->nnpa_int_clear.word = EVT_EXEC_END_MASK;
  }
}

irq_handler_t port_irq_handler() {
  eg_irq_port++;
  eg_pin_rises++;
  colibryPORT->dio_int_clear(camera_img_start_dio);
}

/////////////////////////////////////////////////////////////////////////////
//  Helpers
/////////////////////////////////////////////////////////////////////////////
static volatile uint8_t *nnpa_input_ptr(void) {
  return (volatile uint8_t *)(NNPAMEM_BASE_ADDR +
                              NNPA_NBYTE_PER_MEM_WORD * NNPA_reg->input_start_maddr.word);
}

/* Frame-time dependent settings: keep the same durations at any frame rate.
 * (Distances in pixels - dead band, match distance, min travel - do not
 * depend on the frame rate.) */
static uint32_t frames_for_ms(uint32_t ms, uint32_t max) {
  uint32_t n = (ms * eg_fps + 500) / 1000;
  if (n < 1) n = 1;
  if (n > max) n = max;
  return n;
}

#if EG_LP(4) && EG_LP_FAST
/* Relaxed tracking while idle and for EG_LP_FAST_WINDOW_MS after a wake
 * (app_config.h, EG_LP_FAST): a walker seen in few frames still counts. */
static uint8_t lp_relaxed = 1;
static void lp_apply_relaxed(void) {
  if (lp_relaxed) eg.cfg.side_confirm = 1;
  eg.cfg.min_travel_px = lp_relaxed ? EG_LP_FAST_TRAVEL_PX : EG_MIN_TRAVEL_PX;
  eg.cfg.match_max_dist_px = lp_relaxed ? EG_LP_FAST_MATCH_DIST_PX : EG_MATCH_MAX_DIST_PX;
  eg_set_score_threshold(&eg, lp_relaxed ? EG_LP_FAST_SCORE : EG_SCORE_THRESHOLD);
}
#endif

static void apply_fps(void) {
  eg.cfg.static_frames = EG_STATIC_MS ? (uint8_t)frames_for_ms(EG_STATIC_MS, 255) : 0;
  eg.cfg.max_missed = (uint8_t)frames_for_ms(EG_MAX_MISSED_MS, 255);
  eg.cfg.side_confirm = (uint8_t)frames_for_ms(EG_SIDE_CONFIRM_MS, 255);
  eg_heartbeat_frames = frames_for_ms(EG_BLE_HEARTBEAT_MS, 100000);
#if EG_BG_ENABLE
  {
    uint32_t tau = frames_for_ms(EG_BG_TAU_MS, 65535), sh = 0;
    while ((1u << (sh + 1)) <= tau) sh++;          /* floor(log2(tau frames)) */
    bgm.cfg.alpha_shift = (uint8_t)sh;
    bgm.cfg.boot_frames = (uint16_t)frames_for_ms(EG_BG_BOOT_MS, 65535);
    bgm.cfg.learn_frames = (uint16_t)frames_for_ms(EG_BG_LEARN_MS, 65535);
    bgm.cfg.hold_frames = (uint16_t)frames_for_ms(EG_BG_HOLD_MS, 65535);
  }
#endif
#if EG_LP(4) && EG_LP_FAST
  lp_apply_relaxed();                /* after side_confirm above */
#endif
}

#if EG_BG_ENABLE
static const char * __attribute__((unused)) bg_state_name(uint8_t s) {
  return s == EG_BG_WAIT ? "wait" : s == EG_BG_LEARN ? "learn" : s == EG_BG_READY ? "ok" : "hold";
}

/* EG_BG <frame> st=<state> ev=<event> chg=<% cells changed> g=<frame/bg correlation %>
 *   mean=<frame>/<bg> kept=<n> drop=<n> free=<%> [x0,y0,x1,y1 fg=<% differing cells> K|D] ...
 * chg and g are over the free cells (outside people; free=100: all cells).
 * Printed for frames with boxes or an event, else every 10 frames. fg=255:
 * not tested (no background yet). */
static void __attribute__((unused)) print_bg_diag(uint8_t force) {
#if EG_BG_DIAG
  uint8_t i, kept = 0;
  if (!force && bgm.n_in == 0 && bgm.event == EG_BG_EV_NONE) return;
  for (i = 0; i < bgm.n_in; i++) kept += !bgm.in_drop[i];
  printf("EG_BG %u st=%s ev=%s chg=%u g=%d mean=%u/%u kept=%u drop=%u free=%u",
         (unsigned)eg.frame_index, bg_state_name(bgm.state),
         bgm.event == EG_BG_EV_LEARNED ? "learned" : bgm.event == EG_BG_EV_LIGHT ? "light" : "-",
         (unsigned)bgm.changed_pct, (int)bgm.g_ncc, (unsigned)bgm.mean_cur, (unsigned)bgm.mean_bg,
         (unsigned)kept, (unsigned)(bgm.n_in - kept), (unsigned)bgm.free_pct);
  for (i = 0; i < bgm.n_in; i++) {
    printf(" [%d,%d,%d,%d fg=%u %c]", bgm.in_box[i].x0, bgm.in_box[i].y0, bgm.in_box[i].x1,
           bgm.in_box[i].y1, (unsigned)bgm.in_fg[i], bgm.in_drop[i] ? 'D' : 'K');
  }
  printf("\n");
#else
  (void)force;
#endif
}
#endif

/* Brightness of the frame in NNPA input memory: whole image (every 4th
 * word), top 10 rows, middle 10 rows, bottom 10 rows. The NNPA input layout
 * keeps image row r in bytes [r*160, r*160+160) (pixels interleaved within a
 * row), so row bands are contiguous. A cut frame shows up as a bottom band
 * much darker than the middle, or as NNPA input-loader / ISP size errors. */
static void frame_means(uint32_t m[4]) {
  const volatile uint32_t *w = (const volatile uint32_t *)nnpa_input_ptr();
  const uint32_t row_w = EG_IMG_W / 4, band = 10 * row_w;
  const uint32_t start[3] = {0, (EG_IMG_H / 2 - 5) * row_w, (EG_IMG_H - 10) * row_w};
  uint32_t i, b, s = 0, v;
  for (i = 0; i < EG_IMG_W * EG_IMG_H / 4; i += 4) {
    v = w[i];
    s += (v & 0xFF) + ((v >> 8) & 0xFF) + ((v >> 16) & 0xFF) + (v >> 24);
  }
  m[0] = s / (EG_IMG_W * EG_IMG_H / 4);
  for (b = 0; b < 3; b++) {
    s = 0;
    for (i = start[b]; i < start[b] + band; i++) {
      v = w[i];
      s += (v & 0xFF) + ((v >> 8) & 0xFF) + ((v >> 16) & 0xFF) + (v >> 24);
    }
    m[b + 1] = s / (band * 4);
  }
}

static uint8_t pc_downloading(void) {
#if EG_LP(2)
  return 0;                         /* no PC link in low-power builds */
#else
  return colibrySCU->regmap->scu_core_msg_0.word == MSG_IMAGE_COPIED;
#endif
}

static uint8_t frame_landed(void) {
  return image_received || NNPA_reg->nnpa_int_status.fields.evt_data_loaded;
}

static void ble_send_counts(char why);

static unsigned eg_model_id;   /* model ID of the bitstream loaded at boot (print_nnpa_info) */

/* Commands from the PC (SCU_CORE_MSG_1), handled between frames */
static void __attribute__((unused)) handle_pc_commands(void) {
  uint32_t c = colibrySCU->regmap->scu_core_msg_1.word;
  if (c == 0) return;
  if (c == EG_CMD_RESET_COUNTS) {
    eg_reset_counts(&eg);
    printf("EG_COUNTS_RESET\n");
    /* Each clip starts with a reset: its log then says which model counted it */
    printf("EG_MODEL name=%s id=0x%04x\n", EG_MODEL_NAME, eg_model_id);
    ble_send_counts('R');
  }
#if EG_BG_ENABLE
  else if (c == EG_CMD_CALIB_BG) {
    eg_bg_calibrate(&bgm);
    printf("EG_BG_CALIB learning %u frames (room must be empty)\n", (unsigned)bgm.cfg.learn_frames);
  }
#endif
  else if ((c & 0xFFFFFF00u) == EG_CMD_SET_FPS && (c & 0xFF) >= 1 && (c & 0xFF) <= 30) {
    eg_fps = (uint8_t)(c & 0xFF);
    colibryBoard.startVideoMode(eg_fps);
    apply_fps();
    printf("EG_FPS_SET %u static=%u missed=%u\n", (unsigned)eg_fps,
           (unsigned)eg.cfg.static_frames, (unsigned)eg.cfg.max_missed);
  }
  colibrySCU->regmap->scu_core_msg_1.word = 0;
}

static volatile uint8_t *nnpa_output_ptr(void) {
  return (volatile uint8_t *)(NNPAMEM_BASE_ADDR +
                              NNPA_NBYTE_PER_MEM_WORD * NNPA_reg->ofmap_start_maddr.word);
}

static void print_nnpa_info(void) {
  /* Model ID: first 16 bits of the bitstream header (the compiler prints it as "Model ID is 0x...").
   * Lets the tools check which .nnpa was in flash when a log was recorded. */
  unsigned model_id = (unsigned)(*(volatile const uint32_t *)NNPAMEM_BASE_ADDR & 0xFFFFu);
  eg_model_id = model_id;
  printf("EG_NNPA model_id=0x%04x model_size=%u input_size=%u data_size=%u ifmap=0x%08x ofmap=0x%08x "
         "input_addr=%u output_addr=%u\n",
         model_id, NNPA_reg->rd_model_size.word, NNPA_reg->rd_input_size.word,
         NNPA_reg->rd_data_size.word, NNPA_reg->rd_ifmap_size.word,
         NNPA_reg->rd_ofmap_size.word, NNPA_reg->input_start_maddr.word,
         NNPA_reg->ofmap_start_maddr.word);
}

#if EG_MODE == EG_MODE_CALIBRATE
/* Hex dump in a format parsed by tools/calibrate_ofmap_layout.py */
static void hex_dump(const char *tag, volatile const uint8_t *p, uint32_t n) {
  uint32_t i;
  printf("%s_BEGIN %u\n", tag, (unsigned)n);
  for (i = 0; i < n; i++) {
    printf("%02x", p[i]);
    if ((i & 63) == 63) { printf("\n"); printf_flush(); }
  }
  printf("\n%s_END\n", tag);
  printf_flush();
}
#endif

/* BLE beacon (nRF52832 SPI bridge -> manufacturer data, company 0xABAA).
 * 8 payload bytes (nRF app maximum): id(2) seq(1) in(2) out(2) visible(1).
 * why: 'B' boot, 'C' crossing, 'H' heartbeat, 'R' count reset.
 * lp>=4 times the heartbeat in RTC ticks (the frame rate changes);
 * lp>=5 advertises only EG_LP_BLE_BURST_MS after each message. */
static uint32_t frames_since_ble = 0;
#if EG_LP(4)
static uint32_t ble_last_tick = 0;
#endif
#if EG_LP(5)
static uint8_t ble_adv_on = 0;
static uint32_t ble_adv_tick = 0;
#endif

static void ble_opcode(uint8_t op) {
  colibryBoard.spim0_tx_buff[0] = op;
  colibryBoard.spim0_exchange(1);
}

static void ble_send_counts(char why) {
#if EG_BLE_ENABLE
  static uint8_t seq = 0;
  uint32_t in = eg.count_in, out = eg.count_out;
  uint8_t vis = eg_visible_people(&eg);
  colibryBoard.spim0_tx_buff[0] = APP_SPI_RF_BRIDGE_OPCODE;
  colibryBoard.spim0_tx_buff[1] = EG_BLE_DEMO_ID & 0xFF;
  colibryBoard.spim0_tx_buff[2] = (EG_BLE_DEMO_ID >> 8) & 0xFF;
  colibryBoard.spim0_tx_buff[3] = seq;
  colibryBoard.spim0_tx_buff[4] = in & 0xFF;
  colibryBoard.spim0_tx_buff[5] = (in >> 8) & 0xFF;
  colibryBoard.spim0_tx_buff[6] = out & 0xFF;
  colibryBoard.spim0_tx_buff[7] = (out >> 8) & 0xFF;
  colibryBoard.spim0_tx_buff[8] = vis;
  colibryBoard.spim0_exchange(9);
#if EG_LP(5)
  if (!ble_adv_on) {
    colibrySCU->delay_ms(10);        /* let the nRF release its SPIS buffer */
    ble_opcode(APP_SPI_ADV_START_OPCODE);
    ble_adv_on = 1;
  }
  ble_adv_tick = eg_rtc_ticks;       /* a new message restarts the burst */
#endif
  printf("EG_BLE %c seq=%u in=%u out=%u visible=%u\n", why, (unsigned)seq,
         (unsigned)in, (unsigned)out, (unsigned)vis);
  seq++;
#else
  (void)why;
#endif
  frames_since_ble = 0;
#if EG_LP(4)
  ble_last_tick = eg_rtc_ticks;
#endif
}

/* Once per frame (processed or skipped): send on a crossing, else heartbeat. */
static void ble_frame_tick(uint8_t crossed) {
#if EG_LP(4)
  const uint32_t hb_ms = EG_LP(5) ? EG_LP_BLE_HEARTBEAT_MS : EG_BLE_HEARTBEAT_MS;
  if (crossed) ble_send_counts('C');
  else if ((eg_rtc_ticks - ble_last_tick) * EG_TICK_MS >= hb_ms) ble_send_counts('H');
#if EG_LP(5) && EG_BLE_ENABLE
  if (ble_adv_on && (eg_rtc_ticks - ble_adv_tick) * EG_TICK_MS >= EG_LP_BLE_BURST_MS) {
    ble_opcode(APP_SPI_ADV_STOP_OPCODE);
    ble_adv_on = 0;
    printf("EG_BLE_ADV off\n");
    printf_flush();
  }
#endif
#else
  frames_since_ble++;
  if (crossed) ble_send_counts('C');
  else if (frames_since_ble >= eg_heartbeat_frames) ble_send_counts('H');
#endif
}

#if EG_LP(4)
/* Adaptive frame rate: someone in view (a detection that passed the
 * background gate, or a live non-static track) or no background yet ->
 * active rate; EG_LP_IDLE_AFTER_MS of nothing -> idle rate. */
static void set_fps(uint8_t fps) {
  eg_fps = fps;
  colibryBoard.startVideoMode(eg_fps);
  apply_fps();
  printf("EG_LP_FPS %u frame=%u\n", (unsigned)eg_fps, (unsigned)eg.frame_index);
  printf_flush();
}

static void adapt_fps(void) {
  static uint32_t quiet_frames = 0;
#if EG_LP_FAST
  static uint32_t wake_frame = 0;
#endif
  uint8_t t, busy = eg.n_dets > 0;
  for (t = 0; t < EG_MAX_TRACKS && !busy; t++)
    busy = eg.tracks[t].active && !eg.tracks[t].is_static;
#if EG_BG_ENABLE
  busy |= bgm.state != EG_BG_READY;
#endif
  if (busy) {
    quiet_frames = 0;
    if (eg_fps != EG_LP_ACTIVE_FPS) {
      set_fps(EG_LP_ACTIVE_FPS);
#if EG_LP_FAST
      wake_frame = eg.frame_index;   /* relaxed (still on from idle) until the window ends */
#endif
    }
#if EG_LP_FAST
    else if (lp_relaxed && eg.frame_index - wake_frame >= frames_for_ms(EG_LP_FAST_WINDOW_MS, 1000)) {
      lp_relaxed = 0;                /* someone lingering: normal tracking at the active rate */
      apply_fps();                   /* restores side_confirm, then lp_apply_relaxed() */
      printf("EG_LP_RELAX 0 frame=%u\n", (unsigned)eg.frame_index);
    }
#endif
  } else if (eg_fps != EG_LP_IDLE_FPS && ++quiet_frames >= frames_for_ms(EG_LP_IDLE_AFTER_MS, 1000)) {
    quiet_frames = 0;
#if EG_LP_FAST
    lp_relaxed = 1;                  /* applied by set_fps -> apply_fps */
#endif
    set_fps(EG_LP_IDLE_FPS);
  }
}
#endif

static void __attribute__((unused)) postprocess_and_report(void) {
  static uint8_t led_on = 0;
  uint8_t crossed, i;

  NNPA_reg->nnpa_control.fields.cpu_mem_access = 1;
#if EG_BG_ENABLE
  eg_detect(&eg, nnpa_output_ptr());
  if (bg_sampled) {
    /* state machine, illumination test; hold: no new tracks */
    eg.no_new_tracks = eg_bg_frame(&bgm, eg.dets, eg.n_dets);
    eg.n_dets = eg_bg_gate(&bgm, eg.dets, eg.n_dets);
  } else {
    bgm.n_in = 0;
    bgm.event = EG_BG_EV_NONE;
    eg.no_new_tracks = 0;
  }
  crossed = eg_track(&eg);
  eg.no_new_tracks = 0;
  if (bg_sampled) eg_bg_update(&bgm, &eg);
#else
  crossed = eg_process_frame(&eg, nnpa_output_ptr());
#endif
#if EG_LP_TIMING
  lps_post += RTC_NOW() - lpt_inf1;  /* post-processing compute, before the prints */
#endif

  /* USER LED: on for one frame after each counted crossing (step 4 check) */
#if !EG_LP(1)
  if (led_on) { USER_LED_OFF(); led_on = 0; }
  if (crossed) { USER_LED_ON(); led_on = 1; }
#else
  (void)led_on;
#endif

#if EG_PRINT_DETECTIONS
  printf("F %u dets=%u visible=%u in=%u out=%u total=%u\n",
         (unsigned)eg.frame_index, eg.n_dets, eg_visible_people(&eg),
         (unsigned)eg.count_in, (unsigned)eg.count_out,
         (unsigned)(eg.count_in + eg.count_out));
  for (i = 0; i < eg.n_dets; i++) {
    printf("  box %u: x=%d..%d y=%d..%d score=%u%%\n", i,
           eg.dets[i].x0, eg.dets[i].x1, eg.dets[i].y0, eg.dets[i].y1,
           (unsigned)(eg.dets[i].score * 100 / 255));
  }
#else
  (void)i;
#endif
  if (crossed) {
    printf("CROSSING +%u -> in=%u out=%u\n", crossed,
           (unsigned)eg.count_in, (unsigned)eg.count_out);
  }
#if EG_BG_ENABLE
  print_bg_diag((eg.frame_index % 10) == 0);
#endif

  ble_frame_tick(crossed);
  printf_flush();
}

/////////////////////////////////////////////////////////////////////////////
//  Main
/////////////////////////////////////////////////////////////////////////////
int main() {
  enum {WAIT_IMG_START, RECEIVING_IMG, RUN_INFERENCE, POST_PROC} main_state;
  uint8_t frame_pin_checked = 0, frame_pin_ok = 0;
  uint32_t frames_received = 0;
  uint32_t rises_at_land = 0, last_cam_count = 0;
  uint8_t skip_frame = 0, skip_next = 0, print_stats = 0;
  uint32_t means[4] = {0, 0, 0, 0};
  uint32_t nb_sram_buffers_used;
  board_init_cfg_t board_init_cfg;
  eg_config_t cfg;

  COLIBRY_DRIVERS_INIT();

  board_init_cfg.vdd_setting = EG_CHIP_VDD_VOLTAGE;
  board_init_cfg.hfclk_freq_mhz = EG_HFCLK_FREQUENCY_MHZ;
  board_init_cfg.apb_clk_fdiv = EG_APB_CLK_DIV;
  board_init_cfg.nnpa_clk_fdiv = 1;
  board_init_cfg.spis_enable = !EG_LP(2); // PC image streaming (not in low-power builds)
  board_init_cfg.spim_rf_enable = 1;     // SPI link to the nRF52832 (BLE)
  board_init_cfg.spim_acc_enable = 0;
  board_init_cfg.spis_dma_channel = EG_SPIS_DMA_CHANNEL;
  board_init_cfg.spim0_csn_margin = 300;
  colibryBoard.global_init(board_init_cfg);

#if EG_LP(4)
  eg_fps = EG_LP_ACTIVE_FPS;         /* until the background is learned */
#endif
  colibrySCU->regmap->scu_core_msg_0.word = MSG_NO_STREAMING;
  colibrySCU->regmap->scu_core_msg_1.word = 0;

  // nRF low-frequency clock output: off saves a few uA; on clocks the RTC
  // that wakes the sleep between frames (EG_TICK_MS). Sent explicitly
  // both ways: the nRF keeps the last setting across a Colibry reboot.
  colibryBoard.spim0_tx_buff[0] = EG_TICK_MS ? APP_SPI_LFCLK_EN_OPCODE : APP_SPI_LFCLK_DIS_OPCODE;
  colibryBoard.spim0_exchange(1);

  // Load the model (.nnpa) from external flash into the NNPA
  colibryBoard.copy_bitstream_to_mem(EG_BITSTREAM_FLASH_ADDR, NNPAMEM_BASE_ADDR);
  if (colibryBoard.check_nnpa_bitstream())
    exit(1);
  colibryBoard.nnpa_allocate_buffers();
  print_nnpa_info();

  // Post-processing setup
  eg_default_config(&cfg);
  cfg.out_scale = EG_OUT_SCALE;
  cfg.out_zero_point = EG_OUT_ZERO_POINT;
  cfg.layout = EG_OFMAP_LAYOUT;
  cfg.score_threshold = EG_SCORE_THRESHOLD;
  cfg.nms_iou_pct = EG_NMS_IOU_PCT;
  cfg.contain_pct = EG_CONTAIN_PCT;
  cfg.min_box_h_px = EG_MIN_BOX_H_PX;
  cfg.match_iou_pct = EG_MATCH_IOU_PCT;
  cfg.match_max_dist_px = EG_MATCH_MAX_DIST_PX;
  cfg.min_hits = EG_MIN_HITS;
  cfg.max_missed = 3;                /* set from EG_MAX_MISSED_MS by apply_fps() */
  cfg.size_gate_x10 = EG_SIZE_GATE_X10;
  cfg.static_frames = 10;            /* set from EG_STATIC_MS by apply_fps()     */
  cfg.static_move_px = EG_STATIC_MOVE_PX;
  cfg.static_pct = EG_STATIC_PCT;
  cfg.side_confirm = 1;              /* set from EG_SIDE_CONFIRM_MS by apply_fps() */
  cfg.min_travel_px = EG_MIN_TRAVEL_PX;
  cfg.moved_px = EG_BG_MOVED_PX;
  cfg.invert_direction = EG_COUNT_INVERT;
  cfg.line_orient = EG_LINE_ORIENT;
  cfg.line_pos_px = EG_LINE_POS_PX;
  cfg.line_hysteresis_px = EG_LINE_HYSTERESIS_PX;
  eg_init(&eg, &cfg);
#if EG_BG_ENABLE
  {
    eg_bg_config_t bcfg;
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
    eg_bg_init(&bgm, &bcfg);         /* frame counts set by apply_fps() */
  }
#endif
  apply_fps();                       /* static / missed / heartbeat in frames */

  // Power optimisation (same as vendor example). The external flash is no
  // longer needed once the model is in NNPA memory.
#if EG_TICK_MS == 0
  colibryPORT->regmap->port_lfxo_cfg.word = LFXO_MODE_OFF;
#endif
  colibryBoard.extflash_power_disable();
  colibryBoard.configure_lowpower_io();
  /* SPIS and DBGM clocks stay on in every build, as in the vendor examples
   * (debug/flash access; gated with everything else while asleep). */
  colibrySCU->regmap->scu_periph_clk_en.word = SCU_APB_CLK_EN_MASK | SCU_DMA_CLK_EN_MASK |
    SCU_CAMIF_CLK_EN_MASK | SCU_ISP_CLK_EN_MASK | SCU_DBGM_CLK_EN_MASK |
    SCU_NNPA_CLK_EN_MASK | SCU_PORT_CLK_EN_MASK | SCU_SPIS_CLK_EN_MASK | SCU_SPIM0_CLK_EN_MASK
#if !EG_QUIET
    | SCU_UART_CLK_EN_MASK
#endif
#if EG_TICK_MS > 0
    | SCU_RTC_CLK_EN_MASK
#endif
    ;
  nb_sram_buffers_used = ((uint32_t) &__sram_user_start - 0x10000000) / sram_buffers_size + 1;
  colibrySCU->regmap->sram_cuts_pd_ctrl.word = (uint32_t) ~((1 << nb_sram_buffers_used) - 1);
  printf("EG_SRAM %u of 32 cuts on (code+data+stack %u bytes) lp=%d\n", (unsigned)nb_sram_buffers_used,
         (unsigned)((uint32_t)&__sram_user_start - 0x10000000), EG_LOW_POWER);
  /* Build settings that set the frame budget (make ... hfclk= vdd= fps= active_fps=) */
  printf("EG_CLOCK hfclk=%uMHz apb_div=%u vdd=%umV fps=%u idle_fps=%u active_fps=%u\n",
         (unsigned)EG_HFCLK_FREQUENCY_MHZ, (unsigned)EG_APB_CLK_DIV,
         (unsigned)(EG_CHIP_VDD_VOLTAGE * 1000.0 + 0.5), (unsigned)EG_VIDEO_FPS,
         (unsigned)EG_LP_IDLE_FPS, (unsigned)EG_LP_ACTIVE_FPS);

  USER_LED_ON(); colibrySCU->delay_ms(200); USER_LED_OFF();

  // Camera. Earlier project tests found the sensor rail must be enabled
  // explicitly on this board before camera_init().
  colibryBoard.sensors_power_enable();
  colibrySCU->delay_ms(5);
  printf("EG_DIAG 0 before camera_init\n"); printf_flush();
  colibryBoard.camera_init(EG_IMG_W, EG_IMG_H, EG_CAMERA_ONCHIP_MCLK, eg_fps);
  printf("EG_DIAG 1 after camera_init irq dma=%u(bits 0x%x) nnpa=%u port=%u\n", (unsigned)eg_irq_dma,
         (unsigned)eg_dma_bits, (unsigned)eg_irq_nnpa, (unsigned)eg_irq_port);
  printf_flush();

  NNPA_reg->nnpa_int_en.word = EVT_EXEC_END_MASK | EVT_DATA_LOADED_MASK;
  if (colibryBoard.camera_model == HM0360 || colibryBoard.camera_model == EIS316 ||
      colibryBoard.camera_model == PAG7920LT)
    camera_img_start_dio = CAM_PDWN_IRQ_DIO;
  else
    camera_img_start_dio = CAM_VSYNC_DIO;
  colibryPORT->dio_cfg_in_pd(camera_img_start_dio);

#if EG_BLE_ENABLE
#if EG_LP(5)
  ble_opcode(APP_SPI_ADV_STOP_OPCODE); /* ble_send_counts starts the burst */
  colibrySCU->delay_ms(10);
#else
  ble_opcode(APP_SPI_ADV_START_OPCODE);
  colibrySCU->delay_ms(10);          /* let the nRF release its SPIS buffer */
#endif
  ble_send_counts('B');              /* 0/0 at once, not after a heartbeat */
#endif

  colibrySCU->delay_ms(100);
  USER_LED_ON(); colibrySCU->delay_ms(200); USER_LED_OFF();

  printf("--------------------------------------------\n");
  printf("EdgeGuard person counter (mode %d, %d fps)\n", EG_MODE, eg_fps);
  printf("model=%s line=%s@%dpx\n", EG_MODEL_NAME,
         EG_LINE_ORIENT == EG_LINE_VERTICAL ? "vertical" : "horizontal", EG_LINE_POS_PX);
  /* Tracker settings, so a UART log says which firmware made it (walk_report --board) */
  printf("EG_CFG hyst=%d confirm=%u travel=%d gate=%d contain=%d static=%u/%d%% dist=%d missed=%u invert=%d fps=%u\n",
         EG_LINE_HYSTERESIS_PX, (unsigned)eg.cfg.side_confirm, EG_MIN_TRAVEL_PX, EG_SIZE_GATE_X10,
         EG_CONTAIN_PCT, (unsigned)eg.cfg.static_frames, EG_STATIC_PCT, EG_MATCH_MAX_DIST_PX,
         (unsigned)eg.cfg.max_missed, EG_COUNT_INVERT, (unsigned)eg_fps);
#if EG_LP(4) && EG_LP_FAST
  printf("EG_LP_FAST idle=%u active=%u window=%u score=%u%% travel=%u dist=%u\n",
         (unsigned)EG_LP_IDLE_FPS, (unsigned)EG_LP_ACTIVE_FPS, (unsigned)EG_LP_FAST_WINDOW_MS,
         (unsigned)(EG_LP_FAST_SCORE * 100.0f + 0.5f), (unsigned)EG_LP_FAST_TRAVEL_PX,
         (unsigned)EG_LP_FAST_MATCH_DIST_PX);
#endif
#if EG_BG_ENABLE
  printf("EG_BG_CFG fg=%u/%u%% shift=%u flat=%u light=%u%%/%d|%u%% change=%u boot=%u learn=%u hold=%u alpha=1/%u "
         "margin=%u/%u\n",
         EG_BG_FG_LEVEL, EG_BG_FG_PCT, EG_BG_SHIFT_CELLS, EG_BG_FLAT_STD, EG_BG_LIGHT_PCT,
         EG_BG_LIGHT_NCC, EG_BG_LIGHT_ALL_PCT, EG_BG_CHANGE_LEVEL, (unsigned)bgm.cfg.boot_frames,
         (unsigned)bgm.cfg.learn_frames, (unsigned)bgm.cfg.hold_frames, 1u << bgm.cfg.alpha_shift,
         EG_BG_MARGIN_CELLS, EG_BG_HOLD_MARGIN_CELLS);
#endif
#if !EG_MODEL_PARAMS_GENERATED
  printf("WARNING: model_params.h is a placeholder; run training/gen_model_params.py\n");
#endif
  printf("--------------------------------------------\n");
  printf_flush();

  main_state = WAIT_IMG_START;
  printf("EG_DIAG A0 irq dma=%u(bits 0x%x) nnpa=%u port=%u\n", (unsigned)eg_irq_dma,
         (unsigned)eg_dma_bits, (unsigned)eg_irq_nnpa, (unsigned)eg_irq_port);
  printf_flush();
  printf("EG_DIAG A camif_cnt=%u\n", (unsigned)CAMIF_reg->camif_img_count.fields.img_count);
  printf_flush();
  colibryBoard.startVideoMode(eg_fps);
  printf("EG_DIAG B after startVideoMode\n");
  printf_flush();

  while (1) {
    if (main_state == WAIT_IMG_START) {
      if (frame_pin_ok) {
        /* Deep sleep (PLL off) only while nothing can be streaming in: no frame
         * has landed, the next exposure has not started since the last frame
         * landed (its readout follows the exposure), and the PC is not reading
         * the preview copy (the SPIS DMA needs clocks). Otherwise poll in
         * RECEIVING_IMG with clocks on. Old loop: slept until the pin was high,
         * which at 4 fps could sleep through a readout and cut the frame. */
        /* Not while the exposure pin is high either: that exposure's readout
         * comes next (its rise may have been counted before the last frame
         * landed). The RTC backstop ends the sleep after ~2 frame periods. */
        uint32_t t0 = eg_rtc_ticks;
        uint32_t max_ticks = EG_TICK_MS ? (2000u / eg_fps) / EG_TICK_MS + 2u : 0u;
        while (!frame_landed() && eg_pin_rises == rises_at_land && !pc_downloading() &&
               colibryPORT->dio_in_val_get(camera_img_start_dio) == 0) {
          if (max_ticks && eg_rtc_ticks - t0 >= max_ticks) {
            st_wake_to++;
            printf("EG_DIAG sleep backstop %u: no exposure edge in %u ms, pin=%u rises=%u camif_cnt=%u\n",
                   (unsigned)st_wake_to, (unsigned)((eg_rtc_ticks - t0) * EG_TICK_MS),
                   (unsigned)colibryPORT->dio_in_val_get(camera_img_start_dio), (unsigned)eg_pin_rises,
                   (unsigned)CAMIF_reg->camif_img_count.fields.img_count);
            printf_flush();
            break;
          }
          colibryBoard.enter_low_power(LOW_POWER_CLOCK_OFF_MODE);
        }
      }
      else if (!frame_pin_checked) {
        // First frame: check the frame-start pin with a timeout instead of
        // sleeping on it forever. If it never rises, run without it.
        uint32_t ms = 0;
        while (colibryPORT->dio_in_val_get(camera_img_start_dio) == 0 && ms < EG_FRAME_PIN_TIMEOUT_MS) {
          colibrySCU->delay_ms(1);
          ms++;
          if ((ms % 250) == 0) {
            printf("EG_DIAG C irq dma=%u(0x%x) nnpa=%u port=%u\n", (unsigned)eg_irq_dma, (unsigned)eg_dma_bits,
                   (unsigned)eg_irq_nnpa, (unsigned)eg_irq_port);
            printf("EG_DIAG C %ums pin=%u camif_cnt=%u camif_int=0x%x isp_int=0x%x nnpa_int=0x%x\n",
                   (unsigned)ms, (unsigned)colibryPORT->dio_in_val_get(camera_img_start_dio),
                   (unsigned)CAMIF_reg->camif_img_count.fields.img_count,
                   (unsigned)CAMIF_reg->camif_int_status.word, (unsigned)ISP_reg->isp_int_status.word,
                   (unsigned)NNPA_reg->nnpa_int_status.word);
            printf_flush();
          }
        }
        frame_pin_checked = 1;
        frame_pin_ok = (ms < EG_FRAME_PIN_TIMEOUT_MS);
        printf("EG_DIAG frame-start pin %u %s after %u ms\n", (unsigned)camera_img_start_dio,
               frame_pin_ok ? "rose" : "never rose: no clock gating, no deep sleep", (unsigned)ms);
        printf_flush();
        if (frame_pin_ok) {             // count every exposure start from now on
          colibryPORT->dio_int_clear(camera_img_start_dio);
          colibryPORT->dio_int_rise_en_set(camera_img_start_dio);
#if EG_TICK_MS > 0
          rtc_tick_start(EG_TICK_MS);
#endif
        }
      }
      CAMERA_API_CALL(colibryBoard.camera_model, clearFrameStartIrq());
      main_state = RECEIVING_IMG;
    }
    else if (main_state == RECEIVING_IMG) {
      // The ISP streams the frame into the NNPA input buffer. Poll the IRQ flag
      // and the status bit, with a timeout that prints the pipeline state.
      uint32_t ms = 0, nst, cam;
#if EG_LP_TIMING
      lpt_wake = RTC_NOW();
#endif
#if EG_LP(3) && EG_TICK_MS > 0
      if (frame_pin_ok) {
        /* CPU halted at a slow clock until the NNPA input loader signals the
         * frame (vendor example); RTC ticks bound the wait. */
        uint32_t t0 = eg_rtc_ticks;
        while (!frame_landed() && (eg_rtc_ticks - t0) * EG_TICK_MS < EG_FRAME_TIMEOUT_MS)
          colibryBoard.enter_low_power(LOW_POWER_CLOCK_SLOW_MODE);
        if (!frame_landed()) ms = EG_FRAME_TIMEOUT_MS;
      }
      else
#endif
      while (!frame_landed() && ms < EG_FRAME_TIMEOUT_MS) {
        colibrySCU->delay_ms(1);
        ms++;
      }
#if EG_LP_TIMING
      lpt_land = RTC_NOW();
#endif
      if (!frame_landed()) {
        printf("EG_DIAG no frame in %u ms: camif img_count=%u int=0x%08x fifo=0x%08x | isp int=0x%08x status=0x%08x | "
               "nnpa int=0x%08x status=0x%08x | pin=%u\n",
               (unsigned)ms, (unsigned)CAMIF_reg->camif_img_count.fields.img_count,
               (unsigned)CAMIF_reg->camif_int_status.word, (unsigned)CAMIF_reg->camif_data_fifo_status.word,
               (unsigned)ISP_reg->isp_int_status.word, (unsigned)ISP_reg->isp_status.word,
               (unsigned)NNPA_reg->nnpa_int_status.word, (unsigned)NNPA_reg->nnpa_status.word,
               (unsigned)colibryPORT->dio_in_val_get(camera_img_start_dio));
        printf_flush();
        rises_at_land = eg_pin_rises;   // don't deep-sleep on a stale edge count
        main_state = WAIT_IMG_START;
        continue;
      }
      NNPA_reg->nnpa_int_clear.word = EVT_DATA_LOADED_MASK;
      image_received = 0;
      rises_at_land = eg_pin_rises;
      frames_received++;

      /* Input-path health since the previous frame. An input-loader overflow
       * or ISP size error means the frame that just landed may be incomplete:
       * it is still run through the NNPA (that frees the input buffer) but not
       * used for tracking. The CAMIF frame counter (10 bits) shows camera
       * frames the board did not process. */
      nst = NNPA_reg->nnpa_int_status.word;
      if (nst & EVT_INPUT_LOADER_OVF_MASK) { st_ovf++; skip_frame = 1; }
      if (nst & EVT_ISP_SIZE_ERR_MASK)     { st_size_err++; skip_frame = 1; }
      NNPA_reg->nnpa_int_clear.word = nst & (EVT_INPUT_LOADER_OVF_MASK | EVT_ISP_SIZE_ERR_MASK);
      cam = CAMIF_reg->camif_img_count.fields.img_count;
      if (frames_received > 1) st_cam_missed += ((cam - last_cam_count) & 0x3FF) - 1;
      last_cam_count = cam;

      NNPA_reg->nnpa_control.fields.cpu_mem_access = 1;
      print_stats = !EG_QUIET && !EG_LP(2) && (frames_received == 1 || (frames_received % 10) == 0);
      if (print_stats) frame_means(means);   // now: the NNPA may reuse the input memory
#if EG_BG_ENABLE
      /* 40x30 cell means for the background model (~1 ms), not from a cut frame */
      bg_sampled = !skip_frame;
      if (bg_sampled) eg_bg_sample_nnpa(&bgm, (const volatile uint32_t *)nnpa_input_ptr());
#endif

#if !EG_LP(2)
      // PC streaming handshake
      /* Never wait for the PC for ever: a PC tool stopped in the middle of a
       * handshake would freeze the counting until PWR_OFF. */
      {
        uint32_t waited = 0;
        while (colibrySCU->regmap->scu_core_msg_0.word == MSG_READ_REGISTER) {
          colibrySCU->delay_ms(10);
          if ((waited += 10) >= 2000) {
            colibrySCU->regmap->scu_core_msg_0.word = MSG_NO_STREAMING;
            break;
          }
        }
      }
      if (colibrySCU->regmap->scu_core_msg_0.word == MSG_WAIT_IMAGE_COPY) {
        /* EdgeGuard preview: copy, publish, don't wait (see app_messages) */
        const volatile uint32_t *src = (const volatile uint32_t *)nnpa_input_ptr();
        uint32_t i;
        for (i = 0; i < sizeof(eg_preview) / 4; i++) eg_preview[i] = src[i];
        colibrySCU->regmap->scu_core_msg_2.word = (uint32_t)eg_preview;
        colibrySCU->regmap->scu_core_msg_3.word = eg.frame_index + 1;   // its 'F' line number
        colibrySCU->regmap->scu_core_msg_0.word = MSG_IMAGE_COPIED;
      }
      else if (colibrySCU->regmap->scu_core_msg_0.word == MSG_WAIT_IMAGE_READY) {
        /* Vendor protocol: the board waits for the whole download */
        colibrySCU->regmap->scu_core_msg_0.word = MSG_IMAGE_READY_FOR_DL;
        uint32_t waited = 0;
        while (colibrySCU->regmap->scu_core_msg_0.word == MSG_IMAGE_READY_FOR_DL) {
          colibrySCU->delay_ms(5);
          if ((waited += 5) >= 5000) {       /* the vendor download takes ~1.5 s */
            colibrySCU->regmap->scu_core_msg_0.word = MSG_NO_STREAMING;
            break;
          }
        }
      }
#endif

      // Always run the NNPA, even in stream mode: running it consumes the
      // input buffer. Without it the input loader stays full and every
      // following frame overflows (evt_input_loader_ovf).
#if EG_MODE == EG_MODE_CALIBRATE
      // Dump the input BEFORE inference (the NNPA may reuse that memory while
      // it runs) and only once auto-exposure has settled.
      if (frames_received == EG_CALIB_FRAME) {
        hex_dump("EG_INPUT", nnpa_input_ptr(),
                 NNPA_reg->rd_input_size.word * NNPA_NBYTE_PER_MEM_WORD);
      }
#endif
      main_state = RUN_INFERENCE;
    }
    else if (main_state == RUN_INFERENCE) {
      /* CAMIF/ISP clocks are off only while the NNPA runs, and only if we can
       * tell afterwards whether a readout overlapped (exposure pin). Old loop:
       * off until the end of post-processing (UART printing included). */
      if (frame_pin_ok) {
        colibrySCU->regmap->scu_periph_clk_en.fields.scu_camif_clk_en = 0;
        colibrySCU->regmap->scu_periph_clk_en.fields.scu_isp_clk_en = 0;
      }
      NNPA_reg->nnpa_control.fields.cpu_mem_access = 0;
#if EG_LP_TIMING
      lpt_inf0 = RTC_NOW();
#endif
      NNPA_reg->nnpa_trig_control.word = RUN_START_MASK;
      while (nnpa_inference_done == 0) {
        if (pc_downloading()) continue;   // full clocks: the SPIS DMA is feeding the PC
        colibryBoard.enter_low_power(LOW_POWER_INFERENCE_MODE);
      }
      nnpa_inference_done = 0;
#if EG_LP_TIMING
      lpt_inf1 = RTC_NOW();
#endif
      colibrySCU->regmap->scu_periph_clk_en.fields.scu_camif_clk_en = 1;
      colibrySCU->regmap->scu_periph_clk_en.fields.scu_isp_clk_en = 1;
      /* An exposure that started after the last frame landed and has already
       * ended means its readout began while CAMIF/ISP were off (or busy): the
       * next frame to land may be cut, so it is not used for tracking. An
       * exposure still running is fine (its readout comes later). */
      if (frame_pin_ok && eg_pin_rises != rises_at_land &&
          colibryPORT->dio_in_val_get(camera_img_start_dio) == 0) {
        st_late++;
        skip_next = 1;
      }
      main_state = POST_PROC;
    }
    else if (main_state == POST_PROC) {
#if EG_MODE == EG_MODE_CALIBRATE
      if (frames_received < EG_CALIB_FRAME) {   // let auto-exposure settle
        skip_frame = skip_next; skip_next = 0;
        main_state = WAIT_IMG_START;
        continue;
      }
      NNPA_reg->nnpa_control.fields.cpu_mem_access = 1;
      print_nnpa_info();
      hex_dump("EG_OFMAP", nnpa_output_ptr(), EG_OFMAP_DUMP_BYTES);
      printf("EG_CALIBRATION_DONE skipped=%u ovf=%u sizeerr=%u late=%u\n", (unsigned)st_skipped,
             (unsigned)st_ovf, (unsigned)st_size_err, (unsigned)st_late);
      printf_flush();
      while (1) {
        colibryBoard.enter_low_power(LOW_POWER_CLOCK_OFF_MODE);
      }
#elif EG_MODE == EG_MODE_RUN
      if (skip_frame) {
        /* Possibly cut frame: the tracker sees an empty frame (like a missed
         * detection) and the 'F' line keeps the numbering. */
        st_skipped++;
        eg_process_skipped(&eg);
        printf("EG_SKIP %u\n", (unsigned)eg.frame_index);
        printf("F %u dets=0 visible=%u in=%u out=%u total=%u\n", (unsigned)eg.frame_index,
               eg_visible_people(&eg), (unsigned)eg.count_in, (unsigned)eg.count_out,
               (unsigned)(eg.count_in + eg.count_out));
        ble_frame_tick(0);
        printf_flush();
      } else {
        postprocess_and_report();
      }
#endif
      if (print_stats) {       // after inference: UART time doesn't delay the clock gating
        printf("EG_FRAME %u received (camif img_count=%u) fps=%u cam_missed=%u skipped=%u ovf=%u "
               "sizeerr=%u late=%u mean=%u top=%u mid=%u bot=%u wake_to=%u rtc=%u\n",
               (unsigned)frames_received, (unsigned)last_cam_count, (unsigned)eg_fps,
               (unsigned)st_cam_missed, (unsigned)st_skipped, (unsigned)st_ovf, (unsigned)st_size_err,
               (unsigned)st_late, (unsigned)means[0], (unsigned)means[1], (unsigned)means[2],
               (unsigned)means[3], (unsigned)st_wake_to, (unsigned)eg_rtc_ticks);
        printf_flush();
      }
#if EG_LP(4)
      if (!skip_frame) adapt_fps();
#endif
#if EG_TICK_MS > 0
      if (frame_pin_ok) rtc_poll();
#endif
#if EG_LP_TIMING
      /* EG_LP <frames> fps=<now> read=<us> inf=<us> post=<us> span=<ms>: mean
       * readout wait (wake -> frame in NNPA), inference and post-processing
       * per frame over the last 10 frames (RTC at EG_LF_HZ, 61 us steps). */
      if (lps_n == 0) lps_t0 = lpt_wake;
      lps_n++;
      lps_read += lpt_land - lpt_wake;
      lps_inf += lpt_inf1 - lpt_inf0;
      if (lps_n == 10) {
        printf("EG_RTC ticks=%u cnt=%u comp=%u st=%u en=%u ble_last=%u\n", (unsigned)eg_rtc_ticks,
               (unsigned)colibryRTC->rtc_cnt_val_get(), (unsigned)colibryRTC->rtc_comp_a_get(),
               (unsigned)colibryRTC->regmap->rtc_int_status.word, (unsigned)colibryRTC->rtc_int_en_get(),
#if EG_LP(4)
               (unsigned)ble_last_tick);
#else
               0u);
#endif
        printf("EG_LP %u fps=%u read=%u inf=%u post=%u span=%u\n", (unsigned)frames_received,
               (unsigned)eg_fps, (unsigned)((uint64_t)lps_read * 100000u / EG_LF_HZ),
               (unsigned)((uint64_t)lps_inf * 100000u / EG_LF_HZ), (unsigned)((uint64_t)lps_post * 100000u / EG_LF_HZ),
               (unsigned)((uint64_t)(RTC_NOW() - lps_t0) * 1000u / EG_LF_HZ));
        lps_n = lps_read = lps_inf = lps_post = 0;
        printf_flush();               /* before the next sleep stops the UART clock */
      }
#endif
#if !EG_LP(2)
      handle_pc_commands();
#endif
      NNPA_reg->nnpa_control.fields.cpu_mem_access = 0;
      skip_frame = skip_next;
      skip_next = 0;
      main_state = WAIT_IMG_START;
    }
  }
}
