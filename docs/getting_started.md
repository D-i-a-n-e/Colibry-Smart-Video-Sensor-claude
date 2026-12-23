# Getting started: setup, deployment and operation

Step-by-step guide from a fresh PC to a board counting people on battery.
All commands are run from the repository root.

Contents:

1. [Requirements](#1-requirements)
2. [Installation](#2-installation)
3. [Checks without the board](#3-checks-without-the-board)
4. [Writing the model to flash](#4-writing-the-model-to-flash)
5. [Verifying on-board inference](#5-verifying-on-board-inference)
6. [Running the counter](#6-running-the-counter)
7. [Live view and clip recording](#7-live-view-and-clip-recording)
8. [Receiving the counters over BLE](#8-receiving-the-counters-over-ble)
9. [Standalone and battery operation](#9-standalone-and-battery-operation)
10. [Deploying a new model](#10-deploying-a-new-model)
11. [Troubleshooting](#11-troubleshooting)

## 1. Requirements

| Item | Notes |
|---|---|
| ASYGN ColibryNPU EvalboardTiny + ColibryProbe | USB-C cable that carries data |
| Linux PC (tested on Ubuntu, x86_64) | Bluetooth adapter for the BLE receiver |
| ColibryNPU SDK (ASYGN) | provided with the kit, not redistributed here |
| RISC-V toolchain `riscv32-corev-elf-gcc` | from the SDK, in `PATH` |
| [uv](https://docs.astral.sh/uv/) | Python 3.12 environment manager |
| Host C compiler (`cc`) | unit tests and replay programs |
| nRF52832 application `40_video_numbers_ble` | ASYGN application flashed on the board's nRF (BLE bridge) |

## 2. Installation

```bash
git clone https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor.git
cd Colibry-Smart-Video-Sensor
```

**SDK location.** If the SDK is not in `~/colibryNPU_SDK`:

```bash
export COLIBRY_SDK_PATH=/path/to/colibryNPU_SDK
```

**USB access to the probe** (FTDI 0403:6043, ASYGN user manual §3.3.2).
Create `/etc/udev/rules.d/99-asygn.rules` with:

```text
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="0403", ATTR{idProduct}=="6043", MODE="0666"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", MODE="0666"
ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", RUN+="/sbin/modprobe ftdi_sio", RUN+="/bin/sh -c 'echo 0403 6043 > /sys/bus/usb-serial/drivers/ftdi_sio/new_id'"
```

then reload the rules and reconnect the board:

```bash
sudo udevadm control --reload && sudo udevadm trigger
```

**Python environment** (Python 3.12; TensorFlow 2.18 does not support 3.13):

```bash
uv venv --python 3.12
uv pip install -r requirements.txt
```

Python commands are then run with `uv run`. The `make` targets that call the
SDK Python loaders (`tosram`, `toflash`, `nnpa`) are run as `uv run make ...`.

**Check the connection** (probe switch S3 on JTAG):

```bash
lsusb | grep 0403:6043
ls /dev/ttyUSB*
```

The first command must print one FTDI line, the second `/dev/ttyUSB0` to
`/dev/ttyUSB3`. The UART log is on `/dev/ttyUSB2` at 115200 baud:

```bash
stty -F /dev/ttyUSB2 115200 raw -echo -ixon -ixoff cs8 -cstopb -parenb
cat /dev/ttyUSB2 | tee uart.log
```

## 3. Checks without the board

```bash
make -C firmware test                 # post-processing and background unit tests
.venv-gpu/bin/python training/evaluate.py    # deployed (Aidge) model + firmware post-processing on the test images
uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite   # same network, TFLite route
```

Expected: `All tests passed` and `test_bg: all passed`; the evaluation prints
the metrics of [`evaluation.md`](evaluation.md#1-still-image-test-set).

## 4. Writing the model to flash

The firmware loads the compiled model from external flash at address `0x20000`.

Back up the area first (read-only):

```bash
uv run python tools/read_flash_backup.py --address 0x20000 --size 0x10000 --output flash_0x20000_backup.bin
```

Write the model (the path is relative to `firmware/`). The deployed model is
the Aidge bitstream; `firmware/model_params.h` is generated for it:

```bash
uv run make -C firmware nnpa bitstream=../model/edgeguard_v3_aidge.nnpa
```

To go back to the TFLite route (`model/edgeguard_v3_uint8.tflite.nnpa`),
regenerate `firmware/model_params.h` for it as well (section 10).

## 5. Verifying on-board inference

The `calibrate` mode captures one frame, runs one inference, dumps the raw NNPA
input and output on the UART and stops. Record a new log every time the
bitstream in flash changes.

```bash
make -C firmware clean
make -C firmware all board=EVBTINY mode=calibrate
```

In a second terminal, start recording the UART (section 2) into a new
`uart_calib.log` **before** loading the firmware:

```bash
rm -f uart_calib.log
cat /dev/ttyUSB2 | tee uart_calib.log
```

Then load and run the firmware:

```bash
uv run make -C firmware tosram
```

Wait for `EG_CALIBRATION_DONE`, stop the recording, and compare with the same
model run on the PC (GPU environment, which has Aidge):

```bash
.venv-gpu/bin/python tools/calibrate_ofmap_layout.py uart_calib.log aidge:results/archs/eg_v2 --nnpa model/edgeguard_v3_aidge.nnpa
```

Expected: `Model ID: 0x4934 in flash = model/edgeguard_v3_aidge.nnpa`, then
`MATCH: board inference agrees with the PC model using layout HWC_PAD8`.
Measured: mean difference 2.08 LSB, 72 % of the output bytes within ±2 and
92 % within ±5 (the NNPA and the Aidge CPU kernels round differently; the
TFLite route is bit-exact). For the TFLite bitstream:
`uv run python tools/calibrate_ofmap_layout.py uart_calib.log model/edgeguard_v3_uint8.tflite`.

If another layout is reported, regenerate `firmware/model_params.h`:

```bash
.venv-gpu/bin/python training/gen_model_params.py aidge:results/archs/eg_v2 --nnpa model/edgeguard_v3_aidge.nnpa --name edgeguard_v3_aidge --layout HWC
```

## 6. Running the counter

```bash
make -C firmware clean
make -C firmware all board=EVBTINY
uv run make -C firmware tosram
```

After boot the board learns the background for about 5 s: **keep the field of
view empty**. The UART then shows one `F` line per frame, a `CROSSING` line per
counted crossing and an `EG_BLE` line per BLE message; the USER LED blinks on
each crossing. Settings are in [`firmware/app_config.h`](../firmware/app_config.h)
(see [`firmware.md`](firmware.md#7-main-settings-app_configh)).

Commands while running:

```bash
uv run python tools/eg_cmd.py calib     # relearn the background
uv run python tools/eg_cmd.py reset     # reset the counters
uv run python tools/eg_cmd.py fps 10    # change the frame rate
```

## 7. Live view and clip recording

With the counting firmware running (stop any `cat` on the UART first: the page
reads the UART itself):

```bash
uv run python tools/live_web.py
```

Open http://127.0.0.1:8000. The page shows the 160 × 120 frame seen by the
NNPA, the counting line, the detections with their scores (green: kept; dashed
red: rejected by the background model), the board counters, and buttons to
reset the counters, relearn the background, run a guided walk test and record
clips. Only one tool can use the probe at a time. Clips are saved in
`dataset/clips/aidge_15fps/` (final model and frame rate); for another
configuration, give its folder name with `--clips-subset`, e.g.
`--clips-subset aidge_4fps`.

**Recording a ground-truth clip**: type the location name, click
**Record clip**, let people walk through (30 s to 2 min, both directions),
then **Stop clip** (or **Stop & delete** to discard it). Recent clips can also
be deleted from the list. Then annotate:

```bash
uv run python tools/annotate_clip.py
```

Open http://127.0.0.1:8001; for each person, go to the frame where the body
centre crosses the line and press **E** (entry, moving left) or **S** (exit,
moving right); tick *done* and **Save**. Results:

```bash
uv run python tools/clip_report.py --clips dataset/clips/aidge_15fps
.venv-gpu/bin/python tools/clip_replay.py --images-only --clips dataset/clips/aidge_15fps
```

See [`evaluation.md`](evaluation.md#2-board-video-clips-ground-truth) for the
protocol and metrics.

## 8. Receiving the counters over BLE

On a PC with Bluetooth:

```bash
uv run python receiver/edgeguard_ble_web.py
```

Open http://127.0.0.1:8080 for the counters (entries, exits, people in view);
http://127.0.0.1:8080/history shows every received message with its raw
bytes, a chart of the counts, lost messages, reboots and a CSV export.

```bash
uv run python receiver/edgeguard_ble_web.py --demo          # page test without a board
uv run python receiver/edgeguard_ble_web.py --heartbeat 30  # lp=5 firmware
uv run python receiver/ble_receiver.py                      # terminal output
```

## 9. Standalone and battery operation

Write the firmware to flash so that it starts at every power-up:

```bash
make -C firmware clean
make -C firmware all board=EVBTINY lp=5
uv run make -C firmware toflash
```

This build counts at 15 fps all the time (no idle mode,
[`power.md`](power.md#final-frame-rate-15-fps)).

`firmware/build_lp.sh` builds every low-power level into `firmware/bin/lp/`
(see [`power.md`](power.md)). The model stays in flash at `0x20000` and does
not need to be rewritten.

Board controls (ASYGN user manual):

| Control | Function |
|---|---|
| Board slider **S1** | ON/OFF: connects EXT_VBAT to the board supply |
| Probe button **S2** (PWR_OFF) | toggles the probe's 3.3 V supply to the board |
| Probe button **S1** | reset |
| Probe switch **S3** | JTAG / SWD selector |
| Jumper **J1** | probe 3.3 V → EXT_VBAT; **remove it when running on a battery** |
| **BT1** / **J6** | CR927 coin cell / LiPo (JST ZH 1.5 mm, check the polarity) |

Testing standalone operation while still wired:

1. Flash the `lp=5` firmware, unplug the USB cable, plug it back: the board
   must restart and send a `B` message (sequence 0, counts 0/0) visible on the
   receiver page.
2. While the probe is connected it back-feeds the board through its signal
   lines: the board may keep running with S1 OFF. To check true battery
   operation, unplug the probe, remove J1, connect the battery (or the PPK2 in
   source mode on J6) and switch S1 ON. The receiver page must show a new boot
   followed by heartbeats every 30 s.

Do not power the board from USB and from a battery at the same time.

Power measurement with the PPK2 (Source Meter, 2 V on EXT_VBAT/GND J2, probe
disconnected, firmware booting from flash) is described in
[`power.md`](power.md#ppk2-measurement-procedure).

## 10. Deploying a new model

A new model must keep the contract of [`model.md`](model.md#1-model-contract)
(160 × 120 × 1 uint8 input, 30 × 40 × 5 uint8 output, per-tensor quantization).
Example with `eg_s`:

```bash
uv run python training/evaluate.py --model results/archs/eg_s/eg_s_uint8.tflite --thresholds 0.5,0.6
uv run python training/gen_model_params.py results/archs/eg_s/eg_s_uint8.tflite --nnpa results/archs/eg_s/eg_s_uint8.tflite.nnpa
uv run make -C firmware nnpa bitstream=../results/archs/eg_s/eg_s_uint8.tflite.nnpa
```

`firmware/model_params.h` holds the output quantization, the md5 and the model
ID of one bitstream. `make nnpa` refuses to flash another bitstream and
`make all` stops if the bitstream has changed (`check_model: FAILED`): generate
`model_params.h` first, as above (`force_model=1` skips the check, for a test).
At boot the firmware also prints `EG_MODEL_MISMATCH` if the model in flash is
not the one it was built for. Then verify the output layout (section 5) with
the new `.tflite`, set
`EG_SCORE_THRESHOLD` to the model's `chosen_threshold`
(`results/archs/<arch>/metrics.json`) and rebuild the firmware. Training a new
model is described in [`training/gpu/README.md`](../training/gpu/README.md).

### Aidge bitstream

How the deployed bitstream was produced, to redo it after retraining or for
another architecture ([`model.md` §5](model.md#5-quantization-and-export)).
Exporting needs ASYGN's `aidge_export_colibry` installed in the GPU
environment ([`training/gpu/README.md`](../training/gpu/README.md)).

1. Quantize and export `eg_v2` (writes `results/archs/eg_v2/aidge.json` and
   `aidge_export/`):

   ```bash
   .venv-gpu/bin/python training/gpu/aidge_flow.py results/archs/eg_v2 --coco-val -1
   ```

2. Copy the bitstream next to the other models and read its header (model ID,
   shapes, input and output quantization):

   ```bash
   cp results/archs/eg_v2/aidge_export/dnn/aidge_model_bitstream.nnpa model/edgeguard_v3_aidge.nnpa
   ```

   ```bash
   uv run python training/nnpa_bitstream.py model/edgeguard_v3_aidge.nnpa
   ```

3. Generate `firmware/model_params.h` from the Aidge model; the command checks
   that the bitstream header has the same output quantization as the Aidge
   graph of `aidge.json`:

   ```bash
   .venv-gpu/bin/python training/gen_model_params.py aidge:results/archs/eg_v2 --nnpa model/edgeguard_v3_aidge.nnpa --name edgeguard_v3_aidge
   ```

4. Write the bitstream to flash (section 4):

   ```bash
   uv run make -C firmware nnpa bitstream=../model/edgeguard_v3_aidge.nnpa
   ```

   Then record a **new** calibration log with this bitstream in flash
   (section 5) and compare it with the Aidge model; a log recorded before
   flashing compares the old model's output and does not match:

   ```bash
   .venv-gpu/bin/python tools/calibrate_ofmap_layout.py uart_calib.log aidge:results/archs/eg_v2 --nnpa model/edgeguard_v3_aidge.nnpa
   ```

   The firmware prints the model ID of the bitstream in flash at boot
   (`EG_NNPA model_id=0x...`, the ID printed by the compiler); the command
   stops if it is not the one of `--nnpa`.

5. Rebuild and load the counter firmware (section 6). The evaluation tools
   use the model of `EG_MODEL_SOURCE` in `firmware/model_params.h` by
   default.

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| `JTAG IDCODE: 0xffffffff` or `Unable to connect to Colibry target` | "Wait Start": hold PWR_OFF (probe), hold USER (board), release PWR_OFF, release USER, retry. Check S3 on JTAG. |
| `The device has no langid` / `No FTDI SPI device found` | udev rules missing or not reloaded (section 2) |
| `lsusb` shows nothing | data-capable cable, other USB port, USB pass-through for a VM |
| Live view stalls | the tool resynchronises the SPI link automatically; otherwise restart `live_web.py` |
| Static false detections | relearn the background with an empty field of view (`eg_cmd.py calib`) |
| `make clean` removed `firmware/build/` | expected (SDK behaviour); run `make all` again |
