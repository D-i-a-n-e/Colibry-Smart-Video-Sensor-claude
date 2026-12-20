# Low-power firmware and power measurement

This document describes the cumulative low-power builds (`lp=0..5`), the
measured per-frame timing, the estimated power budget, the PPK2 measurement
procedure and battery-life estimates. Bench data were recorded on 2026-12-07.
**All power figures below are estimates; PPK2 measurements are pending.**

## Builds

`make all board=EVBTINY lp=N` (N = 0..5, cumulative) or `firmware/build_lp.sh`
(clean build of every step → `firmware/bin/lp/edgeguard_lp<N>.bin`; the SDK does not
rebuild when only CFLAGS change). `lp=5` is the full EG_LOW_POWER build.
`firmware/build_lp.sh 5 uart` → `edgeguard_lp5_uart.bin` with the UART log (bench
check only, never for current measurements).

| lp | Adds | Code / bss | SRAM cuts on |
|---|---|---|---|
| 0 | Bench firmware: UART log, PC preview, 15 fps (8 fps until 2026-12-19), BLE advertising every 300 ms | 53.9 k / 37.2 k | 23 / 32 |
| 1 | printf compiled out (`uart_printf=0`, UART clock off), no crossing LED | 49.7 k / 37.3 k | 22 |
| 2 | No PC link: SPIS DMA off, no preview buffer (19.2 kB), no PC commands, no frame statistics; RTC tick 1 s | 49.0 k / 14.6 k | 16 |
| 3 | Frame readout waited for in `LOW_POWER_CLOCK_SLOW_MODE` (CPU halted, PLL slowed, as in the vendor example) instead of a 1 ms polling loop | 49.2 k / 18.6 k | 17 |
| 4 | BLE heartbeat timed by the RTC. Until 2026-12-20 this step was an adaptive frame rate (1 fps idle, 4 fps from the first detection): **removed**, see "Why no idle mode" | 49.7 k / 18.1 k | 17 |
| 5 | BLE in bursts: advertise 2 s after each message, then `ADV_STOP`; heartbeat 30 s (receiver: `--heartbeat 30`) | 49.8 k / 17.9 k | 17 |

Present in every build, lp=0 included: deep sleep between frames (PLL off,
NNPA data buffers shut down by the SDK), sleep during inference, VDD 0.8 V
(the minimum in the product spec) at 40 MHz.
SPIS and DBGM clocks stay on in every build, as in the vendor examples
(debug/flash access). They are gated with everything else during sleep.

Not changed:
- **nRF advertising interval.** The nRF app always advertises at 300 ms:
  `ADV_INTERVAL_MS_NORMAL` (1.8 s) is never used, and no SPI opcode sets the
  interval. Bursts are the only lever without reflashing the nRF.
- **HFCLK.** At 20 MHz the inference would take about 64 ms instead of 32 ms
  with similar dynamic energy, plus more leakage time. This is a PPK2
  experiment, not a default change.

## Fixes found on the bench (all builds)

- **RTC ticks stopped.** The SDK's RTC handler never clears
  `RTC_INT_STATUS`, so the tick counter froze after some minutes (`rtc=`
  stuck at 34 in walk session `20261207_board_A`, at 96 in the stage B log).
  That also disabled stage A's sleep backstop. `main.c` now has its own
  handler (clear, count, reload), plus a once-per-frame poll that recovers a
  compare event lost while another interrupt was being serviced.
- **The RTC runs at 16384 Hz, not 32768.** The nRF's LF clock output
  toggles a pin on each 32 kHz tick, so the frequency is halved. The SDK's
  RTC times were 2× too long (250 ms ticks were really 500 ms).
  `EG_LF_HZ 16384` corrects our own uses. Measured: 166.4 k counts in 10.15 s.

