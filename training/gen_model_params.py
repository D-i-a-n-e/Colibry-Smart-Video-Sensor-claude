#!/usr/bin/env python3
"""Generate firmware/model_params.h (model name, output quantization, output layout).

The firmware needs the output scale and zero point to turn the raw NNPA output
bytes into probabilities and box sizes, and the memory layout of that output.

    # Aidge route: scale from <run>/aidge.json, checked against the .nnpa header (.venv-gpu)
    .venv-gpu/bin/python training/gen_model_params.py aidge:results/archs/eg_v2 \\
        --nnpa model/edgeguard_v3_aidge.nnpa --name edgeguard_v3_aidge --layout HWC_PAD8

    # TFLite route (model currently flashed)
    uv run python training/gen_model_params.py model/edgeguard_v3_uint8.tflite \\
        --nnpa model/edgeguard_v3_uint8.tflite.nnpa --layout HWC_PAD8

Find the layout with tools/calibrate_ofmap_layout.py. Run again every time the
model in flash changes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "training"))
from model_runner import AIDGE_PREFIX, resolve  # noqa: E402
from nnpa_bitstream import describe  # noqa: E402

LAYOUTS = {"HWC": "EG_LAYOUT_HWC", "CHW": "EG_LAYOUT_CHW",
           "HWC_PAD8": "EG_LAYOUT_HWC_PAD8", "HWC_PAD16": "EG_LAYOUT_HWC_PAD16"}
EXPECTED_INPUT = (1, 120, 160, 1)
EXPECTED_OUTPUT = (1, 30, 40, 5)


def tflite_quantization(path: Path):
    try:
        from tflite_runtime.interpreter import Interpreter  # type: ignore
    except ImportError:
        import tensorflow as tf  # type: ignore
        Interpreter = tf.lite.Interpreter
    interp = Interpreter(model_path=str(path))
    inp, out = interp.get_input_details()[0], interp.get_output_details()[0]
    errors = []
    if tuple(int(v) for v in inp["shape"]) != EXPECTED_INPUT:
        errors.append(f"input shape {tuple(inp['shape'])} != {EXPECTED_INPUT}: the camera gives 160x120")
    if tuple(int(v) for v in out["shape"]) != EXPECTED_OUTPUT:
        errors.append(f"output shape {tuple(out['shape'])} != {EXPECTED_OUTPUT}: the firmware expects 30x40x5")
    if out["dtype"].__name__ != "uint8":
        errors.append("output dtype must be uint8 (per-tensor uint8 export)")
    scale, zero_point = out["quantization"]
    return float(scale), int(zero_point), errors


def aidge_quantization(run: Path):
    report = run / "aidge.json"
    q = json.loads(report.read_text()).get("output_quantization") if report.exists() else None
    if q:
        return float(q["scale"]), int(q["zero_point"]), []
    sys.path.insert(0, str(ROOT / "training" / "gpu"))
    from aidge_model import AidgeDetector       # needs PyTorch + Aidge (.venv-gpu)
    det = AidgeDetector.from_run(run)
    return det.output_scale, det.output_zero_point, []


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", help="uint8 .tflite, or aidge:<run folder> for the Aidge route")
    ap.add_argument("--nnpa", type=Path, default=None,
                    help="bitstream written to flash: its header is checked against the model")
    ap.add_argument("--name", default=None, help="model name printed by the firmware (default: file stem)")
    ap.add_argument("--layout", default="HWC_PAD8", choices=sorted(LAYOUTS),
                    help="NNPA output layout (find it with tools/calibrate_ofmap_layout.py)")
    ap.add_argument("--out", type=Path, default=ROOT / "firmware" / "model_params.h")
    args = ap.parse_args()

    spec = resolve(args.model)
    if spec.startswith(AIDGE_PREFIX):
        run = Path(spec[len(AIDGE_PREFIX):])
        scale, zero_point, errors = aidge_quantization(run)
        source = AIDGE_PREFIX + run.resolve().relative_to(ROOT).as_posix()
        name = args.name or f"{run.name}_aidge"
    else:
        path = Path(spec)
        scale, zero_point, errors = tflite_quantization(path)
        source = path.resolve().relative_to(ROOT).as_posix()
        name = args.name or path.stem
    print(f"model {source}: output scale {scale:.9g}, zero point {zero_point}")

    if args.nnpa:
        h = describe(args.nnpa)
        print(f"bitstream {args.nnpa} (id {h['model_id']}): output scale {h['output_scale']:.6g}, "
              f"zero point {h['output_zero_point']}, input zero point {h['input_zero_point']}")
        if h["input_shape"] != [120, 160, 1] or h["output_shape"] != [30, 40, 5]:
            errors.append(f"bitstream shapes {h['input_shape']} -> {h['output_shape']} do not match the firmware")
        if h["output_zero_point"] != zero_point or abs(h["output_scale"] - scale) > 2 ** -15:
            errors.append("the bitstream was not compiled from this model (output quantization differs)")
    if not scale or scale <= 0:
        errors.append("missing or invalid output scale")
    if errors:
        print("\nERROR:\n  " + "\n  ".join(errors))
        return 1

    nnpa_lines = ""
    if args.nnpa:
        # The bitstream these values belong to: "make check_model" (run by "make all" and
        # "make nnpa") compares its md5, and the firmware compares its model ID at boot.
        rel = args.nnpa.resolve()
        rel = rel.relative_to(ROOT).as_posix() if rel.is_relative_to(ROOT) else str(rel)
        nnpa_lines = (f'#define EG_MODEL_NNPA            "{rel}"\n'
                      f'#define EG_MODEL_NNPA_MD5        "{hashlib.md5(args.nnpa.read_bytes()).hexdigest()}"\n'
                      f'#define EG_MODEL_ID              {h["model_id"].lower()}u\n')
    args.out.write_text(f"""/* Generated by training/gen_model_params.py. Do not edit. */
#ifndef EDGEGUARD_MODEL_PARAMS_H
#define EDGEGUARD_MODEL_PARAMS_H

#define EG_MODEL_PARAMS_GENERATED 1
#define EG_MODEL_NAME            "{name}"
#define EG_MODEL_SOURCE          "{source}"   /* model run on the PC by the evaluation tools */
#define EG_OUT_SCALE             {scale:.9g}f
#define EG_OUT_ZERO_POINT        {zero_point}
#define EG_OFMAP_LAYOUT          {LAYOUTS[args.layout]}
{nnpa_lines}
#endif /* EDGEGUARD_MODEL_PARAMS_H */
""")
    print(f"wrote {args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
