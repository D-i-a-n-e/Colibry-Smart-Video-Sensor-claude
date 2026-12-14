# Host-side board tools (FTDI: SPIS / JTAG)

Python utilities run on the Ubuntu host through the ColibryProbe FTDI bridge.
They import the SDK interfaces from `--sdk-root` (default `~/colibryNPU_SDK`)
and need PyFtdi, so run them with the SDK virtualenv and usually `sudo`:

```bash
sudo "$HOME/venvs/colibry-compiler/bin/python" tools/board/<script>.py --sdk-root "$HOME/colibryNPU_SDK" ...
```

Use `--port ftdi://...` only to select a specific FTDI URI.
**None of these scripts flashes the board.**

| Script | What it does | Side effects |
|---|---|---|
| `probe_jtag_idcode.py --port …` | Reads the JTAG TAP IDCODE (expects `0x249511C3`) with PyFtdi's `JtagEngine` directly | Resets only the TAP state machine; no CPU halt, no MMAP, no flash |
| `probe_nnpa_spis.py` | Health check of the SPIS/MMAP link: reads NNPA status, model/input/output sizes, inference counter, SCU message | Read-only. `0xF8000000` repeated = invalid readback |
| `read_flash_sector_jtag_cache_safe.py` | Reads a flash region (JEDEC ID + READ `0x03`) through JTAG/SPIMF, working around an SDK mmap address-cache bug | Read-only on flash, **but halts the CPU** and restarts it at `0x10000000` |
| `dump_nnpa_featuremap.py` | Sends a packed 160x128 input over SPIS, requests one inference from the firmware already running, saves the raw output feature map (`--skip-output-read` to skip the large burst) | Triggers one inference; no reset, no flash |
| `read_nnpa_output_window.py` | Reads an 81,920-byte memory window around the last NNPA output (4 bytes per logical element as a hypothesis) | Read-only; run while firmware is idle |
| `read_nnpa_output_chunk.py` | Reads one bounded 32-byte burst from the NNPA output buffer | One burst; run `probe_nnpa_spis.py` afterwards |
| `check_nnpa_output_read_modes.py` | Compares plain `mmap_read()` words with the head of a saved burst capture (byte order / burst-read issue) | Read-only, no burst |

## Typical feature-map session (YOLOv8n layer-4 experiment)

With the reference firmware running and waiting for an input:

```bash
sudo "$HOME/venvs/colibry-compiler/bin/python" tools/board/dump_nnpa_featuremap.py \
  --sdk-root "$HOME/colibryNPU_SDK" \
  --input "$HOME/models/colibry_yolo/compression_trial/test_person_input_nnpa_packed.bin" \
  --output-dump "$HOME/models/colibry_yolo/compression_trial/nnpa_output_featuremap_raw.bin"

sudo "$HOME/venvs/colibry-compiler/bin/python" tools/board/read_nnpa_output_window.py \
  --sdk-root "$HOME/colibryNPU_SDK" \
  --output "$HOME/models/colibry_yolo/compression_trial/nnpa_output_memory_window4.bin"
```

The flat capture showed a strong byte-stride pattern, hence the larger window
read. The byte lanes are candidates to inspect, not the documented output
layout. Then compare with ONNX Runtime using
[`person_detector/yolo_layer4_reference/compare_nnpa_featuremap.py`](../../person_detector/yolo_layer4_reference/README.md).

A successful inference confirms execution, not person-detection accuracy. Do
not treat a YOLO feature-map capture as validation of the recovered `0x3F7B`
detector.

## Known blocker (2026-11-15)

Ubuntu sees the FTDI bridge (`0403:6043`), but `Ftdi.show_devices()` raises
`The device has no langid` and the SDK flash tool reports
`No FTDI SPI device found`. USB permissions / descriptor access must be fixed
before the read-only flash check of sector `0x20000`.