Bench result, lp=5 with the UART log (2026-12-07, room empty, then one walk):
- ticks every 1.0 s
- heartbeat every 30.5 s
- advertising off 1.5–2 s after each message
- 1 → 4 fps on the first detection
- crossing counted (in=1), and a `C` message sent in the same frame
- back to 1 fps when the room was empty again
- 0 skipped frames, 0 late frames

lp=0 after the fix: ticks every 0.250 s, 7.88 fps, 0 skipped frames,
heartbeat every 10.1 s.

## Measured per-frame timing (lp=5, RTC at 16384 Hz)

| Phase | Time per frame |
|---|---|
| Readout wait: wake on the exposure pin → frame in NNPA memory | 69.1 ms |
| Inference (NNPA, CPU in `LOW_POWER_INFERENCE_MODE`) | 32.2 ms |
| Post-processing: detect, gate, track, background update | 5.7 ms |
| UART log in lp=0 (≈195 chars/frame at 115200 with 2 gated boxes, busy-wait flush) | ≈17 ms (estimate) |

At 8 fps (125 ms per frame) the chip is awake 107–124 ms of each frame, so
deep sleep hardly happens. The frame rate is the main lever.

## Final frame rate: 15 fps

The final version runs **15 fps** while someone is in view (ASYGN's bike
counter also runs 15 fps on this chip, at 200 MHz). The subject's tiers are
strict: Or is > 10 fps, Légendaire is > 15 fps.

