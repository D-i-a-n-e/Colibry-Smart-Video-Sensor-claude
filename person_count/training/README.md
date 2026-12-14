# Host training and compiler export

Training runs on the Ubuntu host with TensorFlow. The Colibry NNPA is an
inference accelerator; it does not train weights.

| Script | Role |
|---|---|
| `train_own_count_cnn.py` | Checks the dataset archive, trains the 4-class CNN, exports float and full-integer uint8 TFLite, writes a JSON report |
| `export_legacy_keras_for_colibry.py` | Re-exports the trained Keras model as a legacy HDF5 file accepted by the Colibry compiler, and checks parity |

## Model

- Input: 160x120 frames resized with Lanczos to **40x30x1** (`[1,30,40,1]`).
- Exactly two trainable layers: `Conv2D(4, 3x3, ReLU)` and `Dense(4)` (Flatten in between).
- Outputs: four logits for `1_person`, `2_person`, `3_person`, `4_person`.
- Class weights are applied; the single 0-person frame is skipped.
- Validation split: source-scene-held-out `StratifiedGroupKFold`, so adjacent frames of a scene
  never leak between training and validation. With only 14 scenes, validation remains preliminary.

## 1. Check (read-only)

From the repository root:

```bash
python3 person_count/training/train_own_count_cnn.py --check-only
```

The default archive is `person_count/dataset/OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip`
(override with `--archive`; extra archives can be appended with `--additional-archive`).

## 2. Train

```bash
python3 person_count/training/train_own_count_cnn.py \
  --epochs 40 \
  --batch-size 8 \
  --output-dir person_count/models/four_class_71plus111_group_split
```

Outputs (ignored by Git):

- `own_count_cnn.keras` — trained host model
- `own_count_cnn.tflite` — float TFLite reference
- `own_count_cnn_uint8.tflite` — full-integer TFLite, uint8 input and output
- `best.weights.h5` — best validation checkpoint
- `experiment_report.json` — split groups, class counts, float and quantized validation metrics, tensor shapes, quantization parameters

The uint8 export is calibrated on training-split frames and checks that the
input is `[1,30,40,1]`, the output `[1,4]`, both uint8. A successful TFLite
export does not prove NNPA compatibility: the compiler must still accept it.

## 3. Legacy Keras export for the compiler

```bash
~/colibry-cnn-env/bin/python person_count/training/export_legacy_keras_for_colibry.py
```

- Default source: `person_count/models/four_class_71plus111_group_split/own_count_cnn.keras`
- Default output: `~/models/edgeguard_own_count/dataset_71plus111/own_count_cnn_legacy.h5`

The exporter verifies the two trainable layers, parameter count, saved/reloaded weights and prediction parity.
The four-class 71+111 export is kept separate from the historical three-class artifacts.

## 4. Compile to NNPA

The compiler rejects the trainer's `own_count_cnn_uint8.tflite`
(`The layer SHAPE is unsupported`, from the Keras 3 Flatten). Compile the
legacy H5 instead and let the compiler quantize it:

```bash
python3 person_count/training/make_calibration_npz.py --output person_count/models/calibration.npz
cd person_count/models
nnpa-compiler own_count_cnn_legacy.h5 --apply_ptq --calibration-npz calibration.npz \
  --quant-output-dir . --quant-output-name own_count_cnn_uint8.tflite --verbose
```

(Pass `--output person_count/models/own_count_cnn_legacy.h5` to the exporter, or adjust the path.)
Verified 2026-12-14: 19,392-byte NNPA, 8,426 cycles, ~0.5 µJ estimated. The
quantized interface is **int8** (input scale 1/255, zero-point −128), unlike the
historical uint8 3-class model: check host/board agreement before trusting board outputs.

## 5. Then

Record the new NNPA size and SHA-256 in [../MODEL_ARTIFACTS.md](../MODEL_ARTIFACTS.md),
and only then update the firmware header checks, class count and output parser.
The board firmware currently still embeds the historical 3-class NNPA.

The 2026-11-16 three-class run is kept outside Git on the VM
(`simple_person_cnn/model/own_count_experiment/` in the old layout and
`~/models/edgeguard_own_count/ptq/`).
