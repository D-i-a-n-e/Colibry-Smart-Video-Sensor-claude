# Firmware: sequencing, post-processing and BLE protocol

The firmware runs on the RISC-V core of the ColibryNPU and implements the whole
counting chain on the board: image acquisition, NNPA inference,
post-processing, counting and Bluetooth Low Energy reporting. Source files are
in [`firmware/`](../firmware).

| File | Role |
|---|---|
| `main.c` | board initialisation, frame state machine, sleep, frame-rate control, BLE messages, PC commands, run modes |
| `edgeguard_postproc.c/.h` | output decoding, NMS, nested-box filter, tracking, static-object filter, line crossing (hardware-independent, unit-tested on the host) |
| `eg_bg.c/.h` | background model: rejects static false detections, handles lighting changes (hardware-independent, unit-tested against `tools/eg_bg.py`) |
| `app_config.h` | every tunable parameter (line, thresholds, frame rate, BLE, low-power levels) |
| `model_params.h` | output quantization and memory layout of the deployed model (generated) |
| `Makefile` | build, load to SRAM, write to flash, write the model, host tests |
| `build_lp.sh` | builds every low-power level into `firmware/bin/lp/` |
| `test/` | host unit tests and replay programs |

## 1. Processing chain

```
PAG7920LT camera (160×120 gray, QQVGA)
   │  CAMIF → ISP → NNPA input buffer (DMA, no CPU copy)
   ▼
NNPA inference (31.7 ms @ 40 MHz)            RISC-V in LOW_POWER_INFERENCE_MODE
   │  output grid 30×40×5 (uint8)
   ▼
RISC-V post-processing (5.7 ms)
   1. objectness threshold (quantized domain)
   2. box decoding (integer pixels), minimum height 12 px
   3. non-maximum suppression (IoU 50 %) and nested-box filter
   4. background gate: drops boxes on unchanged background, detects light changes
   5. tracking: greedy IoU / centroid matching, unique IDs, size gate
   6. static-object filter (objects that never move are never counted)
   7. virtual line crossing with hysteresis (±8 px) and side confirmation
   ▼
Counters  in / out / visible
   ├─ USER LED blink on each counted crossing (bench builds)
   ├─ UART log (bench builds)
   └─ BLE advertisement through the nRF52832 (SPI link)
```

## 2. Frame sequencing

The main loop is a four-state machine: `WAIT_IMG_START → RECEIVING_IMG →
RUN_INFERENCE → POST_PROC`.

| Phase | Duration (measured) | CPU state |
|---|---|---|
| Wait for the next exposure | depends on the frame rate | deep sleep (`LOW_POWER_CLOCK_OFF_MODE`, PLL off); woken by the camera exposure pin or the RTC |
| Readout: exposure pin → frame in NNPA memory | 69.1 ms | slow-clock wait (`LOW_POWER_CLOCK_SLOW_MODE`, lp ≥ 3) |
| Inference | 32.2 ms | sleep during inference (`LOW_POWER_INFERENCE_MODE`) |
| Post-processing, tracking, background update | 5.7 ms | active, 40 MHz |
| BLE message (only when counts change or on heartbeat) | SPI exchange with the nRF | active |

An RTC backstop ends the deep sleep if no exposure edge arrives within two
frame periods, so the loop cannot stall. The model is copied from external
flash (address `0x20000`) into NNPA memory once at boot; the external flash is
then powered down.

At boot the background model learns the scene for about 5 s
(`EG_BG_BOOT_MS`): **the field of view must be empty during this time**. It
can be relearned later with `tools/eg_cmd.py calib`.

## 3. Counting rules

- The counting line is vertical at x = 80 px (`EG_LINE_ORIENT`,
  `EG_LINE_POS_PX`). People move left ↔ right in the image.
- **Entry (`in`)**: the person's centre crosses the line towards the left of
  the image. **Exit (`out`)**: towards the right. `EG_COUNT_INVERT` swaps the
  two directions for an installation facing the other way.
- A track is counted once per crossing. A dead band of ±8 px and a side
  confirmation prevent double counts when someone stands on the line.
- `visible` is the number of confirmed, non-static tracks in the current frame.

## 4. BLE protocol

The firmware sends the counters to the nRF52832 over SPI; the nRF advertises
them as manufacturer-specific data.

| Field | Size | Value |
|---|---|---|
| Company identifier | 2 bytes | `0xABAA` |
| Message identifier | 2 bytes | `0x54AC` (little-endian: `AC 54`) |
| Sequence number | 1 byte | incremented for every new message (0 at boot) |
| Entries | 2 bytes, little-endian | cumulative `in` count |
| Exits | 2 bytes, little-endian | cumulative `out` count |
| Visible | 1 byte | people currently in view |

