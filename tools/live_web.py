#!/usr/bin/env python3
"""Live camera viewer + scripted walk test for the EdgeGuard board (no internet).

Serves a web page on 0.0.0.0:8000 showing the 160x120 frame the NNPA sees,
scaled 4x, with the counting line (red) and, in run mode, the detection boxes
and in/out counts parsed from the UART. The page also runs the walk test:
big prompts with countdowns; every prompt, UART line and frame is logged to
sessions/<time>/ for tools/walk_report.py.

Frames come over SPIS. With the current firmware (fast preview, protocol
6 -> 11, tools/spis_fast.py) the board copies a frame to SRAM and carries on;
the PC reads the copy with big SPI transfers (size checked against the SDK
read at start-up). The board never waits, so Live stays on during the walk
test. The copy carries the number of its 'F' UART line, so boxes are drawn
on (and dataset sidecars written for) exactly the frame they belong to.

Older firmware only knows the vendor handshake (5 -> 10, vendor stream_img_spi.py):
the board waits ~1.5 s per frame (2 fps -> ~0.65 fps), so then the walk test
pauses the image and takes one snapshot every --test-snapshot-s seconds
outside the WALK phases. --legacy-spis forces that path; --test-pause keeps
the snapshot behaviour with the fast firmware too.

"Reset counts" (and every walk-test start) writes EG_CMD_RESET_COUNTS to
SCU_CORE_MSG_1 over SPIS; the run firmware zeroes in/out on its next frame
and prints EG_COUNTS_RESET. "Calibrate background" (room empty!) writes
EG_CMD_CALIB_BG: the firmware learns a new background (EG_BG_CALIB, then an
EG_BG line with ev=learned). Boxes the background gate dropped are drawn
red and dashed with their "% of cells that differ" (eg_bg.c); kept boxes
green as before.

Dataset recording ("Record person frames" / "Record empty / no-person frames")
saves each streamed frame to sessions/board_cam/{person,negative}/ with a .json
sidecar holding the board's boxes for that frame (draft labels / hard
negatives). Frames nearly identical to the last saved one are skipped.

Clip recording ("Record clip", with a place name) saves EVERY streamed frame,
the UART log and the board's detections/counters to
dataset/clips/<subset>/<place>_<time>/ (--clips-subset, default aidge_15fps)
(it resets the counts first). Annotate the crossings with
tools/annotate_clip.py, then score the board with tools/clip_report.py.

Run from the project root, board running the 'run' firmware (docs/getting_started.md, section 6):
    uv run python tools/live_web.py
then open http://127.0.0.1:8000 . Ctrl+C stops it and lets the board run freely.
--host 0.0.0.0 opens the page to other machines (e.g. when it runs in a VM).
"""
import argparse
import io
import json
import os
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdk_path import SDK_HELP, check_sdk, default_sdk  # noqa: E402
from nnpa_image import (CAMIF_IMG_SIZE_CFG_ADDR, INPUT_START_MADDR_ADDR,  # noqa: E402
                            MSG_IMAGE_READY_FOR_DL, MSG_NO_STREAMING, MSG_READ_REGISTER,
                            MSG_WAIT_IMAGE_READY, NNPA_MEM_BASE, descramble_nnpa_image)
from eg_uart import FrameAssembler, clean_line, parse_bg, parse_line, parse_stats  # noqa: E402
import spis_fast as FAST  # noqa: E402

SCALE = 4
LINE_X = 80          # EG_LINE_POS_PX
ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "sessions" / "board_cam"
CLIPS = ROOT / "dataset" / "clips"
# Clips go to dataset/clips/<subset>/: one folder per recording configuration
# (model and frame rate), set with --clips-subset (default: the final one).
CLIP_SUBSET = "aidge_15fps"


def clip_root():
    return CLIPS / CLIP_SUBSET


def set_clip_subset(name):
    global CLIP_SUBSET
    CLIP_SUBSET = name or CLIP_SUBSET
CLASSES = ("person", "negative")
SCU_CORE_MSG1_OFFSET = 4             # SCU_CORE_MSG_1 = SCU_CORE_MSG_0 + 4
EG_CMD_RESET_COUNTS = 0xEC0DE001     # must match main.c
EG_CMD_CALIB_BG = 0xEC0DE002         # must match main.c

