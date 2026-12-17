"""Run a detector on the PC exactly as the NNPA would, whatever produced it.

A model is named by a specification string:

    model/edgeguard_v3_uint8.tflite      uint8 TFLite model (TFLite route), run with TensorFlow Lite
    aidge:results/archs/eg_v2            quantized Aidge network of a trained run (Aidge route),
                                         the network that aidge_export_colibry compiles to .nnpa

Both give the raw uint8 output grid [N, 30, 40, 5] (HWC) that the NNPA writes,
and its output quantization (scale, zero point), which is what the firmware
post-processing consumes. The deployed model is named in firmware/model_params.h
(EG_MODEL_SOURCE).

Environments: TFLite models need TensorFlow (.venv); Aidge models need PyTorch
and Aidge (.venv-gpu, see training/gpu/README.md).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL_PARAMS = ROOT / "firmware" / "model_params.h"
AIDGE_PREFIX = "aidge:"


class TFLiteDetector:
    route = "tflite"

    def __init__(self, path: Path):
        import tensorflow as tf
        self.path = Path(path)
        self.interpreter = tf.lite.Interpreter(model_path=str(self.path))
        self.interpreter.allocate_tensors()
        self.input = self.interpreter.get_input_details()[0]
        self.output = self.interpreter.get_output_details()[0]
        if self.input["dtype"] != np.uint8 or self.output["dtype"] != np.uint8:
            sys.exit(f"{self.path}: input and output must be uint8 (per-tensor uint8 export)")
        scale, zero_point = self.output["quantization"]
        self.output_scale, self.output_zero_point = float(scale), int(zero_point)

    def predict_uint8(self, images: np.ndarray) -> np.ndarray:
        grids = []
        for img in images:
            self.interpreter.set_tensor(self.input["index"], img[None, :, :, None])
            self.interpreter.invoke()
            grids.append(self.interpreter.get_tensor(self.output["index"])[0].copy())
        return np.stack(grids) if grids else np.zeros((0, 30, 40, 5), np.uint8)


class AidgeRunDetector:
    route = "aidge"

    def __init__(self, run: Path):
        sys.path.insert(0, str(ROOT / "training" / "gpu"))
        from aidge_model import AidgeDetector
        self.path = Path(run)
        self._det = AidgeDetector.from_run(self.path)
        self.output_scale = self._det.output_scale
        self.output_zero_point = self._det.output_zero_point

    def predict_uint8(self, images: np.ndarray) -> np.ndarray:
        return self._det.predict_uint8(images)


def resolve(spec: str) -> str:
    """Make a relative path in a specification relative to the repository root if needed."""
    is_aidge = spec.startswith(AIDGE_PREFIX)
    path = Path(spec[len(AIDGE_PREFIX):] if is_aidge else spec)
    if not path.is_absolute() and not path.exists() and (ROOT / path).exists():
        path = ROOT / path
    return (AIDGE_PREFIX if is_aidge else "") + str(path)


def load_detector(spec: str):
    spec = resolve(str(spec))
    if spec.startswith(AIDGE_PREFIX):
        if not aidge_available():
            raise SystemExit(f"{spec} is an Aidge model: run this tool with the GPU environment "
                             "(.venv-gpu/bin/python, see training/gpu/README.md), or pass the TFLite "
                             "model of the same network (--model model/edgeguard_v3_uint8.tflite).")
        return AidgeRunDetector(Path(spec[len(AIDGE_PREFIX):]))
    return TFLiteDetector(Path(spec))


def aidge_available() -> bool:
    """True when this Python environment can run Aidge models (PyTorch + Aidge: .venv-gpu)."""
    import importlib.util
    return all(importlib.util.find_spec(m) is not None
               for m in ("torch", "aidge_core", "aidge_backend_cpu", "aidge_quantization", "aidge_interop_torch"))


def model_path(spec: str) -> Path:
    spec = str(spec)
    return Path(spec[len(AIDGE_PREFIX):] if spec.startswith(AIDGE_PREFIX) else spec)


def short_name(spec: str) -> str:
    spec = str(spec)
    if spec.startswith(AIDGE_PREFIX):
        return f"{Path(spec[len(AIDGE_PREFIX):]).name} (Aidge)"
    return Path(spec).stem


def deployed_model_spec() -> str:
    """Specification of the model the firmware is built for (firmware/model_params.h)."""
    text = MODEL_PARAMS.read_text()
    m = re.search(r'EG_MODEL_SOURCE\s+"([^"]+)"', text)
    if m:
        return m.group(1)
    name = re.search(r'EG_MODEL_NAME\s+"([^"]+)"', text).group(1)
    return f"model/{name}.tflite"
