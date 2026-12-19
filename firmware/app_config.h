/*
 * EdgeGuard application settings. Change values here, rebuild, reload.
 */
#ifndef EDGEGUARD_APP_CONFIG_H
#define EDGEGUARD_APP_CONFIG_H

/* ---- Run mode ------------------------------------------------------------
 * EG_MODE_STREAM_ONLY : camera -> NNPA input, no inference. Debug only (the
 *                       PC can read the frame over SPIS, vendor stream_img_spi.py).
 * EG_MODE_CALIBRATE   : runs inference on ONE frame, dumps raw NNPA input and
 *                       output over UART, then stops. Feed the log to
 *                       tools/calibrate_ofmap_layout.py (step 3 validation).
 * EG_MODE_RUN         : full pipeline: detect, track, count, LED, BLE.     */
#define EG_MODE_STREAM_ONLY  0
#define EG_MODE_CALIBRATE    1
#define EG_MODE_RUN          2

#ifndef EG_MODE
#define EG_MODE              EG_MODE_RUN
#endif

/* ---- Camera / board ---------------------------------------------------- */
#ifndef EG_VIDEO_FPS                      /* make ... fps=N */
#define EG_VIDEO_FPS               8      /* camera frame rate at boot; the PC can change it at run time
                                             (EG_CMD_SET_FPS, tools/eg_cmd.py fps N). Bench 2026-12-04:
                                             2..8 fps all 0 skipped/ovf/late, board 7.88 fps at 8, same
                                             with the preview on; brightness held (AE). Was 2: at 4 fps the old
                                             loop cut frames (clocks gated / PLL off during a readout,
                                             1.5 s blocking preview). Now gated only during inference and
                                             cut frames are detected and skipped (EG_FRAME skipped=)   */
#endif
#define EG_CAMERA_ONCHIP_MCLK      1
#define EG_BITSTREAM_FLASH_ADDR    0x20000
#ifndef EG_CHIP_VDD_VOLTAGE               /* make ... vdd=0.9 */
#define EG_CHIP_VDD_VOLTAGE        0.80
#endif
/* Core/NNPA clock. 40 MHz = SDK video example; inference 32 ms, post 6 ms.
 * The frame loop is sequential (CAMIF/ISP off while the NNPA runs), so above
 * ~9 fps the 40 MHz pipeline drops frames. ASYGN's bike counter runs 15 fps at
 * 200 MHz. make ... hfclk=N raises it (inference ~ 1.27 M cycles / N MHz).
 * Higher clocks may need a higher VDD (vdd=); check EG_FRAME skipped/late. */
#ifndef EG_HFCLK_FREQUENCY_MHZ            /* make ... hfclk=N */
#define EG_HFCLK_FREQUENCY_MHZ     40
#endif
#ifndef EG_APB_CLK_DIV                    /* make ... apb_div=N (APB = HFCLK / N) */
#define EG_APB_CLK_DIV             2
#endif
#define EG_SPIS_DMA_CHANNEL        3
#define EG_FRAME_PIN_TIMEOUT_MS    1500   /* first frame-start check; then fall back */
#define EG_CALIB_FRAME             8      /* calibrate on this frame (AE settled) */
#define EG_FRAME_TIMEOUT_MS        3000   /* print pipeline state if no frame arrives */
#define EG_SLEEP_WAKE_MS           250    /* RTC wake-up tick during the PLL-off sleep between
                                             frames; the sleep ends after ~2 frame periods without
                                             an exposure edge (backstop: before this, a camera pin
                                             that stopped toggling left the chip asleep for good,
                                             seen twice on 2026-12-07). Keeps the nRF's 32 kHz
                                             clock on (~1 uA). 0 = no RTC, no backstop (old). */

