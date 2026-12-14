# NNPA compiler smoke tests

Early (2026-10-11/12) checks that small models built with the project's
operators can be quantized and accepted by the Colibry NNPA compiler.
They are **compiler-acceptance tests only**: models are untrained (or a
reference classifier) and nothing here was run on the physical board.

| Test | Script | Input → output | Config size | Cycles | Est. energy |
|---|---|---|---:|---:|---:|
| Synthetic model | — (not kept) | 160x128x1 → 5 values | 688 B (file) | 208,064 | 11.3 µJ |
| Reference VWW model (SDK example) | — | 96x96x3 → 2 classes | ≈212 KB (file) | — | — |
| Tiny grid detector | `create_tiny_detector_smoke.py` | 160x128x1 → 8x10x5 | 1,904 B | 56,540 | 3.1 µJ |
| Dense grid detector | `create_dense_detector_smoke.py` | 160x128x1 → 32x40x20 | 2,208 B | 167,744 | 9.1 µJ |

Run a generator from the repository root, then compile its INT8 TFLite with
`nnpa-compiler <model>.tflite --verbose`. Generated files go to
`person_detector/compiler_smoke/output/` (ignored by Git).

## Synthetic Model Compiler Smoke Test

Date: 2026-10-12
Compiler: Colibry NPU compiler 0.1.2
TensorFlow: 2.18.1

### Model
- Input: 160 x 128 x 1 grayscale
- Output: 5 numeric values
- Parameters: 381
- Purpose: compiler compatibility test only
- Training: not performed

### Results
- INT8 post-training quantization: passed
- TFLite supported-layer constraint check: passed
- NNPA output generated: yes
- NNPA output file size: 688 bytes
- Reported inference cycles: 208064
- Reported estimated energy: 11.3 uJ per inference
- Reported Colibry memory constraints: passed

### Limitations
- Synthetic, randomly initialized model; not a trained detector.
- Five outputs have not been trained or validated as bounding boxes.
- Physical Colibry NPU inference has not been tested.
- Compiler-reported estimates are not measured hardware performance.

## ColibryNPU Reference Model Compilation Test

Date: 2026-10-11

### Model
- Source: ASYGN SDK MLPerf Visual Wake Words example
- Model type: Person / non-person image classification
- Input: 96 x 96 x 3 RGB
- Output classes: 2

### Compiler environment
- ColibryNPU compiler: 0.1.2
- TensorFlow: 2.18.1
- Python: 3.12.15

### Result
- SavedModel loaded and processed by the compiler.
- Compiler model constraints check passed.
- Compiler reported configuration and data fit Colibry memory constraints.
- Generated NNPA file: models/reference/vww_trained_model_qat.nnpa
- File size: approximately 212 KB.

### Limitations
- Physical-board inference has not been tested.
- This model classifies images; it does not produce person bounding boxes.
- It is a reference model, not the project's final COCO person detector.

## Tiny Detector Baseline — Compiler Smoke Test

**Date:** 2026-10-12  
**Compiler:** Colibry NPU compiler 0.1.2  
**TensorFlow:** 2.18.1

### Purpose

Test whether a small detector-shaped convolutional network can be
post-training quantized and accepted by the Colibry NNPA compiler.

### Model

- Input: 160 x 128 x 1 grayscale
- Output: 8 x 10 x 5 prediction grid
- Operators: Conv2D and DepthwiseConv2D
- Calibration: 32 synthetic random float32 inputs
- Quantization: full-int8 PTQ

### Compiler Results

- TFLite constraint check: passed
- NNPA file generation: reported successful
- Compiler-reported MACs: 905,360
- Compiler-reported cycles: 56,540
- Configuration: 1,904 bytes (119 words)
- Inference data: 2,601 words, 3 buffers
- Estimated energy: 3.1 uJ/inference at VDD=0.8 V
- Compiler reports configuration and data fit its memory constraints

### Limitations

This is an untrained synthetic smoke-test model. Synthetic calibration
data does not establish detection accuracy.

The compiler log mentions VWW person-classification evaluation, but the
available output does not establish valid bounding-box evaluation or
detection accuracy.

Inference on the physical ColibryNPU board has not been tested.

### Generated Artifact

person_detector/compiler_smoke/output/detector_baseline/quantized/tiny_person_grid_detector_int8.tflite.nnpa

Generated model and calibration artifacts remain excluded from Git.

## Dense Detector Baseline — Compiler Smoke Test

**Date:** 2026-10-12
**Compiler:** Colibry NPU compiler 0.1.2
**TensorFlow:** 2.18.1

### Purpose

Check whether a small detector-shaped convolutional network can be
quantized and compiled for the Colibry NPU.

### Architecture

- Input: 160 x 128 x 1 grayscale
- Output: 32 x 40 x 20
- Prediction slots: 4 per cell
- Values per slot: 5
- Parameters before quantization: 1,828
- Operators: Conv2D and DepthwiseConv2D

### Quantization

- Method: post-training quantization (PTQ)
- Calibration samples: 32 synthetic random inputs
- Input and output inference types: INT8

### Compiler Results

- TFLite constraints check: passed
- NNPA file generation: successful
- Reported MACs: 2,647,040
- Reported cycles: 167,744
- Configuration size: 2,208 bytes
- Inference data: 2,601 words, 3 buffers
- Estimated energy: 9.1 uJ per inference at VDD=0.8 V
- Compiler reports configuration and data fit its memory constraints

### Limitations

This model is untrained. Synthetic calibration does not establish
person-detection accuracy.

The compiler log does not provide a verified bounding-box detection
accuracy result. Physical-board inference remains untested.

### Generated Artifact

person_detector/compiler_smoke/output/dense_detector_baseline/quantized/dense_person_grid_detector_int8.tflite.nnpa

Generated model and calibration artifacts are excluded from Git.
