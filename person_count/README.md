# Person-count CNN (main project)

Whole-image people counter trained on the team's own outdoor photographs and
executed on the Colibry NNPA. This is the project's current main line of work
and the implementation of the professor's Task 2 (two-trainable-layer CNN) and
Task 3 (own dataset).

```text
person_count/
├── dataset/            Own 160x120 grayscale datasets (ZIP archives) + README
├── training/           Host TensorFlow training + legacy Keras export for the compiler
├── MODEL_ARTIFACTS.md  Sizes / SHA-256 / quantization of the compiled models
└── firmware/
    ├── batch_inference/  SRAM firmware: embedded images → NNPA → UART RESULT lines
    ├── camera_probe/     SRAM firmware: camera sensor auto-detection only
    └── camera_live/      SRAM firmware: PAG7920LT → CAMIF → ISP scaler → NNPA
```

## End-to-end workflow

| Step | Where | Command / output |
|---|---|---|
| 1. Check dataset | `training/` | `python3 person_count/training/train_own_count_cnn.py --check-only` |
| 2. Train (host) | `training/` | `... train_own_count_cnn.py --epochs 40` → `person_count/models/…` (ignored by Git) |
| 3. Legacy H5 export | `training/` | `export_legacy_keras_for_colibry.py` |
| 4. Compile NNPA | Colibry compiler | `nnpa-compiler own_count_cnn_uint8.tflite --verbose` |
| 5. Board test (static images) | `firmware/batch_inference/` | `make prepare-data && make all board=EVBTINY`, load in SRAM |
| 6. Camera bring-up | `firmware/camera_probe/`, `firmware/camera_live/` | SRAM only |

The NNPA runs **inference only**; weights are always trained on the host.

## Model

- Input `[1, 30, 40, 1]` grayscale uint8 (160x120 frames downscaled 4x, Lanczos on host / ISP scaler on board).
- Exactly two trainable layers: `Conv2D(4, 3x3, ReLU)` → Flatten → `Dense(N)`.
- Current host model: **4 classes** (`1_person` … `4_person`).
- Model embedded in the board firmware: **historical 3-class model** (`1_person` … `3_person`, 14,443 parameters, NNPA 19,392 bytes, model ID `0x723E`). See [MODEL_ARTIFACTS.md](MODEL_ARTIFACTS.md).

No 0-person class, no >4 class, no bounding boxes.

## Current dataset

`dataset/OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip` —
111 unique frames, 14 scenes (1 / 13 / 58 / 25 / 14 images for 0 / 1 / 2 / 3 / 4 people).
The zero-person image is kept but skipped by the 4-output model. Details and
naming convention: [dataset/README.md](dataset/README.md).

## Status (as of 2026-11-21)

**Demonstrated on the physical EvalboardTiny (2026-11-18, 3-class model, SRAM only):**

- NNPA model loaded from the SRAM application; 40x30 uint8 inputs accepted; inference completed.
- First 3 images: host INT8 TFLite and board argmax agreed on all 3, but only 1/3 matched the true label
  (raw outputs differed by up to 11 uint8 levels).
- Full audit of the 71-image historical dataset (5 batches): **68/71 correct (95.77 %)**.

| Actual / Predicted | 1_person | 2_person | 3_person |
|---|---:|---:|---:|
| 1_person (59) | 59 | 0 | 0 |
| 2_person (8) | 2 | 6 | 0 |
| 3_person (4) | 0 | 1 | 3 |

| Class | Precision | Recall | F1 |
|---|---:|---:|---:|
| 1_person | 96.72 % | 100 % | 98.33 % |
| 2_person | 85.71 % | 75 % | 80.00 % |
| 3_person | 100 % | 75 % | 85.71 % |

All three errors are undercounts. **Caveat:** these images were used during
development (image-level split leaking source groups, all four 3-person images
from one source group, 59/8/4 imbalance). This is an inference audit, not an
independent accuracy result. Raw UART logs and `all_71_board_results.csv`
remain on the team's Ubuntu VM (`firmware/batch_inference/build/`).

**Camera path:**

- `camera_probe` — PAG7920LT detected and initialized on the board.
- `camera_live` — continuous video-mode sweep (1 → 150 FPS requested, 2026-11-20) shows the CAMIF frame counter
  advancing at close to the requested rate; this does not prove a valid image was transferred.
  The latest single-frame run (2026-11-21) **failed**: `ISP_SCALER_PSB_ERR=1`,
  `CAMIF_DATA_FIFO_OVERFLOW=1`, frame pixel values only 0–5, `CAMERA_CAPTURE_RESULT: FAIL (5)`.
  See [`docs/hardware/`](../docs/hardware/README.md).

**Not done yet:**

1. Train, quantize and compile the 4-class model; update the firmware header checks, `CLASS_COUNT` and output parser together.
2. Fix the camera/ISP stream (PSB error, FIFO overflow) and visually validate a decoded frame.
3. Live camera → NNPA inference.
4. Collect more independent 2-, 3-, 4-person and empty scenes; evaluate on held-out scenes.

## Safety rules

- Run all firmware from **SRAM only** (`colibry-sramtool.py … 0x10000000 --run`).
  Do **not** use `toflash`, `make nnpa`, `_flash_boot.bin` or `_flash_copy.bin`.
- Flash sector `0x20000` contains the historical 14,224-byte detector NNPA followed by the
  preserved 51,312-byte original tail. The 19,392-byte count NNPA would overlap more of that tail:
  do not program it until a flash layout is designed. Keep both flash backups.
  See [the flash audit](../docs/hardware/detector_artifact_and_flash_audit_2026-11-15.md).
- The system Python on the VM lacks PyFtdi: invoke the SDK loaders with `~/colibry-flash-env/bin/python`.