# Walk test script: (prompt, seconds, kind, expected (in, out) or None).
# Directions alternate, so each walk ends where the next one starts and nobody
# has to cross the view between walks: every phase except 'prep' is scored.
# Left/right are the WALKER'S OWN left/right; the firmware maps that to in/out
# with EG_COUNT_INVERT (1: walking left -> right = in for a camera facing the
# room). kind: 'empty' / 'wait' = nobody crossing, 'walk_lr' / 'walk_rl' = one
# crossing, 'sit' = one still person, 'leave', 'prep' = transition (not scored).
def walk_script():
    s = [("STAND OUT OF VIEW", 20, "empty", (0, 0)),
         ("GET READY: stand on YOUR LEFT side, just out of view", 10, "prep", None)]
    for i in (1, 2, 3):
        s += [(f"WALK LEFT -> RIGHT NOW ({i}/3)", 12, "walk_lr", (1, 0)),
              ("WAIT on your right, out of view", 8, "wait", (0, 0)),
              (f"WALK RIGHT -> LEFT NOW ({i}/3)", 12, "walk_rl", (0, 1)),
              ("WAIT on your left, out of view", 8, "wait", (0, 0))]
    s += [("GET READY: go to a seat in view", 15, "prep", None),
          ("SIT IN VIEW, DON'T MOVE", 30, "sit", (0, 0)),
          ("LEAVE VIEW", 10, "leave", None),
          ("STAND OUT OF VIEW (final check)", 15, "empty", (0, 0))]
    return s


def own(path: Path):
    """Give files created under sudo back to the invoking user."""
    uid, gid = os.environ.get("SUDO_UID"), os.environ.get("SUDO_GID")
    if uid and gid:
        try:
            os.chown(path, int(uid), int(gid))
        except OSError:
            pass


def count_pngs(cls):
    d = DATASET / cls
    return sum(1 for _ in d.glob("*.png")) if d.is_dir() else 0


def ensure_dir(d: Path):
    if not d.is_dir():
        d.mkdir(parents=True, exist_ok=True)
        for q in (d, *d.parents):
            if q == ROOT:
                break
            own(q)


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None            # latest np.uint8 (120,160)
        self.frame_seq = 0
        self.frame_t = 0.0
        self.fps = 0.0
        self.spis_status = "starting"
        self.uart_status = "starting"
        self.det = None              # latest board frame dict (F line + boxes)
        self.det_seq = -1            # frame_seq the detections belong to
        self.png = b""
        self.png_seq = -1
        self.test = None             # dict while a walk test runs
        self.session = None          # Path of the current session dir
        self.files = {}
        self.stream_on = True        # Live/Pause toggle on the page
        self.streaming = False       # handshake currently armed
        self.board_fps = 0.0
        self.last_f_t = 0.0
        self.record = None           # None | "person" | "negative"
        self.rec_total = {c: count_pngs(c) for c in CLASSES}
        self.rec_run = {c: 0 for c in CLASSES}
        self.rec_skipped = 0
        self.rec_last = {}           # class -> last saved frame (dedupe)
        self.rec_pending = {}        # frame seq -> png path awaiting its boxes
        self.cmd_reset = False       # send EG_CMD_RESET_COUNTS on the SPIS thread
        self.reset_seen_t = 0.0      # time the board confirmed (EG_COUNTS_RESET)
        self.snap_every = 10.0       # walk test: one snapshot every N s (0 = none)
        self.fw_cfg = None           # board's EG_CFG boot line (tracker settings)
        self.last_snap = 0.0
        self.fast = False            # firmware answers the non-blocking preview
        self.test_pause = False      # --test-pause: snapshots only during the walk test
        self.spis_tune = None        # chosen SPI transfer size
        self.frame_fno = None        # board 'F' number of the shown image (fast mode)
        self.recent_dets = {}        # board frame number -> det (fast mode pairing)
        self.fw_stats = None         # latest EG_FRAME health line
        self.cmd_fps = None          # camera fps to send (EG_CMD_SET_FPS)
        self.cmd_calib = False       # send EG_CMD_CALIB_BG
        self.calib_seen_t = 0.0      # board started learning (EG_BG_CALIB)
        self.bg = None               # latest EG_BG line (parse_bg)
        self.bg_event = None         # (time, event) of the latest learned / light event
        self.bg_by_frame = {}        # board frame -> EG_BG line (dropped boxes for the image)
        self.clip = None             # dict while a clip is recorded (dataset/clips/...)
        self.recent_clips = []       # clips recorded since the page started (newest first)

    def test_running(self):
        return self.test is not None and self.test.get("kind") != "done"

    def want_stream(self):
        # The fast preview doesn't slow the board: keep it on during the walk test.
        return self.stream_on and (not self.test_running() or (self.fast and not self.test_pause))

    def snapshot_due(self):
        """Walk test: one frame every snap_every s, never during a WALK phase."""
        return (self.test_running() and self.snap_every > 0
                and not self.test.get("kind", "").startswith("walk")
                and self.test.get("end", 0) - time.time() > 2.5    # download must end before the
                and time.time() - self.last_snap >= self.snap_every)  # next (maybe WALK) phase

    # ---- session logging ---------------------------------------------------
    def log(self, name, obj):
        if self.session is None:
            return
        f = self.files.get(name)
        if f is None:
            p = self.session / name
            f = self.files[name] = open(p, "a", buffering=1)
            own(p)
        try:
            f.write(json.dumps(obj) + "\n")
        except ValueError:                   # closed by the other thread (clip stopped)
            pass

    def start_session(self):
        p = ROOT / "sessions" / time.strftime("%Y%m%d_%H%M%S")
        ensure_dir(p)
        self.close_session()
        self.session = p
        return p

    def start_clip(self, place):
        place = "".join(c if c.isalnum() or c in "-_" else "_" for c in place.strip())[:40] or "clip"
        p = clip_root() / f"{place}_{time.strftime('%Y%m%d_%H%M%S')}"
        ensure_dir(p)
        self.close_session()
        self.session = p
        self.clip = {"place": place, "dir": p, "start": time.time(), "frames": 0}
        self.cmd_reset = True                # every clip starts from in 0 / out 0
        self.stream_on = True
        self.log("clip.jsonl", {"t": time.time(), "event": "start", "place": place,
                                "fw_cfg": self.fw_cfg, "line_x": LINE_X})
        return p

    def stop_clip(self):
        if self.clip is None:
            return None
        c = self.clip
        self.log("clip.jsonl", {"t": time.time(), "event": "stop", "frames": c["frames"]})
        self.clip = None
        self.close_session()
        self.session = None                  # stop logging UART lines into the clip
        self.recent_clips.insert(0, {"name": c["dir"].name, "frames": c["frames"],
                                     "seconds": round(time.time() - c["start"], 1),
                                     "time": time.strftime("%H:%M:%S")})
        return c

    def delete_clip(self, name):
        """Delete a clip folder of dataset/clips/<subset> (frames, logs, annotation)."""
        d = (clip_root() / name).resolve()
        if d.parent != clip_root().resolve() or not d.is_dir():
            return False
        if self.clip is not None and self.clip["dir"].resolve() == d:
            self.stop_clip()
        shutil.rmtree(d)
        self.recent_clips = [c for c in self.recent_clips if c["name"] != name]
        print(f"Clip deleted: {d}")
        return True

    def close_session(self):
        for f in self.files.values():
            f.close()
        self.files = {}


