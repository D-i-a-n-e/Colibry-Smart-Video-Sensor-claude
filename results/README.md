# Results

| Path | Content |
|---|---|
| `eval_eg_v2_aidge.json` | deployed model (Aidge) on the 111 still images: detection and counting per threshold, confusion matrix, per-image results (`training/evaluate.py`) |
| `eval_edgeguard_v3_uint8.json` | same evaluation for the TFLite route of the same network (`training/evaluate.py --model model/edgeguard_v3_uint8.tflite`) |
| `compare_archs.md`, `compare_archs.json` | comparison of 8 architectures: accuracy, NNPA energy, latency, frame-rate bound, Pareto front (`training/gpu/compare_archs.py`) |
| `arch_costs.json` | `nnpa-compiler` estimates per architecture: cycles, energy, memory buffers (`training/gpu/nnpa_cost.py`) |
| `archs/<arch>/` | per architecture: `train.out` (training log), `log.csv` (training curves), `metrics.json` (COCO val and test metrics, chosen threshold), `<arch>.onnx` (network graph), `best.pt` (trained weights), `<arch>_deploy.npz` (folded weights), `calib.npz` (calibration images), `aidge.out` / `aidge.json` (Aidge flow log, settings and metrics), `aidge_graphs/` (Aidge graphs before and after quantization); for `eg_v2` also `aidge_export/dnn/aidge_model_bitstream.nnpa` (bitstream exported by `aidge_export_colibry`); for `eg_v2` and `eg_s` also the uint8 TFLite model, its `.nnpa` and `tflite.json` |
| `clips/board_aidge_15fps.json` | **live board counts at the final configuration** (Aidge model, 15 fps, `dataset/clips/aidge_15fps`; `tools/clip_report.py`) |
| `clips/board_aidge_4fps.json`, `clips/board_4fps.json`, `clips/board_8fps.json` | live board counts of the earlier series (Aidge 4 fps, TFLite 4 fps, TFLite 8 fps) |
| `clips/replay_aidge_4fps.json` | Aidge and TFLite replayed on the Aidge 4 fps clips, with the replay-versus-board agreement check |
| `clips/replay_images_only.json` | model comparison by replay on the recorded frames of the TFLite series (`tools/clip_replay.py --images-only`) |
| `clips/replay_images_only_adaptive.json` | same with the adaptive frame rate that was studied for the low-power firmware (`--adaptive`) |
| `clips/replay_4fps.json` | replay at the recording frame rate, with the replay-versus-board agreement check |
| `legacy/` | reports of the earlier models (`edgeguard_coco`, `edgeguard_v2`), the float/quantized format comparison of `edgeguard_v2`, an earlier compiler report and replay outputs |

A summary of all results is given in [`docs/evaluation.md`](../docs/evaluation.md)
and [`docs/model.md`](../docs/model.md).
