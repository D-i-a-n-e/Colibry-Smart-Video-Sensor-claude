# Models

| File | Description |
|---|---|
| `edgeguard_v3_uint8.tflite` | **Deployed model** (architecture `eg_v2`): TFLite, uint8 per-tensor, input 120 × 160 × 1, output 30 × 40 × 5 |
| `edgeguard_v3_uint8.tflite.nnpa` | the same model compiled for the ColibryNPU NNPA (`nnpa-compiler` 0.2.1), written to flash at `0x20000` |
| `legacy/` | earlier models kept for comparison: `edgeguard_coco` (Keras, COCO subset) and `edgeguard_v2` (fine-tuned on own frames), as `.keras`, `.tflite` and `.nnpa` |

The deployed files are byte-identical to
`results/archs/eg_v2/eg_v2_uint8.tflite(.nnpa)`, where the training log,
metrics, FP32 weights (`best.pt`), folded weights and calibration images of the
same model are stored.

| Property | Value |
|---|---|
| Parameters | 16,133 |
| Input quantization | scale 2/255, zero point 127 (raw camera bytes) |
| Output quantization | scale 0.0806504488, zero point 149 |
| Score threshold | 0.50 |
| NNPA | 18,112 bytes of configuration, 1,269,976 cycles, 68.7 µJ per inference, 31.7 ms at 40 MHz |

Details: [`docs/model.md`](../docs/model.md).