S = State()
STOP = threading.Event()
SPIS_OPEN = threading.Event()        # set once the SPI channel is open


# ---------------------------------------------------------------- SPIS thread
def spis_loop(args):
    try:
        spis_stream(args)
    except Exception as exc:  # noqa: BLE001  (show it on the page)
        S.spis_status = f"SPIS error: {type(exc).__name__}: {exc} (board visible? udev rules, docs/getting_started.md section 2)"
        print(S.spis_status)


def show_frame(img, now, last, snapshot, fno=None):
    """Publish a downloaded frame; save it for the walk test / dataset."""
    with S.lock:
        S.fps = 0.8 * S.fps + 0.2 / max(now - last, 1e-3) if S.frame_seq else 0.0
        S.frame, S.frame_t, S.frame_fno = img, now, fno
        S.frame_seq += 1
        seq = S.frame_seq
        S.spis_status = "snapshot" if snapshot else "streaming"
    if S.session is not None and (snapshot or S.test_running() or S.clip):   # keep every frame
        d = S.session / "frames"
        ensure_dir(d)
        fp = d / f"{seq:06d}.png"
        Image.fromarray(img, mode="L").save(fp)
        own(fp)
        S.log("frames.jsonl", {"t": now, "seq": seq, "board_frame": fno, "file": fp.name,
                               "phase": S.test.get("index") if S.test else None,
                               "mean": round(float(img.mean()), 1)})
        if S.clip:
            S.clip["frames"] += 1
    if S.record:
        record_frame(S.record, img, fno if fno is not None else seq, now, args_min_change[0])


args_min_change = [2.0]


def send_commands(intf):
    """One pending command per call, written and confirmed with
    spis_fast.send_command (the board takes MSG_1 once per frame)."""
    if not (S.cmd_reset or S.cmd_fps or S.cmd_calib):
        return
    if S.cmd_reset:
        ok = FAST.send_command(intf, EG_CMD_RESET_COUNTS)
        S.cmd_reset = False
        S.log("phases.jsonl", {"t": time.time(), "event": "counts_reset_sent", "taken": ok})
    elif S.cmd_calib:
        ok = FAST.send_command(intf, EG_CMD_CALIB_BG)
        S.cmd_calib = False
        S.log("phases.jsonl", {"t": time.time(), "event": "calib_bg_sent", "taken": ok})
    elif S.cmd_fps:
        ok = FAST.send_command(intf, FAST.EG_CMD_SET_FPS | S.cmd_fps)
        S.log("phases.jsonl", {"t": time.time(), "event": "fps_sent", "fps": S.cmd_fps, "taken": ok})
        S.cmd_fps = None


