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
| Board clips, live | end-to-end entry/exit counting by the board (camera, NNPA, firmware) | 243 annotated clips, 430 crossings | `tools/clip_report.py` |
| Board clips, replay | the clips replayed on the PC through several models and the firmware C code | 96 clips (comparison below), 51 Aidge clips | `tools/clip_replay.py` |

## 1. Still-image test set

`dataset/images/` holds 111 frames of people walking (3 outdoor locations),
cropped to the camera format (160 × 120 grayscale). `dataset/labels/` holds one
YOLO box per visible person (211 people, 0 to 4 per image, 11 empty images).
See [`dataset/README.md`](../dataset/README.md) for the annotation rules.

```bash
.venv-gpu/bin/python training/evaluate.py
```

The script runs the 8-bit model on the PC (by default the deployed one, named
by `EG_MODEL_SOURCE` in `firmware/model_params.h`: the Aidge model of `eg_v2`)
and feeds its raw outputs to the firmware post-processing compiled from
`firmware/edgeguard_postproc.c` with the settings of `firmware/app_config.h`.
Report: [`results/eval_eg_v2_aidge.json`](../results/eval_eg_v2_aidge.json).

| Threshold | Precision | Recall | F1 | FP / image | Exact count | Count ±1 | MAE | Counted / true |
|---|---|---|---|---|---|---|---|---|
| 0.4 | 0.894 | 0.763 | 0.824 | 0.17 | 61.3 % | 98.2 % | 0.405 | 180 / 211 |
| **0.5 (deployed)** | **0.902** | **0.744** | **0.816** | **0.15** | **58.6 %** | **97.3 %** | **0.441** | 174 / 211 |
| 0.6 | 0.920 | 0.706 | 0.799 | 0.12 | 56.8 % | 95.5 % | 0.477 | 162 / 211 |

Confusion matrix at threshold 0.5 (rows: true count 0–4, columns: predicted):

| true \ predicted | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| 0 | 10 | 1 | 0 | 0 | 0 |
| 1 | 2 | 23 | 0 | 0 | 0 |
| 2 | 1 | 19 | 24 | 4 | 0 |
| 3 | 0 | 0 | 10 | 7 | 1 |
| 4 | 0 | 0 | 2 | 6 | 1 |

The TFLite route of the same network
(`uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite`,
report [`results/eval_edgeguard_v3_uint8.json`](../results/eval_edgeguard_v3_uint8.json))
gives at threshold 0.5: precision 0.920, recall 0.758, F1 0.831, exact count
62.2 %, count ±1 99.1 %, MAE 0.387. The difference (3 more people found out of
211) is within the noise of 111 images.

Most errors are under-counts when people are close together or occlude each
other. False detections are rare (0.15 per image).

## 2. Board video clips (ground truth)

### Protocol

