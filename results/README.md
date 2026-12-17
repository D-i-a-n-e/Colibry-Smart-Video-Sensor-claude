# Results

| Path | Content |
|---|---|
| `eval_edgeguard_v3_uint8.json` | deployed model on the 111 still images: detection and counting per threshold, confusion matrix, per-image results (`training/evaluate.py`) |
| `compare_archs.md`, `compare_archs.json` | comparison of 8 architectures: accuracy, NNPA energy, latency, maximum frame rate, Pareto front (`training/gpu/compare_archs.py`) |
| `arch_costs.json` | `nnpa-compiler` estimates per architecture: cycles, energy, memory buffers (`training/gpu/nnpa_cost.py`) |
| `archs/<arch>/` | per architecture: `metrics.json` (COCO val and test metrics, chosen threshold), `log.csv` (training curves), `<arch>.onnx` (network graph); for `eg_v2` and `eg_s` also `best.pt`, `<arch>_deploy.npz`, `calib.npz`, the uint8 TFLite model, its `.nnpa` and `tflite.json` |
| `clips/board_8fps.json`, `clips/board_4fps.json` | live board counts on the annotated clips (`tools/clip_report.py`) |
| `clips/replay_images_only.json` | model comparison by replay on the recorded frames (`tools/clip_replay.py --images-only`) |
| `clips/replay_images_only_adaptive.json` | same with the adaptive frame rate of the low-power firmware (`--adaptive`) |
| `clips/replay_4fps.json` | replay at the recording frame rate, with the replay-versus-board agreement check |
| `legacy/` | reports of the earlier models (`edgeguard_coco`, `edgeguard_v2`), the float/quantized format comparison of `edgeguard_v2`, an earlier compiler report and replay outputs |

A summary of all results is given in [`docs/evaluation.md`](../docs/evaluation.md)
and [`docs/model.md`](../docs/model.md).