def spis_fast_loop(intf, args):
    """Non-blocking preview. Returns False if the firmware doesn't support it."""
    pv = FAST.Preview(intf)
    S.spis_status = "checking for the fast-preview firmware"
    # Every EdgeGuard firmware answers the fast preview. Falling back to the
    # vendor handshake on a slow answer is dangerous: it writes
    # MSG_READ_REGISTER, which stops the board (it waits for the PC) and can
    # leave it stopped if that write is the last one to land. So keep asking,
    # unless --legacy-spis was given (vendor example firmware).
    t0 = time.time()
    while not pv.wait_frame(timeout=3.0):
        if STOP.is_set():
            return True
        FAST.resync(intf)
        pv.release()
        S.spis_status = (f"no answer from the board for {time.time() - t0:.0f} s: is it running? "
                         "(UART F lines below; if none: PWR_OFF twice, room empty)")
        print(S.spis_status)
    S.spis_status = "checking SPI transfer sizes"
    best, rows = FAST.autotune(intf, intf.mmap_read(FAST.SCU_CORE_MSG2), chunks=FAST.CHUNKS,
                               repeats=2, log=print)
    pv.freq, pv.chunk = best[0], best[1]
    S.spis_tune = (f"{best[1]} words/transfer: {best[2] * 1000:.0f} ms/frame "
                   f"(SDK {rows[0]['seconds'] * 1000:.0f} ms)")
    print("SPIS:", S.spis_tune)
    S.fast = True
    if args.fps:
        S.cmd_fps = args.fps
    last = last_req = time.time()
    while not STOP.is_set():
        send_commands(intf)
        walking = S.test_running() and S.test.get("kind", "").startswith("walk")
        snapshot = not S.want_stream() and not walking and S.snapshot_due()
        if not S.want_stream() and not snapshot:
            if pv.requested or S.streaming:
                pv.release()
                S.streaming = False
            S.spis_status = "paused (board at full speed)"
            time.sleep(0.1)
            last = time.time()
            continue
        S.streaming = True
        if not pv.requested:
            pv.request()
            last_req = time.time()
        if not pv.ready():
            if time.time() - last_req > 2:     # board rebooted: it cleared MSG_0
                stuck = time.time() - last
                if stuck > 5:
                    FAST.resync(intf)            # SPI reads out of step after a bad transfer
                    pv.release()
                pv.request()
                last_req = time.time()
                S.spis_status = ("no frame for 2 s: asking again" if stuck < 20 else
                                 f"no frame for {stuck:.0f} s: stop this page (Ctrl+C) and start it "
                                 "again; if that does not help, PWR_OFF twice (room empty)")
            time.sleep(0.002)
            continue
        raw, fno = pv.fetch()
        if snapshot:
            pv.release()
            S.streaming = False
            S.last_snap = time.time()
        else:
            pv.request()                       # the board copies the next frame meanwhile
            last_req = time.time()
        now = time.time()
        show_frame(FAST.descramble(raw), now, last, snapshot, fno)
        last = now
    return True


