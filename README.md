# EdgeGuard — People entry/exit counter on ColibryNPU

[![Tests](https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor/actions/workflows/tests.yml/badge.svg)](https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor/actions/workflows/tests.yml)

**English** · [Français](README.fr.md)

EdgeGuard is a smart video sensor that counts people entering and leaving a
passage. It runs entirely on the ASYGN **ColibryNPU EvalboardTiny** (PAG7920LT
camera, NNPA neural accelerator, RISC-V core, nRF52832 BLE radio): the board
detects people with a neural network executed on the NNPA, tracks them from
frame to frame, counts those who cross a virtual line in each direction and
broadcasts the counters over Bluetooth Low Energy. No image leaves the board.

Project developed for the **AIDGE Challenge 2026, phase 2**.

```
PAG7920LT camera, 160×120 grayscale
   │  CAMIF → ISP → NNPA memory (DMA)
   ▼
NNPA  person detector (16 k parameters, 8-bit)    31.7 ms, 68.7 µJ / inference
   │  30×40×5 grid: objectness, x, y, w, h
   ▼
RISC-V  threshold → NMS → background gate → tracking → line crossing     5.7 ms
   │
   ├─ BLE advertisement: entries / exits / people in view  (nRF52832)
   └─ UART log + USER LED (bench builds)
```

## Key results

Final configuration: Aidge 8-bit model, 15 fps, 40 MHz, 0.8 V core.