| Message | Sent when |
|---|---|
| `B` (boot) | at start-up, sequence 0, counts 0/0 |
| `C` (crossing) | in the same frame as every counted crossing |
| `R` (reset) | after a counter reset |
| `H` (heartbeat) | every 10 s (bench builds) or 30 s (lp = 5) |

In bench builds the nRF advertises continuously every 300 ms. In the lp = 5
build each message is advertised for 2 s (about 7 advertisements), then
advertising stops until the next message. The receiver counts each sequence
number once and detects lost messages and board reboots.

## 5. Run modes (`make ... mode=`)

| Mode | Purpose |
|---|---|
| `run` (default) | counting, BLE, UART log, PC preview over SPI |
| `stream` | camera to NNPA input only, no inference (debug) |
| `calibrate` | one frame and its raw NNPA input/output dumped on the UART, used to verify on-board inference against the model run on the PC (TFLite or Aidge) |
| `bgtest` | background-model check on the board against the host golden values |

## 6. Low-power levels (`make ... lp=N`)

Levels are cumulative; see [`power.md`](power.md) for measurements and estimates.

| lp | Adds |
|---|---|
| 0 | bench firmware: UART log, PC preview, 8 fps, BLE advertising every 300 ms, heartbeat 10 s |
| 1 | no UART output, no crossing LED |
| 2 | no PC link (SPIS DMA and preview buffer removed), fewer SRAM banks powered, 1 s RTC tick |
| 3 | frame readout waited for in slow-clock mode |
| 4 | adaptive frame rate: 1 fps when nobody is in view, 4 fps from the first detection, back to 1 fps after 3 s without detection |
| 5 | BLE bursts (2 s per message) and 30 s heartbeat |

Deep sleep between frames, sleep during inference and a 0.8 V core supply at
40 MHz are present in every level.

## 7. Main settings (`app_config.h`)

| Setting | Meaning | Value |
|---|---|---|
| `EG_VIDEO_FPS` | frame rate at boot (bench) | 8 |
| `EG_SCORE_THRESHOLD` | detection threshold | 0.50 |
| `EG_NMS_IOU_PCT`, `EG_CONTAIN_PCT` | NMS IoU, nested-box filter | 50 %, 40 % |
| `EG_LINE_ORIENT`, `EG_LINE_POS_PX` | counting line | vertical, x = 80 |
| `EG_LINE_HYSTERESIS_PX` | dead band around the line | ±8 px |
| `EG_BG_ENABLE`, `EG_BG_BOOT_MS` | background model, initial learning time | on, 5 s |
| `EG_BLE_HEARTBEAT_MS` | heartbeat period (bench) | 10 s |
| `EG_LP_IDLE_FPS`, `EG_LP_ACTIVE_FPS`, `EG_LP_IDLE_AFTER_MS` | adaptive frame rate (lp ≥ 4) | 1, 4, 3 s |
| `EG_LP_BLE_BURST_MS`, `EG_LP_BLE_HEARTBEAT_MS` | BLE bursts (lp = 5) | 2 s, 30 s |

## 8. PC commands (bench builds, through the probe)

```bash
uv run python tools/eg_cmd.py calib     # relearn the background (empty field of view)
uv run python tools/eg_cmd.py reset     # reset the counters
uv run python tools/eg_cmd.py fps 4     # change the camera frame rate
```

## 9. UART log format (bench builds, 115200 baud)

```
F 12 dets=1 visible=1 in=3 out=1 total=4      one line per frame, followed by the boxes
CROSSING ...                                   every counted crossing
EG_BLE C seq=.. in=3 out=1 visible=1           every BLE message
```

## 10. Memory (RISC-V SRAM, 128 kB)

| Build | Code | Data + BSS | SRAM banks powered |
|---|---|---|---|
| lp = 0 | 53.9 kB | 37.2 kB | 23 of 32 |
| lp = 5 | 49.8 kB | 17.9 kB | 17 of 32 |

## 11. Host tests

```bash
make -C firmware test
```

Builds and runs on the PC:

- `test_postproc`: decoding, NMS, tracking, counting in both directions, two
  people crossing each other, oscillation on the line, static objects;
- `test_bg`: the C background model compared frame by frame with its Python
  reference (`tools/eg_bg.py`, golden values in `test/bg_golden.h`).

`test/eval_detect.c` and `test/replay_clip.c` run the firmware post-processing
on model outputs computed on the PC; they are used by `training/evaluate.py`
and `tools/clip_replay.py`.