/* ---- Detection / tracking (see eg_config_t) ---------------------------- */
#define EG_SCORE_THRESHOLD         0.50f   /* best on held-out own scenes with EG_CONTAIN_PCT 70 */
#define EG_NMS_IOU_PCT             50
#define EG_CONTAIN_PCT             40     /* suppress nested duplicate boxes. Was 70 (0a2c687), 55 (ea81699).
                                           40: merges the shelf's two boxes (overlap 49-55 % of the
                                           smaller) and scores like 55 on the 111 own scene frames */
#define EG_MIN_BOX_H_PX            12
#define EG_MATCH_IOU_PCT           20
#define EG_MATCH_MAX_DIST_PX       30
#define EG_MIN_HITS                2
#define EG_MAX_MISSED_MS           1500   /* drop a track after 1.5 s unseen (was 3 frames @2 fps)   */
#define EG_SIZE_GATE_X10           20     /* refuse a track match if box HEIGHT changes > 2x; 0 = off.
                                             04707c9 also gated width: that split real walkers */
#define EG_MIN_TRAVEL_PX           30     /* a crossing needs the centre 30 px from the track's birth
                                             point: box flicker on the line never counts (new)  */

/* ---- Static-object filter (laptop, chair, poster ...) ------------------ */
#define EG_STATIC_MS               5000   /* still for 5 s -> static (was 10 frames @2 fps); 0 = off */
#define EG_STATIC_MOVE_PX          3      /* minimum stillness tolerance (px)                     */
#define EG_STATIC_PCT              50     /* tolerance = max(3 px, 50 % of box width), over the
                                             whole still window. ea81699 used 3 px from the first
                                             centre, which a shelf flickering 98<->118 never met  */

/* ---- Background model + gate (eg_bg.c) ---------------------------------
 * A 40x30 background of the empty scene (4x4-pixel cell means) is learned at
 * boot, EG_BG_BOOT_MS after the camera starts (auto-exposure settled), and on
 * demand (EG_CMD_CALIB_BG: tools/eg_cmd.py calib). The room must
 * be empty while it learns (EG_BG_LEARN_MS).
 * Gate: a box is dropped when fewer than EG_BG_FG_PCT % of its cells differ
 * from the background by more than EG_BG_FG_LEVEL grey levels, after fitting
 * brightness (gain 1/2..2 + offset) over the box and allowing a shift of
 * EG_BG_SHIFT_CELLS cells (camera shake). Offline replay (eg_bg.py copy) of
 * sessions 143400 / 150007: static boxes (wall object, window glare) 0-2 %,
 * people 33-100 % (all 118 kept). In 142307 the camera was knocked twice; after a knock a
 * person in view is re-learned into the background (0-22 %) until they move.
 * Illumination: if more than EG_BG_LIGHT_PCT % of the free cells (outside
 * this frame's boxes and the tracked people; all cells if fewer than 1/4 are
 * free) change by more than EG_BG_CHANGE_LEVEL while keeping the scene's
 * structure (correlation >= EG_BG_LIGHT_NCC %), or EG_BG_LIGHT_ALL_PCT % of
 * them change whatever the structure, the background is re-learned
 * (people's cells re-lit, not copied) and for EG_BG_HOLD_MS no new track may
 * start; tracked people go on and still count. Board 2026-12-07: a walker
 * close to the camera (60-90 % of the frame) was taken for a light change
 * and the old hold (all boxes dropped) lost the count.
 * Slow update outside tracks and kept boxes, time constant EG_BG_TAU_MS.  */
#define EG_BG_ENABLE               1
#define EG_BG_BOOT_MS              5000
#define EG_BG_LEARN_MS             1000
#define EG_BG_FG_LEVEL             16
#define EG_BG_FG_PCT               8      /* was 20. Board 2026-12-07 (walk 4, 11 passes): static boxes
                                             0-4 % (2020 boxes), a walker half out of the frame or
                                             entering a static false box 5-19 %: 20 counted 2/11
                                             passes, 8 counts 9/11 in replay (6: 10/11). */
