# Task 2 — Very small CNN with two trainable layers

The deliverable for this task is the **person-count CNN** in
[`person_count/`](../../person_count/README.md): input 40x30x1, `Conv2D(4, 3x3, ReLU)` → Flatten → `Dense`,
trained on the team's dataset and run on the Colibry NNPA (SRAM board test, 2026-11-18).

This folder keeps the **earlier binary prototype** (`person` / `no_person`)
used to learn the training → TFLite export flow.

## Architecture

| Stage | Operation | Configuration |
|---|---|---|
| Input | Grayscale image | 32 × 32 × 1 |
| Preprocessing | Rescaling 1/255 | not trainable |
| Trainable layer 1 | Conv2D | 4 filters, 3 × 3, ReLU |
| Shape operation | Flatten | not trainable |
| Trainable layer 2 | Dense | 1 output, sigmoid (≥ 0.5 → `person`) |

Trainable parameters: 4,137. `simple_cnn.py` checks that the only trainable
layers are Conv2D and Dense (`tests/test_two_layer_cnn.py` too).

## Files

| File | Role |
|---|---|
| `train_demo.py` | Two-image smoke demo on `demo_images/` (60 epochs) |
| `simple_cnn.py` | Train/evaluate on a real `train/` + `validation/` dataset, export, or `--predict` one image |
| `demo_images/` | `person/000000016730.png`, `no_person/000000000459.png` (COCO) |
| `model/` | `simple_person_cnn.keras` / `.tflite` produced by the two-image demo |

## Run

```bash
python3 -m pip install tensorflow==2.18.1 numpy pillow

# Two-image demo (pipeline check only)
python3 professor_tasks/task2_two_layer_cnn/train_demo.py
python3 professor_tasks/task2_two_layer_cnn/simple_cnn.py --predict professor_tasks/task2_two_layer_cnn/demo_images/person/000000016730.png
python3 professor_tasks/task2_two_layer_cnn/simple_cnn.py --predict professor_tasks/task2_two_layer_cnn/demo_images/no_person/000000000459.png

# Real training (dataset/{train,validation}/{person,no_person}/, not versioned)
python3 professor_tasks/task2_two_layer_cnn/simple_cnn.py --epochs 5 --data-dir /path/to/dataset
```

## Demo result

| Image | Expected | Prediction | Person probability |
|---|---|---|---|
| 000000016730.png | person | person | 0.8567 |
| 000000000459.png | no_person | no_person | 0.1814 |

The model was trained and tested on the same two images: this demonstrates
the pipeline, not generalization. The binary prototype does not produce
bounding boxes and its compatibility with the Colibry compiler was not tested.
