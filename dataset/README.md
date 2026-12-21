# Evaluation datasets

This folder contains the project's own test data. **It is used for evaluation
only**: no image or clip from this folder is used for training, model
selection, threshold selection or quantization calibration. Training uses
COCO 2017 (see [`docs/model.md`](../docs/model.md#3-training-data)).

## 1. Still images (`images/`, `labels/`)

111 photographs of people walking (3 outdoor locations, November 2026),
cropped to the camera format: **160 × 120 grayscale (QQVGA)**.

| Folder | Content |
|---|---|
| `images/` | 111 PNG images |
| `labels/` | one YOLO file per image: one line `0 cx cy w h` per person, coordinates normalised to [0, 1]; an empty file means no person |

| Statistic | Value |
|---|---|
| Images | 111 (11 without people) |
| People | 211 (0 to 4 per image) |

Annotation rules: every visible person has a box, including seated and
overlapping people; a person almost entirely outside the frame (only an arm or
a leg visible at the border) is not annotated. The true count of an image is
its number of boxes. File names are those of the original photographs.

Used by `training/evaluate.py` and `training/gpu/train.py` (test report only).

## 2. Board video clips (`clips/`)

Clips recorded with the board camera through `tools/live_web.py` and
annotated by hand with `tools/annotate_clip.py`. All people filmed consented
to the publication of the recordings.

The clips are grouped by recording configuration, **one sub-folder per model
and frame rate**: a result is only computed on clips recorded with the
configuration it describes.

| Sub-folder | Model on the board | Frame rate | Clips | Annotated crossings |
|---|---|---|---|---|
| `clips/tflite_8fps/` | edgeguard_v3, TFLite bitstream (ID 0x9246) | 8 fps | 40 | 87 |
| `clips/tflite_4fps/` | edgeguard_v3, TFLite bitstream (ID 0x9246) | 4 fps | 52 | 90 |
| `clips/aidge_4fps/` | edgeguard_v3, Aidge bitstream (ID 0x4934, deployed) | 4 fps | 51 | 94 |
| `clips/aidge_15fps/` | edgeguard_v3, Aidge bitstream (deployed), final frame rate | 15 fps | 100 | 159 |
| **Total** | | | **243** | **430** |

Scenarios: single walkers, people one after another, people crossing each
other, fast walking, carried objects, empty scenes. Since 2026-12-18 each
clip's UART log names the model (`EG_MODEL name=...`; the `id=` printed in
run mode before 2026-12-21 is not reliable: the firmware read it without NNPA
memory access, e.g. 0x545d or 0xc006 for the 0x4934 bitstream); the frame
rate is in its `EG_FPS_SET` / `EG_CFG ... fps=` lines.

Each clip folder `<sub-folder>/<place>_<YYYYMMDD>_<HHMMSS>/` contains:

| File | Content |
|---|---|
| `frames/NNNNNN.png` | 160 × 120 frames received through the probe preview (a subset of the frames processed by the board) |
| `frames.jsonl` | one line per saved frame: PC timestamp, board frame number, file name, mean level |
| `dets.jsonl` | one line per board frame: detections (boxes, scores), visible people, `in` / `out` counters |
| `uart.jsonl` | raw UART log of the board during the clip |
| `clip.jsonl`, `phases.jsonl` | start/stop events, counter reset, settings |
| `truth.json` | ground truth: list of crossings (frame, time, direction), `in` / `out` totals, `done` flag |

Direction convention: **in** = the person moves towards the left of the image
(firmware `EG_COUNT_INVERT 1`); the event is placed at the frame where the
body centre crosses the line (x = 80 px).

Used by `tools/clip_report.py` (live board counts) and `tools/clip_replay.py`
(model comparison by replay); pass `--clips dataset/clips/<sub-folder>` to
score one configuration (default: all clips). New clips go to
`clips/aidge_15fps/` (`tools/live_web.py --clips-subset NAME` to change it). Protocol and results:
[`docs/evaluation.md`](../docs/evaluation.md#2-board-video-clips-ground-truth).
