#!/usr/bin/env python3
"""Export the trained Keras grid detector to a full-integer uint8 TFLite model
for the ColibryNPU compiler, then (optionally) compile it to .nnpa.

Input  : uint8 grayscale 160x120 camera pixels (scale 1/255, zero point 0), so
         the NNPA consumes ISP output directly with no preprocessing.
Output : uint8 grid [1, 30, 40, 5] raw logits (objectness, x, y, w, h).

Example (VM, CNN environment with TensorFlow 2.18 + tf_keras):
    python training/export_detector_int8.py \
        --model runs/v3/edgeguard_detector.keras \
        --images ~/edgeguard_data/processed/images/train \
        --out model/edgeguard_detector_uint8.tflite --compile
"""
import argparse
import random
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

EXPECTED_IN = (120, 160, 1)
EXPECTED_OUT = (30, 40, 5)


def load_model(path: Path):
    try:
        import tf_keras as keras
    except ImportError:
        from tensorflow import keras  # type: ignore
    return keras.models.load_model(path, compile=False)


def representative_images(folders, limit):
    files = []
    for folder in folders:
        for ext in ("*.png", "*.jpg", "*.jpeg"):
            files += list(Path(folder).rglob(ext))
    if not files:
        raise SystemExit("No images found for calibration (--images).")
    random.seed(0)
    random.shuffle(files)
    files = files[:limit]
    print(f"Using {len(files)} calibration images")
    for f in files:
        img = Image.open(f).convert("L")
        if img.size != (160, 120):
            img = img.resize((160, 120), Image.BILINEAR)
        x = np.asarray(img, dtype=np.float32)[None, :, :, None] / 255.0
        yield [x]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, help=".keras / .h5 model or SavedModel dir")
    ap.add_argument("--images", nargs="+", required=True, help="folders of 160x120 images (board captures preferred)")
    ap.add_argument("--out", default="model/edgeguard_detector_uint8.tflite")
    ap.add_argument("--limit", type=int, default=300, help="max calibration images")
    ap.add_argument("--compile", action="store_true", help="run nnpa-compiler on the result")
    args = ap.parse_args()

    import tensorflow as tf

    model = load_model(Path(args.model))
    in_shape = tuple(model.input_shape[1:])
    out_shape = tuple(model.output_shape[1:])
    print(f"Keras model: input {in_shape} -> output {out_shape}")
    if in_shape != EXPECTED_IN or out_shape != EXPECTED_OUT:
        print(f"ERROR: expected input {EXPECTED_IN} and output {EXPECTED_OUT}.\n"
              "The camera delivers 160x120; retrain with IMAGE_HEIGHT=120 (current training script).")
        return 1

    conv = tf.lite.TFLiteConverter.from_keras_model(model)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.representative_dataset = lambda: representative_images(args.images, args.limit)
    conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    conv.inference_input_type = tf.uint8
    conv.inference_output_type = tf.uint8
    # The NNPA supports per-tensor weight quantization only: nnpa-compiler warns
    # "per-channel quantization which is not supported by the hardware" otherwise.
    conv._experimental_disable_per_channel = True
    tflite = conv.convert()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(tflite)
    print(f"Wrote {out} ({len(tflite)} bytes)")

    interp = tf.lite.Interpreter(model_content=tflite)
    i, o = interp.get_input_details()[0], interp.get_output_details()[0]
    print(f"TFLite input  {i['shape']} {i['dtype'].__name__} q={i['quantization']}")
    print(f"TFLite output {o['shape']} {o['dtype'].__name__} q={o['quantization']}")

    if args.compile:
        exe = shutil.which("nnpa-compiler")
        if not exe:
            print("nnpa-compiler not on PATH: pip install colibry-npu (see requirements.txt), then run nnpa-compiler on the .tflite")
            return 0
        print("Running nnpa-compiler ...")
        res = subprocess.run([exe, str(out)], capture_output=True, text=True)
        print(res.stdout[-3000:])
        if res.returncode:
            print(res.stderr[-3000:])
            print("Compiler failed: check that every layer is NNPA-supported (Conv2D, DepthwiseConv2D, ReLU, Add).")
            return res.returncode
        print("Next: python training/gen_model_params.py", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
