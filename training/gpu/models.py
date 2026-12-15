"""Person detectors for ColibryNPU, described as a plain layer list ("spec").

The same spec builds:
  * a PyTorch model for training (convolutions + BatchNorm + ReLU),
  * a deployable PyTorch model with BatchNorm folded into the convolutions
    (what Aidge and the NNPA compiler receive),
  * an identical Keras model (training/gpu/to_tflite.py) for the uint8 TFLite
    route used by the firmware tools.

Only ColibryNPU operators are used: Conv2D (standard, pointwise, depthwise),
BatchNorm (folded), ReLU and Add. No pooling, no upsampling, no concatenation.

Contract (unchanged firmware):
  input  1 x 1 x 120 x 160, grey levels normalised to [-1, 1] (x / 127.5 - 1),
         the convention of the ASYGN BikeCounter example and of Aidge PTQ;
  output 1 x 5 x 30 x 40 logits (objectness, x offset, y offset, width, height),
         stride 4, decoded by firmware/edgeguard_postproc.c.

Padding follows TensorFlow "same" (for stride 2: 0 before / 1 after with a 3x3
kernel, 1 / 2 with 5x5) so that the PyTorch, Aidge and Keras models compute
exactly the same thing.
"""
from __future__ import annotations

import copy
import math

import torch
from torch import nn

IMAGE_H, IMAGE_W = 120, 160
GRID_H, GRID_W = 30, 40
OUT_CH = 5
OBJ_PRIOR = 0.01            # initial objectness probability (as BikeDetector)


# ---------------------------------------------------------------- spec helpers
def conv(cin, cout, k=1, s=1, relu=True):
    return {"op": "conv", "cin": cin, "cout": cout, "k": k, "s": s, "relu": relu}


def dw(c, k=5, s=1, relu=True):
    return {"op": "dw", "c": c, "k": k, "s": s, "relu": relu}


def res(*body):
    """Residual block: x -> relu(x + body(x)). The body must keep the channel count."""
    return {"op": "res", "body": list(body)}


def head(cin):
    return {"op": "conv", "cin": cin, "cout": OUT_CH, "k": 1, "s": 1, "relu": False, "head": True}


def edgeguard_family(stem=16, stages=((32, 8),), k=5, expand=1, head_ch=0, down_k=3):
    """EdgeGuard-style network.

    stem: conv3x3/2 -> depthwise down_k/2 -> pointwise (first stage width)
    stages: list of (channels, blocks); a pointwise transition widens between stages
    blocks: expand == 1 -> [dw k, relu, pw linear] + Add + ReLU (EdgeGuard v2)
            expand > 1  -> [pw expand relu, dw k relu, pw linear] + Add + ReLU (MobileNetV2-like)
    head_ch > 0: extra pointwise + depthwise 3x3 before the output (BikeCounter head)
    """
    c0 = stages[0][0]
    spec = [conv(1, stem, 3, 2), dw(stem, down_k, 2), conv(stem, c0, 1)]
    cur = c0
    for c, n in stages:
        if c != cur:
            spec.append(conv(cur, c, 1))
            cur = c
        for _ in range(n):
            if expand == 1:
                spec.append(res(dw(c, k), conv(c, c, 1, relu=False)))
            else:
                e = c * expand
                spec.append(res(conv(c, e, 1), dw(e, k), conv(e, c, 1, relu=False)))
    if head_ch:
        spec += [conv(cur, head_ch, 1), dw(head_ch, 3)]
        cur = head_ch
    spec.append(head(cur))
    return spec


def bike_counter():
    """ASYGN BikeCounter (aidge_export_colibry/examples/30_bike_vision/model.py),
    same layers, used here as the reference architecture."""
    s = [conv(1, 16, 3, 2), conv(16, 32, 1), dw(32, 5, 2), conv(32, 64, 1)]
    for a, b in ((64, 80), (80, 96), (96, 96), (96, 112), (112, 112), (112, 128), (128, 128)):
        s += [dw(a), conv(a, b, 1)]
    s += [dw(128), conv(128, 128, 1), conv(128, 64, 1), dw(64, 3), head(64)]
    return s


# Architectures compared by compare_archs.py. Cost (NNPA cycles, energy, memory)
# depends only on the architecture: see results/arch_costs.json (nnpa_cost.py).
ARCHS = {
    # lighter than the current model (energy budget of the "legendary" level)
    "eg_xs":  lambda: edgeguard_family(8, ((24, 6),)),
    # current on-board model (training/edgeguard_model.py), retrained with BatchNorm
    "eg_v2":  lambda: edgeguard_family(16, ((32, 8),)),
    # same budget class, deeper/wider trade-offs
    "eg_s":   lambda: edgeguard_family(16, ((32, 4), (48, 6))),
    "eg_m":   lambda: edgeguard_family(16, ((48, 4), (64, 6))),
    "eg_l":   lambda: edgeguard_family(24, ((64, 4), (96, 6)), head_ch=64),
    # MobileNetV2-like inverted residual blocks
    "ir_s":   lambda: edgeguard_family(16, ((24, 3), (32, 5)), expand=3),
    "ir_m":   lambda: edgeguard_family(16, ((32, 3), (48, 5)), expand=3),
    # ASYGN reference (about 7.5x the energy of eg_v2)
    "bike":   bike_counter,
}


