#!/usr/bin/env python3
"""The challenge's Aidge flow for a trained run: FP32 -> PTQ -> export for ColibryNPU.

Same steps and settings as the ASYGN example aidge_export_colibry/examples/
30_bike_vision/bikeVision.ipynb, applied to our detector:

  1. PyTorch model -> Aidge graph (aidge_interop_torch.wrap), BatchNorm fused
     (folded beforehand in PyTorch: see note below), meta-operators expanded;
  2. FP32 inference in Aidge, compared with PyTorch;
  3. post-training quantization (aidge_quantization.quantize_network,
     8-bit activations and weights, 32-bit biases, per-tensor, MSE clipping by
     default; the notebook uses MAX) calibrated on calib.npz (the same 300 images as to_tflite.py);
  4. quantized inference in Aidge and the same metrics, so the loss due to
     quantization is measured on the same images with the same post-processing;
  5. export with aidge_export_colibry (.nnpa + C inference template), if that
     package is installed (ASYGN's GitLab repository, not on PyPI).

    uv run python training/gpu/aidge_flow.py runs/eg_m
    uv run python training/gpu/aidge_flow.py runs/eg_m --clipping MSE --coco-val 500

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

BATCH = 16


def need_aidge():
    try:
        import aidge_core               # noqa: F401  (aidge_core first: the others register on it)
        import aidge_backend_cpu        # noqa: F401
        import aidge_quantization       # noqa: F401
        import aidge_interop_torch      # noqa: F401
    except ImportError as e:
        sys.exit(f"Aidge is not installed ({e}): see training/gpu/README.md (uv pip install -r requirements.txt)")
    import aidge_quantization as q
    if not hasattr(q, "quantize_network") or not hasattr(q, "auto_assign_node_precision"):
        sys.exit("This Aidge version has no quantize_network/auto_assign_node_precision (the API of the "
                 "BikeCounter notebook). Install the versions of training/gpu/requirements.txt (0.10.1) "
                 "or the ones ASYGN gives with aidge_export_colibry.")


def run_graph(graph, x_batches, dtype):
    """Run an Aidge graph on numpy batches [BATCH,1,120,160] -> numpy [N,5,30,40]."""
    import aidge_core
    outs = []
    sched = aidge_core.SequentialScheduler(graph)
    out_node = graph.get_ordered_outputs()[0][0]
    for x in x_batches:
        t = aidge_core.Tensor(x)
        t.to_dtype(dtype)
        sched.forward(True, [t])
        outs.append(np.array(out_node.get_operator().get_output(0), dtype=np.float32).copy())
    return np.concatenate(outs)


def batches(imgs_u8, quantized):
    """uint8 images -> list of [BATCH,1,120,160] inputs (last batch padded), as in the notebook:
    float input x/127.5-1; int8 input round((x/127.5-1)*127)."""
    x = imgs_u8.astype(np.float32) / 127.5 - 1.0
    if quantized:
        x = np.round(x * 127).astype(np.int8)
    n = len(x)
    pad = (-n) % BATCH
    if pad:
        x = np.concatenate([x, np.repeat(x[-1:], pad, 0)])
    x = x[:, None]
    return [np.ascontiguousarray(x[i:i + BATCH]) for i in range(0, len(x), BATCH)], n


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
    ap.add_argument("--clipping", default="MSE",
                    help="PTQ clipping: MSE (default: keeps eg_v2 at its float F1 on the test set, "
                         "where MAX, the notebook's, loses 0.08), MAX, KL, AA, SIGMA3...")
    ap.add_argument("--calib-batches", type=int, default=5, help="calibration batches of 16 (notebook: 5)")
    ap.add_argument("--threshold", type=float, default=None,
                    help="detection threshold (default: the one chosen on COCO val by train.py)")
    ap.add_argument("--no-export", action="store_true", help="skip aidge_export_colibry")
    args = ap.parse_args()

    need_aidge()
    import aidge_core
    import aidge_backend_cpu  # noqa: F401
    import aidge_quantization
    import aidge_interop_torch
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
    graph = aidge_interop_torch.wrap(dep, input_size=[BATCH, 1, 120, 160])._graph_view
    aidge_core.remove_flatten(graph)
    aidge_core.fuse_batchnorm(graph)
    aidge_core.expand_metaops(graph)
    graph.forward_dims(dims=[[BATCH, 1, 120, 160]], allow_data_dependency=True)
    graph.compile("cpu", aidge_core.dtype.float32, dims=[[BATCH, 1, 120, 160]])
    print("      nodes: " + ", ".join(sorted({n.type() for n in graph.get_nodes()})))

    report = {"arch": arch, "run": str(args.run), "threshold": thr, "clipping": args.clipping,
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
        xb, n = batches(imgs, quantized=False)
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
    cal_batches, _ = batches(calib, quantized=False)
    calibration_set = [aidge_core.Tensor(b) for b in cal_batches]
    ptq = graph.clone()
    aidge_quantization.auto_assign_node_precision(          # as the notebook: "Keep this configuration for Colibry"
        graphview=ptq, act_precision=aidge_core.dtype.int8, weight_precision=aidge_core.dtype.int8,
        bias_precision=aidge_core.dtype.int32)
    aidge_quantization.quantize_network(
        network=ptq, calibration_set=calibration_set,
        clipping_mode=getattr(aidge_quantization.Clipping, args.clipping),
        no_quant=False, optimize_signs=False, single_shift=False, fold_graph=False,
        fake_quantize=False, verbose=False, dequantize=True)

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
        xb, n = batches(imgs, quantized=True)
        lq = run_graph(ptq, xb, aidge_core.dtype.int8)[:n]
        r = evaluate("ptq", lq, n, (imgs, gts))
        pq = 1 / (1 + np.exp(-np.clip(lq[:, 0], -30, 30)))
        pf = 1 / (1 + np.exp(-np.clip(ref[sname][:, 0], -30, 30)))
        r["objectness_mean_abs_diff_vs_fp32"] = round(float(np.abs(pq - pf).mean()), 4)
        report["results"][sname]["ptq_aidge"] = r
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
            x0, _ = batches(next(iter(sets.values()))[0][:1], quantized=True)
            inp = aidge_core.Tensor(x0[0][:1])
            inp.to_dtype(aidge_core.dtype.int8)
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