def spis_stream(args):
    intf = FAST.connect(args.sdk, freq=args.freq, p=args.p)
    SPIS_OPEN.set()
    msg = intf.SCU_CORE_MSG0_ADDR
    try:
        if not args.legacy_spis and spis_fast_loop(intf, args):
            return
        while not STOP.is_set():
            S.spis_status = "waiting for firmware (register access)"
            t0 = time.time()
            while intf.mmap_read(msg) != MSG_READ_REGISTER and not STOP.is_set():
                intf.mmap_write(msg, MSG_READ_REGISTER)
                if time.time() - t0 > 5:
                    S.spis_status = "no answer from firmware: is the board running?"
                    t0 = time.time()
            size = intf.mmap_read(CAMIF_IMG_SIZE_CFG_ADDR)
            w, h = size & 0xFFFF, (size >> 16) & 0xFFFF
            addr = NNPA_MEM_BASE + intf.mmap_read(INPUT_START_MADDR_ADDR) * 16
            if (w, h) != (160, 120):
                S.spis_status = f"unexpected image size {w}x{h}; retrying"
                time.sleep(1)
                continue
            n_words = (w * h + 3) // 4
            S.streaming = False
            last = time.time()
            while not STOP.is_set():
                send_commands(intf)
                walking = S.test_running() and S.test.get("kind", "").startswith("walk")
                # a pending snapshot is cancelled when a WALK phase starts
                snapshot = not S.want_stream() and not walking and (
                    S.snapshot_due() or (S.streaming and S.test_running()))
                if not S.want_stream() and not snapshot:
                    if S.streaming:            # releases the firmware if it is waiting
                        intf.mmap_write(msg, MSG_NO_STREAMING)
                        S.streaming = False
                    S.spis_status = ("paused during walk test (board at full speed)" if S.test
                                     else "paused (board at full speed)")
                    time.sleep(0.1)
                    last = time.time()
                    continue
                if not S.streaming:
                    intf.mmap_write(msg, MSG_WAIT_IMAGE_READY)
                    S.streaming = True
                    last = time.time()
                if intf.mmap_read(msg) != MSG_IMAGE_READY_FOR_DL:
                    if time.time() - last > 5:     # board rebooted / handshake lost
                        S.spis_status = "no frame for 5 s: re-syncing"
                        break
                    time.sleep(0.002)
                    continue
                raw = intf.mmap_readburst(addr, n_words, byte_array=True)
                if snapshot:                   # one frame only, then let the board run
                    intf.mmap_write(msg, MSG_NO_STREAMING)
                    S.streaming = False
                    S.last_snap = time.time()
                else:
                    intf.mmap_write(msg, MSG_WAIT_IMAGE_READY)
                now = time.time()
                show_frame(descramble_nnpa_image(raw, h, w), now, last, snapshot)
                last = now
    finally:
        # Release the firmware: it waits in the handshake while MSG is WAIT/READY.
        # A write can be lost while the chip sleeps between frames: check it landed.
        for _ in range(50):
            intf.mmap_write(msg, MSG_NO_STREAMING)
            if intf.mmap_read(msg) == MSG_NO_STREAMING:
                break
            time.sleep(0.02)
        S.spis_status = "stopped"
        FAST.close(intf)


# ---------------------------------------------------------------- UART thread
def uart_loop(args):
    while True:
        try:
            if args.uart.startswith("ftdi://") and not args.no_spis_wait:
                SPIS_OPEN.wait(10)          # pyftdi: open the SPI channel first
            ser = FAST.open_uart(args.uart, timeout=0.5)
        except Exception as exc:  # noqa: BLE001
            S.uart_status = f"cannot open {args.uart}: {exc}"
            time.sleep(2)
            continue
        S.uart_status = "connected (waiting for F lines; run mode only)"
        asm = FrameAssembler()
        buf = b""
        while True:
            chunk = ser.read(4096)
            now = time.time()
            if not chunk:
                done = asm.flush() if asm.cur and now - asm.cur["t"] > 0.3 else None
                if done:
                    publish_det(done)
                continue
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                line = clean_line(raw)
                S.log("uart.jsonl", {"t": now, "line": line})
                if "COUNTS_RESET" in line:
                    S.reset_seen_t = now
                if "EG_BG_CALIB" in line:
                    S.calib_seen_t = now
                bgl = parse_bg(line)
                if bgl:
                    with S.lock:
                        S.bg = bgl
                        if bgl["event"]:
                            S.bg_event = (now, bgl["event"])
                        S.bg_by_frame[bgl["frame"]] = bgl
                        for k in [k for k in S.bg_by_frame if k < bgl["frame"] - 40]:
                            S.bg_by_frame.pop(k)
                    continue
                if line.startswith("EG_CFG"):
                    S.fw_cfg = line[len("EG_CFG"):].strip()
                stats = parse_stats(line)
                if stats:
                    S.fw_stats = stats
                p = parse_line(line)
                if p is None:
                    continue
                done = asm.feed(p[0], p[1], now)
                if done:
                    publish_det(done)
                if p[0] == "F":
                    S.uart_status = "run mode: detections live"


def publish_det(det):
    with S.lock:
        S.det = det
        S.det_seq = S.frame_seq          # legacy: the frame downloaded just before this F line
        S.recent_dets[det["frame"]] = det
        for k in [k for k in S.recent_dets if k < det["frame"] - 40]:
            S.recent_dets.pop(k)
        if S.last_f_t:
            dt = det["t"] - S.last_f_t
            if 0 < dt < 10:
                S.board_fps = 0.8 * S.board_fps + 0.2 / dt if S.board_fps else 1.0 / dt
        S.last_f_t = det["t"]
        png = S.rec_pending.pop(det["frame"] if S.fast else S.det_seq, None)
    S.log("dets.jsonl", dict(det, seq=S.det_seq))
    if png is not None:
        write_sidecar(png, det)


