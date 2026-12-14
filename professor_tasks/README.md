# Professor's board assignment

Index of the three demonstrations requested for the Colibry board assignment.

| Task | Content | Implementation | Status |
|---|---|---|---|
| 1. Simple C program | LED blinker on the EvalboardTiny | [task1_led_blinker/](task1_led_blinker/) | Red user LED observed blinking; the provenance of the booted firmware was not re-verified against this `main.c` |
| 2. Very small CNN (two trainable layers) | Conv2D + Dense, trained on host, inference on the NNPA | **[person_count/](../person_count/README.md)** (main deliverable) — earlier binary prototype in [task2_two_layer_cnn/](task2_two_layer_cnn/) | Board inference demonstrated (SRAM, 2026-11-18); not yet a reliable counter |
| 3. Own outdoor dataset | Team photographs, 160x120 grayscale | **[person_count/dataset/](../person_count/dataset/README.md)** — see [task3_dataset/](task3_dataset/) | 111 unique frames, 14 scenes |

Project scope stays limited to these three tasks unless the team explicitly
changes it.