**Measured on the board (bench firmware, lp=0, 40 MHz, 0.8 V, 2026-12-19):**
`make all board=EVBTINY fps=15`, live page with preview and UART on:
board rate **14.58 fps**, skipped 0, late 0, ovf 0. (At 8 fps the same
firmware gives 7.88 fps: the camera's frame clock runs slightly slow.)

So the earlier "9.4 fps maximum" was wrong: the 69.1 ms "readout wait" above
was measured at 1–4 fps from the exposure pin and is mostly exposure, which the
sensor shortens when the frame period is shorter. At 15 fps (66.7 ms per frame)
the 40 MHz pipeline (inference 32 ms + post-processing 6 ms, + UART ≈17 ms in
lp=0) ends before the next readout starts.

**lp=5 at 15 fps (2026-12-19, UART log, 40 MHz):** inference measured
49.8 ms per frame (not 32 ms), readout wait 10.8–14.9 ms, post-processing
1.1–5.0 ms, 10 frames in 726 ms: **13.8 fps** processed, 0 skipped frames.
The longer inference is not explained yet (same 1.27 M-cycle model); a
higher clock (`hfclk=80`) is the next test.

A higher clock was not needed for 15 fps in the bench firmware. It stays available
(`make ... hfclk=N`, `vdd=V`) to test rates above 15 fps; inference time scales
as 1.27 M cycles / clock (16 ms at 80 MHz, 6.4 ms at 200 MHz). Each boot
prints `EG_CLOCK hfclk=… vdd=… fps=…`.

Final low-power build, 15 fps all the time:

```bash
make -C firmware clean && make -C firmware all board=EVBTINY lp=5
```

Bench check of the same firmware with the UART log on (lp=5 has no PC link):

```bash
make -C firmware clean && make -C firmware all board=EVBTINY lp=5 lp_uart=1
```

### Why no idle mode

The final firmware runs 15 fps **all the time**: there is no idle rate. An
idle mode was built and tried, then removed (2026-12-20):

- **Adaptive frame rate** (lp=4, from 2026-12-07): 1 fps while nobody is in
  view, 4 fps from the first detection, back to 1 fps after 3 s. The camera
  finishes its 1 s idle frame period before a new rate applies, so a walker
  is first seen up to 1 s late, often already past the line.
- **`fast=1`** (ported 2026-12-19 from the earlier EdgeGuard firmware's
  `lp5_fast` / `lp5_f15` builds): 3 fps idle, 15 fps active, relaxed tracking
  (score 0.40, 1-frame side confirmation) for 3 s after a wake. On the board
  (2026-12-19, lp=5 lp_uart=1, 40 MHz) the rate changes worked (15 → 3 fps
  3 s after the last detection), but the UART log stopped 25 frames after the
  switch to 3 fps; the cause was not found. Its relaxed values were also
  tuned for another model.

Reasons for the choice:
1. **Counting.** At a fixed 15 fps every walker is seen from the first frame
   in view; no blind gap after a wake, no relaxed tracking to tune.
2. **One configuration to evaluate.** The frame rate scored by the subject
   ("images acquired and processed per second") is the one the counter
   really runs, and clips recorded at 15 fps evaluate exactly the deployed
   firmware.
3. **Power stays in budget.** Measured 2.05–2.20 mW at 15 fps on the battery
   (below), within the Or tier (< 5 mW). An idle mode would lower the
   average only while nobody is in view, at the cost of missed walkers.

The offline replay tool keeps its `--adaptive` option (results in
[`evaluation.md`](evaluation.md)) as a record of that study.

**Power at 15 fps (estimate, same model as below).** Energy per inference does
not depend much on the clock at a fixed voltage (compiler: 68.7 µJ at 0.8 V;
our current model gives 32.2 ms × 2.1 mA × 0.8 V = 54 µJ). Always active at
15 fps: core ≈ 15 × (54 µJ inference + ≈15 µJ readout wait + ≈5 µJ
post-processing) ≈ 1.1 mW, camera 0.23 mW, nRF 0.05 mW: **≈ 1.4 mW**,
≈ 1.6 mW at the battery with η 0.85. Measured below: 2.05–2.20 mW. The
estimate leaves out regulator losses, LEDs and leakage, and a higher `vdd` raises every energy term by (V/0.8)².

## Measured: battery current at 15 fps (2026-12-19)

| | Value |
|---|---|
| Firmware | 15 fps (final frame rate, 40 MHz, 0.8 V core) |
| Supply | MIKROE-1120 Li-polymer battery, 3.7 V nominal, 2000 mAh |
| Battery current | **0.555–0.595 mA** (≈ 0.57 mA) |
| Battery power at 3.7 V nominal | **2.05–2.20 mW** (≈ 2.1 mW) |

This is the whole board seen from the battery: regulators, LEDs, camera, nRF
and leakage included. Power scales with the actual battery voltage (a charged
Li-po is near 4.2 V, ≈ 2.3–2.5 mW at the same current if the current does not
drop). The estimate above (≈ 1.4 mW at the rails, ≈ 1.6 mW with η 0.85, i.e.
≈ 0.44 mA at 3.7 V) is ≈ 25–35 % below the measurement: the difference is
what the model leaves out (regulator efficiency, board LEDs, leakage).

Subject tiers: 2.05–2.20 mW is in **Or** (< 5 mW), just above Légendaire
(< 2 mW).

Battery life on this battery at that current: 2000 mAh / 0.555–0.595 mA =
140–150 days (≈ 126–135 days with 90 % usable capacity).

## Estimated average power per step

Model per frame:
`(readout × I_read + inference × 2.1 mA + (post + UART) × I_cpu + sleep × I_sleep) / period`.

| Parameter | Value | Source |
|---|---|---|
| I_inf | 2.1 mA at 0.8 V, 40 MHz | Product spec: "2.1 mA continuous inferences" |
| I_cpu | 1.0 mA (CPU 40 MHz × 20 µA/MHz = 0.8 mA, + 0.2 mA peripherals/SRAM) | Spec + **assumption** |
| I_read in slow mode | 0.4 mA | **Assumption** |
| I_sleep | 50 µA at 23 SRAM cuts, −1 µA per cut powered off | **Assumption** |
| Camera | 0.015 + 0.0144 × fps mW | Fit to the PAG7830LT, a sibling sensor (no PAG7920LT figure is published) |
| nRF advertising every 300 ms | +50 µA | Vendor note in the nRF app |
| nRF LF clock output (GPIOTE channel) | ~10 µA | Vendor note in the nRF app |
| nRF base | ~3 µA | **Assumption** |

Rail voltages used: Colibry core 0.8 V, camera 1.8 V, nRF 3.0 V.
"Input @3.3 V" is the total power divided by 3.3 V with ideal regulators.
Regulator losses, board LEDs and leakage are **not** included: that is what
the PPK2 is for.

Rows 4 and 5 below are for the adaptive frame rate that was removed (kept
as a record; the final firmware runs 15 fps all the time).

| Step | Colibry core | Camera | nRF | Total | Input @3.3 V |
|---|---|---|---|---|---|
| 0 bench, 8 fps | 1276 µA (1021 µW) | 130 µW | 180 µW | **1331 µW** | ≈403 µA |
| 1 no UART / LED | 1146 µA (917 µW) | 130 µW | 180 µW | **1227 µW** | ≈372 µA |
| 2 no PC link, SRAM 17 cuts, 1 s tick | 1146 µA (917 µW) | 130 µW | 180 µW | **1227 µW** | ≈372 µA |
| 3 slow-clock readout | 814 µA (651 µW) | 130 µW | 180 µW | **961 µW** | ≈291 µA |
| 4 idle (1 fps) | 140 µA (112 µW) | 29 µW | 180 µW | **321 µW** | ≈97 µA |
| 4 active (4 fps) | 429 µA (343 µW) | 72 µW | 180 µW | **595 µW** | ≈180 µA |
| 5 idle, BLE bursts | 140 µA (112 µW) | 29 µW | 48 µW | **189 µW** | ≈57 µA |
| 5, someone in view 5 % of the time, 20 crossings/h | | | | **≈206 µW** | ≈62 µA |

Notes:
- **Step 2.** It saves almost nothing at 8 fps, because the chip never
  sleeps. Its SRAM saving (6 cuts) only counts once there is sleep time
  (steps 4–5). It matters for the next steps, not on its own.
- **Inference.** It is the largest share per frame: 68 µC, against 28 µC for
  the slow-mode readout and 6 µC for post-processing. Fewer frames (step 4)
  saves the most.
- **At lp=5 idle, the floor is the sleep current.** Fifty of the
  112 µW Colibry figure is assumed sleep power, and the nRF's LF clock output
  (≈30 µW) needed for the RTC is the largest nRF item. Both need measuring.

## PPK2 measurement procedure

From the EvalboardTiny user manual (`ColibryNPU_EvaluationKit_UM.pdf`,
§4.2.2, 4.2.12, 4.2.15, 4.3.3, 4.3.5):
- **Supply:** the board runs from EXT_VBAT (min 2.0 V), selected with
  slider S1.
- **Sources:** EXT_VBAT comes from the probe's 3.3 V through the VBAT
  jumper **J1**, from a CR927 coin cell in holder **BT1**, or from a LiPo on
  **J6** (JST ZH 1.5 mm).
- **J1 for measurement:** "for power measurement an ammeter can be
  connected to J1 instead of the jumper".
- **PWR_OFF:** the probe's power button cuts the probe's 3.3 V.
- **Battery use:** remove J1 when running on a battery.

### Method A (main): PPK2 Ampere Meter in series on J1, probe connected

This measures the whole board as supplied through EXT_VBAT at 3.3 V, so the
"Input @3.3 V" column above applies directly. PWR_OFF still works.
The probe's USB link stays up, so you can flash between steps without
recabling.

**Prepare:**
1. Build every step: `firmware/build_lp.sh`. Leave the model in flash at
   0x20000 (it does not change).
2. Flash the step to measure:
   `uv run python ${COLIBRY_SDK_PATH:-~/colibryNPU_SDK}/riscv_runtime/tools/bin_loader/colibry-flashtool.py firmware/bin/lp/edgeguard_lpN.bin 0x0 -i spi`
3. Stop every PC tool that uses the FTDI (`live_web.py`, `uart_log.py`, `eg_cmd.py`). A running tool keeps driving the UART and SPI lines
   (see leakage below), and SPIS reads add current.

**Connect:**
4. Press PWR_OFF until the board is off (it toggles: no LED; the receiver
   page goes stale).
5. Remove jumper **J1**. **No battery in BT1, nothing on J6.**
6. PPK2 in **Ampere Meter** mode, its own USB connected for power and data.
   - **VIN** goes to the J1 pin on the **probe's 3.3 V side**.
   - **VOUT** goes to the J1 pin on the **board's EXT_VBAT side** (check the
     silkscreen or schematic).
   - **GND** goes to board GND (the PPK2 needs it as reference).
   - Leave S1 where the manual sets it for EXT_VBAT.
