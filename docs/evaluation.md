# Evaluation: datasets, protocols and results

Three complementary evaluations are used. None of their data is used for
training, threshold selection or quantization calibration. One choice uses the
clip frames without their annotations: the clipping mode of the Aidge
quantization, chosen by agreement with the FP32 network
([`model.md` §5](model.md#5-quantization-and-export)); the TFLite route does
not depend on the clips at all.

| Evaluation | What it measures | Data | Tool |
|---|---|---|---|
| Still images | detection (precision, recall, F1) and per-image people count of the 8-bit model + firmware post-processing | 111 own frames, 211 people | `training/evaluate.py` |
| Board clips, live | end-to-end entry/exit counting by the board (camera, NNPA, firmware) | 96 annotated clips, 189 crossings | `tools/clip_report.py` |
| Board clips, replay | the same clips replayed on the PC through several models and the firmware C code | same 96 clips | `tools/clip_replay.py` |

## 1. Still-image test set

`dataset/images/` holds 111 frames of people walking (3 outdoor locations),
cropped to the camera format (160 × 120 grayscale). `dataset/labels/` holds one
YOLO box per visible person (211 people, 0 to 4 per image, 11 empty images).
See [`dataset/README.md`](../dataset/README.md) for the annotation rules.

```bash
uv run python training/evaluate.py
```

The script runs the 8-bit model on the PC (by default the one named by
`EG_MODEL_SOURCE` in `firmware/model_params.h`, the uint8 TFLite model) and
feeds its raw outputs to the firmware post-processing compiled from
`firmware/edgeguard_postproc.c` with the settings of `firmware/app_config.h`.
Report: [`results/eval_edgeguard_v3_uint8.json`](../results/eval_edgeguard_v3_uint8.json).

The Aidge model of the same network is evaluated the same way
(`.venv-gpu/bin/python training/evaluate.py --model aidge:results/archs/eg_v2`,
report [`results/eval_eg_v2_aidge.json`](../results/eval_eg_v2_aidge.json)):
precision 0.902, recall 0.744, F1 0.816 at threshold 0.5.

| Threshold | Precision | Recall | F1 | FP / image | Exact count | Count ±1 | MAE | Counted / true |
|---|---|---|---|---|---|---|---|---|
| 0.4 | 0.901 | 0.777 | 0.835 | 0.16 | 62.2 % | 99.1 % | 0.387 | 182 / 211 |
| **0.5 (deployed)** | **0.920** | **0.758** | **0.831** | **0.13** | **62.2 %** | **99.1 %** | **0.387** | 174 / 211 |
| 0.6 | 0.943 | 0.711 | 0.811 | 0.08 | 57.7 % | 95.5 % | 0.468 | 159 / 211 |

Confusion matrix at threshold 0.5 (rows: true count 0–4, columns: predicted):

| true \ predicted | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| 0 | 10 | 1 | 0 | 0 | 0 |
| 1 | 2 | 23 | 0 | 0 | 0 |
| 2 | 0 | 20 | 26 | 2 | 0 |
| 3 | 0 | 0 | 9 | 9 | 0 |
| 4 | 0 | 0 | 1 | 7 | 1 |

Most errors are under-counts when people are close together or occlude each
other. False detections are rare (0.13 per image).

## 2. Board video clips (ground truth)

### Protocol

1. The board runs the counting firmware (`mode=run`) at a fixed frame rate.
   `tools/live_web.py` records each clip into `dataset/clips/<place>_<time>/`:
   the frames received through the probe preview, the board detections, the
   UART log and the board counters; the counters are reset at the start of
   each clip.
2. Crossings are annotated by hand with `tools/annotate_clip.py`, without
   looking at the board output: for each person, the frame where the centre
   of the body crosses the red line, with its direction (entry: towards the
   left of the image; exit: towards the right). Annotations are stored in
   `truth.json`; only clips marked `done` are used.
3. `tools/clip_report.py` compares the board crossings with the annotations.
   A board crossing is a true positive if an annotated crossing of the same
   direction lies within 2 s.

Metrics:

- **Exact clips**: clips where both the entry and the exit counts are right.
- **Count accuracy**: 1 − Σ|counting error| / Σ true crossings.
- **Precision, recall, F1** of individual crossings (time-matched).

All people filmed gave their consent for the recordings to be published.

### Live results on the board

| Recording | Clips | True crossings | Board crossings | Exact clips | Count accuracy | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|---|
| 8 fps | 40 | 87 | 79 | 30 | 0.862 | 0.899 | 0.816 | 0.855 |
| 4 fps | 56 | 102 | 90 | 46 | 0.882 | 0.956 | 0.843 | 0.896 |
| **All** | **96** | **189** | **169** | **76** | **0.873** | **0.929** | **0.831** | **0.877** |

Reports: [`results/clips/board_8fps.json`](../results/clips/board_8fps.json),
[`results/clips/board_4fps.json`](../results/clips/board_4fps.json).

### Replay: model comparison on the same clips

`tools/clip_replay.py` runs each 8-bit model (TFLite, or Aidge with
`.venv-gpu`) on the recorded frames, then
feeds its outputs to the firmware itself (`firmware/test/replay_clip.c`:
background model, tracking, line, settings of `app_config.h`). Every model
uses the threshold chosen on COCO val. A bootstrap over clips gives the 95 %
confidence interval of the F1 difference with the deployed model.

The PC preview receives only part of the frames processed by the board
(≈ 2–3 fps), so the replay is run on the recorded frames only
(`--images-only`). It is a fair comparison between models (same frames for
every model), but not a reproduction of the live board result.

| Model | µJ / inference | Exact clips | Count accuracy | Precision | Recall | F1 | ΔF1 vs deployed (95 % CI) |
|---|---|---|---|---|---|---|---|
| **edgeguard_v3 (deployed, `eg_v2`), TFLite** | 68.7 | 73 / 96 | 0.836 | 0.951 | 0.815 | **0.877** | – |
| edgeguard_v3 (`eg_v2`), Aidge | 68.7 | 71 / 96 | 0.825 | 0.933 | 0.810 | 0.867 | [−0.037, +0.013] |
| `eg_s`, TFLite | 133.1 | 79 / 96 | 0.878 | 0.958 | 0.852 | 0.902 | [−0.006, +0.056] |
| `eg_s`, Aidge | 133.1 | 74 / 96 | 0.852 | 0.946 | 0.836 | 0.888 | [−0.022, +0.043] |
| edgeguard_v2 (legacy) | 68.7 | 64 / 96 | 0.783 | 0.927 | 0.735 | 0.820 | [−0.105, −0.012] |
| edgeguard_coco (legacy) | 68.7 | 57 / 96 | 0.725 | 0.949 | 0.688 | 0.798 | [−0.132, −0.029] |

With the adaptive frame rate of the low-power firmware simulated
(`--adaptive`, 1 fps idle / 4 fps active): deployed F1 0.874, Aidge `eg_v2`
0.860 (difference [−0.039, +0.012]), `eg_s` 0.902 (difference
[+0.001, +0.059]).

Reports: [`results/clips/replay_images_only.json`](../results/clips/replay_images_only.json),
[`replay_images_only_adaptive.json`](../results/clips/replay_images_only_adaptive.json),
[`replay_4fps.json`](../results/clips/replay_4fps.json).

Conclusions:

- The retrained model (`edgeguard_v3`) is significantly better than the two
  legacy models for counting.
- `eg_s` is slightly better, at twice the NNPA energy; the difference is not
  significant at 95 % on 96 clips with all frames, and borderline with the
  adaptive frame rate.
- The Aidge and TFLite 8-bit versions of the same network give the same
  counting performance within the uncertainty of the 96 clips.

### Replay validity check

On the 4 fps clips, the replay of the deployed model agrees with the live
board counts on 70 % of the clips; the differences come from frames that the
board processed but that were not received by the PC. With all frames
received, the replay is expected to match the board exactly (checked on a
synthetic clip: 100 % agreement). The frame alignment between the recorded
images and the board detections was verified (offset 0, 80 % raw box
agreement).

To record every frame for replay, use a frame rate the PC preview can follow
(`tools/live_web.py --fps 2`).

## 3. Data leakage review

- **Deployed model (`edgeguard_v3`)**: trained on COCO only; thresholds are
  chosen on COCO val; quantization is calibrated on COCO training images. The
  111 still images and the 96 clips are pure test data.
- **Post-processing settings** (`app_config.h`) were tuned during development
  on walk tests and partly on the still-image scenes, before the clips were
  recorded. The clip results are therefore the most independent measure of
  the full system.
- **Legacy `edgeguard_v2`**: fine-tuned on 32 own frames from 10 scenes and
  tested on 39 frames from 4 held-out scenes (007, 009, 013, 014). Its
  metrics on the 111 images include its own training frames and are
  optimistic. Its clip results (above) are leakage-free.

## 4. Reproducing the results

```bash
uv run python training/evaluate.py                                   # still images
uv run python tools/clip_report.py --out results/clips/board.json    # board clips, live
.venv-gpu/bin/python training/evaluate.py --model aidge:results/archs/eg_v2   # still images, Aidge model
.venv-gpu/bin/python tools/clip_replay.py --images-only              # replay comparison (TFLite and Aidge)
.venv-gpu/bin/python tools/clip_replay.py --images-only --adaptive   # with adaptive frame rate
```

`tools/clip_replay.py --model name=path.tflite:threshold` (or
`name=aidge:<run folder>:threshold`) adds any other 8-bit model to the
comparison. Aidge models need the GPU environment
(`.venv-gpu/bin/python tools/clip_replay.py ...`); with `uv run` they are
skipped. The replay validity check always uses the model that was on the board
when the clips were recorded (`--recorded-with`, the TFLite model). `tools/prune_clips.py` lists (and with `--delete`
removes) clips that are not annotated as done.
