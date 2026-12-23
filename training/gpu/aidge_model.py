"""Aidge model of a trained run: FP32 import and 8-bit post-training quantization.

Shared by aidge_flow.py (the challenge flow and its report) and by the
evaluation tools (training/model_runner.py), so that every tool runs exactly
the quantized network that aidge_export_colibry compiles for the NNPA.

    from aidge_model import AidgeDetector
    det = AidgeDetector(Path("results/archs/eg_v2"))
    grids = det.predict_uint8(images_u8)      # [N, 30, 40, 5] uint8, as read from NNPA memory
    det.output_scale, det.output_zero_point   # quantization of those bytes

Input convention. The network is trained on u = x / 127.5 - 1 for a camera
byte x. The BikeCounter notebook feeds the quantized graph with
round(u * 127), but on the board the NNPA reads the raw byte with the input
zero point 128 stored in the bitstream, i.e. the int8 value q = x - 128, which
differs from round(u * 127) by one LSB on about two pixels out of three.
With input_mode "nnpa" (the default) the graph is built for the board's input:
since u = (q + 0.5) / 127.5 exactly, the first convolution is rescaled
(nnpa_input_model) so that, fed with q / 127 (float) or q (int8), it computes
what the trained network computes on u. "notebook" keeps the notebook's
convention and graph, for comparison.
"""
from __future__ import annotations

import sys
from pathlib import Path

import copy

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BATCH = 16
INPUT_SHAPE = [BATCH, 1, 120, 160]
OUTPUT_ZERO_POINT = 128          # int8 output stored with an offset of 128 in NNPA memory
INPUT_MODES = ("nnpa", "notebook")
DEFAULT_CLIPPING = "SIGMA5"      # closest to FP32 on the clip frames (see aidge_flow.py --clipping)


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
                 "BikeCounter notebook). Install the versions of training/gpu/requirements.txt (0.10.0.post3) "
                 "or the ones ASYGN gives with aidge_export_colibry.")


def network_input(imgs_u8: np.ndarray, quantized: bool, input_mode: str = "notebook") -> np.ndarray:
    """uint8 images [N,120,160] -> network input [N,120,160].

    "notebook": float x / 127.5 - 1, int8 round((x / 127.5 - 1) * 127);
    "nnpa":     float (x - 128) / 127, int8 x - 128 (what the NNPA reads).
    """
    if input_mode not in INPUT_MODES:
        raise ValueError(f"input_mode must be one of {INPUT_MODES}")
    if input_mode == "nnpa":
        q = imgs_u8.astype(np.int16) - 128
        return q.astype(np.int8) if quantized else (q / 127.0).astype(np.float32)
    x = imgs_u8.astype(np.float32) / 127.5 - 1.0
    return np.round(x * 127).astype(np.int8) if quantized else x


def batches(imgs_u8, quantized, input_mode="notebook"):
    """uint8 images -> list of [BATCH,1,120,160] inputs (last batch padded), and the image count."""
    x = network_input(imgs_u8, quantized, input_mode)
    n = len(x)
    pad = (-n) % BATCH
    if pad:
        x = np.concatenate([x, np.repeat(x[-1:], pad, 0)])
    x = x[:, None]
    return [np.ascontiguousarray(x[i:i + BATCH]) for i in range(0, len(x), BATCH)], n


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


def nnpa_input_model(dep_model):
    """Copy of a folded model whose first convolution takes v = (x - 128) / 127.

    The trained network takes u = x / 127.5 - 1 = a * v + c with a = 127 / 127.5
    and c = 0.5 / 127.5, so conv(u) = (a W) * v + (b + c * sum(W)). The only
    difference is at the zero-padded image border (padding 0 in v is u = c,
    i.e. 0.004 instead of 0), which is negligible.
    """
    import torch
    import torch.nn as nn
    model = copy.deepcopy(dep_model).eval()
    conv = next(m for m in model.modules() if isinstance(m, nn.Conv2d))
    a, c = 127.0 / 127.5, 0.5 / 127.5
    with torch.no_grad():
        w = conv.weight.clone()
        conv.bias.add_(c * w.sum(dim=(1, 2, 3)))
        conv.weight.mul_(a)
    return model


def import_fp32(dep_model):
    """Folded PyTorch model -> compiled FP32 Aidge graph.

    Aidge 0.10.1 does not import the running statistics of a wrapped PyTorch
    BatchNorm, so the model given here has its BatchNorm already folded.
    """
    import aidge_core
    import aidge_interop_torch
    graph = aidge_interop_torch.wrap(dep_model, input_size=INPUT_SHAPE)._graph_view
    aidge_core.remove_flatten(graph)
    aidge_core.fuse_batchnorm(graph)
    aidge_core.expand_metaops(graph)
    graph.forward_dims(dims=[INPUT_SHAPE], allow_data_dependency=True)
    graph.compile("cpu", aidge_core.dtype.float32, dims=[INPUT_SHAPE])
    return graph


