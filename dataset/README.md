# Own outdoor dataset (160x120 grayscale)

| Archive | Status | Used by |
|---|---|---|
| `OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip` | **Current** training dataset (111 unique frames, 4 classes) | `training/train_own_count_cnn.py` (default) |
| `OWN_Dataset_160x120_Grayscale_processed_only.zip` | Historical 71-image, 3-class set | `firmware/batch_inference` (default, 71-image board audit) |

All images are 160x120 8-bit grayscale PNG (mode L, Pillow Lanczos resize from the original photos).

## Current archive — deduplicated 71 + 111 walking scenes (2026-11-21)

The source collections contained 182 records: 71 legacy processed images and
111 newer timestamped outdoor photos. Exact pixel comparison after 160x120
grayscale normalization showed that **every legacy image duplicates an image
already present in the newer collection** (the 71 legacy frames contain only
three distinct pixel patterns). The deduplicated union therefore contains
**111 unique frames**. The newer timestamped frames are retained because they
preserve scene order; the 71 removed legacy entries are mapped in
`duplicates_removed.csv`.

| Visible people | Unique images | Training handling |
|---|---:|---|
| 0 | 1 | Kept in `0_person/`, skipped by the 4-output model |
| 1 | 13 | Included |
| 2 | 58 | Included |
| 3 | 25 | Included |
| 4 | 14 | Included |
| **Total** | **111** | **110 training examples** |

Archive contents: `0_person/` … `4_person/`, `manifest.csv`,
`scene_directions.csv`, `scene_summary.csv`, `duplicates_removed.csv`,
`source_reconciliation.csv`, `README.md`.

### Naming convention

`{count}_person/I{count}_{scene}_{frame}.png` — e.g. `2_person/I2_001_003.png`
= two visible people, scene 001, third frame of the scene. Frame numbers
increase across **all** class folders of a scene.

- 14 scenes, derived from the source WhatsApp timestamps; each keeps its real
  length (1–15 frames, not padded).
- Within a timestamp group, files are ordered by numeric collision suffix
  (base, `(1)`, `(2)`, …): reproducible, but not a proof of sub-second chronology.
- The four-person frames come from six source-time groups and include
  near-consecutive frames: they are not 14 independent scenes.

### Direction metadata

`scene_directions.csv` (copied into each manifest row) gives one entry/exit
record per scene:

- Six longer reviewed scenes (15.08.18–15.08.23): entry and exit `LEFT_AND_RIGHT`, movement `BIDIRECTIONAL`.
- Eight shorter scenes: `UNKNOWN` (stills do not establish a reliable path).

These are scene-level observations only: no persistent person IDs, no
bounding boxes, no per-person trajectories.

## Historical archive — 71 images, 3 classes (2026-11-16)

| Class | Images |
|---|---:|
| 1_person | 59 |
| 2_person | 8 |
| 3_person | 4 |

Three zero-person originals were left pending and are not included. All four
3-person images come from one source group. This archive was used to train
the 3-class model currently embedded in the board firmware and for the
71-image board audit. It is superseded as a training set.

## Superseded intermediate archives (not in the repository)

- `OWN_Dataset_160x120_Grayscale_additional_111_4class.zip` — the 111 new photos alone (now included in the current archive).
- `OWN_Dataset_182_Scene_Frames_160x120.zip` — 71 + 111 without deduplication; contains exact duplicates and **must not** be used.

## Collection rules

- Keep near-identical frames and frames of the same scene in the same split
  (the trainer uses a scene-held-out split).
- Obtain appropriate consent before publishing identifiable people's photographs in a public repository.
