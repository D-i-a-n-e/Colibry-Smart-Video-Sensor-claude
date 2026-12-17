# EdgeGuard stage C – results (2026-12-07)

Stage C is committed and pushed (`0db40cc`), and the low-power build works on
the board. The current figures are still estimates: the PPK2 measurement is
still to run, with the procedure in [power.md](../power.md).

**STATUS:** stage B is noted as verified (in 3 / out 2) in
`docs/STATUS_2026-12-07.md`, now the newest STATUS file.

**Low-power mode:** `make all lp=N` adds one change per step, so the PPK2 can
measure each on its own. `firmware/build_lp.sh` builds all of them into
`bin/lp/`, and `lp=5` is the full low-power build.

| lp | Adds | Est. power |
|---|---|---|
| 0 | Bench firmware, 8 fps | 1.33 mW |
| 1 | No UART prints, no LED | 1.23 mW |
| 2 | No preview buffer or PC link, 17 of 32 SRAM blocks on (was 23) | 1.23 mW (saves little at 8 fps: the chip never sleeps) |
| 3 | CPU halted at a slow clock while the frame is read out | 0.96 mW |
| 4 | 1 fps when nobody is in view, 4 fps when someone is | 0.32 mW idle / 0.60 mW active |
| 5 | BLE sent in 2 s bursts, 30 s heartbeat | **0.19 mW idle** (≈57 µA at 3.3 V) |

Deep sleep between frames was already in every build. The estimates use the
measured times per frame (readout 69 ms, inference 32 ms, post-processing
5.7 ms). The sleep current, the readout current and the camera are
assumptions (the camera uses a sibling sensor's figures), so they rest on the
PPK2 numbers. The full model and its parameters are in [power.md](../power.md).

**Board check of lp=5 (with the UART log on):**
- The frame rate went from 1 to 4 fps when the walker came in.
- The crossing was counted and its BLE message went out in the same frame.
- It went back to 1 fps when the room was empty.
- Heartbeats came every 30 s, and advertising stopped 2 s after each message.

**Things found and fixed (they affect every build):**
- **RTC timer stopped:** the vendor's interrupt handler never cleared its
  flag, so the timer froze after a few minutes. That also disabled stage A's
  sleep safety net. It's now steady on the board.
- **RTC clock runs at half speed:** 16384 Hz, not the 32768 Hz the SDK
  assumes, so every RTC time was 2× too long. Corrected.
- **Receiver README was wrong:** the nRF always advertises every 300 ms. The
  README is fixed.

**Limitations:**
- The advertising interval can only be changed by reflashing the nRF, which
  is why lp=5 uses bursts instead.
- At 1 fps idle, a fast walker can first be seen already past the line, so
  check counting with a walk test on lp=5.
- The two counting misses from stage A happened again: right→left walkers
  seen too late, and a close walker read as a light change.

**For the Mac:** run the receiver with `--heartbeat 30` when lp=5 is on the
board. The bench firmware (lp=0) is back on the board.

Sources:
- [PAG7920LT (EPS Global)](https://www.epsglobal.com/products/semiconductors/sensing-and-haptics/cmos-image-sensors/pag7920lt)
- [PAG7830LT power figures (EPS Global)](https://www.epsglobal.com/products/semiconductors/sensing-and-haptics/cmos-image-sensors/pag7830lt)

## PPK2 measurement procedure

The procedure is kept in one place:
[POWER.md → PPK2 measurement procedure](../power.md#ppk2-measurement-procedure).
- **Method A (main):** PPK2 Ampere Meter in series on jumper J1, probe
  connected, with a check for leakage through the probe's signal lines.
- **Method B:** battery only, probe unplugged, PPK2 Source Meter on J6.

POWER.md also has the table to fill in and the battery-life estimates
(CR927 vs LiPo).