#define EG_BG_SHIFT_CELLS          1
#define EG_BG_FLAT_STD             4
#define EG_BG_CHANGE_LEVEL         25
#define EG_BG_LIGHT_PCT            60
#define EG_BG_LIGHT_NCC            50
#define EG_BG_LIGHT_ALL_PCT        90     /* >= this % of the free cells changed: light change
                                             whatever the correlation. Board 2026-12-07: light
                                             back on saturates (mean 240, NCC 38-47) for 4 frames;
                                             a false box kept then was protected by the relearn
                                             and stayed kept (fg 20) for 40 s. */
#define EG_BG_HOLD_MS              1500
#define EG_BG_TAU_MS               8000
#define EG_BG_MARGIN_CELLS         1
#define EG_BG_MOVED_PX             24     /* the background protects a track while it moves, and
                                             after it has once moved this far (x or y) from where
                                             it appeared (a person standing still). A box static
                                             from birth (false positive) stops being protected
                                             once the tracker calls it static (EG_STATIC_MS) and
                                             fades into the background. Board 2026-12-07: a false
                                             box at fg 10-12 % protected itself for minutes. */
#define EG_BG_HOLD_MARGIN_CELLS    3      /* protection margin during a hold (people keep moving) */
#define EG_BG_DIAG                 1      /* EG_BG line: per frame with boxes or an event, else every 10 frames */

/* ---- Virtual counting line --------------------------------------------- */
#define EG_LINE_ORIENT             EG_LINE_VERTICAL   /* people walk left<->right */
#define EG_LINE_POS_PX             80                 /* middle of 160 px width  */
#define EG_LINE_HYSTERESIS_PX      8      /* dead band +/-8 px. History: 6 (ea81699), 15 (04707c9).
                                             Open-room walk 212845: 15 + 2 frames/side counted
                                             6/10 passes, 8 + 1 frame/side 10/10; 10 loses a walk */
#define EG_SIDE_CONFIRM_MS         500    /* time on a side before/after a crossing: 1 frame @2 fps,
                                             2 @4 fps (04707c9 used 2 frames @2 fps = 1 s: lost walks).
                                             Durations above are turned into frames at the current
                                             frame rate (main.c apply_fps), so the tracker behaves
                                             the same in seconds at any fps                          */
#define EG_COUNT_INVERT            1      /* 1: moving to the image LEFT counts as "in". The camera
                                             faces the room, so a person walking left -> right
                                             (their own view) moves right -> left in the image */

/* ---- Output / communication -------------------------------------------- */
#define EG_PRINT_DETECTIONS        1      /* per-frame boxes on UART (debug) */
#define EG_BLE_ENABLE              1
#define EG_BLE_DEMO_ID             0x54AC /* same ID as vendor nRF app       */
#define EG_BLE_HEARTBEAT_MS        10000  /* resend counts every 10 s            */
#define EG_OFMAP_DUMP_BYTES        19200  /* 30*40*16, covers all layouts    */

/* ---- Low-power mode (stage C) ------------------------------------------
 * make all lp=N  (N = 0..5, cumulative; lp=5 is the full EG_LOW_POWER build).
 * Each step is a separate build so the PPK2 can measure what it saves
 * (docs/power.md).
 *   0  bench firmware: UART log, PC preview, 8 fps, BLE 300 ms continuous
 *   1  quiet: printf compiled out (uart_printf=0, UART clock off), no LED
 *   2  no PC link: SPIS DMA off, no preview buffer (19.2 kB), no PC commands,
 *      no frame statistics; RTC tick EG_LP_TICK_MS (wakes less often)
 *   3  frame readout waited for in LOW_POWER_CLOCK_SLOW_MODE (CPU halted,
 *      PLL slowed, as in the vendor example) instead of a 1 ms polling loop
 *   4  adaptive frame rate: EG_LP_IDLE_FPS while nobody is in view,
 *      EG_LP_ACTIVE_FPS from the first detection until EG_LP_IDLE_AFTER_MS
 *      with no detection and no live track
 *   5  BLE in bursts: advertise EG_LP_BLE_BURST_MS after each message, then
 *      stop (the nRF app always advertises at 300 ms and has no opcode to
 *      change it); heartbeat every EG_LP_BLE_HEARTBEAT_MS
 * lp_uart=1 keeps the UART log in an lp build (logic check on the bench,
 * prints EG_LP timing lines; not for current measurements).
 * Deep sleep between frames (PLL off, NNPA data buffers shut down) and sleep
 * during inference are in every build, lp=0 included.                     */
