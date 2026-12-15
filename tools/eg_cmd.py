#!/usr/bin/env python3
"""Send one EdgeGuard command to the running board over SPIS (SCU_CORE_MSG_1),
(background calibration, counter reset, frame rate).

    python tools/eg_cmd.py calib        # learn the background now (room empty!)
    python tools/eg_cmd.py reset        # in/out counters to 0
    python tools/eg_cmd.py fps 4        # camera frame rate

The firmware takes the command between two frames and clears the register;
this tool waits for that (the UART then shows EG_BG_CALIB / EG_COUNTS_RESET /
EG_FPS_SET). Do not run it while uart_log.py run holds the FTDI (use 'uart_log.py cmd' then).
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdk_path import SDK_HELP, check_sdk, default_sdk  # noqa: E402
import spis_fast as FAST  # noqa: E402

EG_CMD_CALIB_BG = 0xEC0DE002      # main.c


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("calib", "reset", "fps"))
    ap.add_argument("value", nargs="?", type=int)
    ap.add_argument("--sdk", default=default_sdk(), help=SDK_HELP)
    ap.add_argument("-p", default=None, help="FTDI URL (default: the SDK's)")
    a = ap.parse_args()
    check_sdk(a.sdk)
    if a.cmd == "fps" and not (a.value and 1 <= a.value <= 30):
        sys.exit("fps needs a value 1..30")
    word = {"calib": EG_CMD_CALIB_BG, "reset": FAST.EG_CMD_RESET_COUNTS,
            "fps": FAST.EG_CMD_SET_FPS | (a.value or 0)}[a.cmd]
    intf = FAST.connect(a.sdk, p=a.p)
    try:
        t0 = time.time()
        ok = FAST.send_command(intf, word)
        print(f"{a.cmd}: {'taken by the board' if ok else 'NOT taken (is the run firmware running?)'} "
              f"after {time.time() - t0:.2f} s")
    finally:
        FAST.close(intf)

if __name__ == "__main__":
    main()
