# Colibry Smart Video Sensor

Embedded AI person detection and counting on the ASYGN **ColibryNPU**
EvalboardTiny (RISC-V + NNPA accelerator), for the CEA / Embedded France
**AIDGE 2026 challenge — "Smart Video Sensor"** subject.

Target chain (challenge Phase 2):
camera → ISP → NNPA inference → post-processing (threshold, tracking, line crossing, counting) → BLE.

## Repository map

| Folder | What it is | Status |
|---|---|---|
| [`person_count/`](person_count/README.md) | **Main project.** Own outdoor dataset, two-trainable-layer CNN that classifies the number of people (1–4) in a 40x30 frame, SRAM firmware for the board (static images, camera probe, live camera) | Board inference demonstrated (3-class model); camera capture blocked by an ISP error |
| [`person_detector/`](person_detector/README.md) | Bounding-box track: COCO person dataset, compact grid-detector trainer, YOLO/compiler compatibility checker, compiler smoke tests, recovered detector NNPA | Compiles for the NNPA; not run with live input |
| [`tools/board/`](tools/board/README.md) | Host Python tools talking to the board through the ColibryProbe FTDI (JTAG/SPIS probes, NNPA output readback, flash read) | FTDI/PyFtdi access issue open |
| [`professor_tasks/`](professor_tasks/README.md) | Index of the professor's three tasks (LED blinker, small CNN, own dataset) | — |
| [`docs/`](docs/README.md) | Hardware notebook (flash, camera, ISP) and the ASYGN reference documents | — |
| [`third_party/asygn_sdk_reference/`](third_party/asygn_sdk_reference/README.md) | Read-only copies of selected ColibryNPU SDK sources | Not built |
| [`tests/`](tests/) | Dependency-light unit tests (run in CI) | — |

## Where things stand

**Demonstrated on the physical board**

- SRAM firmware loads the person-count NNPA and runs inference on 40x30 uint8 inputs.
- 71-image board audit of the 3-class model: 68/71 correct — on development images, so not an independent accuracy result.
- PAG7920LT camera detected and initialized; CAMIF frame counter advances in video mode.

**Verified on the host**

- The original INT8 grid detector (input `[1,128,160,1]`, output `[1,32,40,5]`) was recovered;
  compiler 0.2.1 reproduces its 14,224-byte NNPA byte-for-byte (model ID `0x3F7B`).

**Open**

1. Camera capture: `ISP_SCALER_PSB_ERR` and `CAMIF_DATA_FIFO_OVERFLOW`, invalid frame (pixels 0–5).
2. Train / compile / integrate the 4-class count model (firmware still embeds the 3-class one).
3. FTDI: PyFtdi fails on USB string descriptors, so flash sector `0x20000` cannot be re-verified.
4. Detector: input/ISP configuration, output decoding, live inference, bounding boxes for tracking.
5. Phase 2 items not started in this repository: tracking, virtual-line counting, BLE output, power measurement.

Details: [person_count/README.md](person_count/README.md#status-as-of-2026-11-21) and
[person_detector/README.md](person_detector/README.md#status).

## Environment

- Board: ASYGN Colibry EvalboardTiny Rev1 + ColibryProbe (FTDI `0403:6043`); UART `/dev/ttyUSB2` at 115200 baud.
- Host: Ubuntu VM (UTM).
- SDK at `~/colibryNPU_SDK` (override `COLIBRY_SDK_PATH` in Makefiles or `--sdk-root` in tools); RISC-V Core-V toolchain.
- Colibry NPU compiler 0.2.1 (`nnpa-compiler model.tflite --verbose`).
- Python: TensorFlow 2.18.x for training; [`requirements.txt`](requirements.txt) for dataset scripts; PyFtdi (SDK venv) for board tools.

Step-by-step test guide (PC then board): [docs/TESTING.md](docs/TESTING.md).

Run Python scripts **from the repository root**; build firmware from its own folder (`make all board=EVBTINY`).

## Safety rules

- Load test firmware into **SRAM only** (`colibry-sramtool.py … 0x10000000 --run`). Do not use `toflash` / `make nnpa`.
- Do not erase or program flash sector `0x20000` until a flash layout is agreed; keep both sector backups.
- Model binaries, datasets downloaded from COCO, training outputs and build products stay out of Git
  (two documented exceptions: the detector NNPA in `person_detector/models/` and the professor task 2 prototype model).

## History

This repository is a reorganized copy of
[dnagaraju271/Colibry-Smart-Video-Sensor](https://github.com/dnagaraju271/Colibry-Smart-Video-Sensor) (`main`, commit `50de541`).
[docs/REORGANIZATION.md](docs/REORGANIZATION.md) maps every old path to its new location and lists the files that were removed.
