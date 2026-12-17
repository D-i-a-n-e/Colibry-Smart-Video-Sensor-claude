# Models

| File | Description |
|---|---|
| `edgeguard_v3_aidge.nnpa` | **Deployed model** (architecture `eg_v2`), quantized (8-bit per-tensor) and exported by the Aidge flow (`training/gpu/aidge_flow.py`, `aidge_export_colibry`), written to flash at `0x20000`; model ID `0x4934` |
| `edgeguard_v3_uint8.tflite` | the same network through the TFLite route: uint8 per-tensor, input 120 × 160 × 1, output 30 × 40 × 5 (cross-check, model on the board when the clips were recorded) |
| `edgeguard_v3_uint8.tflite.nnpa` | the TFLite model compiled for the NNPA (`nnpa-compiler` 0.2.1), model ID `0x9246` |
| `legacy/` | earlier models kept for comparison: `edgeguard_coco` (Keras, COCO subset) and `edgeguard_v2` (fine-tuned on own frames), as `.keras`, `.tflite` and `.nnpa` |

`edgeguard_v3_aidge.nnpa` is byte-identical to
`results/archs/eg_v2/aidge_export/dnn/aidge_model_bitstream.nnpa`; the Aidge
model it was compiled from is defined by the run folder `results/archs/eg_v2`
(trained weights `best.pt`, calibration images, settings in `aidge.json`) and
is run on the PC with the model specification `aidge:results/archs/eg_v2`. The
TFLite files are byte-identical to `results/archs/eg_v2/eg_v2_uint8.tflite(.nnpa)`.

| Property | Aidge bitstream (deployed) | TFLite bitstream |
|---|---|---|
| Parameters | 16,133 | 16,133 |
| Input quantization | byte − 128 (zero point 128) | scale 2/255, zero point 127 |
| Output quantization | scale 0.116639316, zero point 128 | scale 0.0806504488, zero point 149 |
| Score threshold | 0.50 | 0.50 |
| NNPA | 18,112 bytes of configuration, 1,269,976 cycles, 68.7 µJ per inference, 31.7 ms at 40 MHz | same |
| Test F1 (111 images) | 0.816 | 0.831 |

Details: [`docs/model.md`](../docs/model.md).
