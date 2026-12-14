# YOLOv8n layer-4 reference (feature-map comparison)

Diagnostic experiment used to check whether the NNPA reproduces a reference
network numerically: a YOLOv8n graph truncated after layer 4 is run both on
the board (through `tools/board/dump_nnpa_featuremap.py`) and in ONNX Runtime,
on the same input. This does **not** validate the recovered `0x3F7B` person
detector, and a feature map is not a decoded detection.

| Script | Role | Touches the board |
|---|---|---|
| `rebuild_yolo_layer4.py` | Builds reference and Colibry-friendly rewritten layer-4 subgraphs from `~/models/colibry_yolo/relu_experiment/yolov8n_relu_experiment.onnx` and compares them in ONNX Runtime. Writes to `~/models/colibry_yolo/compression_trial/`. | No |
| `compare_nnpa_featuremap.py` | Compares a saved NNPA raw feature map with ONNX Runtime output for the same input | No |

Requires `onnx`, `onnxruntime`, `numpy`.

## Compare a board capture with ONNX

After saving `nnpa_output_memory_window4.bin` with
`tools/board/read_nnpa_output_window.py`:

```bash
python3 person_detector/yolo_layer4_reference/compare_nnpa_featuremap.py \
  --input "$HOME/models/colibry_yolo/compression_trial/test_person_input_nchw_u8.bin" \
  --raw-output "$HOME/models/colibry_yolo/compression_trial/nnpa_output_memory_window4.bin" \
  --model "$HOME/models/colibry_yolo/compression_trial/yolov8n_layer4_qdq_conv_add_int8_terminal.onnx"
```

Scale and zero-point are read from the ONNX model's final `DequantizeLinear`
node, not from board registers. If the raw output file is 81,920 bytes, the
four candidate byte lanes are evaluated. The script reports output ranges and
comparison metrics for HWC and NCHW flattening. A large discrepancy can come
from preprocessing, quantization, memory ordering or compiler/runtime
differences; it is not by itself proof of a defective accelerator.