def write_sidecar(png, det):
    """What the board detected on this frame (draft labels / hard negatives)."""
    side = png.with_suffix(".json")
    side.write_text(json.dumps({"board_frame": det["frame"], "boxes": det["boxes"],
                                "complete": det.get("complete", True)}))
    own(side)


# ---------------------------------------------------------------- dataset recording
def record_frame(cls, img, seq, t, min_change):
    """seq: board frame number (fast preview) or download number (legacy)."""
    last = S.rec_last.get(cls)
    if last is not None and float(np.abs(img.astype(np.int16) - last).mean()) < min_change:
        S.rec_skipped += 1
        return
    d = DATASET / cls
    ensure_dir(d)
    ts = time.strftime("%Y%m%d_%H%M%S", time.localtime(t)) + f"_{int(t * 1000) % 1000:03d}"
    p = d / f"board_{ts}_{seq:06d}.png"
    Image.fromarray(img, mode="L").save(p)
    own(p)
    with S.lock:
        S.rec_last[cls] = img.astype(np.int16)
        S.rec_total[cls] += 1
        S.rec_run[cls] += 1
        det = S.recent_dets.get(seq) if S.fast else None
        if det is None:                  # boxes not on the UART yet: write when they arrive
            S.rec_pending[seq] = p
        for k in [k for k in S.rec_pending if k < seq - 5]:   # no UART (stream mode): no sidecar
            S.rec_pending.pop(k)
    if det is not None:
        write_sidecar(p, det)


# ---------------------------------------------------------------- walk test
def test_loop():
    steps = walk_script()
    S.log("phases.jsonl", {"t": time.time(), "event": "test_start",
                           "script": [[p, d, k, e] for p, d, k, e in steps]})
    t_start = time.time() + 5
    S.test = {"index": -1, "prompt": "GET READY: the test starts in", "kind": "prep",
              "end": t_start, "n": len(steps)}
    while time.time() < t_start:
        if S.test is None:
            return
        time.sleep(0.05)
    for i, (prompt, dur, kind, exp) in enumerate(steps):
        if S.test is None:
            S.log("phases.jsonl", {"t": time.time(), "event": "test_aborted"})
            return
        t0 = time.time()
        S.test = {"index": i, "prompt": prompt, "kind": kind, "end": t0 + dur, "n": len(steps)}
        S.log("phases.jsonl", {"t": t0, "event": "phase", "index": i, "prompt": prompt,
                               "kind": kind, "seconds": dur, "expected": exp})
        while time.time() < t0 + dur:
            if S.test is None:
                break
            time.sleep(0.05)
    S.log("phases.jsonl", {"t": time.time(), "event": "test_end"})
    S.test = {"index": len(steps), "prompt": "TEST DONE - thank you", "kind": "done",
              "end": time.time(), "n": len(steps)}


# ---------------------------------------------------------------- rendering
try:
    FONT = ImageFont.truetype("DejaVuSans-Bold.ttf", 18)
    FONT_S = ImageFont.truetype("DejaVuSans.ttf", 14)
except OSError:
    FONT = FONT_S = ImageFont.load_default()


