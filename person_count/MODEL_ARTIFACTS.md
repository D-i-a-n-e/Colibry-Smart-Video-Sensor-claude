# Person-count model artifacts

Model binaries and weights are **not** committed. They live on the team's VM
under `~/models/edgeguard_own_count/`. Re-check SHA-256 before use.

## Historical 3-class model (embedded in the current firmware)

Converted to full-integer uint8 TFLite and compiled with Colibry NPU compiler 0.2.1 (2026-11-16).

| Artifact | Size | SHA-256 |
|---|---:|---|
| `ptq/own_count_cnn_uint8.tflite` | 17,312 bytes | `df8d84655a0c1142aa556120920587ce256f26bd14a0c0c5a8c598bfbfe9a45a` |
| `ptq/own_count_cnn_uint8.tflite.nnpa` | 19,392 bytes | `ee9940c9edb9c66a75b4c005b9eb264a1732bf3428404c958a6f864cc156080e` |

- Input: uint8 `[1,30,40,1]`, scale ≈ 1/255, zero point 0.
- Output: uint8 `[1,3]`, scale `0.024000564590096474`, zero point 241.
- Model ID reported on the board: `0x723E`.
- 14,443 trainable parameters.

Both `firmware/batch_inference/generate_board_data.py` and
`firmware/camera_live/generate_nnpa_header.py` refuse an NNPA whose size or
SHA-256 differs from the values above.

## 4-class retrain (pending)

The host trainer and legacy exporter now target output `[1,4]`. The 3-class
artifact above is **not compatible** with four-class labels and must not be used
to claim 4-person predictions. After training: regenerate the uint8 TFLite,
compile a new NNPA, record its size and SHA-256 here, then update the
firmware's embedded-header checks and output parser.
