# Training a compact Colibry person detector

This training entry point produces a small, hardware-oriented grid detector for
the camera's QQVGA **160-pixel-wide × 120-pixel-high** grayscale input
(retargeted from 160 × 128 on 2026-11-16). It is not the
original YOLOv8 architecture. The original YOLO model can provide optional
training-only pseudo boxes, and should remain the accuracy reference.

> **Resolution note.** The trainer targets 160 × 120 (grid 30 × 40), but the
> COCO preparation scripts in `../dataset/scripts/` still write 160 × 128 images
> and the recovered `0x3F7B` artifact is 160 × 128 (grid 32 × 40). Prepare a
> 160 × 120 dataset before training, otherwise the image-size check fails.

## Input and labels

The processed dataset directory must contain:

```text
processed/
  images/
    train/
    val/
  labels/
    train/
    val/
```

Images must already be 160 × 120 pixels (width × height). They are converted
to grayscale and normalized to [0, 1]. Labels use standard YOLO text format:
`class_id center_x center_y width height`, normalized to [0, 1], with class
`0` representing a person. Include an empty `.txt` file for every image with
no person annotations so background images are retained during training.

Dataset images and model weights are not committed to GitHub. Pass the location
of your local processed dataset with `--dataset`.

## 1. Validate before training

Use the Python environment that has TensorFlow 2.18.x, `tf_keras`, NumPy, and
Pillow installed. From the repository root:

```bash
python person_detector/training/train_colibry_person_detector.py \
  --dataset /path/to/coco_person_hardneg/processed \
  --teacher-train-cache /path/to/yolo_teacher_train.json \
  --check-only
```

The teacher-cache argument is optional. When supplied, it must be a JSON array
whose entries contain `image`, `teacher_xyxy`, and `teacher_scores`; box
coordinates are normalized `[x1, y1, x2, y2]`. The cache IDs must match the
training image IDs exactly. The teacher adds a limited number of high-confidence
boxes only to images that already have ground-truth people. It never adds
pseudo people to a known-empty image. Validation does not use pseudo boxes.

Check the printed contract before training:

- Keras input: `(N, 120, 160, 1)` (height, width, channel order).
- Image dimensions: **160 wide × 120 high**.
- Grid output: `(N, 30, 40, 5)`.
- Known-empty image count and pseudo-label count.
- Ground-truth/label alignment and all image dimensions.

## 2. Train

After the validation check passes, run the same command without `--check-only`.
Optional flags include `--epochs`, `--batch-size`, `--learning-rate`,
`--min-person-height-px`, `--pseudo-confidence`, and `--output-dir`.

For example:

```bash
python person_detector/training/train_colibry_person_detector.py \
  --dataset /path/to/coco_person_hardneg/processed \
  --teacher-train-cache /path/to/yolo_teacher_train.json \
  --epochs 40 \
  --batch-size 8 \
  --output-dir runs/colibry_person_detector
```

The objectness loss averages positive-image loss separately from per-image
hard-negative loss. This is meant to avoid letting the proportion of empty
images drive the trivial near-constant-confidence solution seen in the prior
experiment. The residual model and revised loss are experimental; the change
does not guarantee improved accuracy.

The run writes the best weights, final weights, Keras model, epoch history, and
`training_report.json` to the output directory. The report uses a greedy
one-to-one box-match metric with IoU 0.50 and NMS IoU 0.50; it is **not COCO
mAP**. Compare precision, recall, and false positives with the original
YOLOv8n baseline before deciding whether to continue.

## 3. Compile and test separately

Training success does not prove that the graph compiles for NNPA or works on a
physical ColibryNPU board. First inspect the saved model with
`person_detector/compat/check_yolo_colibry_compat.py`, then follow the documented
compiler gate. Do not flash firmware until the inference runtime and output
decoder are ready.
