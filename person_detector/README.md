# Person detector (bounding-box track)

Compact grayscale grid detector intended to output person bounding boxes
(5 values per grid cell: objectness, x, y, w, h). This was the project's first line of work (Phase 1, October–November
2026). It is not yet running on the board with live camera input.

```text
person_detector/
├── dataset/                 COCO-2017 "person 1000" subset: manifest, preparation & audit scripts, audit CSVs
├── training/                train_colibry_person_detector.py (training entry point) + guide
├── compat/                  YOLO/ONNX/TFLite candidate inspector + compiler gate (configured by JSON)
├── compiler_smoke/          Untrained detector-shaped models used to test the NNPA compiler + results
├── models/                  The one compiled NNPA kept in Git (see its README for provenance)
└── yolo_layer4_reference/   YOLOv8n layer-4 truncation + ONNX vs board feature-map comparison
```

Board access scripts (SPIS/JTAG, NNPA output readback, feature-map dump) are
in [`tools/board/`](../tools/board/README.md).

## Input resolution

| Component | Resolution (W × H) | Grid |
|---|---|---|
| Recovered INT8 artifact `0x3F7B`, COCO dataset scripts, `compat/yolo_colibry_check.json` | 160 × 128 | 32 × 40 |
| `training/train_colibry_person_detector.py` (retargeted 2026-11-16 to the camera's QQVGA) | 160 × 120 | 30 × 40 |

The dataset scripts have not been updated to 160 × 120 yet.

## Pipeline

```text
COCO 2017 annotations ─► dataset/scripts/select_coco2017.py ─► manifest.csv (1000 images)
                      ─► download_prepare_coco2017.py ─► processed/{images,labels}/{train,val} (YOLO txt)
                      ─► audit + validate_coco_person_1000.py
                      ─► training/train_colibry_person_detector.py ─► Keras model + training_report.json
                      ─► INT8 TFLite ─► compat/check_yolo_colibry_compat.py --run-compiler ─► .nnpa
```

## Status

- **Recovered detector:** the original 35,280-byte INT8 TFLite grid detector was recovered and inspected.
  Input `[1,128,160,1]` INT8 (scale 1/255, zero-point −128); output `[1,32,40,5]` INT8
  (scale 0.058669433, zero-point 87).
- **Reproducible compilation:** Colibry NPU compiler 0.2.1 reproduced the historical 14,224-byte NNPA
  byte-for-byte (model ID `0x3F7B`, SHA-256 `fe9897ff…be9fd2`, 1,078,012 cycles, 17,373,440 MACs,
  estimated 58.3 µJ/inference).
- **Flash:** the historical deployment recipe targets sector 2 (`0x20000`); its current content has not
  been re-verified because PyFtdi fails on the FTDI USB string descriptors.
- **Not demonstrated:** detection accuracy, inference on live camera frames, output dequantization and
  grid decoding on the board.

Full audit: [docs/hardware/detector_artifact_and_flash_audit_2026-11-15.md](../docs/hardware/detector_artifact_and_flash_audit_2026-11-15.md).

## Next milestones

1. Resolve PyFtdi USB descriptor/permission access without changing flash.
2. Read flash sector `0x20000` read-only and compare it with the known backup/replacement hashes.
3. Confirm the active firmware's NNPA model configuration and runtime input/output sizes.
4. Establish the camera/ISP configuration that delivers the 160 x 128 grayscale input
   (the SDK selects QVGA for 160 x 128; QQVGA only up to 160 x 120).
5. Run controlled board inference; validate output dequantization and grid decoding against host TFLite.
6. Demonstrate person and empty-scene tests with live camera frames.
