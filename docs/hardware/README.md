# Hardware notes (board, flash, camera, ISP)

Engineering notebook for the camera / ISP bring-up on the ColibryNPU EvalboardTiny.

| Document | Content |
|---|---|
| [isp_register_reference.md](isp_register_reference.md) | ISP register fields, masks, HAL comments and interpretation, with SDK source paths |
| [camera_capture_investigation_2026-11-18.md](camera_capture_investigation_2026-11-18.md) | PAG7920LT single-frame capture: measured UART evidence, what it proves, next safe checks |
| [camera_fps_tests_2026-11-20.md](camera_fps_tests_2026-11-20.md) | Continuous video-mode CAMIF frame counts (1 → 150 FPS requested) and register snapshots |

Related firmware: [`firmware/camera_live/`](../../firmware/camera_live/README.md).

## Rules for updates

1. Record measured values exactly as printed; separate observations from hypotheses.
2. Include date, firmware commit/hash when known, board/sensor, scene and exact commands.
3. Do not mark a test successful only because a frame counter or NNPA byte count advanced: validate image content and all error flags.
4. Preserve earlier records: add a new dated file or a dated section rather than rewriting history.
5. Do not copy proprietary manuals here; cite SDK paths and keep only the definitions needed to explain measurements
6. Keep UART logs and images as test artifacts when practical, but commit compact reports and reproducible decoder commands, not build products.
