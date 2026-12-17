#!/usr/bin/env python3
"""Figures for the documentation, from the versioned results.

    uv run --with matplotlib python training/gpu/plot_results.py

Inputs:  results/compare_archs.json, results/archs/<arch>/log.csv
Outputs: docs/figures/
  quantization_f1.png      test F1 at each step: FP32 PyTorch, Aidge PTQ, uint8 TFLite (NNPA)
  accuracy_vs_energy.png   COCO val F1 against NNPA energy per inference (8 architectures)
  training_<arch>.png      training loss and COCO val F1 per epoch
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

# Validated categorical palette (light surface), fixed order
SERIES = ["#257de0", "#f47230", "#00b894"]
NEUTRAL = "#9c9c9c"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
DEPLOYED = "eg_v2"


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=TEXT_2, labelsize=9)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def plot_quantization(rows, out: Path):
    """Dot plot: one row per architecture, one marker per stage."""
    stages = [("test_f1", "FP32 (PyTorch)", "o"),
              ("aidge_ptq_f1", "8-bit PTQ (Aidge)", "s"),
              ("uint8_tflite_f1", "uint8 TFLite (deployed route)", "D")]
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=200)
    names = [r["arch"] for r in rows]
    for i, (key, label, marker) in enumerate(stages):
        xs = [r.get(key) for r in rows]
        pts = [(x, y) for y, x in enumerate(xs) if x is not None]
        ax.scatter([p[0] for p in pts], [p[1] + (i - 1) * 0.18 for p in pts], s=42, marker=marker,
                   color=SERIES[i], edgecolor="white", linewidth=1.2, label=label, zorder=3)
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels([f"{n} (deployed)" if n == DEPLOYED else n for n in names], color=TEXT)
    ax.invert_yaxis()
    ax.set_xlabel("Detection F1 on the test set (111 images, IoU ≥ 0.5)", color=TEXT_2, fontsize=9)
    ax.set_title("Accuracy after each step of the flow", color=TEXT, fontsize=11, loc="left")
    style(ax)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=3, frameon=False, fontsize=8, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


# label offsets (points) so that close architectures do not overlap
LABEL_OFFSET = {"eg_m": (-30, 8), "ir_s": (6, -13), "eg_l": (-28, 6), "bike": (6, 4), "ir_m": (6, -12),
                "eg_v2": (8, -12), "eg_s": (6, -13), "eg_xs": (6, 4)}


def plot_accuracy_energy(rows, out: Path):
    fig, ax = plt.subplots(figsize=(7.5, 4.2), dpi=200)
    pareto = sorted((r for r in rows if r.get("pareto")), key=lambda r: r["uJ"])
    ax.plot([r["uJ"] for r in pareto], [r["val_f1"] for r in pareto], color=SERIES[0], linewidth=2,
            zorder=2, label="Pareto front")
    for r in rows:
        on = r["arch"] == DEPLOYED
        ax.scatter(r["uJ"], r["val_f1"], s=70 if on else 40, zorder=3, edgecolor="white", linewidth=1.5,
                   color=SERIES[1] if on else (SERIES[0] if r.get("pareto") else NEUTRAL))
        ax.annotate(r["arch"] + (" (deployed)" if on else ""), (r["uJ"], r["val_f1"]),
                    textcoords="offset points", xytext=LABEL_OFFSET.get(r["arch"], (6, 5)), fontsize=8,
                    color=TEXT if on else TEXT_2)
    ax.set_xscale("log")
    ax.set_xticks([25, 50, 100, 200, 400, 800])
    ax.get_xaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax.get_xaxis().set_minor_formatter(matplotlib.ticker.NullFormatter())
    ax.set_xlabel("NNPA energy per inference (µJ, nnpa-compiler estimate, log scale)", color=TEXT_2, fontsize=9)
    ax.set_ylabel("Detection F1, COCO val", color=TEXT_2, fontsize=9)
    ax.set_title("Accuracy against energy, 8 NNPA-compatible architectures", color=TEXT, fontsize=11, loc="left")
    style(ax)
    ax.legend(loc="lower right", frameon=False, fontsize=8, labelcolor=TEXT)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def plot_training(arch: str, out: Path):
    with open(ROOT / "results" / "archs" / arch / "log.csv") as f:
        log = list(csv.DictReader(f))
    ep = [int(r["epoch"]) + 1 for r in log]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(9, 3.4), dpi=200)
    a1.plot(ep, [float(r["loss"]) for r in log], color=SERIES[0], linewidth=2)
    a1.set_title("Training loss", color=TEXT, fontsize=10, loc="left")
    val = [(e, float(r["val_f1"])) for e, r in zip(ep, log) if r["val_f1"]]
    a2.plot([v[0] for v in val], [v[1] for v in val], color=SERIES[0], linewidth=2, marker="o", markersize=3)
    best = max(val, key=lambda v: v[1])
    a2.annotate(f"best {best[1]:.3f} (epoch {best[0]})", best, textcoords="offset points", xytext=(-70, -45),
                fontsize=8, color=TEXT, arrowprops={"arrowstyle": "-", "color": TEXT_2, "linewidth": 0.8})
    a2.set_title("Detection F1, COCO val", color=TEXT, fontsize=10, loc="left")
    for ax in (a1, a2):
        ax.set_xlabel("epoch", color=TEXT_2, fontsize=9)
        style(ax)
    fig.suptitle(f"Training of {arch} (PyTorch, full COCO, 150 epochs)", color=TEXT, fontsize=11, x=0.01,
                 ha="left")
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "figures")
    ap.add_argument("--train-archs", nargs="*", default=[DEPLOYED, "eg_s"])
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = json.loads((ROOT / "results" / "compare_archs.json").read_text())["rows"]
    plot_quantization(rows, args.out / "quantization_f1.png")
    plot_accuracy_energy(rows, args.out / "accuracy_vs_energy.png")
    for arch in args.train_archs:
        plot_training(arch, args.out / f"training_{arch}.png")
    print(f"wrote figures to {args.out}")


if __name__ == "__main__":
    main()
