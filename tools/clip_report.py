#!/usr/bin/env python3
"""Score the board's entry / exit counting against hand-annotated clips.

    uv run python tools/clip_report.py                       # every clip marked "done"
    uv run python tools/clip_report.py --replay side_ms=300  # + tracking settings replayed on the logs

Clips are recorded with tools/live_web.py ("Record clip") and annotated with
tools/annotate_clip.py (truth.json). The board's crossings come from its own
in / out counters in the UART log (dets.jsonl), so the result is the real
model + post-processing chain running on the NNPA, camera included.

Metrics (per clip and in total):
  - counts: true in / out against the board's in / out; clip exact when both match;
    count error = |in - in_true| + |out - out_true|;
    count accuracy = 1 - total count error / number of true crossings;
  - events: a board crossing matches a true one of the same direction within
    --tol seconds (each used once) -> precision, recall, F1. A count can be right
    with wrong events (a miss and a false count cancel out): F1 shows it.

--replay k=v,...  re-runs the firmware tracker (Python copy, tools/walk_report.py)
on the boxes the board logged, with changed settings, to tune counting without
reflashing (keys: those of walk_report.py BOARD).
Report: results/clips/board.json.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from annotate_clip import CLIPS, clip_dirs, read_jsonl  # noqa: E402
from walk_report import BOARD, at_fps, board_crossings, parse_spec, replay  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def clip_fps(d: Path, default=8):
    """Board frame rate during the clip, measured from its 'F' lines (the rate
    set with live_web.py --fps before the clip is not in the clip's own log)."""
    fr = [f for f in read_jsonl(d / "dets.jsonl") if "t" in f]
    if len(fr) > 10:
        fr.sort(key=lambda f: f["t"])
        span = fr[-1]["t"] - fr[0]["t"]
        if span > 1 and fr[-1]["frame"] > fr[0]["frame"]:
            return max(1, round((fr[-1]["frame"] - fr[0]["frame"]) / span))
    fps = None
    for e in read_jsonl(d / "uart.jsonl"):
        m = (re.search(r"EG_FPS_SET (\d+)", e["line"]) or re.search(r"EG_CFG .*fps=(\d+)", e["line"])
             or re.search(r"person counter \(mode \d+, (\d+) fps\)", e["line"]))
        if m:
            fps = int(m.group(1))
    if fps is None:
        for e in read_jsonl(d / "clip.jsonl"):
            m = re.search(r"fps=(\d+)", e.get("fw_cfg") or "")
            if m:
                fps = int(m.group(1))
    return fps or default


def events_from_increments(frames, inc):
    ev = []
    for f, (a, b) in zip(frames, inc):
        ev += [{"t": f["t"], "dir": "in"}] * a + [{"t": f["t"], "dir": "out"}] * b
    return ev


def match(truth, pred, tol):
    """Greedy one-to-one matching by time, same direction. Returns (tp, fp, fn, pairs)."""
    used, tp, pairs = set(), 0, []
    for p in sorted(pred, key=lambda e: e["t"]):
        best = None
        for k, t in enumerate(truth):
            if k in used or t["dir"] != p["dir"] or abs(t["t"] - p["t"]) > tol:
                continue
            if best is None or abs(t["t"] - p["t"]) < abs(truth[best]["t"] - p["t"]):
                best = k
        if best is not None:
            used.add(best)
            tp += 1
            pairs.append(round(p["t"] - truth[best]["t"], 2))
    return tp, len(pred) - tp, len(truth) - tp, pairs


def score_clip(d: Path, tol, spec=None):
    truth = json.loads((d / "truth.json").read_text())
    frames = sorted(read_jsonl(d / "dets.jsonl"), key=lambda f: f["t"])
    if not frames:
        return None
    t0 = min(e["t"] for e in read_jsonl(d / "frames.jsonl")) if (d / "frames.jsonl").exists() else frames[0]["t"]
    if spec is None:
        inc = board_crossings(frames)
    else:
        inc = [c[0] for c in replay(frames, at_fps(spec, clip_fps(d)))]
    pred = events_from_increments(frames, inc)
    tev = [{"t": e["t"], "dir": e["dir"]} for e in truth["events"]]
    tp, fp, fn, lags = match(tev, pred, tol)
    pin = sum(e["dir"] == "in" for e in pred)
    pout = len(pred) - pin
    tin = sum(e["dir"] == "in" for e in tev)
    tout = len(tev) - tin
    seq = [f["frame"] for f in frames]
    skipped = sum(1 for e in read_jsonl(d / "uart.jsonl") if e["line"].startswith("EG_SKIP"))
    gaps = sum(max(0, b - a - 1) for a, b in zip(seq, seq[1:]) if 0 < b - a < 1000)
    return {"clip": d.name, "seconds": round(frames[-1]["t"] - t0, 1), "board_frames": len(frames),
            "board_fps": round((len(frames) - 1) / max(frames[-1]["t"] - frames[0]["t"], 1e-3), 2),
            "skipped_pct": round(100 * skipped / len(frames), 1),
            "lost_board_lines": gaps, "true_in": tin, "true_out": tout, "in": pin, "out": pout,
            "exact": (pin, pout) == (tin, tout), "count_error": abs(pin - tin) + abs(pout - tout),
            "tp": tp, "fp": fp, "fn": fn, "lag_s": lags,
            "false_events": [round(e["t"] - t0, 1) for e in pred
                             if not any(abs(e["t"] - t["t"]) <= tol and e["dir"] == t["dir"] for t in tev)]}


def summary(rows):
    n_true = sum(r["true_in"] + r["true_out"] for r in rows)
    err = sum(r["count_error"] for r in rows)
    tp, fp, fn = (sum(r[k] for r in rows) for k in ("tp", "fp", "fn"))
    p = tp / (tp + fp) if tp + fp else 1.0
    rc = tp / (tp + fn) if tp + fn else 1.0
    return {"clips": len(rows), "true_crossings": n_true,
            "board_crossings": sum(r["in"] + r["out"] for r in rows),
            "clips_exact": sum(r["exact"] for r in rows), "count_error": err,
            "count_accuracy": round(1 - err / n_true, 3) if n_true else None,
            "precision": round(p, 3), "recall": round(rc, 3),
            "f1": round(2 * p * rc / (p + rc), 3) if p + rc else 0.0}


def print_table(title, rows, s):
    print(f"\n{title}")
    print(f"{'clip':40s} {'s':>6s} {'true in/out':>12s} {'board in/out':>13s} {'err':>4s} {'TP':>3s} {'FP':>3s} {'FN':>3s} {'fps':>5s} {'skip%':>6s}")
    for r in rows:
        print(f"{r['clip'][:40]:40s} {r['seconds']:6.1f} {r['true_in']:5d} / {r['true_out']:<4d} "
              f"{r['in']:6d} / {r['out']:<4d} {r['count_error']:4d} {r['tp']:3d} {r['fp']:3d} {r['fn']:3d} {r['board_fps']:5.1f} {r['skipped_pct']:6.1f}"
              + ("" if r["exact"] else "   <-"))
    if any(r["skipped_pct"] > 10 for r in rows):
        print("WARNING: the board skipped >10 % of frames in some clips (cut camera frames): "
              "lower the camera rate (live_web.py --fps 4) for those recordings")
    print(f"TOTAL: {s['clips']} clips, {s['true_crossings']} true crossings, board {s['board_crossings']}; "
          f"clips exact {s['clips_exact']}/{s['clips']}; count accuracy {s['count_accuracy']}; "
          f"events precision {s['precision']} recall {s['recall']} F1 {s['f1']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", type=Path, default=CLIPS)
    ap.add_argument("--tol", type=float, default=2.0, help="time tolerance to match a crossing (s)")
    ap.add_argument("--all", action="store_true", help="also score clips whose annotation is not 'done'")
    ap.add_argument("--replay", action="append", default=[], help="k=v,... tracker settings to replay")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "clips" / "board.json")
    args = ap.parse_args()

    dirs = []
    for d in clip_dirs(args.clips):
        t = d / "truth.json"
        if not t.exists():
            print(f"{d.name}: not annotated, skipped")
        elif not (json.loads(t.read_text()).get("done") or args.all):
            print(f"{d.name}: annotation not marked done, skipped (--all to include)")
        else:
            dirs.append(d)
    if not dirs:
        sys.exit(f"no annotated clip in {args.clips}")

    report = {"tol_s": args.tol}
    rows = [r for r in (score_clip(d, args.tol) for d in dirs) if r]
    report["board"] = {"summary": summary(rows), "clips": rows}
    print_table("BOARD (counters printed by the firmware)", rows, report["board"]["summary"])
    for spec in args.replay:
        p = parse_spec(spec, BOARD)
        rr = [r for r in (score_clip(d, args.tol, p) for d in dirs) if r]
        report[f"replay {spec}"] = {"summary": summary(rr), "clips": rr}
        print_table(f"REPLAY {spec}", rr, report[f"replay {spec}"]["summary"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1))
    print(f"\n-> {args.out}")


if __name__ == "__main__":
    main()