def render_png():
    with S.lock:
        img, seq, det, det_seq = S.frame, S.frame_seq, S.det, S.det_seq
        paused = not S.streaming
        own_det = S.recent_dets.get(S.frame_fno) if S.fast and S.frame_fno is not None else None
        own_bg = S.bg_by_frame.get(S.frame_fno) if S.fast and S.frame_fno is not None else None
        key = (seq, det["frame"] if det else None, paused, own_det is not None, own_bg is not None)
        if key == S.png_seq:
            return S.png
    if img is None:
        return b""
    big = Image.fromarray(img, mode="L").resize((160 * SCALE, 120 * SCALE), Image.NEAREST).convert("RGB")
    d = ImageDraw.Draw(big)
    d.line([(LINE_X * SCALE, 0), (LINE_X * SCALE, 120 * SCALE)], fill=(255, 40, 40), width=3)
    if paused:
        d.rectangle([0, 120 * SCALE - 30, 640, 120 * SCALE], fill=(0, 0, 0))
        d.text((8, 120 * SCALE - 26), "IMAGE PAUSED - orange boxes are LIVE, drawn on this OLD image",
               fill=(255, 170, 40), font=FONT)
    # Streaming: only boxes that belong to this frame (fast preview: matched by
    # the board frame number). Paused: the latest boxes, in orange.
    if S.fast and not paused:
        boxes = own_det["boxes"] if own_det else []
    else:
        boxes = det["boxes"] if det is not None and (paused or det_seq >= seq - 1) else []
    if own_bg and not paused:              # boxes the background gate dropped on this frame
        for x0, y0, x1, y1, fg, drop in own_bg["boxes"]:
            if not drop:
                continue
            r = [x0 * SCALE, y0 * SCALE, x1 * SCALE, y1 * SCALE]
            for k in range(r[0], r[2], 12):     # dashed outline
                d.line([(k, r[1]), (min(k + 6, r[2]), r[1])], fill=(255, 60, 60), width=2)
                d.line([(k, r[3]), (min(k + 6, r[2]), r[3])], fill=(255, 60, 60), width=2)
            for k in range(r[1], r[3], 12):
                d.line([(r[0], k), (r[0], min(k + 6, r[3]))], fill=(255, 60, 60), width=2)
                d.line([(r[2], k), (r[2], min(k + 6, r[3]))], fill=(255, 60, 60), width=2)
            d.text((r[0] + 4, r[3] - 16), "bg" if fg == 255 else f"bg {fg}%", fill=(255, 90, 90), font=FONT_S)
    if det is not None:
        for b in boxes:
            r = [b["x0"] * SCALE, b["y0"] * SCALE, b["x1"] * SCALE, b["y1"] * SCALE]
            col = (255, 150, 30) if paused else (40, 255, 80)   # orange: not this image's boxes
            d.rectangle(r, outline=col, width=3)
            d.text((r[0] + 4, r[1] + 2), f"{b['score']}%", fill=col, font=FONT_S)
        txt = f"in {det['in']}   out {det['out']}   visible {det['visible']}"
        d.rectangle([0, 0, 330, 28], fill=(0, 0, 0))
        d.text((8, 4), txt, fill=(255, 255, 255), font=FONT)
    out = io.BytesIO()
    big.save(out, format="PNG")
    with S.lock:
        S.png, S.png_seq = out.getvalue(), key
    return S.png


def state_json():
    with S.lock:
        img = S.frame
        st = {
            "seq": S.frame_seq,
            "time": time.strftime("%H:%M:%S", time.localtime(S.frame_t)) if S.frame_t else "-",
            "age": round(time.time() - S.frame_t, 1) if S.frame_t else None,
            "mean": round(float(img.mean()), 1) if img is not None else None,
            "fps": round(S.fps, 2),
            "board_fps": round(S.board_fps, 2),
            "stream_on": S.stream_on, "streaming": S.streaming,
            "record": S.record, "rec_total": S.rec_total, "rec_run": S.rec_run,
            "rec_skipped": S.rec_skipped, "dataset": str(DATASET.relative_to(ROOT)),
            "snap_every": S.snap_every,
            "next_snap": (max(0.0, round(S.last_snap + S.snap_every - time.time(), 1))
                          if S.test_running() and S.snap_every else None),
            "reset_seen": (time.strftime("%H:%M:%S", time.localtime(S.reset_seen_t))
                           if S.reset_seen_t else None),
            "reset_pending": S.cmd_reset,
            "calib_pending": S.cmd_calib,
            "calib_seen": (time.strftime("%H:%M:%S", time.localtime(S.calib_seen_t))
                           if S.calib_seen_t else None),
            "bg": S.bg and {k: S.bg[k] for k in ("state", "changed", "g_ncc", "mean", "mean_bg",
                                                  "kept", "drop")},
            "bg_event": (S.bg_event and [time.strftime("%H:%M:%S", time.localtime(S.bg_event[0])),
                                         S.bg_event[1]]),
            "fw_cfg": S.fw_cfg,
            "fast": S.fast, "spis_tune": S.spis_tune, "fw_stats": S.fw_stats,
            "frame_fno": S.frame_fno,
            "spis": S.spis_status, "uart": S.uart_status,
            "board_frame": S.det["frame"] if S.det else None,
            "in": S.det["in"] if S.det else None, "out": S.det["out"] if S.det else None,
            "visible": S.det["visible"] if S.det else None,
            "dets": S.det["dets"] if S.det else None,
            "session": str(S.session.relative_to(ROOT)) if S.session else None,
            "recent_clips": S.recent_clips[:10],
            "clip": S.clip and {"dir": str(S.clip["dir"].relative_to(ROOT)), "name": S.clip["dir"].name,
                                "frames": S.clip["frames"],
                                "seconds": round(time.time() - S.clip["start"], 1)},
        }
    t = S.test
    if t is not None:
        st["test"] = {"index": t["index"], "n": t["n"], "prompt": t["prompt"], "kind": t["kind"],
                      "remaining": max(0.0, round(t["end"] - time.time(), 1))}
    return json.dumps(st).encode()