| Criterion (challenge) | Result |
|---|---|
| **Performance**: entry/exit counting on the board, 100 annotated clips, 159 crossings | count accuracy **0.956**, crossing F1 **0.945** (95 % CI 0.901–0.981; precision 0.967, recall 0.925), 95 / 100 clips exact ([evaluation](docs/evaluation.md#live-results-on-the-board)) |
| **Frame rate**: images acquired and processed per second | **15.03 fps** measured on the board during the 100 clips (bench firmware), 0.09 % of frames skipped; 13.8 fps measured in the low-power build ([power](docs/power.md#final-frame-rate-15-fps)) |
| **Power**: average power of the whole board | **2.05–2.20 mW** at 15 fps: battery current 0.555–0.595 mA at 3.7 V ([power](docs/power.md#measured-battery-current-at-15-fps)) |

| Supporting result | Value |
|---|---|
| Detection, own test images (111 images, 211 people, IoU ≥ 0.5) | F1 0.816 (precision 0.902, recall 0.744), deployed model with the firmware post-processing |
| Quantization | test F1: FP32 0.822, Aidge 8-bit 0.816, uint8 TFLite 0.831; board inference within 2 LSB of Aidge on the PC |
| NNPA resources (compiler) | 130.2 kB of 640 kB memory (configuration 17.7 kB + peak activations 112.5 kB), 1.27 M cycles, 68.7 µJ per inference |

![Accuracy against energy of the 8 compared architectures](docs/figures/accuracy_vs_energy.png)

Details: [model](docs/model.md) · [evaluation](docs/evaluation.md) ·
[power](docs/power.md).

## Challenge requirements

| Requirement | Implementation | Reference |
|---|---|---|
| FP32 training | PyTorch training on full COCO 2017 converted to 160×120 grayscale (41,254 images, 150 epochs), 8 architectures compared; models imported into Aidge as in the ASYGN BikeCounter example (FP32 Aidge = PyTorch within 1e-5) | [`training/gpu/`](training/gpu/README.md) |
| 8-bit quantization with Aidge and export | Aidge PTQ (8-bit per-tensor, SIGMA5 clipping, first layer adapted to the NNPA input `x − 128`) run on all 8 architectures, with logs, metrics and graphs versioned; **deployed bitstream exported with ASYGN's `aidge_export_colibry`** (model ID `0x4934`) and verified on the board; the TFLite uint8 route of the same network is kept as a cross-check | [`docs/model.md` §5](docs/model.md#5-quantization-and-export) |
| Accuracy close to FP32 | test F1: FP32 0.822 / Aidge PTQ 0.816 / uint8 TFLite 0.831; clips: Aidge 0.867 / TFLite 0.877 | [`docs/model.md` §6](docs/model.md#6-fp32--quantized--nnpa-comparison) |
| Memory (weights + activations ≤ 640 kB), cycles, energy per inference | 130.2 kB (configuration 17.7 kB + activations 112.5 kB), 1,269,976 cycles, 68.7 µJ (compiler) | [`docs/model.md` §7](docs/model.md#7-nnpa-resources-compiler-estimates) |
| Model outputs: class, score, bounding box | person objectness score + box per grid cell, decoded on the RISC-V | [`docs/model.md` §1](docs/model.md#1-model-contract) |
| Firmware chain: acquisition → inference → post-processing → BLE | camera/ISP → NNPA → threshold, NMS, tracking, line crossing, counting → nRF52832 advertisement | [`docs/firmware.md`](docs/firmware.md) |
| RISC-V sleep between inferences | deep sleep between frames, sleep during inference, BLE bursts (an adaptive frame rate was tried and dropped for a fixed 15 fps) | [`docs/firmware.md` §6](docs/firmware.md#6-low-power-levels-make--lpn), [`docs/power.md`](docs/power.md) |
| Dataset, network graph, sequencing | own still images and board clips; ONNX graph; frame state machine | [`dataset/`](dataset/README.md), [`docs/model.md` §2](docs/model.md#2-network-graph-eg_v2-deployed-as-edgeguard_v3), [`docs/firmware.md` §2](docs/firmware.md#2-frame-sequencing) |

### Roadmap status

| Step | Status |
|---|---|
| 1. SDK example running | done |
| 2. Image stream to the PC, dataset enrichment | done: live view and clip recorder (`tools/live_web.py`), 243 annotated board clips, one folder per model and frame rate |
| 3. Model deployed in flash | done: Aidge bitstream `model/edgeguard_v3_aidge.nnpa` at `0x20000`, on-board inference verified against Aidge on the PC (earlier: TFLite bitstream, bit-exact) |
| 4. Post-processing validated through UART / USER LED | done: unit tests, walk tests, clip evaluation |
| 5. BLE counter received on the PC | done: web receiver with message history (`receiver/`) |
| 6. Power measurement | battery current measured at 15 fps: 0.555–0.595 mA at 3.7 V = 2.05–2.20 mW ([`docs/power.md`](docs/power.md)); inference energy alone (PPK2 trace) still to isolate |

## Repository structure

| Path | Content |
|---|---|
| [`EdgeGuard.ipynb`](EdgeGuard.ipynb) | **demonstration notebook**, in the steps of the subject: dataset, training, compression and export with Aidge, firmware design, hardware deployment (phase 2 roadmap), optimization, field results, summary |
| [`firmware/`](firmware) | board firmware (C): main loop, post-processing, background model, configuration, low-power builds, host unit tests |
| [`model/`](model/README.md) | deployed model (`.tflite` and compiled `.nnpa`), legacy models |
| [`training/`](training) | dataset preparation, Keras training and export, evaluation with the firmware C code, format comparison, firmware parameter generation |
| [`training/gpu/`](training/gpu/README.md) | GPU training (PyTorch), architecture comparison, Aidge flow, TFLite/NNPA export |
| [`dataset/`](dataset/README.md) | test data: 111 annotated still images and 243 annotated board clips (one folder per model and frame rate) |
| [`tools/`](tools) | PC tools for the board: live view and clip recorder, clip annotation, clip reports and replay, inference verification, commands, UART logging, flash backup |
| [`receiver/`](receiver) | BLE receiver: web page (`/` counters, `/history` all messages) and terminal version |
| [`results/`](results/README.md) | evaluation reports, architecture comparison, compiler estimates, clip results |
| [`docs/`](docs) | technical documentation |
| [`doc_challenge/`](doc_challenge/README.md) | challenge documents (poster, brochure, subject presentation) |

## Quick start

Requirements: ColibryNPU EvalboardTiny with its probe, the ASYGN ColibryNPU SDK
and RISC-V toolchain, Linux, [uv](https://docs.astral.sh/uv/). The complete
procedure (udev rules, verification, troubleshooting) is in
[`docs/getting_started.md`](docs/getting_started.md).

```bash
git clone https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor.git
cd Colibry-Smart-Video-Sensor
uv venv --python 3.12
uv pip install -r requirements.txt
```

**Demonstration notebook.** [`EdgeGuard.ipynb`](EdgeGuard.ipynb) reproduces the
chain from the trained model to the board results (Aidge flow, evaluation, clip
results) without the board, in a few minutes on a CPU. It needs Linux x86_64
(or Windows with WSL 2: Aidge has no macOS wheels), a C compiler and access to
gitlab.eclipse.org:

```bash
uv venv --python 3.12 .venv-gpu
uv pip install --python .venv-gpu -r training/gpu/requirements-lock.txt
uv pip install --python .venv-gpu --no-deps git+https://gitlab.eclipse.org/eclipse/aidge/aidge_export_colibry.git@162a4c7ae5954ebfab02150c377f2e8160832e82
.venv-gpu/bin/jupyter lab EdgeGuard.ipynb
```

The last command installs ASYGN's `aidge_export_colibry` from the Eclipse Aidge
GitLab repository, at the commit with which the exported bitstream is identical
to the deployed `model/edgeguard_v3_aidge.nnpa`. The notebook's introduction
lists all the requirements.

Host tests and model evaluation (no board needed). The deployed model is the
Aidge one and runs in the GPU environment ([`training/gpu/`](training/gpu/README.md));
the TFLite model of the same network runs in the main environment:

```bash
make -C firmware test
.venv-gpu/bin/python training/evaluate.py
uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite
```

Write the model to flash, then build and run the counter:

```bash
uv run make -C firmware nnpa bitstream=../model/edgeguard_v3_aidge.nnpa
make -C firmware all board=EVBTINY
uv run make -C firmware tosram
```

Keep the field of view empty for 5 s after boot (background learning). Then:

```bash
uv run python tools/live_web.py                # live view on http://127.0.0.1:8000
uv run python receiver/edgeguard_ble_web.py    # BLE counters on http://127.0.0.1:8080
```

Standalone low-power firmware, started from flash at every power-up:

```bash
make -C firmware clean
make -C firmware all board=EVBTINY lp=5
uv run make -C firmware toflash
```

## Documentation

| Document | Content |
|---|---|
| [`docs/getting_started.md`](docs/getting_started.md) | installation, flashing, on-board verification, operation, clip recording, BLE, battery operation, troubleshooting |
| [`docs/model.md`](docs/model.md) | model contract, network graph, training data, training, quantization, FP32 → quantized → NNPA comparison, NNPA resources, architecture study |
| [`docs/firmware.md`](docs/firmware.md) | processing chain, frame sequencing, counting rules, BLE protocol, run modes, low-power levels, settings |
| [`docs/evaluation.md`](docs/evaluation.md) | datasets, evaluation protocols, results, model comparison on board clips, data leakage review |
| [`docs/power.md`](docs/power.md) | low-power builds, measured timing, power estimates, PPK2 procedure, battery life |
| [`training/gpu/README.md`](training/gpu/README.md) | GPU training, architecture comparison and Aidge flow |

## Data and licences

- **Own data** (`dataset/`): the 111 still images and the 243 board clips were
  recorded and annotated by the team; every person filmed gave their consent
  for the recordings to be published.
- **COCO** (training, and the 300 calibration images in
  `results/archs/*/calib.npz`): images from the [COCO dataset](https://cocodataset.org/),
  converted to 160 × 120 grayscale. The annotations are under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the images keep
  their own Flickr licences ([COCO terms of use](https://cocodataset.org/#termsofuse)).
- **Software**: Aidge and `aidge_export_colibry` are Eclipse Aidge projects
  (EPL-2.0); the ColibryNPU SDK and `colibry-npu` are ASYGN's, under their own
  licence, and are not included in this repository.

## Known limitations and next steps

- People who are very close to each other or occlude each other are
  sometimes counted as one (most still-image errors are under-counts).
- People walking right to left are sometimes detected only after the line
  and then not counted.
- The background model learns the scene at boot: the field of view must be
  empty during the first 5 s (it can be relearned later with
  `tools/eg_cmd.py calib`).
- Power was measured as the battery current of the whole board; the energy
  of one inference alone (PPK2 trace) remains to be isolated.
- Lower total power: the frame rate could be reduced when nobody is in view
  and raised again on the first detection (adaptive frame rate). The final
  firmware keeps a fixed 15 fps so that every walker is seen from the first
  frame.
- The training data is COCO only; images captured with the board camera at the
  installation site would likely improve recall further.