# ---------------------------------------------------------------- counting
def walk(spec):
    for layer in spec:
        if layer["op"] == "res":
            yield from walk(layer["body"])
        else:
            yield layer


def cost(spec):
    """Parameters and multiply-accumulates of one inference (BN folded)."""
    h, w = IMAGE_H, IMAGE_W
    params = macs = 0
    for l in walk(spec):
        if l["s"] == 2:
            h, w = h // 2, w // 2
        if l["op"] == "conv":
            p = l["cin"] * l["cout"] * l["k"] ** 2
            params += p + l["cout"]
        else:
            p = l["c"] * l["k"] ** 2
            params += p + l["c"]
        macs += p * h * w
    return params, macs


# ---------------------------------------------------------------- PyTorch
def _pad(k, s):
    """TensorFlow 'same' padding (left, right, top, bottom) for even input sizes."""
    if s == 1:
        return None
    t = k - s
    return (t // 2, t - t // 2, t // 2, t - t // 2)


class ConvBN(nn.Module):
    """Conv (+ BatchNorm while training) (+ ReLU). fold() removes the BatchNorm."""

    def __init__(self, l, bn=True):
        super().__init__()
        groups = l["c"] if l["op"] == "dw" else 1
        cin = l["c"] if l["op"] == "dw" else l["cin"]
        cout = l["c"] if l["op"] == "dw" else l["cout"]
        p = _pad(l["k"], l["s"])
        self.pad = nn.ZeroPad2d(p) if p else nn.Identity()
        self.conv = nn.Conv2d(cin, cout, l["k"], l["s"], 0 if p else l["k"] // 2,
                              groups=groups, bias=not bn)
        self.bn = nn.BatchNorm2d(cout) if bn else nn.Identity()
        self.act = nn.ReLU(inplace=True) if l["relu"] else nn.Identity()

    def forward(self, x):
        return self.act(self.bn(self.conv(self.pad(x))))


class Residual(nn.Module):
    def __init__(self, body: nn.Module):
        super().__init__()
        self.body = body

    def forward(self, x):
        return torch.relu(x + self.body(x))


def _build(spec, bn):
    mods = []
    for l in spec:
        if l["op"] == "res":
            mods.append(Residual(_build(l["body"], bn)))
        else:
            mods.append(ConvBN(l, bn=bn and not l.get("head")))
    return nn.Sequential(*mods)


class Detector(nn.Module):
    def __init__(self, spec, bn=True):
        super().__init__()
        self.spec = spec
        self.net = _build(spec, bn)
        if bn:
            self._init()

    def _init(self):
        for m in self.modules():
            if isinstance(m, nn.Conv2d):
                nn.init.kaiming_normal_(m.weight, mode="fan_out", nonlinearity="relu")
                if m.bias is not None:
                    nn.init.zeros_(m.bias)
        # the last conv of each residual body starts near zero (block = identity)
        for m in self.modules():
            if isinstance(m, Residual):
                last = [c for c in m.body.modules() if isinstance(c, ConvBN)][-1]
                if isinstance(last.bn, nn.BatchNorm2d):
                    nn.init.zeros_(last.bn.weight)
        out = [c for c in self.modules() if isinstance(c, ConvBN)][-1].conv
        nn.init.normal_(out.weight, std=0.01)
        with torch.no_grad():
            out.bias.zero_()
            out.bias[0] = math.log(OBJ_PRIOR / (1 - OBJ_PRIOR))

    def forward(self, x):
        return self.net(x)


def build(name_or_spec, bn=True) -> Detector:
    spec = ARCHS[name_or_spec]() if isinstance(name_or_spec, str) else name_or_spec
    return Detector(spec, bn=bn)


@torch.no_grad()
def fold(model: Detector) -> Detector:
    """Same function, BatchNorm folded into the convolutions (eval statistics)."""
    model = copy.deepcopy(model).eval().cpu()
    dep = Detector(model.spec, bn=False).eval()
    src = [m for m in model.modules() if isinstance(m, ConvBN)]
    dst = [m for m in dep.modules() if isinstance(m, ConvBN)]
    for s, d in zip(src, dst):
        w = s.conv.weight
        b = s.conv.bias if s.conv.bias is not None else torch.zeros(w.shape[0])
        if isinstance(s.bn, nn.BatchNorm2d):
            g = s.bn.weight / torch.sqrt(s.bn.running_var + s.bn.eps)
            w = w * g.reshape(-1, 1, 1, 1)
            b = (b - s.bn.running_mean) * g + s.bn.bias
        d.conv.weight.copy_(w)
        d.conv.bias.copy_(b)
    return dep


def deploy_layers(dep: Detector):
    """Folded weights in spec order: list of (layer dict, weight ndarray, bias ndarray)."""
    convs = [m.conv for m in dep.modules() if isinstance(m, ConvBN)]
    return [(l, c.weight.detach().cpu().numpy(), c.bias.detach().cpu().numpy())
            for l, c in zip(walk(dep.spec), convs)]


def normalize(img_u8: torch.Tensor) -> torch.Tensor:
    """uint8 grey image(s) -> network input in [-1, 1]."""
    return img_u8.float() / 127.5 - 1.0