def quantize(graph, calib_u8: np.ndarray, clipping: str = DEFAULT_CLIPPING, input_mode: str = "nnpa"):
    """8-bit per-tensor PTQ of a clone of `graph`, settings of the BikeCounter notebook."""
    import aidge_core
    import aidge_quantization
    cal_batches, _ = batches(calib_u8, quantized=False, input_mode=input_mode)
    ptq = graph.clone()
    aidge_quantization.auto_assign_node_precision(          # notebook: "Keep this configuration for Colibry"
        graphview=ptq, act_precision=aidge_core.dtype.int8, weight_precision=aidge_core.dtype.int8,
        bias_precision=aidge_core.dtype.int32)
    aidge_quantization.quantize_network(
        network=ptq, calibration_set=[aidge_core.Tensor(b) for b in cal_batches],
        clipping_mode=getattr(aidge_quantization.Clipping, clipping),
        no_quant=False, optimize_signs=False, single_shift=False, fold_graph=False,
        fake_quantize=False, verbose=False, dequantize=True)
    return ptq


def output_scale(ptq) -> float:
    """Scaling factor of the final Dequantizer: float output = int8 output x scale."""
    for node in ptq.get_nodes():
        if node.type() == "Dequantizer":
            for inner in node.get_operator().get_micro_graph().get_nodes():
                if inner.type() == "Producer" and inner.name() == "ScalingFactor":
                    return float(np.array(inner.get_operator().get_output(0)).ravel()[0])
    raise RuntimeError("no Dequantizer with a ScalingFactor in the quantized graph")


def load_graphs(run: Path, clipping: str = DEFAULT_CLIPPING, calib_batches: int = 5, input_mode: str = "nnpa"):
    """Trained run -> (checkpoint, folded PyTorch model, FP32 Aidge graph, quantized Aidge graph).

    The PyTorch model returned is the trained one (input u); the Aidge graphs
    take the input of `input_mode`.
    """
    need_aidge()
    import aidge_core
    import models as M
    from export import load_run
    aidge_core.Log.set_console_level(aidge_core.Level.Warn)
    ck, model = load_run(run)
    dep = M.fold(model)
    graph = import_fp32(nnpa_input_model(dep) if input_mode == "nnpa" else dep)
    calib = np.load(run / "calib.npz")["images"][:calib_batches * BATCH]
    return ck, dep, graph, quantize(graph, calib, clipping, input_mode)


def run_settings(run: Path) -> dict:
    """PTQ settings of the last aidge_flow.py run (reports older than --input-mode used "notebook")."""
    import json
    f = Path(run) / "aidge.json"
    r = json.loads(f.read_text()) if f.exists() else {}
    return {"clipping": r.get("clipping", DEFAULT_CLIPPING),
            "calib_batches": r.get("calibration_images", 5 * BATCH) // BATCH,
            "input_mode": r.get("input_mode", "notebook" if r else "nnpa")}


class AidgeDetector:
    """Quantized Aidge network of a run, giving the uint8 grid the NNPA writes."""

    def __init__(self, run: Path, clipping: str = DEFAULT_CLIPPING, calib_batches: int = 5, input_mode: str = "nnpa"):
        self.run = Path(run)
        self.ck, _, _, self.ptq = load_graphs(self.run, clipping, calib_batches, input_mode)
        self.output_scale = output_scale(self.ptq)
        self.output_zero_point = OUTPUT_ZERO_POINT
        self.input_mode = input_mode

    @classmethod
    def from_run(cls, run: Path) -> "AidgeDetector":
        """Detector with the PTQ settings recorded in <run>/aidge.json by aidge_flow.py,
        i.e. the quantized network that was exported for the NNPA."""
        settings = run_settings(run)
        return cls(run, settings["clipping"], settings["calib_batches"], settings["input_mode"])

    def predict_uint8(self, imgs_u8: np.ndarray) -> np.ndarray:
        """uint8 images [N,120,160] -> uint8 output grids [N,30,40,5] (HWC)."""
        import aidge_core
        if len(imgs_u8) == 0:
            return np.zeros((0, 30, 40, 5), np.uint8)
        xb, n = batches(imgs_u8, quantized=True, input_mode=self.input_mode)
        logits = run_graph(self.ptq, xb, aidge_core.dtype.int8)[:n]          # dequantized: int8 x scale
        q = np.round(logits / self.output_scale) + self.output_zero_point
        return np.clip(q, 0, 255).astype(np.uint8).transpose(0, 2, 3, 1).copy()
