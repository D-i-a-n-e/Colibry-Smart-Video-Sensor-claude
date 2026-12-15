#!/usr/bin/env python3
"""NNPA cost of each architecture, measured by the official compiler.

For every architecture of models.ARCHS (or the given ones): BatchNorm folded,
ONNX export, then `nnpa-compiler` on the float ONNX. The compiler reports the
configuration size, the cycles of one inference and its energy estimate. These
depend only on the architecture, not on the trained weights, so this runs
without any training. With the BikeCounter architecture it reproduces the log
quoted in the challenge notebook (9 641 484 cycles, 521.6 uJ).

    uv run python training/gpu/nnpa_cost.py                  # all architectures
    uv run python training/gpu/nnpa_cost.py --arch eg_v2 bike
    uv run python training/gpu/nnpa_cost.py --onnx runs/eg_m/eg_m.onnx

Needs torch, onnx, onnxsim and nnpa-compiler (pip colibry-npu) in the same
environment, or --compiler pointing to nnpa-compiler.
Writes results/arch_costs.json.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

FPS = (5, 10, 15)
NNPA_MHZ = 200      # ColibryNPU clock assumed for latency (BikeCounter slides: "a 200 MHz")


def export_onnx(model, path: Path):
    """Folded model -> simplified ONNX that only contains Conv / Relu / Add."""
    import onnx
    import torch
    model = model.eval().cpu()
    torch.onnx.export(model, torch.zeros(1, 1, 120, 160), str(path), opset_version=13,
                      input_names=["input"], output_names=["grid"], dynamo=False)
    m = onnx.load(str(path))
    try:
        import onnxsim
        m, ok = onnxsim.simplify(m)
        if not ok:
            raise RuntimeError("onnxsim could not validate the simplified model")
    except ImportError:
        sys.exit("onnxsim is needed to fold the padding into the convolutions: pip install onnxsim")
    ops = sorted({n.op_type for n in m.graph.node})
    bad = [o for o in ops if o not in ("Conv", "Relu", "Add")]
    if bad:
        raise RuntimeError(f"{path.name}: operators the NNPA does not run: {bad}")
    onnx.save(m, str(path))
    return ops


def run_compiler(model_path: Path, compiler: str | None = None, extra=()):
    exe = compiler or shutil.which("nnpa-compiler")
    if not exe:
        return {"error": "nnpa-compiler not found (pip install colibry-npu, or --compiler)"}
    r = subprocess.run([exe, str(model_path), *extra], capture_output=True, text=True,
                       cwd=model_path.parent)
    log = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)
    out = {"compiler_ok": r.returncode == 0 and "ERROR" not in log}
    m = re.search(r"configuration uses (\d+) bytes, (\d+) words, (\d+) buffers", log)
    if m:
        out.update(config_bytes=int(m[1]), config_words=int(m[2]), config_buffers=int(m[3]))
    m = re.search(r"Inference requires (\d+) data words (\d+) data buffer", log)
    if m:
        out.update(data_words=int(m[1]), data_buffers=int(m[2]))
    m = re.search(r"Inference requires (\d+) cycles", log)
    if m:
        out["cycles"] = int(m[1])
    m = re.search(r"([\d.]+) uJ per inference", log)
    if m:
        out["uJ"] = float(m[1])
    out["fits"] = "fits the Colibry memory constraints" in log
    errs = [l.strip() for l in log.splitlines() if "ERROR" in l]
    if errs:
        out["errors"] = errs
    if "float" in log.lower() and "config_bytes" in out and str(model_path).endswith(".onnx"):
        out["config_bytes_uint8"] = out["config_bytes"] // 4     # float ONNX: 32-bit words
    if "cycles" in out:
        out["latency_ms"] = round(out["cycles"] / (NNPA_MHZ * 1e3), 2)
    if "uJ" in out:
        out["nnpa_mW"] = {f"{f}fps": round(out["uJ"] * f / 1000, 3) for f in FPS}
    return out


def arch_cost(name, compiler=None, keep_dir: Path | None = None):
    import models as M
    spec = M.ARCHS[name]()
    params, macs = M.cost(spec)
    dep = M.fold(M.build(spec))
    with tempfile.TemporaryDirectory() as tmp:
        d = keep_dir or Path(tmp)
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{name}.onnx"
        export_onnx(dep, p)
        res = run_compiler(p, compiler)
    return {"arch": name, "params": params, "mmac": round(macs / 1e6, 2), **res}


def table(rows):
    cols = ["arch", "params", "mmac", "cycles", "latency_ms", "uJ", "mW@10fps", "mW@15fps", "config_kB", "fits"]
    out = []
    for r in rows:
        out.append({"arch": r["arch"], "params": r.get("params", "-"), "mmac": r.get("mmac", "-"),
                    "cycles": r.get("cycles", "-"), "latency_ms": r.get("latency_ms", "-"),
                    "uJ": r.get("uJ", "-"),
                    "mW@10fps": r.get("nnpa_mW", {}).get("10fps", "-"),
                    "mW@15fps": r.get("nnpa_mW", {}).get("15fps", "-"),
                    "config_kB": round(r.get("config_bytes_uint8", r.get("config_bytes", 0)) / 1024, 1) or "-",
                    "fits": r.get("fits", "-")})
    w = {c: max(len(c), *(len(str(o[c])) for o in out)) for c in cols}
    print("  ".join(c.rjust(w[c]) for c in cols))
    for o in out:
        print("  ".join(str(o[c]).rjust(w[c]) for c in cols))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arch", nargs="*", help="architectures (default: all of models.ARCHS)")
    ap.add_argument("--onnx", type=Path, help="compile this ONNX file instead")
    ap.add_argument("--compiler", help="path to nnpa-compiler")
    ap.add_argument("--out", type=Path, default=ROOT / "results" / "arch_costs.json")
    args = ap.parse_args()

    if args.onnx:
        print(json.dumps(run_compiler(args.onnx.resolve(), args.compiler), indent=2))
        return 0
    import models as M
    rows = []
    for name in args.arch or list(M.ARCHS):
        print(f"compiling {name} ...", flush=True)
        rows.append(arch_cost(name, args.compiler))
    table(rows)
    old = json.loads(args.out.read_text()) if args.out.exists() else {}
    old.update({r["arch"]: r for r in rows})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(old, indent=2) + "\n")
    print(f"\nwrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