#ifndef EG_LOW_POWER
#define EG_LOW_POWER               0
#endif
#ifndef EG_LP_UART
#define EG_LP_UART                 0
#endif
#define EG_LP_TICK_MS              1000   /* RTC tick in lp>=2 (sleep backstop, BLE timing) */
#define EG_LF_HZ                   16384  /* Colibry RTC clock = the nRF's LFCLK output, which the nRF
                                             makes by toggling a pin on each 32768 Hz tick: 16384 Hz.
                                             The SDK assumes 32768 (its RTC times are 2x long).
                                             Board 2026-12-07: 166.4k counts per 10.15 s.        */
/* lp>=4 fast variant (make ... lp=5 fast=1), from the earlier EdgeGuard
 * firmware (its edgeguard_lp5_fast / lp5_f15 builds). At 1 fps idle, the
 * first frame after the waking detection comes up to 1 s later (the camera
 * finishes its idle frame period first), and a walker crossing in 1-2 s is
 * mostly gone. The fast variant:
 *   - idles at EG_LP_IDLE_FPS 3 (blind gap after the wake 333 ms, not 1 s);
 *   - runs EG_LP_ACTIVE_FPS 15 (final frame rate) after a detection;
 *   - "relaxed" tracking while idle and for EG_LP_FAST_WINDOW_MS after the
 *     wake: score threshold EG_LP_FAST_SCORE, side confirmed by 1 frame,
 *     min travel EG_LP_FAST_TRAVEL_PX, match distance EG_LP_FAST_MATCH_DIST_PX.
 *     After the window, while still active (someone lingering), the normal
 *     values above apply.
 * The relaxed values come from that firmware (another model, 6 fps active):
 * not yet tuned for this model or 15 fps.                                  */
#ifndef EG_LP_FAST                        /* make ... fast=1 */
#define EG_LP_FAST                 0
#endif
#if EG_LP_FAST
#ifndef EG_LP_IDLE_FPS                    /* make ... idle_fps=N */
#define EG_LP_IDLE_FPS             3
#endif
#ifndef EG_LP_ACTIVE_FPS                  /* make ... active_fps=N */
#define EG_LP_ACTIVE_FPS           15     /* bench lp=0: 14.58 fps, 0 skipped (2026-12-19) */
#endif
#ifndef EG_LP_FAST_WINDOW_MS
#define EG_LP_FAST_WINDOW_MS       3000
#endif
#ifndef EG_LP_FAST_SCORE                  /* make ... fast_score=0.40 */
#define EG_LP_FAST_SCORE           0.40f
#endif
#ifndef EG_LP_FAST_TRAVEL_PX
#define EG_LP_FAST_TRAVEL_PX       20
#endif
#ifndef EG_LP_FAST_MATCH_DIST_PX
#define EG_LP_FAST_MATCH_DIST_PX   45
#endif
#else
#ifndef EG_LP_IDLE_FPS                    /* make ... idle_fps=N */
#define EG_LP_IDLE_FPS             1
#endif
#ifndef EG_LP_ACTIVE_FPS                  /* make ... lp=5 active_fps=8 to change it */
#define EG_LP_ACTIVE_FPS           4      /* bench: 2..8 fps clean; 1 fps tested 2026-12-07 */
#endif
#endif
#define EG_LP_IDLE_AFTER_MS        3000
#define EG_LP_BLE_BURST_MS         2000   /* ~7 adverts at 300 ms per message */
#define EG_LP_BLE_HEARTBEAT_MS     30000  /* receiver: --heartbeat 30 */

#endif /* EDGEGUARD_APP_CONFIG_H */
