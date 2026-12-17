#!/usr/bin/env python3
"""Replay the annotated clips through other models, on the PC, with the firmware's code.

    .venv-gpu/bin/python tools/clip_replay.py --images-only     # deployed model + the other candidates
    .venv-gpu/bin/python tools/clip_replay.py --model mine=aidge:results/archs/eg_m:0.6 --model v3=model/edgeguard_v3_uint8.tflite

Models are named as in training/model_runner.py: a uint8 .tflite, or
aidge:<run folder> for the quantized Aidge network (the Aidge route, run with
the NNPA input convention). Aidge models need .venv-gpu.

For every clip marked "done" in tools/annotate_clip.py, and every model:
  recorded camera frames -> model (quantized network, raw camera bytes in)
  -> firmware/test/replay_clip.c = the firmware's own C code (decode, NMS,
     background gate, tracking, line crossing, app_config.h settings, the
     clip's frame rate; frames the board skipped are skipped)
  -> entries / exits, scored against truth.json like tools/clip_report.py.

1. Replay check (the model the board ran while the clips were recorded,
   --recorded-with; the clips of December 2026 were recorded with the TFLite
   route model edgeguard_v3_uint8): its replay must give the board's own counts. If it does, the replay measures what the
   board would count, and the other models can be compared in replay.
   It can differ a little: the board ran the NNPA (not TFLite), and the replay
   starts with a background learned from the clip (median image) and no
   track, where the board had been running before the clip.
2. Comparison: all models in replay (also the deployed one, never board vs
   replay), same clips, each with its own score threshold chosen beforehand on
   COCO val (not on the clips). Differences to the reference model come with a
   95 % interval (bootstrap over clips): an interval that contains 0 means the
   clips cannot tell the two models apart.

Clips need an image for every frame the board processed: the PC preview keeps
up with about 2-4 fps (frames without an image are replayed as skipped and
counted in 'missing'). Options:
  --adaptive      simulate the low-power frame rate of the final firmware
                  (lp>=4: EG_LP_IDLE_FPS while nobody is in view, every frame
                  from the first detection, back after EG_LP_IDLE_AFTER_MS);
                  clips recorded at EG_LP_ACTIVE_FPS (live_web.py --fps 4).
                  The switch depends on each model's detections, so it is
                  simulated per model.
  --images-only   clips recorded faster than the PC could follow: replay only
                  the recorded images, at their measured rate (fair between
                  models, but not the board's frame rate; no replay check).
Report: results/clips/replay.json.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware"
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "training"))
from annotate_clip import CLIPS, clip_dirs, read_jsonl  # noqa: E402
from clip_report import clip_fps, match, summary  # noqa: E402
from walk_report import board_crossings  # noqa: E402
from model_runner import (AIDGE_PREFIX, aidge_available, deployed_model_spec, load_detector,  # noqa: E402
                          model_path, resolve, short_name)

IMG_H, IMG_W = 120, 160


def app_define(name):
    m = re.search(rf"#define\s+{name}\s+([0-9.]+)", (FW / "app_config.h").read_text())
    return m.group(1)


def app_threshold():
    m = re.search(r"#define\s+EG_SCORE_THRESHOLD\s+([0-9.]+)", (FW / "app_config.h").read_text())
    return float(m.group(1))


def deployed_model():
    return resolve(deployed_model_spec())


def arch_threshold(arch):
    p = ROOT / "results" / "archs" / arch / "metrics.json"
    return float(json.loads(p.read_text())["chosen_threshold"]) if p.exists() else app_threshold()


RECORDED_WITH = "model/edgeguard_v3_uint8.tflite"   # board model of the clips recorded before EG_MODEL lines
# EG_MODEL name printed by the firmware (EG_MODEL_NAME) -> model run on the PC
BOARD_MODELS = {"edgeguard_v3_uint8": "model/edgeguard_v3_uint8.tflite",
                "edgeguard_v3_aidge": "aidge:results/archs/eg_v2"}


def clip_board_model(d: Path, default: str) -> str:
    """Model the board ran during a clip: from its EG_MODEL line (printed at each counter
    reset since the firmware of December 2026), else `default`."""
    for e in read_jsonl(d / "uart.jsonl"):
        m = re.match(r"EG_MODEL name=(\S+)", e["line"])
        if m:
            if m.group(1) in BOARD_MODELS:
                return resolve(BOARD_MODELS[m.group(1)])
            print(f"WARNING {d.name}: unknown board model {m.group(1)}; replay check with {rel_spec(default)}")
            return default
    return default


def default_models():
    dep = deployed_model()
    m = re.search(r'EG_MODEL_NAME\s+"([^"]+)"', (FW / "model_params.h").read_text())
    cand = [(f"{m.group(1)} (deployed)", dep, app_threshold()),
            ("edgeguard_v3 Aidge", "aidge:results/archs/eg_v2", app_threshold()),
            ("edgeguard_v3 TFLite", "model/edgeguard_v3_uint8.tflite", app_threshold()),
            ("eg_s Aidge", "aidge:results/archs/eg_s", arch_threshold("eg_s")),
            ("eg_s TFLite", "results/archs/eg_s/eg_s_uint8.tflite", arch_threshold("eg_s")),
            ("edgeguard_v2 (legacy)", "model/legacy/edgeguard_v2_uint8.tflite", 0.5),
            ("edgeguard_coco (legacy)", "model/legacy/edgeguard_coco_uint8.tflite", 0.5)]
    seen, out, skipped = set(), [], []
    with_aidge = aidge_available()
    for name, spec, thr in cand:
        spec = resolve(spec)
        if spec.startswith(AIDGE_PREFIX) and not with_aidge:
            skipped.append(name)
            continue
        if model_path(spec).exists() and spec not in seen:
            seen.add(spec)
            out.append((name, spec, thr))
    if skipped:
        print(f"Aidge models skipped (no PyTorch/Aidge in this environment; use .venv-gpu): {', '.join(skipped)}")
    return out


def parse_model(arg):
    name, rest = arg.split("=", 1) if "=" in arg else (short_name(arg), arg)
    spec, thr = (rest.rsplit(":", 1) if re.search(r":[0-9.]+$", rest) else (rest, app_threshold()))
    return name, resolve(spec), float(thr)


def rel_spec(spec):
    return spec.replace(str(ROOT) + "/", "")


def load_clip(d: Path):
    """Board frames of the clip in order, with image (or None), skip flag, time, board counters."""
    dets = {}
    for f in read_jsonl(d / "dets.jsonl"):
        dets.setdefault(f["frame"], f)
    skipped = set()
    for e in read_jsonl(d / "uart.jsonl"):
        m = re.match(r"EG_SKIP (\d+)", e["line"])
        if m:
            skipped.add(int(m.group(1)))
    images = {}
    for e in read_jsonl(d / "frames.jsonl"):
        if e.get("board_frame") is not None:
            images.setdefault(e["board_frame"], (d / "frames" / e["file"], e["t"]))
    nums = sorted(set(dets) | set(images))
    # Drop a stray number far from the rest (UART corruption): keep the longest run.
    nums = [n for n in nums if nums[0] <= n <= nums[-1]]
    if not nums:
        return []
    first, last = nums[0], nums[-1]
    if last - first > 20 * max(len(nums), 1):
        sys.exit(f"{d.name}: board frame numbers look corrupted ({first}..{last} for {len(nums)} frames)")
    frames, t_prev = [], None
    for k in range(first, last + 1):
        img = images.get(k)
        t = dets[k]["t"] if k in dets else (img[1] if img else None)
        if t is None:
            t = t_prev
        t_prev = t
        frames.append({"frame": k, "img": img[0] if img else None, "skip": k in skipped, "t": t,
                       "det": dets.get(k)})
    return frames


def background(frames):
    paths = [f["img"] for f in frames if f["img"] is not None]
    pick = paths[:: max(1, len(paths) // 200)]
    stack = np.stack([np.asarray(Image.open(p).convert("L")) for p in pick])
    return np.median(stack, axis=0).round().astype(np.uint8)


def build_replay(tmp: Path) -> Path:
    exe = tmp / "replay_clip"
    subprocess.run(["cc", "-O2", f"-I{FW}", str(FW / "test" / "replay_clip.c"), str(FW / "edgeguard_postproc.c"),
                    str(FW / "eg_bg.c"), "-lm", "-o", str(exe)], check=True)
    return exe


DETECTORS = {}


def run_model(model: str, frames, cache):
    if model not in DETECTORS:
        DETECTORS[model] = load_detector(model)
    det = DETECTORS[model]
    key = (model, id(frames))
    if key not in cache:
        idx = [i for i, f in enumerate(frames) if f["img"] is not None and not f["skip"]]
        imgs = np.stack([np.asarray(Image.open(frames[i]["img"]).convert("L")) for i in idx]) if idx else \
            np.zeros((0, IMG_H, IMG_W), np.uint8)
        grids = det.predict_uint8(imgs)
        cache[key] = (dict(zip(idx, grids)), {i: im for i, im in zip(idx, imgs)},
                      (det.output_scale, det.output_zero_point))
    return cache[key]


def replay(exe: Path, tmp: Path, frames, bg, model, thr, fps, cache, adaptive=None):
    grids, imgs, (scale, zp) = run_model(model, frames, cache)
    blank_img = np.zeros((IMG_H, IMG_W), np.uint8).tobytes()
    blank_grid = bytes(30 * 40 * 5)
    binf = tmp / "frames.bin"
    with open(binf, "wb") as fh:
        fh.write(bg.tobytes())
        for i, f in enumerate(frames):
            if i in grids:
                fh.write(b"\0" + imgs[i].tobytes() + grids[i].tobytes())
            else:
                fh.write(b"\1" + blank_img + blank_grid)
    cmd = [str(exe), str(binf), str(fps), repr(thr), repr(scale), str(zp)]
    if adaptive:
        cmd += [str(adaptive[0]), str(adaptive[1])]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.split("\n")
    rows = [tuple(map(int, ln.split())) for ln in out if ln.strip()]
    events, prev = [], (0, 0)
    for f, r in zip(frames, rows):
        events += [{"t": f["t"], "dir": "in"}] * (r[0] - prev[0]) + [{"t": f["t"], "dir": "out"}] * (r[1] - prev[1])
        prev = r[:2]
    return events, rows


def board_events(frames):
    fr = [dict(f["det"], t=f["t"]) for f in frames if f["det"] is not None]
    ev = []
    for f, (a, b) in zip(fr, board_crossings(fr)):
        ev += [{"t": f["t"], "dir": "in"}] * a + [{"t": f["t"], "dir": "out"}] * b
    return ev


def score(name, truth_events, events, tol):
    tp, fp, fn, _ = match(truth_events, events, tol)
    tin = sum(e["dir"] == "in" for e in truth_events)
    pin = sum(e["dir"] == "in" for e in events)
    tout, pout = len(truth_events) - tin, len(events) - pin
    return {"clip": name, "true_in": tin, "true_out": tout, "in": pin, "out": pout,
            "exact": (pin, pout) == (tin, tout), "count_error": abs(pin - tin) + abs(pout - tout),
            "tp": tp, "fp": fp, "fn": fn}


def bootstrap_diff(rows_a, rows_b, n=2000, seed=0):
    """95 % interval of (model A - model B) over clips resampled with replacement."""
    rng = np.random.default_rng(seed)
    k = len(rows_a)
    d_f1, d_acc = [], []
    for _ in range(n):
        idx = rng.integers(0, k, k)
        sa, sb = summary([rows_a[i] for i in idx]), summary([rows_b[i] for i in idx])
        d_f1.append(sa["f1"] - sb["f1"])
        if sa["count_accuracy"] is not None and sb["count_accuracy"] is not None:
            d_acc.append(sa["count_accuracy"] - sb["count_accuracy"])
    q = lambda v: [round(float(np.percentile(v, 2.5)), 3), round(float(np.percentile(v, 97.5)), 3)] if v else None
    return {"f1": q(d_f1), "count_accuracy": q(d_acc)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", type=Path, default=CLIPS)
    ap.add_argument("--model", action="append", default=[],
                    help="name=model[:threshold], model = path.tflite or aidge:<run> (repeatable; "
                         "default: deployed model and the other candidates)")
    ap.add_argument("--recorded-with", default=RECORDED_WITH,
                    help="model the board ran during clips whose log has no EG_MODEL line (replay check)")
    ap.add_argument("--tol", type=float, default=2.0, help="time tolerance to match a crossing (s)")
    ap.add_argument("--fps", type=int, default=0, help="board frame rate (default: from each clip's UART log)")
    ap.add_argument("--adaptive", action="store_true", help="simulate the lp>=4 adaptive frame rate")
    ap.add_argument("--images-only", action="store_true",
                    help="replay only the recorded images, at their measured rate")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "clips" / "replay.json")
    args = ap.parse_args()

    models = [parse_model(m) for m in args.model] or default_models()
    dep = deployed_model()
    ref = next((m for m in models if m[1] == dep), models[0])
    recorded = resolve(args.recorded_with)
    dirs = [d for d in clip_dirs(args.clips) if (d / "truth.json").exists()
            and json.loads((d / "truth.json").read_text()).get("done")]
    if not dirs:
        sys.exit(f"no clip marked done in {args.clips}")
    print("models: " + "; ".join(f"{n} ({rel_spec(p)}, threshold {t})" for n, p, t in models))

    report = {"tol_s": args.tol, "models": [{"name": n, "model": rel_spec(p), "threshold": t} for n, p, t in models],
              "check": [], "per_model": {n: [] for n, _, _ in models}}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        exe = build_replay(tmp)
        for d in dirs:
            frames = load_clip(d)
            if not frames:
                continue
            fps = args.fps or clip_fps(d)
            if args.images_only:
                kept = [f for f in frames if f["img"] is not None]
                span = kept[-1]["t"] - kept[0]["t"] if len(kept) > 1 else 1.0
                fps = args.fps or max(1, round((len(kept) - 1) / max(span, 1e-3)))
                frames = [dict(f, skip=False, det=None) for f in kept]
            adaptive = None
            if args.adaptive:
                idle, act = int(app_define("EG_LP_IDLE_FPS")), int(app_define("EG_LP_ACTIVE_FPS"))
                if fps != act:
                    print(f"WARNING {d.name}: recorded at {fps} fps, the final firmware runs at {act} fps "
                          f"when someone is in view (record with live_web.py --fps {act})")
                if fps % idle:
                    sys.exit(f"{d.name}: {fps} fps is not a multiple of the idle rate {idle} fps")
                adaptive = (idle, int(app_define("EG_LP_IDLE_AFTER_MS")))
            truth = [{"t": e["t"], "dir": e["dir"]} for e in json.loads((d / "truth.json").read_text())["events"]]
            n_img = sum(f["img"] is not None for f in frames)
            missing = sum(f["img"] is None and not f["skip"] for f in frames)
            bg = background(frames)
            cache = {}
            print(f"\n{d.name}: {len(frames)} board frames at {fps} fps, {n_img} images, "
                  f"{missing} without image ({100 * missing / len(frames):.0f} %), "
                  f"{sum(f['skip'] for f in frames)} skipped by the board")
            board_model = clip_board_model(d, recorded)
            for name, path, thr in models:
                ev, rows = replay(exe, tmp, frames, bg, path, thr, fps, cache, adaptive)
                r = score(d.name, truth, ev, args.tol)
                r["missing_pct"] = round(100 * missing / len(frames), 1)
                report["per_model"][name].append(r)
                if path == board_model and not args.images_only and not args.adaptive:
                    bev = board_events(frames)
                    tp, fp, fn, _ = match(bev, ev, 1.0)
                    both = [(f["det"], row) for f, row in zip(frames, rows) if f["det"] is not None]
                    vis = sum(det["visible"] == row[2] for det, row in both) / max(len(both), 1)
                    ndet = sum(det["dets"] == row[3] for det, row in both) / max(len(both), 1)
                    b_in = sum(e["dir"] == "in" for e in bev)
                    chk = {"clip": d.name, "board_model": rel_spec(board_model), "board_in": b_in, "board_out": len(bev) - b_in,
                           "replay_in": r["in"], "replay_out": r["out"],
                           "same_events": tp, "board_only": fn, "replay_only": fp,
                           "visible_agree": round(vis, 3), "n_dets_agree": round(ndet, 3),
                           "missing_pct": r["missing_pct"]}
                    report["check"].append(chk)

    print("\n1. REPLAY CHECK: model that was on the board during each clip (EG_MODEL line, else "
          f"{rel_spec(recorded)}), replay vs what the board counted live")
    print(f"{'clip':40s} {'board in/out':>13s} {'replay in/out':>14s} {'same':>5s} {'board only':>11s} "
          f"{'replay only':>12s} {'boxes=':>7s} {'missing':>8s}")
    for c in report["check"]:
        print(f"{c['clip'][:40]:40s} {c['board_in']:6d} / {c['board_out']:<4d} {c['replay_in']:7d} / {c['replay_out']:<4d} "
              f"{c['same_events']:5d} {c['board_only']:11d} {c['replay_only']:12d} {c['n_dets_agree']:7.0%} "
              f"{c['missing_pct']:7.0f}%")
    if report["check"]:
        same = sum(c["same_events"] for c in report["check"])
        tot = sum(c["same_events"] + c["board_only"] + c["replay_only"] for c in report["check"])
        agree = same / tot if tot else 1.0
        report["check_agreement"] = round(agree, 3)
        print(f"crossings in agreement (board and replay, within 1 s): {same}/{tot} = {agree:.0%}"
              + ("  -> the replay reproduces the board" if agree >= 0.9 else
                 "  -> WARNING: replay and board differ; compare the models with care (see the docstring)"))

    print(f"\n2. MODELS IN REPLAY (same clips; reference: {ref[0]})")
    print(f"{'model':28s} {'thr':>4s} {'true':>5s} {'counted':>8s} {'exact clips':>12s} {'count acc':>10s} "
          f"{'P':>6s} {'R':>6s} {'F1':>6s}   F1 - ref [95 %]       count acc - ref [95 %]")
    report["summary"] = {}
    for name, _, thr in models:
        rows = report["per_model"][name]
        s = summary(rows)
        diff = bootstrap_diff(rows, report["per_model"][ref[0]]) if name != ref[0] else None
        s["vs_reference_95"] = diff
        report["summary"][name] = s
        tail = "" if diff is None else f"   {diff['f1']}   {diff['count_accuracy']}"
        print(f"{name[:28]:28s} {thr:4.2f} {s['true_crossings']:5d} {s['board_crossings']:8d} "
              f"{s['clips_exact']:5d}/{s['clips']:<6d} {s['count_accuracy'] if s['count_accuracy'] is not None else '-':>10} "
              f"{s['precision']:6.3f} {s['recall']:6.3f} {s['f1']:6.3f}{tail}")
    print("An interval containing 0: no measurable difference on these clips.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1))
    print(f"\n-> {args.out}")


if __name__ == "__main__":
    main()
