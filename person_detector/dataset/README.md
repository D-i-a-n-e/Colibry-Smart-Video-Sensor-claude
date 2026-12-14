# COCO person dataset (160 x 128 grayscale, YOLO labels)

A 1000-image subset of COCO 2017 `train2017`, split into train/val, resized to
**160 x 128**, converted to grayscale, with YOLO-format person labels
(`class cx cy w h`, normalized, class `0` = person; empty `.txt` for
background images).

Only metadata is versioned. Images, labels and COCO annotations are
downloaded locally and ignored by Git.

```text
dataset/
├── coco_person_1000/
│   ├── manifest.csv            versioned — image_id, file_name, coco_url, size, category, split, person_box_count
│   ├── processed/              ignored — images/{train,val}, labels/{train,val}, raw_downloads/
│   └── review_excluded/        ignored — images removed after visual review
├── coco2017_annotations/       ignored — instances_train2017.json (download from cocodataset.org)
├── audit/                      versioned — review results (CSV)
└── scripts/
```

All scripts use paths relative to the **repository root**; run them from there.

## Build the dataset

| Order | Script | Result |
|---|---|---|
| 1 | `scripts/select_coco2017.py` | Seeded (42) selection → `coco_person_1000/manifest.csv` |
| 2 | `scripts/download_coco_parallel.py` *(optional)* | 8-thread download of the raw JPEGs into `processed/raw_downloads/` |
| 3 | `scripts/download_prepare_coco2017.py` | Downloads missing images (reuses `raw_downloads/`), writes 160x128 grayscale PNG + YOLO labels |
| 4 | `scripts/validate_coco_person_1000.py` | Checks image/label pairing, sizes, boxes, and that the review decisions are applied |

```bash
python3 person_detector/dataset/scripts/select_coco2017.py
python3 person_detector/dataset/scripts/download_prepare_coco2017.py
python3 person_detector/dataset/scripts/validate_coco_person_1000.py
```

## Audit and review

| Script | Output (in `audit/`) |
|---|---|
| `scripts/audit_empty_labels_by_split.py` | `corrected_empty_label_audit.csv` — images with zero COCO person annotations, checked against the correct split JSON |
| `scripts/review_empty_labels.py` | `empty_label_contact_sheet.jpg` (ignored) — contact sheet for visual review |
| `scripts/compare_manifest_labels.py` | `manifest_label_mismatches.csv` — manifest box count vs current label files |

Other versioned audit files:

- `review_decisions.csv` — manual decisions applied by the validator
  (`000000198635`, `000000454637`: keep empty label; `000000252203`: excluded from the active dataset).
- `source_split_audit.csv` — per-image destination split and person-box count.
