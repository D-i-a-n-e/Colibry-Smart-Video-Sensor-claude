# Reorganization notes (2026-12)

This repository is a cleaned-up copy of
[dnagaraju271/Colibry-Smart-Video-Sensor](https://github.com/dnagaraju271/Colibry-Smart-Video-Sensor)
at commit `50de541` (branch `main`, identical to the team's ZIP export).
Project decisions, code behaviour and recorded results are unchanged; only the
layout, the documentation and the file selection were reworked.
The full history, other branches and every removed file remain available in
that repository.

## Code changes beyond moving files

- Paths updated to the new layout (training defaults, Makefile dataset path,
  dataset-script paths, compiler-smoke output dir, compatibility-checker config path, test imports).
- `tools/board/dump_nnpa_featuremap.py` = former `run_nnpa_packed_input_inference.py`,
  which was `dump_nnpa_featuremap.py` plus the `--skip-output-read` option.
- `professor_tasks/task2_two_layer_cnn/`: the two copies of the binary CNN were merged; outputs
  are named `simple_person_cnn.*` so `--predict` works after `train_demo.py`; default dataset dir is `./dataset`.
- `tests/test_colibry_person_training_contract.py` expected 160 x 128, but the trainer had been
  retargeted to 160 x 120 (commit `d651562`) and the test was failing; the test now checks the code's 160 x 120 / 30 x 40 grid.
- CI workflow renamed to `tests.yml`, runs on `main` and pull requests.

## Old path → new path

| Old | New |
|---|---|
| `.github/workflows/yolo-compat-check.yml` | `.github/workflows/tests.yml` |
| `.gitignore` | .gitignore (rewritten for the new layout) |
| `README.md` | README.md (rewritten; detector and board sections moved to person_detector/ and tools/board/) |
| `configs/yolo_colibry_check.json` | `person_detector/compat/yolo_colibry_check.json` |
| `dataset/coco_person_1000/manifest.csv` | `person_detector/dataset/coco_person_1000/manifest.csv` |
| `datasets/mobile_160x120/OWN_Dataset_160x120_Grayscale_processed_only.zip` | `person_count/dataset/OWN_Dataset_160x120_Grayscale_processed_only.zip` |
| `datasets/mobile_160x120/OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip` | `person_count/dataset/OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip` |
| `datasets/mobile_160x120/README_71plus111.md` | `person_count/dataset/README.md` |
| `docs/COLIBRY_PERSON_TRAINING.md` | `person_detector/training/README.md` |
| `docs/DETECTOR_ARTIFACT_RECOVERY_2026-11-15.md` | `docs/hardware/detector_artifact_and_flash_audit_2026-11-15.md` |
| `docs/DEVELOPMENT_PROGRESS.md` | README.md + person_detector/README.md (merged) |
| `docs/YOLO_COLIBRY_COMPATIBILITY.md` | `person_detector/compat/README.md` |
| `docs/reference/ASYGN_Challenge_Mission_Book_Phase_2_2026-11-05.md` | `docs/reference/ASYGN_Challenge_Mission_Book_Phase_2_2026-11-05.md` |
| `docs/reference/ASYGN_Mission_Book_Phase_1_2026-10-08.md` | `docs/reference/ASYGN_Mission_Book_Phase_1_2026-10-08.md` |
| `docs/reference/ColibryNPU_EvaluationKit_User_Manual_v0.3.md` | `docs/reference/ColibryNPU_EvaluationKit_User_Manual_v0.3.md` |
| `docs/reference/ColibryNPU_Product_Specification_v1.0.md` | `docs/reference/ColibryNPU_Product_Specification_v1.0.md` |
| `docs/reference/README.md` | `docs/reference/README.md` |
| `experiments/professor_demo/README.md` | `professor_tasks/README.md` |
| `experiments/professor_demo/task1_c_blinker/Makefile` | `professor_tasks/task1_led_blinker/Makefile` |
| `experiments/professor_demo/task1_c_blinker/README.md` | `professor_tasks/task1_led_blinker/README.md` |
| `experiments/professor_demo/task1_c_blinker/main.c` | `professor_tasks/task1_led_blinker/main.c` |
| `experiments/professor_demo/task2_simple_cnn/README.md` | `professor_tasks/task2_two_layer_cnn/README.md` |
| `experiments/professor_demo/task2_simple_cnn/simple_cnn.py` | `professor_tasks/task2_two_layer_cnn/simple_cnn.py` |
| `experiments/professor_demo/task2_simple_cnn/test_simple_cnn.py` | `tests/test_two_layer_cnn.py` |
| `experiments/professor_demo/task3_dataset/README.md` | `professor_tasks/task3_dataset/README.md` |
| `models/compiled/colibry_person_detector_int8.tflite.nnpa` | `person_detector/models/colibry_person_detector_int8.tflite.nnpa` |
| `probe_jtag_idcode.py` | tools/board/probe_jtag_idcode.py (root copy was an older duplicate) |
| `projects/own_dataset_person_count_cnn/README.md` | `person_count/README.md` |
| `projects/own_dataset_person_count_cnn/board_firmware/.gitignore` | (covered by root .gitignore) |
| `projects/own_dataset_person_count_cnn/board_firmware/Makefile` | `person_count/firmware/batch_inference/Makefile` |
| `projects/own_dataset_person_count_cnn/board_firmware/README.md` | `person_count/firmware/batch_inference/README.md` |
| `projects/own_dataset_person_count_cnn/board_firmware/generate_board_data.py` | `person_count/firmware/batch_inference/generate_board_data.py` |
| `projects/own_dataset_person_count_cnn/board_firmware/main.c` | `person_count/firmware/batch_inference/main.c` |
| `projects/own_dataset_person_count_cnn/board_firmware/summarize_batch_results.py` | `person_count/firmware/batch_inference/summarize_batch_results.py` |
| `projects/own_dataset_person_count_cnn/camera_live_test/Makefile` | `person_count/firmware/camera_live/Makefile` |
| `projects/own_dataset_person_count_cnn/camera_live_test/README.md` | `person_count/firmware/camera_live/README.md` |
| `projects/own_dataset_person_count_cnn/camera_live_test/decode_frame_log.py` | `person_count/firmware/camera_live/decode_frame_log.py` |
| `projects/own_dataset_person_count_cnn/camera_live_test/docs/README.md` | `docs/hardware/README.md` |
| `projects/own_dataset_person_count_cnn/camera_live_test/docs/capture-investigation-2026-11-18.md` | `docs/hardware/camera_capture_investigation_2026-11-18.md` |
| `projects/own_dataset_person_count_cnn/camera_live_test/docs/continuous-camera-fps-tests-2026-11-20.md` | `docs/hardware/camera_fps_tests_2026-11-20.md` |
| `projects/own_dataset_person_count_cnn/camera_live_test/docs/isp-register-reference.md` | `docs/hardware/isp_register_reference.md` |
| `projects/own_dataset_person_count_cnn/camera_live_test/generate_nnpa_header.py` | `person_count/firmware/camera_live/generate_nnpa_header.py` |
| `projects/own_dataset_person_count_cnn/camera_live_test/main.c` | `person_count/firmware/camera_live/main.c` |
| `projects/own_dataset_person_count_cnn/camera_probe/Makefile` | `person_count/firmware/camera_probe/Makefile` |
| `projects/own_dataset_person_count_cnn/camera_probe/README.md` | `person_count/firmware/camera_probe/README.md` |
| `projects/own_dataset_person_count_cnn/camera_probe/main.c` | `person_count/firmware/camera_probe/main.c` |
| `projects/own_dataset_person_count_cnn/model_export/README.md` | `person_count/MODEL_ARTIFACTS.md` |
| `projects/own_dataset_person_count_cnn/training/README.md` | `person_count/training/README.md` |
| `projects/own_dataset_person_count_cnn/training/export_legacy_keras_for_colibry.py` | `person_count/training/export_legacy_keras_for_colibry.py` |
| `projects/own_dataset_person_count_cnn/training/train_own_count_cnn.py` | `person_count/training/train_own_count_cnn.py` |
| `rebuild_yolo_layer4.py` | `person_detector/yolo_layer4_reference/rebuild_yolo_layer4.py` |
| `requirements.txt` | `requirements.txt` |
| `scripts/board/check_nnpa_output_read_modes.py` | `tools/board/check_nnpa_output_read_modes.py` |
| `scripts/board/compare_nnpa_featuremap.py` | `person_detector/yolo_layer4_reference/compare_nnpa_featuremap.py` |
| `scripts/board/dump_nnpa_featuremap.py` | tools/board/dump_nnpa_featuremap.py (merged: run_nnpa_packed_input_inference.py is the same script plus --skip-output-read) |
| `scripts/board/probe_jtag_idcode.py` | `tools/board/probe_jtag_idcode.py` |
| `scripts/board/probe_nnpa_spis.py` | `tools/board/probe_nnpa_spis.py` |
| `scripts/board/read_flash_sector_jtag_cache_safe.py` | `tools/board/read_flash_sector_jtag_cache_safe.py` |
| `scripts/board/read_nnpa_output_chunk.py` | `tools/board/read_nnpa_output_chunk.py` |
| `scripts/board/read_nnpa_output_window.py` | `tools/board/read_nnpa_output_window.py` |
| `scripts/board/run_nnpa_packed_input_inference.py` | `tools/board/dump_nnpa_featuremap.py` |
| `scripts/dataset/audit_empty_labels_by_split.py` | `person_detector/dataset/scripts/audit_empty_labels_by_split.py` |
| `scripts/dataset/compare_manifest_labels.py` | `person_detector/dataset/scripts/compare_manifest_labels.py` |
| `scripts/dataset/download_coco_parallel.py` | `person_detector/dataset/scripts/download_coco_parallel.py` |
| `scripts/dataset/download_prepare_coco2017.py` | `person_detector/dataset/scripts/download_prepare_coco2017.py` |
| `scripts/dataset/review_empty_labels.py` | `person_detector/dataset/scripts/review_empty_labels.py` |
| `scripts/dataset/select_coco2017.py` | `person_detector/dataset/scripts/select_coco2017.py` |
| `scripts/dataset/validate_coco_person_1000.py` | `person_detector/dataset/scripts/validate_coco_person_1000.py` |
| `scripts/model/check_yolo_colibry_compat.py` | `person_detector/compat/check_yolo_colibry_compat.py` |
| `scripts/model/create_dense_detector_smoke.py` | `person_detector/compiler_smoke/create_dense_detector_smoke.py` |
| `scripts/model/create_tiny_detector_smoke.py` | `person_detector/compiler_smoke/create_tiny_detector_smoke.py` |
| `scripts/model/train_colibry_person_detector.py` | `person_detector/training/train_colibry_person_detector.py` |
| `simple_person_cnn/CNN_EXPERIMENT_REPORT.md` | `professor_tasks/task2_two_layer_cnn/README.md` |
| `simple_person_cnn/DEMO_GUIDE.md` | `professor_tasks/task2_two_layer_cnn/README.md` |
| `simple_person_cnn/README.md` | `professor_tasks/task2_two_layer_cnn/README.md` |
| `simple_person_cnn/demo_dataset/train/no_person/000000000459.png` | `professor_tasks/task2_two_layer_cnn/demo_images/no_person/000000000459.png` |
| `simple_person_cnn/demo_dataset/train/person/000000016730.png` | `professor_tasks/task2_two_layer_cnn/demo_images/person/000000016730.png` |
| `simple_person_cnn/model/simple_person_cnn.keras` | `professor_tasks/task2_two_layer_cnn/model/simple_person_cnn.keras` |
| `simple_person_cnn/model/simple_person_cnn.tflite` | `professor_tasks/task2_two_layer_cnn/model/simple_person_cnn.tflite` |
| `simple_person_cnn/train_demo.py` | `professor_tasks/task2_two_layer_cnn/train_demo.py` |
| `tests/compiler_smoke/DENSE_DETECTOR_BASELINE_TEST.md` | person_detector/compiler_smoke/README.md (4 reports merged) |
| `tests/compiler_smoke/DETECTOR_BASELINE_TEST.md` | person_detector/compiler_smoke/README.md (4 reports merged) |
| `tests/compiler_smoke/REFERENCE_MODEL_TEST.md` | person_detector/compiler_smoke/README.md (4 reports merged) |
| `tests/compiler_smoke/SYNTHETIC_MODEL_TEST.md` | person_detector/compiler_smoke/README.md (4 reports merged) |
| `tests/empty_label_audit/corrected_empty_label_audit.csv` | `person_detector/dataset/audit/corrected_empty_label_audit.csv` |
| `tests/empty_label_audit/manifest_label_mismatches.csv` | `person_detector/dataset/audit/manifest_label_mismatches.csv` |
| `tests/empty_label_audit/review_decisions.csv` | `person_detector/dataset/audit/review_decisions.csv` |
| `tests/empty_label_audit/source_split_audit.csv` | `person_detector/dataset/audit/source_split_audit.csv` |
| `tests/test_colibry_person_training_contract.py` | tests/test_colibry_person_training_contract.py (updated to the 160x120 trainer) |
| `tests/test_yolo_colibry_compat.py` | `tests/test_yolo_colibry_compat.py` |
| `third_party/asygn-sdk-camera-pipeline/LICENSE.txt` | `third_party/asygn_sdk_reference/LICENSE.txt` |
| `third_party/asygn-sdk-camera-pipeline/README.md` | `third_party/asygn_sdk_reference/README.md` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/CAMIF/includes/camif_driver.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/CAMIF/includes/camif_driver.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/CAMIF/includes/camif_hal.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/CAMIF/includes/camif_hal.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/CAMIF/includes/camif_mmap.h` | `third_party/asygn_sdk_reference/colibry_drivers/CAMIF/includes/camif_mmap.h` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/CAMIF/src/camif_driver.cpp` | `third_party/asygn_sdk_reference/colibry_drivers/CAMIF/src/camif_driver.cpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/DMA/includes/dma_driver.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/DMA/includes/dma_driver.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/DMA/includes/dma_hal.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/DMA/includes/dma_hal.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/DMA/includes/dma_mmap.h` | `third_party/asygn_sdk_reference/colibry_drivers/DMA/includes/dma_mmap.h` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/DMA/src/dma_driver.cpp` | `third_party/asygn_sdk_reference/colibry_drivers/DMA/src/dma_driver.cpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/ISP/includes/isp_driver.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/ISP/includes/isp_driver.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/ISP/includes/isp_hal.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/ISP/includes/isp_hal.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/ISP/includes/isp_mmap.h` | `third_party/asygn_sdk_reference/colibry_drivers/ISP/includes/isp_mmap.h` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/ISP/src/isp_driver.cpp` | `third_party/asygn_sdk_reference/colibry_drivers/ISP/src/isp_driver.cpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/NNPA/includes/nnpa_driver.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/NNPA/includes/nnpa_driver.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/NNPA/includes/nnpa_hal.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/NNPA/includes/nnpa_hal.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/NNPA/includes/nnpa_mmap.h` | `third_party/asygn_sdk_reference/colibry_drivers/NNPA/includes/nnpa_mmap.h` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/NNPA/src/nnpa_driver.cpp` | `third_party/asygn_sdk_reference/colibry_drivers/NNPA/src/nnpa_driver.cpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/SCU/includes/scu_driver.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/SCU/includes/scu_driver.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/SCU/includes/scu_hal.hpp` | `third_party/asygn_sdk_reference/colibry_drivers/SCU/includes/scu_hal.hpp` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/SCU/includes/scu_mmap.h` | `third_party/asygn_sdk_reference/colibry_drivers/SCU/includes/scu_mmap.h` |
| `third_party/asygn-sdk-camera-pipeline/colibry_drivers/SCU/src/scu_driver.cpp` | `third_party/asygn_sdk_reference/colibry_drivers/SCU/src/scu_driver.cpp` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/BOARDS/colibry_board.cpp` | `third_party/asygn_sdk_reference/components_drivers/BOARDS/colibry_board.cpp` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/BOARDS/colibry_board.hpp` | `third_party/asygn_sdk_reference/components_drivers/BOARDS/colibry_board.hpp` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/EIS316/eis316.cpp` | `third_party/asygn_sdk_reference/components_drivers/EIS316/eis316.cpp` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/EIS316/eis316.h` | `third_party/asygn_sdk_reference/components_drivers/EIS316/eis316.h` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/HM0360/hm0360.cpp` | `third_party/asygn_sdk_reference/components_drivers/HM0360/hm0360.cpp` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/HM0360/hm0360.h` | `third_party/asygn_sdk_reference/components_drivers/HM0360/hm0360.h` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/HM0360/hm0360_regs.h` | `third_party/asygn_sdk_reference/components_drivers/HM0360/hm0360_regs.h` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/PAG7920LT/pag7920lt.cpp` | `third_party/asygn_sdk_reference/components_drivers/PAG7920LT/pag7920lt.cpp` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/PAG7920LT/pag7920lt.h` | `third_party/asygn_sdk_reference/components_drivers/PAG7920LT/pag7920lt.h` |
| `third_party/asygn-sdk-camera-pipeline/components_drivers/PAG7920LT/pag7920lt_regs.h` | `third_party/asygn_sdk_reference/components_drivers/PAG7920LT/pag7920lt_regs.h` |
| `third_party/asygn-sdk-camera-pipeline/examples/30_mlperf_vww/Makefile` | `third_party/asygn_sdk_reference/examples/30_mlperf_vww/Makefile` |
| `third_party/asygn-sdk-camera-pipeline/examples/30_mlperf_vww/main.c` | `third_party/asygn_sdk_reference/examples/30_mlperf_vww/main.c` |
| `third_party/asygn-sdk-examples/40_video_numbers_ble/main.c` | `third_party/asygn_sdk_reference/examples/40_video_numbers_ble/main.c` |
| `third_party/asygn-sdk-examples/50_person_detector/main.c` | `third_party/asygn_sdk_reference/examples/50_person_detector/main.c` |
| `third_party/asygn-sdk-examples/LICENSE.txt` | `third_party/asygn_sdk_reference/LICENSE.txt` |
| `third_party/asygn-sdk-examples/README.md` | `third_party/asygn_sdk_reference/README.md` |

## Removed files

| Old path | Reason |
|---|---|
| `experiments/professor_demo/task3_dataset/images/train/no_person/.gitkeep` | .gitkeep placeholders of an empty dataset (task 3 is the person_count dataset) |
| `experiments/professor_demo/task3_dataset/images/train/person/.gitkeep` | .gitkeep placeholders of an empty dataset (task 3 is the person_count dataset) |
| `experiments/professor_demo/task3_dataset/images/validation/no_person/.gitkeep` | .gitkeep placeholders of an empty dataset (task 3 is the person_count dataset) |
| `experiments/professor_demo/task3_dataset/images/validation/person/.gitkeep` | .gitkeep placeholders of an empty dataset (task 3 is the person_count dataset) |
| `projects/own_dataset_person_count_cnn/training/reorganize_combined_scene_dataset.py` | Builds the superseded 182-entry archive (with duplicates); its inputs are not in the repository |
| `scripts/dataset/analyze_person_sizes.py` | Early COCO128 learning demo |
| `scripts/dataset/audit_all_empty_labels.py` | Superseded by audit_empty_labels_by_split.py (wrong split JSON) |
| `scripts/dataset/audit_coco2017.py` | One-off COCO statistics |
| `scripts/dataset/augment_corridor_dataset.py` | Undocumented corridor_people dataset; data never committed |
| `scripts/dataset/image_basics.py` | OpenCV tutorial script |
| `scripts/dataset/make_audit_gallery.py` | One-off visual gallery (generated output, ignored) |
| `scripts/dataset/prepare_coco128.py` | Early COCO128 learning demo |
| `scripts/dataset/prepare_coco8.py` | Early COCO8 learning demo |
| `scripts/dataset/preprocess_corridor_dataset.py` | Undocumented corridor_people dataset; data never committed |
| `scripts/dataset/split_corridor_dataset.py` | Undocumented corridor_people dataset; data never committed |
| `scripts/dataset/verify_corridor_dataset.py` | Undocumented corridor_people dataset; data never committed |
| `scripts/dataset/visualize_labels.py` | Early COCO128 learning demo |
| `scripts/model/` — 89 files (list below) | Exploratory detector experiment (overfit/diagnose/sweep/evaluate/variant trainers, single-slot, dense, deeper, CenterNet, MobileNet QAT, teacher distillation). Not referenced by any documentation; the documented training entry point is `person_detector/training/train_colibry_person_detector.py` |
| `simple_person_cnn/audit_images.py` | Contact-sheet generators for the binary prototype |
| `simple_person_cnn/audit_images_readable.py` | Contact-sheet generators for the binary prototype |
| `simple_person_cnn/dataset/train/no_person/.gitkeep` | .gitkeep placeholders of an empty dataset |
| `simple_person_cnn/dataset/train/person/.gitkeep` | .gitkeep placeholders of an empty dataset |
| `simple_person_cnn/dataset/validation/no_person/.gitkeep` | .gitkeep placeholders of an empty dataset |
| `simple_person_cnn/dataset/validation/person/.gitkeep` | .gitkeep placeholders of an empty dataset |
| `simple_person_cnn/dataset_audit/contact_sheet_01.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_02.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_03.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_04.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_05.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_06.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_07.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_08.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_09.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_10.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_11.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit/contact_sheet_12.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_01.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_02.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_03.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_04.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_05.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_06.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_07.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_08.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_09.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_10.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_11.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_12.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_13.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_14.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_15.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_16.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_17.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_18.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_19.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_20.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_21.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_22.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_23.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_24.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_25.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_26.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_27.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_28.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_29.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/dataset_audit_readable/contact_sheet_30.jpg` | Generated contact sheets (≈14.5 MB) |
| `simple_person_cnn/simple_cnn.py` | Duplicate of the task 2 script (kept one copy) |
| `simple_person_cnn/test_images/no_person/000000000459.png` | Exact duplicates of demo_dataset images |
| `simple_person_cnn/test_images/person/000000016730.png` | Exact duplicates of demo_dataset images |
| `tests/empty_label_audit/empty_label_audit.csv` | Output of the superseded audit; replaced by corrected_empty_label_audit.csv |

### Removed `scripts/model/` files

`_auto_diag_hardneg_expanded.py`, `_auto_diag_wide_expanded.py`, `_auto_eval_hardneg_expanded.py`, `_auto_eval_wide_expanded.py`, `_auto_sweep_hardneg_expanded.py`, `_auto_sweep_wide_expanded.py`, `_auto_train_hardneg_expanded.py`, `_auto_train_wide_expanded.py`, `_auto_visualize_hardneg_expanded.py`, `_auto_visualize_wide_expanded.py`, `_auto_wide_model.py`, `audit_grid_targets.py`, `audit_visible_person_sizes.py`, `benchmark_pretrained_teacher.py`, `build_mobilenet_npu_smoke.py`, `check_colibry_qat_compatibility.py`, `check_target_encoding.py`, `compare_float_int8_validation.py`, `compare_train_val.py`, `compile_qat_colibry_compat.py`, `create_deeper_detector.py`, `create_diverse_subset.py`, `create_diverse_subset_v2.py`, `create_visible_160_subset.py`, `diagnose_confidence.py`, `diagnose_diverse_160_thresholds.py`, `diagnose_fresh_scores.py`, `diagnose_gradients.py`, `diagnose_loss_components.py`, `diagnose_mobilenet_deeper.py`, `diagnose_mobilenet_int8_quantization.py`, `diagnose_model_collapse.py`, `diagnose_single_slot.py`, `diagnose_single_slot_gradients.py`, `diagnose_slot_usage.py`, `diagnose_validation.py`, `evaluate_deeper_detector.py`, `evaluate_dense_detector.py`, `evaluate_diverse_160_giou.py`, `evaluate_fresh_coco_24px.py`, `evaluate_fresh_coco_focal_24px.py`, `evaluate_fresh_coco_hardneg_24px.py`, `evaluate_mobilenet_int8.py`, `evaluate_mobilenet_int8_per_channel.py`, `evaluate_mobilenet_int8_recalibrated.py`, `evaluate_single_slot_detector.py`, `evaluate_teacher_on_fresh_val.py`, `evaluate_visible_24px.py`, `export_mobilenet_colibry_qat.py`, `grid_target_utils.py`, `make_mobilenet_calibration.py`, `overfit_debug.py`, `overfit_deeper_debug.py`, `overfit_diverse_16_giou.py`, `overfit_diverse_4_giou.py`, `overfit_easy_4_giou.py`, `overfit_easy_4_objectness.py`, `overfit_localization_debug.py`, `overfit_single_slot_balanced.py`, `overfit_single_slot_debug.py`, `prepare_fresh_coco_person.py`, `run_centernet_24px_pipeline.py`, `run_person_detector_pipeline.py`, `run_wider_person_detector_pipeline.py`, `sweep_centernet_low_thresholds.py`, `sweep_fresh_confidence.py`, `test_encoder_decoder.py`, `test_local_peak_decoder.py`, `train_deeper_detector.py`, `train_dense_detector.py`, `train_diverse_160_giou.py`, `train_diverse_160_objectness.py`, `train_fresh_coco_24px.py`, `train_fresh_coco_focal_24px.py`, `train_fresh_coco_hardneg_24px.py`, `train_fresh_focal_loss.py`, `train_fresh_hardneg_loss.py`, `train_mobilenet_colibry_qat.py`, `train_mobilenet_colibry_qat_recovery.py`, `train_mobilenet_npu_deeper_detector.py`, `train_mobilenet_npu_deeper_detector_v2.py`, `train_mobilenet_npu_detector.py`, `train_single_slot_detector.py`, `train_teacher_guided_student.py`, `train_teacher_score_distillation.py`, `train_visible_24px_detector.py`, `verify_mobilenet_qat_checkpoint.py`, `visualize_fresh_predictions.py`, `visualize_single_slot_predictions.py`