7. Enable the PPK2 power output (in Ampere Meter mode the current passes
   through it). Press PWR_OFF once to power the board.
8. Check the firmware runs without the UART: on the PC,
   `uv run python receiver/edgeguard_ble_web.py` (lp=0..4) or add `--heartbeat 30` (lp=5).
   The page shows "receiving".

**Leakage through the probe's signal lines.** With the probe connected, its
UART, SPI and JTAG lines stay wired to the board. A line the FTDI drives
high (UART TX idles high) can feed the board through the chip's I/O
protection diodes. That current bypasses J1, so the PPK2 reads **too low**.
A line held low against a board pull-up adds current that **does** pass
J1 (reads too high). Check it once, before the series:
- **Back-feed test:** J1 open, nothing on VIN, probe connected, PC tools
  stopped. Measure EXT_VBAT to GND with a multimeter. It must be about 0 V.
  A few hundred mV or more means the probe is feeding the board through
  its signal lines, and the board LED may glow faintly.
- **Cross-check:** measure one build (lp=5 idle) with method A and again
  with method B (no probe). Different averages mean probe leakage. Correct
  the method-A results by that offset, or use method B for the final
  numbers.
- **Probe switch:** if the probe has the JTAG/SPI selector, try both
  positions; keep the one with less difference.

