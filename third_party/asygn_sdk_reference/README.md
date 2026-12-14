# ASYGN Colibry SDK — reference copies

Unmodified copies of selected files from the ASYGN ColibryNPU SDK
(`~/colibryNPU_SDK`), kept for reading while working on the camera/ISP/NNPA
firmware. They are **not** a standalone SDK and are not used by the builds:
every Makefile includes the installed SDK through `COLIBRY_SDK_PATH`
(default `~/colibryNPU_SDK`). Make project changes in project files, never here.

| Path (same as in the SDK) | Content |
|---|---|
| `colibry_drivers/{CAMIF,DMA,ISP,NNPA,SCU}/` | Camera interface, DMA, ISP, NNPA and system-control drivers |
| `components_drivers/BOARDS/` | `ColibryBoard` (`camera_init()`, `get_image_to_nnpa()`) |
| `components_drivers/{EIS316,HM0360,PAG7920LT}/` | Camera sensor drivers |
| `examples/30_mlperf_vww/` | MLPerf Visual Wake Words example |
| `examples/40_video_numbers_ble/main.c` | Camera/video capture + BLE reference |
| `examples/50_person_detector/main.c` | Person detector firmware reference |

## Licence

See [LICENSE.txt](LICENSE.txt). SPDX identifier:
`LicenseRef-Asygn-BSD3-NoReverse-NoExternalUse`. Copyright (c) 2026 Asygn SAS.
These files must only be used with an Asygn SAS integrated circuit; all
original copyright and licence conditions must be retained.
