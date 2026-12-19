#!/usr/bin/env python3
"""Compare the trained architectures: accuracy against NNPA energy and speed.

    uv run python training/gpu/compare_archs.py                    # runs/*/
    uv run python training/gpu/compare_archs.py --budget-uj 150 runs/eg_s runs/eg_m

For every run folder it reads metrics.json (train.py), and if present
aidge.json (aidge_flow.py), tflite.json (to_tflite.py) and nnpa_cost.json; the
cost of an architecture without its own file comes from results/arch_costs.json
(nnpa_cost.py).

The choice is made on the COCO validation F1 only (the threshold is the one
chosen on COCO validation too); the own test set (dataset/) is shown but never
used to choose, so its numbers stay an honest estimate.

Writes results/compare_archs.md and results/compare_archs.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def row_at(rows, thr):
    return next((r for r in rows if abs(r["threshold"] - thr) < 1e-9), None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="*", type=Path, help="run folders (default: runs/*)")
    ap.add_argument("--budget-uj", type=float, default=200.0,
                    help="max NNPA energy per inference for the recommendation "
                         "(200 uJ = 2 mW at 10 FPS, 3 mW at 15 FPS)")
    ap.add_argument("--fps", type=float, default=10.0, help="frame rate used for the power column")
    ap.add_argument("--mhz", type=float, default=40.0,
                    help="ColibryNPU clock of the firmware (EG_HFCLK_FREQUENCY_MHZ, 40 in app_config.h)")
    ap.add_argument("--readout-ms", type=float, default=69.1,
                    help="camera readout per frame, measured on the board (docs/power.md)")
    ap.add_argument("--post-ms", type=float, default=5.7,
                    help="post-processing + tracking per frame, measured on the board (docs/power.md)")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "compare_archs")
    args = ap.parse_args()

    runs = args.runs or sorted(p.parent for p in (ROOT / "runs").glob("*/metrics.json"))
    if not runs:
        sys.exit("no run with metrics.json (train.py writes it at the end)")
    costs = load(ROOT / "results" / "arch_costs.json") or {}

    rows = []
    for run in runs:
        m = load(run / "metrics.json")
        if not m:
            print(f"skip {run}: no metrics.json")
            continue
        arch, thr = m["arch"], m["chosen_threshold"]
        cost = load(run / "nnpa_cost.json") or costs.get(arch, {})
        v = row_at(m["val"], thr)
        t = row_at(m.get("test", {}).get("rows", []), thr) or {}
        a = (load(run / "aidge.json") or {}).get("results", {})
        q = (load(run / "tflite.json") or {}).get("results", {})
        uj = cost.get("uJ")
        rows.append({
            "run": run.name, "arch": arch, "params": m["params"], "mmac": m["mmac"],
            "uJ": uj, "mW": round(uj * args.fps / 1000, 2) if uj else None,
            "ms": round(cost["cycles"] / (args.mhz * 1e3), 1) if cost.get("cycles") else None,
            "max_fps": round(1000 / (args.readout_ms + cost["cycles"] / (args.mhz * 1e3) + args.post_ms), 1)
            if cost.get("cycles") else None,
            "thr": thr, "epoch": m["best_epoch"],
            "val_f1": v["f1"], "val_p": v["precision"], "val_r": v["recall"],
            "test_f1": t.get("f1"), "test_exact": t.get("exact"), "test_within1": t.get("within_1"),
            "test_mae": t.get("mae"),
            "aidge_fp32_f1": a.get("test", {}).get("fp32_aidge", {}).get("f1"),
            "aidge_ptq_f1": a.get("test", {}).get("ptq_aidge", {}).get("f1"),
            "aidge_ptq_val_f1": a.get("coco_val", {}).get("ptq_aidge", {}).get("f1"),
            "uint8_tflite_f1": q.get("test", {}).get("f1"),
            "uint8_tflite_val_f1": q.get("coco_val", {}).get("f1"),
        })

    # Pareto front on (energy, COCO val F1)
    for r in rows:
        r["pareto"] = r["uJ"] is not None and not any(
            o is not r and o["uJ"] is not None and o["uJ"] <= r["uJ"] and o["val_f1"] >= r["val_f1"]
            and (o["uJ"] < r["uJ"] or o["val_f1"] > r["val_f1"]) for o in rows)
    rows.sort(key=lambda r: (r["uJ"] is None, r["uJ"] or 0))
    ok = [r for r in rows if r["uJ"] is not None and r["uJ"] <= args.budget_uj]
    pick = max(ok, key=lambda r: r["val_f1"]) if ok else None

    cols = [("run", "run"), ("params", "params"), ("mmac", "M MAC"), ("uJ", "uJ/inf"),
            ("mW", f"mW@{args.fps:g}fps"), ("ms", f"NNPA ms@{args.mhz:g}MHz"),
            ("max_fps", "max FPS"), ("val_f1", "COCO val F1"), ("thr", "thr"),
            ("test_f1", "test F1"), ("test_exact", "test exact"), ("test_within1", "test ±1"),
            ("test_mae", "test MAE"), ("aidge_ptq_f1", "Aidge PTQ test F1"),
            ("uint8_tflite_f1", "uint8 TFLite test F1"), ("pareto", "Pareto")]
    fmt = lambda x: "–" if x is None else ("yes" if x is True else ("" if x is False else str(x)))  # noqa: E731
    md = ["| " + " | ".join(h for _, h in cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        md.append("| " + " | ".join(("**" + fmt(r[k]) + "**") if pick is r and k == "run" else fmt(r[k])
                                    for k, _ in cols) + " |")
    text = "\n".join(md)
    note = (f"\nChoice (best COCO val F1 with at most {args.budget_uj:g} uJ per inference): "
            + (f"**{pick['run']}** ({pick['arch']}), F1 {pick['val_f1']} at threshold {pick['thr']}, "
               f"{pick['uJ']} uJ = {pick['mW']} mW at {args.fps:g} FPS" if pick else "none under the budget"))
    print(text)
    print(note)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".md").write_text(
        "# Architecture comparison\n\n"
        "F1: person detection at IoU >= 0.5 with the firmware post-processing; score threshold chosen on "
        "COCO val. 'test' = the repository evaluation set dataset/ (never used for training or selection). "
        f"NNPA energy and cycles: ColibryNPU compiler estimates; latency at {args.mhz:g} MHz; "
        f"max FPS = 1000 / (camera readout {args.readout_ms:g} ms + inference + post-processing {args.post_ms:g} ms), "
        "with readout and post-processing measured on the board (docs/power.md), no overlap. "
        "Conservative bound: that readout was measured at 1-4 fps and includes the exposure; "
        "eg_v2 runs 14.58 fps on the board at 40 MHz (docs/power.md).\n\n" + text + "\n" + note + "\n")
    args.out.with_suffix(".json").write_text(json.dumps({"budget_uJ": args.budget_uj, "fps": args.fps,
                                                         "choice": pick and pick["run"], "rows": rows}, indent=1))
    print(f"\nwrote {args.out.with_suffix('.md')} and .json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