### Method B (alternative): battery only, probe disconnected

The board runs exactly as in the field: no probe lines, no leakage, battery
voltage instead of 3.3 V.
1. Flash the step as in method A (steps 1–3), then power off and **unplug
   the probe**.
2. **Remove J1.** No coin cell in BT1.
3. PPK2 in **Source Meter** mode at the battery voltage to emulate:
   3.0 V for a CR927, 3.7 V for a LiPo (do not go below EXT_VBAT min
   2.0 V). VOUT goes to **J6 +**, GND to **J6 −**, through a JST ZH 1.5 mm
   lead. **Check the polarity on the board before connecting.**
4. Enable the output. The board starts without PWR_OFF (that button is on the
   probe). Check on the receiver page as in step 8.

### Record (nRF Connect Power Profiler, 100 kS/s, both methods)

9. Wait 15 s: the background learns (≈6 s), then lp≥4 drops to 1 fps.
10. **Idle:** room empty, 120 s window (four lp=5 heartbeats). Note the
    average current.
11. **Active:** someone walks back and forth across the line for 60 s. Note
    the average and the crossings on the receiver page.
12. **One frame:** zoom on one frame and note:
    - the sleep floor (I_sleep)
    - the readout plateau (≈69 ms; I_read)
    - the inference block (32 ms; I_inf)
    - the post-processing tail (6 ms; I_cpu)
    - for lp=5: one advertising burst (2 s, 7 events) and the nRF floor
      between bursts

    These four currents replace the assumptions above. Re-run the model with
    them and compare with steps 10–11.
13. Repeat for each lp step. Method A only needs step 2 and a PWR_OFF press
    between steps.

**Afterwards:** put J1 back (method A) or reconnect the probe and put J1 back
(method B). Flash `firmware/bin/lp/edgeguard_lp0.bin` for bench work.

**Fill in:**

