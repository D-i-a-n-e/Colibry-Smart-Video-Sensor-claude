#!/usr/bin/env python3
"""Per-phase report of a walk test recorded by tools/uart_log.py.

    python tools/walk_report.py walk_sessions/<time>
    python tools/walk_report.py walk_sessions/<time> --replay match_dist=60,max_missed=4,score=60

Without --replay the numbers are what the board printed (detections and the
in/out counters from its 'F' lines). With --replay the board's logged boxes are
run again through a Python copy of the firmware tracker (update_tracks in
edgeguard_postproc.c) with the given parameters, so tracking settings can be
tuned against the walk test without reflashing. Replaying with the board's own
settings must reproduce the board's counts: that is checked and printed.

Replay limits: boxes come after the board's score threshold (0.50) and NMS, so
'score' can only be raised, and a box line lost to UART corruption is missing
from the replay (such frames are counted as 'incomplete').
"""
import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Firmware versions, for --board (what the session was recorded with) and as
# starting points for --replay:
#   v0 (0a2c687): no static filter, containment 70
#   v1 (ea81699): anchor static filter (3 px), containment 55   <- both walk sessions
#   v2 (04707c9): window static filter relative to box size,
#       containment 40, dead band 15, 2 frames per side, 2x size gate (w and h)
#   v3 (4cd1d40): v2 static filter + containment 40, but v1-style
#       counting (dead band 8, 1 frame per side) and a height-only 2x size gate:
#       v2's counting rules missed 4 of 10 passes in the open-room session 212845
#   v4 (current app_config.h): v3 with its frame counts set as durations
#       (static 5 s, max missed 1.5 s, 0.5 s per side), turned into frames at
#       the board's frame rate exactly like main.c apply_fps(). Same as v3 at 2 fps.
COMMON = dict(score=50, match_iou=20, match_dist=30, min_hits=2, max_missed=3,
              line=80, min_h=12, static_frames=10, static_px=3, static_refuse=0, still_zero_v=0, static_gate=0, jitter_damp=0, gate_h_only=0, invert=0, min_travel=0, max_w=0)
FIRMWARE = {
    "v0": dict(COMMON, hyst=6, contain=70, static_frames=0, static_mode=1, static_pct=0,
               side_confirm=1, size_gate=0),
    "v1": dict(COMMON, hyst=6, contain=55, static_mode=1, static_pct=0, side_confirm=1, size_gate=0),
    "v2": dict(COMMON, hyst=15, contain=40, static_mode=2, static_pct=50, static_refuse=0,
               side_confirm=2, size_gate=20),
    "v3": dict(COMMON, hyst=8, contain=40, static_mode=2, static_pct=50, static_refuse=0,
               side_confirm=1, size_gate=20, gate_h_only=1, min_travel=30, invert=1),
}
FIRMWARE["v4"] = dict(FIRMWARE["v3"], static_ms=5000, missed_ms=1500, side_ms=500)
BOARD = FIRMWARE["v4"]


