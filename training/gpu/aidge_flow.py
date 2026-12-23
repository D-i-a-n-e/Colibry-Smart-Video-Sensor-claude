#!/usr/bin/env python3
"""The challenge's Aidge flow for a trained run: FP32 -> PTQ -> export for ColibryNPU.

Same steps and settings as the ASYGN example aidge_export_colibry/examples/
30_bike_vision/bikeVision.ipynb, applied to our detector:

  1. PyTorch model -> Aidge graph (aidge_interop_torch.wrap), BatchNorm fused
     (folded beforehand in PyTorch: see note below), meta-operators expanded;
     by default the first convolution is adapted to the input the NNPA really
     reads, the camera byte minus 128 (see aidge_model.py, --input-mode);
  2. FP32 inference in Aidge, compared with PyTorch;
  3. post-training quantization (aidge_quantization.quantize_network,
     8-bit activations and weights, 32-bit biases, per-tensor, SIGMA5 clipping by
     default; the notebook uses MAX) calibrated on calib.npz (the same 300 images as to_tflite.py);
  4. quantized inference in Aidge and the same metrics, so the loss due to
     quantization is measured on the same images with the same post-processing;
     plus the agreement with the FP32 network on the frames of the recorded
     clips (dataset/clips, no annotation used), the criterion for --clipping;
  5. export with aidge_export_colibry (.nnpa + C inference template), if that
     package is installed (ASYGN's GitLab repository, not on PyPI).

    uv run python training/gpu/aidge_flow.py runs/eg_m
    uv run python training/gpu/aidge_flow.py runs/eg_m --clipping MAX --coco-val 500

Report: <run>/aidge.json, printed as the "FP32 / quantized / ColibryNPU" table.

Note: with Aidge 0.10.1 the BatchNorm of a wrapped PyTorch model is not imported
with its running statistics (outputs differ by ~100 %), so the model given to
Aidge has its BatchNorm already folded (models.fold). The graph is the same.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from aidge_model import (BATCH, DEFAULT_CLIPPING, INPUT_MODES, batches, import_fp32, need_aidge,  # noqa: E402
                         nnpa_input_model, output_scale, quantize, run_graph)


def clip_frames(clips: Path, step: int = 4) -> np.ndarray:
    """Every `step`-th frame of the recorded clips, uint8 [N,120,160] (empty if none)."""
    from PIL import Image
    files = sorted(clips.glob("**/frames/*"))[::step] if clips and clips.exists() else []
    if not files:
        return np.zeros((0, 120, 160), np.uint8)
    return np.stack([np.asarray(Image.open(f).convert("L").resize((160, 120))) for f in files])


def agreement(obj_q, obj_f, thr):
    """Quantized vs FP32 objectness logits: mean probability difference and agreement of the
    cells above the threshold (F1 of the quantized cells against the FP32 ones)."""
    pq = 1 / (1 + np.exp(-np.clip(obj_q, -30, 30)))
    pf = 1 / (1 + np.exp(-np.clip(obj_f, -30, 30)))
    dq, df = pq > thr, pf > thr
    return {"frames": int(len(obj_q)),
            "objectness_mean_abs_diff": round(float(np.abs(pq - pf).mean()), 4),
            "cell_f1_vs_fp32": round(float(2 * (dq & df).sum() / max(1, dq.sum() + df.sum())), 4),
            "cells_quantized": int(dq.sum()), "cells_fp32": int(df.sum())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", type=Path, help="run folder from train.py (best.pt, calib.npz)")
    ap.add_argument("--data", type=Path, nargs="+",
                    default=[Path.home() / "edgeguard_data" / "full" / "processed"],
                    help="dataset with the COCO validation split")
    ap.add_argument("--coco-val", type=int, default=500,
                    help="COCO validation images evaluated in Aidge (CPU inference is slow; 0 = all, "
                         "-1 = none). Skipped automatically when --data has no images/val.")
    ap.add_argument("--test", type=Path, default=ROOT / "dataset", help="own test set (report only)")
    ap.add_argument("--clipping", default=DEFAULT_CLIPPING,
                    help="PTQ clipping: SIGMA5 (default: closest to FP32 on the clip frames for eg_v2, "
                         "as close as the TFLite route), MAX (the notebook's), MSE, KL, AA, SIGMA3, SIGMA4")
    ap.add_argument("--clips", type=Path, default=ROOT / "dataset" / "clips",
                    help="recorded clips whose frames measure the agreement with FP32 (every 4th frame)")
    ap.add_argument("--input-mode", choices=INPUT_MODES, default="nnpa",
                    help="nnpa (default): graph for the board's input, byte - 128; notebook: the "
                         "BikeCounter notebook's round((x / 127.5 - 1) * 127), one LSB off on the board")
    ap.add_argument("--calib-batches", type=int, default=5, help="calibration batches of 16 (notebook: 5)")
    ap.add_argument("--threshold", type=float, default=None,
                    help="detection threshold (default: the one chosen on COCO val by train.py)")
    ap.add_argument("--no-export", action="store_true", help="skip aidge_export_colibry")
    args = ap.parse_args()

    need_aidge()
    import aidge_core
    import torch
    import models as M
    import metrics as MT
    from data import load_val
    from export import load_run

    aidge_core.Log.set_console_level(aidge_core.Level.Warn)
    ck, model = load_run(args.run)
    arch = ck["arch"]
    dep = M.fold(model)
    run_metrics = json.loads((args.run / "metrics.json").read_text()) if (args.run / "metrics.json").exists() else {}
    thr = args.threshold or run_metrics.get("chosen_threshold") or MT.fw_settings()["thr"]

    # evaluation sets
    sets = {}
    if args.test and (args.test / "images").exists():
        _, imgs, gts = MT.own_test_set(args.test)
        sets["test"] = (imgs, gts)
    xva = None
    if args.coco_val >= 0:
        try:
            xva, gva = load_val(args.data, args.coco_val)
            sets["coco_val"] = (xva, gva)
        except FileNotFoundError as e:
            print(f"COCO validation skipped ({e}); evaluating on the test set only")
    if not sets:
        sys.exit("nothing to evaluate: no test set (--test) and no COCO validation (--data)")

    # 1. PyTorch -> Aidge
    print(f"[1/5] {arch}: PyTorch -> Aidge graph", flush=True)
    graph = import_fp32(nnpa_input_model(dep) if args.input_mode == "nnpa" else dep)
    print("      nodes: " + ", ".join(sorted({n.type() for n in graph.get_nodes()})))

    report = {"arch": arch, "run": str(args.run), "threshold": thr, "clipping": args.clipping,
              "input_mode": args.input_mode,
              "calibration_images": args.calib_batches * BATCH, "results": {}}

    def evaluate(name, logits_nchw, n, imgs_set):
        imgs, gts = imgs_set
        rows = MT.evaluate_logits(logits_nchw[:n].transpose(0, 2, 3, 1), gts, thresholds=(thr,))
        return rows[0]

    t0 = time.time()
    # 2. FP32: PyTorch and Aidge
    print("[2/5] FP32 inference (PyTorch, Aidge)", flush=True)
    ref = {}
    for sname, (imgs, gts) in sets.items():
        with torch.no_grad():
            lt = np.concatenate([dep(M.normalize(torch.from_numpy(imgs[i:i + 256])[:, None])).numpy()
                                 for i in range(0, len(imgs), 256)])
        xb, n = batches(imgs, quantized=False, input_mode=args.input_mode)
        la = run_graph(graph, xb, aidge_core.dtype.float32)[:n]
        ref[sname] = lt
        report["results"].setdefault(sname, {})["fp32_pytorch"] = evaluate("pt", lt, n, (imgs, gts))
        r = evaluate("aidge", la, n, (imgs, gts))
        r["max_abs_diff_vs_pytorch"] = round(float(np.abs(la - lt).max()), 5)
        report["results"][sname]["fp32_aidge"] = r
        print(f"      {sname}: PyTorch vs Aidge FP32 max difference {r['max_abs_diff_vs_pytorch']}", flush=True)

    # 3. PTQ
    print(f"[3/5] post-training quantization (8 bits, per tensor, clipping {args.clipping})", flush=True)
    calib = np.load(args.run / "calib.npz")["images"][:args.calib_batches * BATCH]
    ptq = quantize(graph, calib, args.clipping, args.input_mode)
    report["output_quantization"] = {"scale": output_scale(ptq), "zero_point": 128}

    # Graphs of the Aidge model before and after quantization (Mermaid, readable on GitHub)
    graph_dir = args.run / "aidge_graphs"
    graph_dir.mkdir(exist_ok=True)
    graph.save(str(graph_dir / "fp32"), show_producers=False)
    ptq.save(str(graph_dir / "ptq_int8"), show_producers=False)
    report["graphs"] = sorted(str(f.relative_to(args.run)) for f in graph_dir.glob("*.mmd"))
    print(f"      graphs written to {graph_dir}", flush=True)

    # 4. quantized inference
    print("[4/5] quantized inference (int8 input, as on the NNPA)", flush=True)
    for sname, (imgs, gts) in sets.items():
        xb, n = batches(imgs, quantized=True, input_mode=args.input_mode)
        lq = run_graph(ptq, xb, aidge_core.dtype.int8)[:n]
        r = evaluate("ptq", lq, n, (imgs, gts))
        pq = 1 / (1 + np.exp(-np.clip(lq[:, 0], -30, 30)))
        pf = 1 / (1 + np.exp(-np.clip(ref[sname][:, 0], -30, 30)))
        r["objectness_mean_abs_diff_vs_fp32"] = round(float(np.abs(pq - pf).mean()), 4)
        report["results"][sname]["ptq_aidge"] = r
    frames = clip_frames(args.clips)
    if len(frames):
        with torch.no_grad():
            lt = np.concatenate([dep(M.normalize(torch.from_numpy(frames[i:i + 256])[:, None])).numpy()
                                 for i in range(0, len(frames), 256)])
        xb, n = batches(frames, quantized=True, input_mode=args.input_mode)
        lq = run_graph(ptq, xb, aidge_core.dtype.int8)[:n]
        report["clip_frames_agreement"] = agreement(lq[:, 0], lt[:, 0], thr)
        print(f"      clip frames: {report['clip_frames_agreement']}", flush=True)
    print(f"      ({time.time() - t0:.0f} s)")

    # 5. export
    print("[5/5] export for ColibryNPU (aidge_export_colibry)", flush=True)
    if args.no_export:
        report["export"] = "skipped (--no-export)"
    else:
        try:
            import aidge_export_colibry
        except ImportError:
            aidge_export_colibry = None
            report["export"] = "aidge_export_colibry not installed"
            print("      aidge_export_colibry is not installed: install it from the ASYGN GitLab repository "
                  "(see training/gpu/README.md), then run this script again. Everything else above is valid.")
        if aidge_export_colibry:
            x0, _ = batches(next(iter(sets.values()))[0][:1], quantized=True, input_mode=args.input_mode)
            inp = aidge_core.Tensor(np.ascontiguousarray(x0[0][:1]))
            inp.to_dtype(aidge_core.dtype.int8)
            # one forward pass with the export's input (batch 1): the export needs the tensor sizes
            ptq.forward_dims(dims=[[1, 1, 120, 160]], allow_data_dependency=True)
            aidge_core.SequentialScheduler(ptq).forward(True, [inp])
            aidge_core.fuse_to_metaop(ptq, "@NNPA")
            folder = aidge_export_colibry.export(graph=ptq, input_tensors=[inp], dtype="int8")
            folder = Path(folder) if folder else Path("export_graph_int8_colibry")
            dest = args.run / "aidge_export"
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(folder, dest)
            nnpa = sorted(dest.rglob("*.nnpa"))
            report["export"] = {"folder": str(dest), "nnpa": [str(p) for p in nnpa]}
            print(f"      export copied to {dest}" + (f"; bitstream {nnpa[0]}" if nnpa else ""))

    cost_f = args.run / "nnpa_cost.json"
    if cost_f.exists():
        report["nnpa_cost"] = json.loads(cost_f.read_text())
    (args.run / "aidge.json").write_text(json.dumps(report, indent=1))

    cols = ["stage", "set", "f1", "precision", "recall", "exact", "within_1", "mae"]
    rows = []
    for sname, res in report["results"].items():
        for stage, r in res.items():
            rows.append({"stage": stage, "set": sname, **{c: r[c] for c in cols[2:]}})
    print(f"\nPerformance after each step (threshold {thr}, firmware post-processing)")
    w = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in cols}
    print("  ".join(c.rjust(w[c]) for c in cols))
    for r in rows:
        print("  ".join(str(r[c]).rjust(w[c]) for c in cols))
    print(f"\nwrote {args.run / 'aidge.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