| lp | Method | Idle avg (mA) | Active avg (mA) | Sleep floor | Readout | Inference | Notes |
|---|---|---|---|---|---|---|
| 0 | A | | | | | | |
| 1 | A | | | | | | |
| 2 | A | | | | | | |
| 3 | A | | | | | | |
| 4 | A | | | | | | |
| 5 | A | | | | | | |
| 5 | B (3.0 V) | | | | | | |

**Optional experiments** (one change at a time, measured against lp=5):
- `EG_HFCLK_FREQUENCY_MHZ 20`: longer inference, lower peak
- `EG_LP_BLE_BURST_MS 1000` and a 60 s heartbeat

## Battery life (estimate)

Battery current = estimated board power / (battery voltage × regulator
efficiency η). η is not known for this board, so the table shows η = 1
(ideal) and 0.8. Usable capacity is derated from the nominal:
- **CR927:** 30 mAh nominal, ≈24 mAh usable at these currents.
- **LiPo:** ≈90 % of nominal. 110 mAh and 500 mAh are example sizes that
  fit J6.

Estimates made before the 15 fps choice; the idle rows are for the removed
adaptive mode. For the final firmware, use the measured current above
(0.555–0.595 mA: 140–150 days on a 2000 mAh battery).

| Firmware | Battery current (CR927 3.0 V / LiPo 3.7 V, η 0.8) | CR927 | LiPo 110 mAh | LiPo 500 mAh |
|---|---|---|---|---|
| lp=0, 8 fps (1.33 mW) | 555 / 450 µA | 1.8–2.3 days | 9–12 days | 42–52 days |
| lp=3, 8 fps (0.96 mW) | 400 / 325 µA | 2.5–3.1 days | 13–16 days | 58–72 days |
| lp=4, idle (0.32 mW) | 134 / 108 µA | 7.5–9.3 days | 38–48 days | 173–216 days |
| lp=5, idle (0.19 mW) | 79 / 64 µA | 13–16 days | 65–82 days | 294–367 days |
| lp=5, 5 % active, 20 crossings/h (0.21 mW) | 86 / 70 µA | 12–15 days | 60–75 days | 269–337 days |

Ranges are η 0.8 to 1.0.

**Caveats:**
- These rest on the estimated power: redo them with the PPK2 averages
  (method B, at the battery voltage, gives the battery current directly).
- **CR927 peaks:** a coin cell this small is rated for about 0.1 mA
  continuous, and its internal resistance grows as it drains. The 30–70 ms
  per-frame peaks (inference ≈2 mA at the core, plus camera and nRF) will
  pull its voltage down. Watch the minimum EXT_VBAT during a frame with the
  PPK2 (source mode cannot show this, a real cell can). Expect usable life
  below the table, and a cut-off well before the cell is "empty" (EXT_VBAT
  min 2.0 V).
- **Which battery:** a CR927 is a demo-only option, even at lp=5. A LiPo on
  J6 runs lp=5 for months.

## Later: VBAT in the BLE heartbeat (not implemented)

The nRF can measure EXT_VBAT on **P0.28** through a VBAT/3.2 divider,
enabled with **P0.27** (user manual). The vendor nRF app already implements
`APP_SPI_GET_VBAT_OPCODE` (0x50):
- it enables the divider, takes one SAADC sample (gain 1/6, internal 0.6 V
  reference, so 3.6 V full scale at the pin), and turns the divider off again
- the 16-bit result comes back (high byte first) in the **next** SPI
  exchange's received bytes

Plan:
- **When:** send 0x50 before each heartbeat. Read `spim0_rx_buff[0..1]`
  from the following exchange: the RF bridge message, so no extra
  transaction is needed.
- **Convert:** VBAT ≈ adc / 2^res × 3.6 V × 3.2, with `res` the SAADC
  resolution set in the nRF app (check it).
- **Payload:** all 8 bytes are used (`MAX_BLE_APP_DATA_LEN` 8). Either
  replace `visible`, or send VBAT in a second message type marked by a
  different id (e.g. 0x54AD) only on heartbeats. The receiver then shows
  battery voltage and, with the PPK2 curve, remaining life.

