#!/usr/bin/env python3
"""Headless board session logger: UART -> sessions/<name>/ in the same
format (uart.jsonl, dets.jsonl, phases.jsonl) that walk_report.py scores.
For scripted board tests (no image preview).

    python tools/uart_log.py run sessions/20261207_board_A        # logs until Ctrl+C / --seconds
    python tools/uart_log.py mark sessions/20261207_board_A "LAMP ON/OFF" wait 0 0 [seconds]
    python tools/uart_log.py cmd sessions/20261207_board_A calib  # calib | reset | fps N

'run' opens the SPIS channel first and then the UART through pyftdi, in one
process (with the kernel ftdi_sio driver on the UART channel, SPIS reads return
stale words; see spis_fast.py). 'cmd' leaves a command in <session>/cmd, which
'run' sends over SPIS (SCU_CORE_MSG_1) and logs to phases.jsonl.
--tty /dev/ttyUSB2 reads the kernel tty instead (no SPIS commands then).

'mark' starts a phase now (prompt, kind, expected in, expected out); the
previous phase ends there. Kinds: empty, wait, walk_lr, walk_rl,
sit, leave, prep (prep and expected '-' are not scored).
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdk_path import SDK_HELP, check_sdk, default_sdk  # noqa: E402
from eg_uart import FrameAssembler, clean_line, parse_line  # noqa: E402


def log(d: Path, name, obj):
    with open(d / name, "a") as f:
        f.write(json.dumps(obj) + "\n")


CMDS = {"calib": 0xEC0DE002, "reset": 0xEC0DE001, "fps": 0xEC0DF000}   # main.c


def send_pending(d: Path, intf):
    f = d / "cmd"
    if intf is None or not f.exists():
        return
    words = f.read_text().split()
    f.unlink()
    if not words or words[0] not in CMDS:
        print("unknown command", words)
        return
    import spis_fast as FAST
    val = CMDS[words[0]] | (int(words[1]) if words[0] == "fps" else 0)
    ok = FAST.send_command(intf, val)
    log(d, "phases.jsonl", {"t": time.time(), "event": f"{words[0]}_sent", "value": words[1:], "taken": ok})
    print(f"sent {' '.join(words)} (0x{val:08X}): {'taken' if ok else 'NOT taken'}", flush=True)


# Lines echoed to the console (the rest, e.g. per-frame boxes, only goes to uart.jsonl)
ECHO_PREFIXES = ("EG_CLOCK", "EG_LP", "EG_BLE", "EG_COUNT", "EG_MODEL", "EG_NNPA", "EG_SRAM",
                 "EG_CFG", "EG_DIAG", "EG_BG_CALIB", "EG_FPS", "EG_SKIP", "CROSSING", "CRC", "Bitstream")


def run(d: Path, tty: str, seconds: float, sdk: str, echo: bool = True):
    d.mkdir(parents=True, exist_ok=True)
    if not (d / "phases.jsonl").exists():
        log(d, "phases.jsonl", {"t": time.time(), "event": "test_start", "script": []})
    intf = None
    if tty:
        import serial  # pyserial
        ser = serial.Serial(tty, 115200, timeout=0.3)
    else:
        import spis_fast as FAST
        intf = FAST.connect(sdk)                    # SPI first, then the UART (see above)
        ser = FAST.open_uart(FAST.UART_URL, timeout=0.3)
        v = intf.mmap_read(0x2001E004)
        print("SPIS check: CAMIF size register 0x%08x (0x007800a0 = 160x120)" % v, flush=True)
        if v == 0xFFFFFFFF:
            # Seen 2026-12-07: PWR_OFF pressed twice leaves the board off; the
            # UART then only replays a few stale buffered lines.
            print("SPIS: no answer (all ones). Normal for low-power builds (lp>=2 turn the PC link "
                  "off): the UART is logged anyway. With lp=0, the board is off or not running: "
                  "press PWR_OFF once and restart the logger.", flush=True)
            log(d, "phases.jsonl", {"t": time.time(), "event": "board_not_answering"})
    asm = FrameAssembler()
    buf = b""
    t_end = time.time() + seconds if seconds else None
    try:
        while t_end is None or time.time() < t_end:
            send_pending(d, intf)
            chunk = ser.read(4096)
            now = time.time()
            if not chunk:
                continue
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                line = clean_line(raw)
                log(d, "uart.jsonl", {"t": now, "line": line})
                if echo and line.startswith(ECHO_PREFIXES):
                    print(line, flush=True)
                p = parse_line(line)
                if p:
                    done = asm.feed(p[0], p[1], now)
                    if done:
                        log(d, "dets.jsonl", done)
    except KeyboardInterrupt:
        pass
    done = asm.flush()
    if done:
        log(d, "dets.jsonl", done)
    log(d, "phases.jsonl", {"t": time.time(), "event": "test_end"})
    if intf is not None:
        import spis_fast as FAST
        ser.close()
        FAST.close(intf)


def mark(d: Path, prompt, kind, e_in, e_out, seconds):
    exp = None if e_in == "-" else [int(e_in), int(e_out)]
    log(d, "phases.jsonl", {"t": time.time(), "event": "phase", "prompt": prompt, "kind": kind,
                            "expected": exp, "seconds": seconds})
    print(f"phase started: {prompt} ({kind}, expected {exp})")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("session", type=Path)
    r.add_argument("--tty", default="", help="read this kernel tty instead of pyftdi (no SPIS)")
    r.add_argument("--seconds", type=float, default=0)
    r.add_argument("--sdk", default=default_sdk(), help=SDK_HELP)
    c = sub.add_parser("cmd")
    c.add_argument("session", type=Path)
    c.add_argument("words", nargs="+")
    m = sub.add_parser("mark")
    m.add_argument("session", type=Path)
    m.add_argument("prompt")
    m.add_argument("kind")
    m.add_argument("e_in")
    m.add_argument("e_out")
    m.add_argument("seconds", nargs="?", type=float, default=60)
    a = ap.parse_args()
    if a.cmd == "run":
        if not a.tty:
            check_sdk(a.sdk)
        run(a.session, a.tty, a.seconds, a.sdk)
    elif a.cmd == "cmd":
        (a.session / "cmd").write_text(" ".join(a.words))
    else:
        mark(a.session, a.prompt, a.kind, a.e_in, a.e_out, a.seconds)


if __name__ == "__main__":
    main()