1. The board runs the counting firmware (`mode=run`) at a fixed frame rate.
   `tools/live_web.py` records each clip into
   `dataset/clips/<model>_<fps>fps/<place>_<time>/` (one sub-folder per recording
   configuration, [`dataset/README.md`](../dataset/README.md#2-board-video-clips-clips)):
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

| Recording | Board model | Clips | True crossings | Board crossings | Exact clips | Count accuracy | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|---|---|
| **15 fps (final firmware)** | **Aidge** | **100** | **159** | **152** | **95** | **0.956** | **0.967** | **0.925** | **0.945** |
| 4 fps | Aidge | 51 | 94 | 81 | 39 | 0.862 | 0.901 | 0.777 | 0.834 |
| 8 fps | TFLite | 40 | 87 | 79 | 30 | 0.862 | 0.899 | 0.816 | 0.855 |
| 4 fps | TFLite | 52 | 90 | 83 | 46 | 0.922 | 0.964 | 0.889 | 0.925 |
| All TFLite | TFLite | 92 | 177 | 162 | 76 | 0.893 | 0.932 | 0.853 | 0.891 |

**Final configuration (15 fps, Aidge, 40 MHz, bench firmware with the UART
log and preview):** 100 clips, 25 min. 95 / 100 clips
exactly counted; F1 0.945, 95 % CI [0.901, 0.981] (bootstrap over clips, 2000 resamples, seed 0, `EdgeGuard.ipynb`);
count accuracy 0.956 [0.912, 0.989]. Board rate 15.03 fps on average
(14.89–15.09), 0.09 % of frames skipped (max 2.4 % in one clip). Of the 5
wrong clips, 4 have only missed crossings and 1 a crossing counted in the
wrong direction; 9 clips have no crossing and none of them got a count.

Compared with the 4 fps series, F1 is higher by 0.111 [0.039, 0.182] (Aidge,
4 fps) and 0.090 [0.013, 0.172] (TFLite, 8 fps); against TFLite 4 fps the
difference is 0.020 [−0.042, +0.090], not significant. These series were
filmed on other days and scenes, so the gain is not due to the frame rate
alone; the 15 fps series is the one that evaluates the delivered
configuration. All 15 fps clips come from one session in one place.

The Aidge clips were recorded with the deployed bitstream; the TFLite clips
with the TFLite bitstream of the same network, before the switch to Aidge.
The two series were filmed in different scenes, so their live figures are not
directly comparable; the replay below runs both models on the same frames
(on the 51 Aidge clips: Aidge 0.768, TFLite 0.773, difference
[−0.022, +0.033], no measurable difference; report
[`results/clips/replay_aidge_4fps.json`](../results/clips/replay_aidge_4fps.json)).

Four clips of the 4 fps TFLite series (12 crossings, all four counted wrong by
the board) were removed from the dataset after its first evaluation. With them
the series gave F1 0.896, count accuracy 0.882 and 46 / 56 exact clips: the
4 fps TFLite row above is therefore optimistic.

Reports: [`results/clips/board_aidge_15fps.json`](../results/clips/board_aidge_15fps.json),
[`results/clips/board_aidge_4fps.json`](../results/clips/board_aidge_4fps.json),
[`results/clips/board_8fps.json`](../results/clips/board_8fps.json),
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
| **edgeguard_v3 (deployed, `eg_v2`), Aidge** | 68.7 | 71 / 96 | 0.825 | 0.933 | 0.810 | **0.867** | – |
| edgeguard_v3 (`eg_v2`), TFLite | 68.7 | 73 / 96 | 0.836 | 0.951 | 0.815 | 0.877 | [−0.013, +0.037] |
| `eg_s`, Aidge | 133.1 | 74 / 96 | 0.852 | 0.946 | 0.836 | 0.888 | [−0.014, +0.056] |
| `eg_s`, TFLite | 133.1 | 79 / 96 | 0.878 | 0.958 | 0.852 | 0.902 | [+0.004, +0.070] |
| edgeguard_v2 (legacy) | 68.7 | 64 / 96 | 0.783 | 0.927 | 0.735 | 0.820 | [−0.092, −0.003] |
| edgeguard_coco (legacy) | 68.7 | 57 / 96 | 0.725 | 0.949 | 0.688 | 0.798 | [−0.121, −0.018] |

With the adaptive frame rate of the low-power firmware simulated
(`--adaptive`, 1 fps idle / 4 fps active): deployed (Aidge) F1 0.860, TFLite
`eg_v2` 0.874 (difference [−0.012, +0.039]), `eg_s` Aidge 0.887
([−0.006, +0.060]), `eg_s` TFLite 0.902 ([+0.014, +0.073]).

Reports: [`results/clips/replay_images_only.json`](../results/clips/replay_images_only.json),
[`replay_images_only_adaptive.json`](../results/clips/replay_images_only_adaptive.json),
[`replay_4fps.json`](../results/clips/replay_4fps.json).

Conclusions:

- The retrained model (`edgeguard_v3`) is significantly better than the two
  legacy models for counting.
- The Aidge and TFLite 8-bit versions of the same network give the same
  counting performance within the uncertainty of the 96 clips.
- `eg_s` is better, at twice the NNPA energy: by +0.02 F1 in its Aidge
  version (not significant at 95 %) and +0.035 in its TFLite version
  (significant).

### Replay validity check

On the 4 fps clips, the replay of the model that was on the board during the
recording agrees with the live
board counts on 70 % of the clips; the differences come from frames that the
board processed but that were not received by the PC. With all frames
received, the replay is expected to match the board exactly (checked on a
synthetic clip: 100 % agreement). The frame alignment between the recorded
images and the board detections was verified (offset 0, 80 % raw box
agreement).

The PC preview receives about 3 frames per second, so the replay of a 15 fps
clip uses a subset of the frames; the live result does not depend on it.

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
.venv-gpu/bin/python training/evaluate.py                            # still images, deployed Aidge model
uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite   # still images, TFLite route
uv run python tools/clip_report.py --clips dataset/clips/aidge_15fps --out results/clips/board_aidge_15fps.json  # live, final configuration
uv run python tools/clip_report.py --clips dataset/clips/aidge_4fps --out results/clips/board_aidge_4fps.json
uv run python tools/clip_report.py --clips dataset/clips/tflite_4fps --out results/clips/board_4fps.json
uv run python tools/clip_report.py --clips dataset/clips/tflite_8fps --out results/clips/board_8fps.json
.venv-gpu/bin/python tools/clip_replay.py --images-only              # replay comparison (TFLite and Aidge)
.venv-gpu/bin/python tools/clip_replay.py --images-only --adaptive   # with adaptive frame rate
```

`tools/clip_replay.py --model name=path.tflite:threshold` (or
`name=aidge:<run folder>:threshold`) adds any other 8-bit model to the
comparison. Aidge models need the GPU environment
(`.venv-gpu/bin/python tools/clip_replay.py ...`); with `uv run` they are
skipped. The replay validity check uses the model that was on the board during each
clip: the firmware prints it (`EG_MODEL name=... id=0x...`) at each counter
reset, i.e. at the start of every clip; clips recorded before this line existed
were all recorded with the TFLite model (`--recorded-with`). `tools/prune_clips.py` lists (and with `--delete`
removes) clips that are not annotated as done.