PAGE = (Path(__file__).resolve().parent / "live_web.html")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):   # keep the console quiet
        pass

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/state.json":
            self.send(200, state_json(), "application/json")
        elif path == "/frame.png":
            png = render_png()
            self.send(200 if png else 503, png or b"no frame yet", "image/png" if png else "text/plain")
        else:
            self.send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path.startswith("/clip/start"):
            from urllib.parse import parse_qs, urlparse
            place = parse_qs(urlparse(self.path).query).get("place", ["clip"])[0]
            if S.test_running():
                self.send(409, b"walk test running", "text/plain")
                return
            S.stop_clip()
            print(f"Clip recording to {S.start_clip(place)}")
            self.send(200, b"ok", "text/plain")
        elif self.path.startswith("/clip/delete"):
            from urllib.parse import parse_qs, urlparse
            name = parse_qs(urlparse(self.path).query).get("name", [""])[0]
            ok = bool(name) and S.delete_clip(name)
            self.send(200 if ok else 404, b"ok" if ok else b"no such clip", "text/plain")
        elif self.path == "/clip/stop":
            c = S.stop_clip()
            if c:
                print(f"Clip saved: {c['dir']} ({c['frames']} frames)")
            self.send(200, b"ok", "text/plain")
        elif self.path == "/start_test":
            if S.clip is not None:
                self.send(409, b"clip recording", "text/plain")
                return
            if S.test is None or S.test.get("kind") == "done":
                p = S.start_session()
                print(f"Walk test started, logging to {p}")
                S.cmd_reset = True           # every test starts from in 0 / out 0
                S.last_snap = 0.0            # first snapshot right away
                S.test = {"index": -1, "prompt": "starting", "kind": "prep", "end": time.time(), "n": 0}
                threading.Thread(target=test_loop, daemon=True).start()
            self.send(200, b"ok", "text/plain")
        elif self.path == "/stop_test":
            S.test = None
            self.send(200, b"ok", "text/plain")
        elif self.path == "/reset_counts":
            S.cmd_reset = True
            self.send(200, b"ok", "text/plain")
        elif self.path == "/calib_bg":
            S.cmd_calib = True
            self.send(200, b"ok", "text/plain")
        elif self.path.startswith("/preview/"):
            S.stream_on = self.path.endswith("/on")
            self.send(200, b"ok", "text/plain")
        elif self.path.startswith("/record/"):
            cls = self.path.rsplit("/", 1)[1]
            S.record = cls if cls in CLASSES else None
            if S.record:
                S.stream_on = True          # recording needs frames
                S.rec_last.pop(S.record, None)
            self.send(200, b"ok", "text/plain")
        else:
            self.send(404, b"not found", "text/plain")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sdk", default=default_sdk(), help=SDK_HELP)
    ap.add_argument("-p", default=None, help="FTDI URL, e.g. ftdi://ftdi:4232hp/2 (default: found by the SDK)")
    ap.add_argument("--freq", type=float, default=10e6, help="SPI clock in Hz")
    ap.add_argument("--uart", default=FAST.UART_URL,
                    help="board UART: pyftdi URL (default, needed next to SPIS without sudo) or /dev/tty...")
    ap.add_argument("--no-spis-wait", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-uart", action="store_true", help="preview only (stream mode)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 = reachable from other machines")
    ap.add_argument("--min-change", type=float, default=2.0,
                    help="recording: skip a frame whose mean |difference| to the last saved one is below this")
    ap.add_argument("--test-snapshot-s", type=float, default=10.0,
                    help="walk test with --test-pause or old firmware: one image every N s outside WALK phases")
    ap.add_argument("--test-pause", action="store_true",
                    help="pause the image during the walk test even with the fast preview")
    ap.add_argument("--legacy-spis", action="store_true",
                    help="use the vendor handshake (board waits for each download)")
    ap.add_argument("--fps", type=int, default=0, help="set the camera frame rate at start (EG_CMD_SET_FPS)")
    ap.add_argument("--clips-subset", default="aidge_15fps",
                    help="clips go to dataset/clips/<this>/ (model_fps, default %(default)s)")
    args = ap.parse_args()
    set_clip_subset("".join(c if c.isalnum() or c in "-_" else "_" for c in args.clips_subset))
    check_sdk(args.sdk)
    S.snap_every = args.test_snapshot_s
    S.test_pause = args.test_pause
    args_min_change[0] = args.min_change

    spis = threading.Thread(target=spis_loop, args=(args,), daemon=True)
    spis.start()
    if args.no_uart:
        S.uart_status = "disabled (--no-uart)"
    else:
        threading.Thread(target=uart_loop, args=(args,), daemon=True).start()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"EdgeGuard live viewer on http://{args.host}:{args.port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        S.test = None
        STOP.set()
        spis.join(timeout=3)     # writes MSG_NO_STREAMING so the board runs freely
        S.close_session()
        print("stopped")


if __name__ == "__main__":
    main()