def frames_for_ms(ms, fps, hi=255):
    """Same rounding as main.c frames_for_ms()."""
    return max(1, min(hi, (ms * fps + 500) // 1000))


def at_fps(p, fps):
    """Settings given as durations (v4) -> frame counts at this frame rate."""
    p = dict(p)
    if "static_ms" in p:
        p["static_frames"] = frames_for_ms(p["static_ms"], fps) if p["static_ms"] else 0
    if "missed_ms" in p:
        p["max_missed"] = frames_for_ms(p["missed_ms"], fps)
    if "side_ms" in p:
        p["side_confirm"] = frames_for_ms(p["side_ms"], fps)
    return p


def session_fps(session: Path):
    """Board frame rate from the UART log: boot banner, EG_CFG or EG_FPS_SET
    lines (the last one seen before the first test phase wins). Logs from
    firmware before the fps option ran at 2 fps."""
    import re
    fps, first_phase = None, None
    for ln in (session / "phases.jsonl").read_text().splitlines():
        e = json.loads(ln)
        if e["event"] == "phase":
            first_phase = e["t"]
            break
    p = session / "uart.jsonl"
    changes = []
    for ln in (p.read_text().splitlines() if p.exists() else []):
        d = json.loads(ln)
        m = (re.search(r"EG_FPS_SET (\d+)", d["line"]) or re.search(r"EG_CFG .*fps=(\d+)", d["line"])
             or re.search(r"person counter \(mode \d+, (\d+) fps\)", d["line"]))
        if m:
            changes.append((d["t"], int(m.group(1))))
    before = [f for t, f in changes if first_phase is None or t <= first_phase]
    during = {f for t, f in changes if first_phase is not None and t > first_phase}
    fps = before[-1] if before else (changes[0][1] if changes else 2)
    if during - {fps}:
        print(f"WARNING: the frame rate changed during the session ({sorted(during)}); replay uses {fps} fps")
    return fps
# Keys: static_mode 1 = anchor (centre within static_px of where it stopped),
# 2 = window (centre range over the still streak within max(static_px,
# static_pct % of box width); a static track keeps that tolerance and only
# accepts detections inside it if static_refuse=1; with 0 it can follow a
# person who walks out of it, turning dynamic, so that walk is still counted). side_confirm = matched frames needed on a side
# before it counts as that track's side. size_gate = refuse a track match whose
# box width or height changes more than size_gate/10 times (20 = 2x, 0 = off).
# max_w (replay only) drops boxes wider than max_w px.
# Experiments tried on the two walk sessions and NOT adopted (each lost a real
# walk): static_refuse=1, still_zero_v=1, static_gate=13/15, jitter_damp=1 -
# a slow walker close to the camera moves 4-24 px/frame, the same as a shelf's
# box flicker (16-20 px), so no displacement rule separates them.
MAX_TRACKS = 16


def cdiv(a, b):
    """C integer division (truncates toward zero)."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def iou_pct(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0
    inter = (ix1 - ix0) * (iy1 - iy0)
    uni = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return 0 if uni <= 0 else (inter * 100) // uni


@dataclass
class Track:
    id: int
    box: tuple
    cx: int = 0
    cy: int = 0
    vx: int = 0
    vy: int = 0
    hits: int = 1
    missed: int = 0
    side: int = 0
    ax: int = 0
    ay: int = 0
    still: int = 0
    is_static: bool = False
    mnx: int = 0
    mxx: int = 0
    mny: int = 0
    mxy: int = 0
    tol: int = 0
    cand: int = 0
    cand_n: int = 0
    bx: int = 0          # centre x where the track was born (min_travel)

    def set_box(self, b):
        self.box = b
        self.cx, self.cy = cdiv(b[0] + b[2], 2), cdiv(b[1] + b[3], 2)


@dataclass
class Tracker:
    p: dict
    tracks: list = field(default_factory=lambda: [None] * MAX_TRACKS)
    next_id: int = 1
    count_in: int = 0
    count_out: int = 0
    frame: int = 0
    events: list = field(default_factory=list)   # side changes of confirmed tracks
    history: dict = field(default_factory=dict)  # track id -> [(frame, cx, cy, w, h)]

    def side_of(self, cx):
        if cx < self.p["line"] - self.p["hyst"]:
            return -1
        if cx > self.p["line"] + self.p["hyst"]:
            return 1
        return 0

    def static_refuses(self, t, dcx, dcy):
        """A static track only takes detections inside its tolerance (v2)."""
        return (self.p["static_mode"] == 2 and self.p.get("static_refuse", 0) and t.is_static and
                (abs(dcx - t.ax) > t.tol or abs(dcy - t.ay) > t.tol))

    def update_static(self, t, w):
        p = self.p
        if not p["static_frames"]:
            return
        if p["static_mode"] == 1:
            if abs(t.cx - t.ax) > p["static_px"] or abs(t.cy - t.ay) > p["static_px"]:
                t.ax, t.ay, t.still, t.is_static = t.cx, t.cy, 0, False
            else:
                t.still = min(t.still + 1, 255)
                t.is_static = t.is_static or t.still >= p["static_frames"]
            return
        tol = max(p["static_px"], p["static_pct"] * w // 100)
        if t.is_static:
            if abs(t.cx - t.ax) <= t.tol and abs(t.cy - t.ay) <= t.tol:
                return
            t.is_static = False
        nx0, nx1 = min(t.mnx, t.cx), max(t.mxx, t.cx)
        ny0, ny1 = min(t.mny, t.cy), max(t.mxy, t.cy)
        if nx1 - nx0 <= tol and ny1 - ny0 <= tol:
            t.mnx, t.mxx, t.mny, t.mxy = nx0, nx1, ny0, ny1
            t.still = min(t.still + 1, 255)
            if t.still >= p["static_frames"]:
                t.is_static = True
                t.ax, t.ay = cdiv(nx0 + nx1, 2), cdiv(ny0 + ny1, 2)
                t.tol = tol
        else:
            t.mnx = t.mxx = t.cx
            t.mny = t.mxy = t.cy
            t.still = 0

    def size_jump(self, t, db):
        g = self.p["size_gate"]
        if t.is_static and self.p.get("static_gate"):
            g = self.p["static_gate"]     # a static object only takes a box of its own size
        if not g:
            return False
        tw, th = max(t.box[2] - t.box[0], 1), max(t.box[3] - t.box[1], 1)
        dw, dh = max(db[2] - db[0], 1), max(db[3] - db[1], 1)
        if self.p.get("gate_h_only"):    # a walker's width swings 22..111 px, height doesn't
            return th * 10 > g * dh or dh * 10 > g * th
        return tw * 10 > g * dw or dw * 10 > g * tw or th * 10 > g * dh or dh * 10 > g * th

    def predict(self, t):
        steps = t.missed + 1
        dx, dy = t.vx * steps, t.vy * steps
        if self.p.get("still_zero_v") and (t.is_static or t.still >= self.p["still_zero_v"]):
            dx = dy = 0          # jittering in place: its 'velocity' is just box flicker
        b = t.box
        return t.cx + dx, t.cy + dy, (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)

    def step(self, dets, no_new=False):
        """dets: list of (x0, y0, x1, y1) sorted by score. Returns crossings (in, out).
        no_new: detections only continue tracks (firmware no_new_tracks, light hold)."""
        p = self.p
        max_d2 = p["match_dist"] ** 2
        det_used = [False] * len(dets)
        trk_used = [False] * MAX_TRACKS
        cin = cout = 0
        for d, db in enumerate(dets):
            dcx, dcy = cdiv(db[0] + db[2], 2), cdiv(db[1] + db[3], 2)
            best, best_iou, best_d2 = -1, 0, max_d2 + 1
            for ti, t in enumerate(self.tracks):
                if t is None or trk_used[ti]:
                    continue
                if self.size_jump(t, db) or self.static_refuses(t, dcx, dcy):
                    continue
                _, _, pbox = self.predict(t)
                iou = iou_pct(db, pbox)
                if iou >= p["match_iou"] and iou > best_iou:
                    best, best_iou = ti, iou
            if best < 0:
                for ti, t in enumerate(self.tracks):
                    if t is None or trk_used[ti]:
                        continue
                    if self.size_jump(t, db) or self.static_refuses(t, dcx, dcy):
                        continue
                    px, py, _ = self.predict(t)
                    d2 = (dcx - px) ** 2 + (dcy - py) ** 2
                    if d2 <= max_d2 and d2 < best_d2:
                        best, best_d2 = ti, d2
            if best >= 0:
                t = self.tracks[best]
                steps = t.missed + 1
                mvx, mvy = cdiv(dcx - t.cx, steps), cdiv(dcy - t.cy, steps)
                trk_used[best] = det_used[d] = True
                jtol = max(p["static_px"], p["static_pct"] * (db[2] - db[0]) // 100)
                if p.get("jitter_damp") and abs(mvx) <= jtol and abs(mvy) <= jtol:
                    t.vx, t.vy = cdiv(t.vx, 2), cdiv(t.vy, 2)   # box jitter, not motion: decay
                elif t.hits <= 1:
                    t.vx, t.vy = mvx, mvy
                else:
                    t.vx, t.vy = cdiv(t.vx + mvx, 2), cdiv(t.vy + mvy, 2)
                old_cx = t.cx
                t.set_box(db)
                self.history.setdefault(t.id, []).append((self.frame, t.cx, t.cy, db[2] - db[0], db[3] - db[1]))
                t.hits = min(t.hits + 1, 255)
                t.missed = 0
                self.update_static(t, db[2] - db[0])
                s = self.side_of(t.cx)
                if s != 0:
                    if s == t.cand:
                        t.cand_n = min(t.cand_n + 1, 255)
                    else:
                        t.cand, t.cand_n = s, 1
                if s != 0 and t.cand_n >= p["side_confirm"]:
                    if t.side == 0:
                        t.side = s
                    elif (s != t.side and t.hits >= p["min_hits"]
                          and abs(t.cx - t.bx) < p.get("min_travel", 0)):
                        pass            # not travelled far enough yet: keep the old side
                    elif s != t.side and t.hits >= p["min_hits"]:
                        self.events.append(dict(frame=self.frame, id=t.id, to=s, counted=not t.is_static,
                                                from_cx=old_cx, cx=t.cx, w=db[2] - db[0], h=db[3] - db[1],
                                                steps=steps, hits=t.hits))
                        if not t.is_static:
                            if (s > 0) != bool(p.get("invert")):
                                cin += 1
                            else:
                                cout += 1
                        t.side = s
        for ti, t in enumerate(self.tracks):
            if t is None or trk_used[ti]:
                continue
            t.missed += 1
            if t.missed > (p["static_frames"] if t.is_static else p["max_missed"]):
                self.tracks[ti] = None
        for d, db in enumerate(dets):
            if det_used[d] or no_new:
                continue
            for ti in range(MAX_TRACKS):
                if self.tracks[ti] is None:
                    t = Track(id=self.next_id, box=db)
                    self.next_id = self.next_id + 1 or 1
                    t.set_box(db)
                    self.history.setdefault(t.id, []).append((self.frame, t.cx, t.cy, db[2] - db[0], db[3] - db[1]))
                    t.ax, t.ay = t.cx, t.cy
                    t.bx = t.cx
                    t.mnx = t.mxx = t.cx
                    t.mny = t.mxy = t.cy
                    s = self.side_of(t.cx)
                    t.cand, t.cand_n = s, 1 if s else 0
                    t.side = s if p["side_confirm"] <= 1 else 0
                    self.tracks[ti] = t
                    break
        self.count_in += cin
        self.count_out += cout
        self.frame += 1
        return cin, cout

    def visible(self):
        return sum(1 for t in self.tracks if t is not None and t.missed == 0 and not t.is_static
                   and t.hits >= self.p["min_hits"])


def load(session: Path):
    phases, end = [], None
    for ln in (session / "phases.jsonl").read_text().splitlines():
        e = json.loads(ln)
        if e["event"] == "phase":
            phases.append(e)
        elif e["event"] in ("test_end", "test_aborted"):
            end = e["t"]
    for i, ph in enumerate(phases):
        ph["t_end"] = phases[i + 1]["t"] if i + 1 < len(phases) else (end or ph["t"] + ph["seconds"])
    frames = [json.loads(ln) for ln in (session / "dets.jsonl").read_text().splitlines()]
    return phases, frames


def board_crossings(frames):
    """Per-frame (in, out) increments from the board's cumulative counters.

    A counter change is accepted only when the next frame confirms it, so a
    single corrupted line cannot fake a crossing; a drop means a reboot.
    """
    inc = [(0, 0)] * len(frames)
    prev = None
    for i, f in enumerate(frames):
        cur = (f["in"], f["out"])
        nxt = (frames[i + 1]["in"], frames[i + 1]["out"]) if i + 1 < len(frames) else cur
        if prev is None:
            prev = cur
            continue
        if cur != prev and cur == nxt:
            if cur[0] >= prev[0] and cur[1] >= prev[1]:
                inc[i] = (cur[0] - prev[0], cur[1] - prev[1])
            prev = cur
    return inc


def contained(a, b, pct):
    ix0, iy0, ix1, iy1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return False
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return smaller > 0 and (ix1 - ix0) * (iy1 - iy0) * 100 > pct * smaller


def replay(frames, p, tracker=None):
    """Re-run filtering + tracking on the logged boxes (already score-sorted by
    the board). 'contain' re-applies the containment test to the logged boxes,
    which can only remove more boxes than the board did."""
    tr = tracker or Tracker(p)
    out = []
    for f in frames:
        dets = []
        for b in f["boxes"]:
            box = (b["x0"], b["y0"], b["x1"], b["y1"])
            if b["score"] < p["score"] or b["y1"] - b["y0"] < p["min_h"]:
                continue
            if p["max_w"] and b["x1"] - b["x0"] > p["max_w"]:
                continue
            if p["contain"] and any(contained(box, d, p["contain"]) for d in dets):
                continue
            dets.append(box)
        out.append((tr.step(dets, f.get("no_new", False)), len(dets), tr.visible()))
    return out


def parse_spec(spec, base):
    """'k=v,...' changed from base; a leading firmware name ('v1,...') starts from that version."""
    p = dict(base)
    for kv in filter(None, spec.split(",")):
        if kv in FIRMWARE:
            p = dict(FIRMWARE[kv])
            continue
        k, v = kv.split("=")
        if k not in p:
            sys.exit(f"unknown key {k}; use one of {', '.join(p)}")
        p[k] = int(v)
    return p


def report(phases, frames, inc, ndets, vis, title):
    print(f"\n== {title}")
    print(f"{'#':>2} {'phase':<34}{'frames':>7}{'w/ det':>8}{'boxes':>7}{'w/ vis':>8}   "
          f"{'in':>3} {'out':>3}   expected  ok")
    tot_in = tot_out = 0
    ok_all = True
    for i, ph in enumerate(phases):
        idx = [k for k, f in enumerate(frames) if ph["t"] <= f["t"] < ph["t_end"]]
        n = len(idx)
        wdet = sum(1 for k in idx if ndets[k] > 0)
        boxes = sum(ndets[k] for k in idx)
        wvis = sum(1 for k in idx if vis[k] > 0)
        cin = sum(inc[k][0] for k in idx)
        cout = sum(inc[k][1] for k in idx)
        tot_in += cin
        tot_out += cout
        exp = ph.get("expected")
        ok = "" if exp is None else ("yes" if (cin, cout) == tuple(exp) else "NO")
        if ok == "NO":
            ok_all = False
        if ph["kind"] == "empty" and (boxes or wvis):
            ok = (ok + f" ({boxes} false boxes, {wvis} frames with a phantom visible person)").strip()
        name = ph["prompt"][:33]
        e = "-" if exp is None else f"{exp[0]}/{exp[1]}"
        print(f"{i:>2} {name:<34}{n:>7}{wdet:>8}{boxes:>7}{wvis:>8}   {cin:>3} {cout:>3}   {e:>8}  {ok}")
    exp_in = sum(ph["expected"][0] for ph in phases if ph.get("expected"))
    exp_out = sum(ph["expected"][1] for ph in phases if ph.get("expected"))
    print(f"   total in {tot_in} / out {tot_out}  (expected {exp_in} / {exp_out}; "
          f"all scored phases {'correct' if ok_all else 'NOT correct'})")
    return tot_in, tot_out


def print_events(frames, phases, p, label):
    """Every side change of a confirmed track: when, which phase, which track and how it moved."""
    tr = Tracker(p)
    replay(frames, p, tr)
    t0 = phases[0]["t"] if phases else frames[0]["t"]

    def phase_at(t):
        for i, ph in enumerate(phases):
            if ph["t"] <= t < ph["t_end"]:
                return f"{i}:{ph['kind']}"
        return "after test" if phases and t >= phases[-1]["t_end"] else "before test"

    print(f"\n== CROSSING EVENTS ({label})  t = seconds from phase 0")
    print(f"{'t':>7} {'phase':<12}{'trk':>5} {'dir':<4}{'counted':<9}{'cx from->to':<13}{'box w x h':<11}"
          f"{'gap':>4}  track life (frame:cx/w ...)")
    for e in tr.events:
        f = frames[e["frame"]]
        hist = tr.history[e["id"]]
        life = " ".join(f"{fr - e['frame']:+d}:{cx}/{w}" for fr, cx, _, w, _ in hist
                        if e["frame"] - 6 <= fr <= e["frame"] + 2)
        print(f"{f['t'] - t0:7.1f} {phase_at(f['t']):<12}{e['id']:>5} {'in' if e['to'] > 0 else 'out':<4}"
              f"{'yes' if e['counted'] else 'static':<9}{e['from_cx']:>4} ->{e['cx']:>4}   "
              f"{e['w']:>3} x {e['h']:<4}{e['steps'] - 1:>4}  {life}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", type=Path)
    ap.add_argument("--replay", action="append", default=[],
                    help="k=v,... settings to replay, changed from --board (keys: " + ", ".join(BOARD) + "); repeatable")
    ap.add_argument("--events", action="store_true", help="list every crossing with its track")
    ap.add_argument("--board", default="", help="firmware the session was recorded with: v0 .. v4 "
                    "(+ ',k=v' changes); default: current app_config.h (v4)")
    ap.add_argument("--fps", type=int, default=0, help="board frame rate (default: read from the UART log)")
    ap.add_argument("--mirror", action="store_true",
                    help="swap expected in/out: the walker's left/right was mirrored relative to the image")
    args = ap.parse_args()
    fps = args.fps or session_fps(args.session)
    board = at_fps(parse_spec(args.board, BOARD), fps)
    print(f"board frame rate {fps} fps: static {board['static_frames']} frames, max missed "
          f"{board['max_missed']}, {board['side_confirm']} frame(s) per side")

    phases, frames = load(args.session)
    if args.mirror:
        for ph in phases:
            if ph.get("expected"):
                ph["expected"] = ph["expected"][::-1]
    frames.sort(key=lambda f: f["t"])
    incomplete = sum(1 for f in frames if not f.get("complete", True))
    print(f"{args.session}: {len(frames)} board frames in the log, {incomplete} with a lost box line")

    b_in, b_out = report(phases, frames, board_crossings(frames), [f["dets"] for f in frames],
                         [f["visible"] for f in frames], "BOARD (as printed by the firmware)")

    # Whole log (test phases and before/after), board counters vs replay.
    binc = board_crossings(frames)
    b_in, b_out = sum(c[0] for c in binc), sum(c[1] for c in binc)
    r = replay(frames, board)
    rin, rout = sum(c[0][0] for c in r), sum(c[0][1] for c in r)
    vis_agree = sum(1 for f, c in zip(frames, r) if f["visible"] == c[2]) / max(len(frames), 1)
    print(f"\nReplay check with board settings over the whole log: in {rin} / out {rout} vs board "
          f"in {b_in} / out {b_out} -> {'matches' if (rin, rout) == (b_in, b_out) else 'DIFFERS'}; "
          f"'visible' agrees on {vis_agree:.1%} of frames")

    if args.events:
        print_events(frames, phases, board, "board settings")
    for spec in args.replay:
        ps = at_fps(parse_spec(spec, board), fps)
        if args.events:
            print_events(frames, phases, ps, spec)
        r = replay(frames, ps)
        report(phases, frames, [c[0] for c in r], [c[1] for c in r], [c[2] for c in r], f"REPLAY {spec}")


if __name__ == "__main__":
    main()
