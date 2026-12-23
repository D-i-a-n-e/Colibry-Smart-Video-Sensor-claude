# GPU training, architecture comparison and Aidge flow

This package trains the person detector on an NVIDIA GPU, compares several
ColibryNPU-compatible architectures (accuracy versus NNPA energy) and applies
the Aidge design flow required by the challenge to the selected model:
**FP32 model → 8-bit per-tensor post-training quantization → ColibryNPU
export**, measuring performance after each step. The flow follows the ASYGN
BikeCounter example (`aidge_export_colibry/examples/30_bike_vision`).

Every model keeps the firmware contract: 160 × 120 grayscale input, 30 × 40 × 5
output grid. A model produced here can be deployed on the board without any
change to the C code.

## Improvements over the legacy Keras pipeline (`training/train_edgeguard.py`)

| | Legacy pipeline | This package |
|---|---|---|
| Data | 3,000 COCO images with people + 1,000 without | all eligible COCO images: ≈ 31,000 with people + 10,000 without (`--full`) |
| Training | Keras on CPU, 60 epochs, no batch normalization | PyTorch on GPU, 150 epochs, batch normalization folded at export, AdamW, weight EMA, mixed precision |
| Augmentation | flip, contrast, zoom-out, mosaic | same + zoom-in, blur, low resolution, vignetting, noise (closer to the board camera) |
| Architecture | one (16 k parameters) | 8 architectures, from 34 µJ to 522 µJ per inference |
| Threshold | fixed at 0.5 | the one that maximises F1 on COCO val |
| Quantization | TFLite uint8 per-tensor | **Aidge** PTQ and TFLite uint8 per-tensor, on the same 300 calibration images |

## Compared architectures

All architectures use NNPA operators only (standard, pointwise and depthwise
convolutions, folded batch normalization, ReLU, Add). Costs are given by the
official `nnpa-compiler` 0.2.1 (`nnpa_cost.py`,
[`results/arch_costs.json`](../../results/arch_costs.json)); they depend only on
the architecture. For the BikeCounter architecture the compiler reproduces the
reference log of the challenge description (9,641,484 cycles, 521.6 µJ).

| Name | Description | Params | M MAC | µJ / inference | NNPA power at 10 / 15 fps | NNPA time (200 MHz) |
|---|---|---|---|---|---|---|
| `eg_xs` | light EdgeGuard: 8 → 24 channels, 6 blocks | 7,845 | 9.3 | 33.6 | 0.34 / 0.50 mW | 3.1 ms |
| `eg_v2` | **deployed**: 32 channels, 8 residual depthwise 5 × 5 blocks | 16,133 | 19.2 | 68.7 | 0.69 / 1.03 mW | 6.4 ms |
| `eg_s` | 32 then 48 channels, 4 + 6 blocks | 31,845 | 37.6 | 133.1 | 1.33 / 2.00 mW | 12.3 ms |
| `eg_m` | 48 then 64 channels, 4 + 6 blocks | 53,941 | 63.7 | 223.5 | 2.24 / 3.35 mW | 20.7 ms |
| `ir_s` | inverted residual blocks (MobileNetV2-like, expansion 3), 24 then 32 channels | 61,805 | 72.6 | 251.0 | 2.51 / 3.77 mW | 23.2 ms |
| `eg_l` | 64 then 96 channels + BikeCounter head | 109,637 | 129.9 | 451.0 | 4.51 / 6.77 mW | 41.7 ms |
| `ir_m` | inverted residual, 32 then 48 channels | 117,797 | 138.9 | 477.5 | 4.78 / 7.16 mW | 44.1 ms |
| `bike` | ASYGN BikeCounter (16 → 128 channels, no residual blocks) | 127,381 | 152.9 | 521.6 | 5.22 / 7.82 mW | 48.2 ms |

All architectures fit in NNPA memory (9 to 130 kB of configuration out of
640 kB). Pairs of similar cost compare families at equal budget: `eg_m` vs
`ir_s`, and `eg_l` vs `ir_m` vs `bike`.

The challenge scores the power of the **whole system** and the frame rate. The NNPA is
only one part of the budget (camera, RISC-V and Bluetooth add to it): above
about 200 µJ per inference, the NNPA alone uses 2 mW at 10 fps. The comparison
script therefore recommends the best model **under an energy budget**
(`--budget-uj`, 200 µJ by default).

Results: [`results/compare_archs.md`](../../results/compare_archs.md).

## 0. GPU machine

- Linux (or Windows with WSL2), NVIDIA GPU with a recent driver (the PyPI
  PyTorch wheel bundles CUDA), 16 GB RAM, 25 GB disk.
- [uv](https://docs.astral.sh/uv/) and git.
- Data augmentation runs on the CPU: more cores train faster (`--workers`,
  default 8).

## 1. Installation

```bash
git clone https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor.git
cd Colibry-Smart-Video-Sensor
```

GPU + Aidge environment (`.venv-gpu`):

```bash
uv venv --python 3.12 .venv-gpu
uv pip install --python .venv-gpu -r training/gpu/requirements.txt
```

`requirements-lock.txt` pins the exact versions of the environment
`EdgeGuard.ipynb` was run in (Linux x86_64); use it instead of
`requirements.txt` to reproduce that environment.

Check that PyTorch sees the GPU (prints `True` and the GPU name):

```bash
.venv-gpu/bin/python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name())"
```

Repository environment (`.venv`, TensorFlow + `nnpa-compiler`), for step 6:

```bash
uv venv --python 3.12
uv pip install -r requirements.txt
```

**Aidge export to ColibryNPU.** The `aidge_export_colibry` package is not on
PyPI. Install it into `.venv-gpu` from the ASYGN GitLab repository
(`gitlab.eclipse.org/eclipse/aidge/aidge_export_colibry`):

```bash
uv pip install --python .venv-gpu git+https://gitlab.eclipse.org/eclipse/aidge/aidge_export_colibry.git@162a4c7ae5954ebfab02150c377f2e8160832e82
```

or, from a local clone, `uv pip install --python .venv-gpu -e ../aidge_export_colibry`.

Commit `162a4c7` is the one the deployed bitstream was checked with: from the
model of `results/archs/eg_v2`, `aidge_flow.py` and `EdgeGuard.ipynb` export a
`.nnpa` identical to `model/edgeguard_v3_aidge.nnpa` (md5
`9168823eeedf174a90cf4f84c34787cd`). It requires Aidge 0.10.0.post3, the
version pinned in `requirements.txt`.

Without it, everything else works (training, Aidge quantization, metrics);
only the `.nnpa` export by Aidge is skipped. The TFLite route (step 6) always
produces a `.nnpa` for the board.

### arm64 machines (e.g. NVIDIA DGX Spark)

Aidge wheels are published for x86_64 and Windows only. On arm64, run
**training only** (steps 2 to 4 with `SKIP_AIDGE=1`), then run steps 5 and 6 on
an x86_64 PC after copying the `runs/<arch>/` folders. The arm64 PyTorch wheel
on PyPI has no CUDA: use the PyTorch index (CUDA 13).

```bash
uv venv --python 3.12 .venv-gpu
uv pip install --python .venv-gpu torch --index-url https://download.pytorch.org/whl/cu130
uv pip install --python .venv-gpu -r training/gpu/requirements-train.txt
.venv-gpu/bin/python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name())"
```

If CUDA is not available, use NVIDIA's PyTorch NGC container and install only
`requirements-train.txt` inside it. Architecture sweep on a 20-core machine:

```bash
SKIP_AIDGE=1 WORKERS=16 PY=.venv-gpu/bin/python training/gpu/sweep.sh
```

## 2. Data: full COCO at 160 × 120

Downloads the COCO 2017 annotations (250 MB), then about 42,000 images, crops
them to 4:3, resizes them to 160 × 120 and converts them to grayscale. Images
with 1 to 6 people are kept (no crowds, no tiny or heavily truncated people),
plus images without people. The download resumes where it stopped.

```bash
.venv-gpu/bin/python training/build_coco_160x120.py --full --out ~/edgeguard_data/full
```

Output: `~/edgeguard_data/full/processed/{images,labels}/{train,val}/`. The
first training run caches the images (`.cache_*.npz`) so that later runs start
in seconds.

## 3. Training one architecture

```bash
.venv-gpu/bin/python training/gpu/train.py --arch eg_v2
```

Options: `--epochs 150` (default), `--batch 256`, `--workers 8`,
`--data <processed folder>` (several allowed), `--resume`, `--out runs/<name>`.

The script logs the loss every epoch and the COCO val F1 (firmware
post-processing, several thresholds) every 5 epochs, and keeps the best epoch.
At the end it reports COCO val and, **for information only**, the repository
test set (`dataset/`, never used for training or selection). Outputs in
`runs/<arch>/`:

| File | Content |
|---|---|
| `best.pt`, `last.pt` | weights (best epoch; last epoch for `--resume`) |
| `log.csv` | loss and F1 per epoch |
| `metrics.json` | COCO val and test results per threshold, chosen threshold |
| `<arch>.onnx` | folded network: Conv, Relu, Add only (network graph, open with [Netron](https://netron.app)) |
| `<arch>_deploy.npz` | folded weights for step 6 |
| `calib.npz` | 300 calibration images (shared by Aidge and TFLite) |

Duration: about 30 minutes to 2 hours per architecture depending on the GPU
and CPU.

## 4. Comparing architectures

All architectures, sequentially (or one queue per GPU with `GPUS="0 1"`):

```bash
PY=.venv-gpu/bin/python training/gpu/sweep.sh
```

A subset:

```bash
PY=.venv-gpu/bin/python training/gpu/sweep.sh eg_v2 eg_s eg_m ir_s
```

Each architecture is trained (step 3) and run through the Aidge flow (step 5);
the comparison table is written at the end. Logs: `runs/<arch>/train.out` and
`aidge.out`. The table can be regenerated at any time:

```bash
.venv-gpu/bin/python training/gpu/compare_archs.py --budget-uj 200
```

It writes `results/compare_archs.md` and `.json`: for each architecture,
parameters, MACs, NNPA energy and power, latency, maximum frame rate, COCO val
F1, test F1 and counting metrics, F1 after Aidge and TFLite quantization, and
whether it lies on the **Pareto front** (no other architecture is both cheaper
and more accurate). The recommended model is the best COCO val F1 under the
energy budget; the test set never takes part in the choice.

## 5. Aidge flow (challenge method)

```bash
.venv-gpu/bin/python training/gpu/aidge_flow.py runs/eg_v2
```

Same steps as the BikeCounter notebook:

1. PyTorch model → Aidge graph (`aidge_interop_torch.wrap`, `fuse_batchnorm`,
   `expand_metaops`). By default (`--input-mode nnpa`) the first convolution
   is first rescaled for the input the NNPA really reads, the camera byte
   minus the input zero point 128, instead of the notebook's
   `round((x / 127.5 − 1) × 127)` (one LSB apart on two pixels out of three;
   `aidge_model.nnpa_input_model`);
2. FP32 inference in Aidge, compared with PyTorch (difference ≈ 0.03 on the
   logits with the NNPA input, from the zero padding at the image border;
   1e-5 with `--input-mode notebook`);
3. post-training quantization: `auto_assign_node_precision` (8-bit
   activations and weights, 32-bit biases) then `quantize_network`
   (per-tensor, SIGMA5 clipping), calibrated on 80 images of `calib.npz`
   (5 batches of 16, as in the notebook);
4. quantized inference (int8 input, as on the NNPA) with the same metrics,
   and the agreement with the FP32 network on every 4th frame of the recorded
   clips (`dataset/clips`, annotations not used);
5. `aidge_export_colibry.export` (`.nnpa` + C inference code) into
   `runs/<arch>/aidge_export/`.

The script prints the "performance after each step" table (FP32 PyTorch, FP32
Aidge, quantized Aidge) on the test set and on 500 COCO val images, and writes
it to `runs/<arch>/aidge.json` with the settings and the output quantization of
the network (scale of the final Dequantizer, zero point 128), which
`training/gen_model_params.py` checks against the bitstream header. Variants:
`--clipping MAX` (the notebook's), `MSE`, `KL`, `AA`, `SIGMA3`, `SIGMA4`;
`--calib-batches 18` (all calibration images); `--input-mode notebook`.
Without the COCO folder only the test set is evaluated; `--coco-val -1` skips
COCO explicitly.

Choice of the clipping mode for `eg_v2` (agreement of the cells above the
threshold with FP32 on 1,211 clip frames; TFLite route: 0.838): MAX 0.578,
MSE 0.683, SIGMA3 0.748, AA 0.797, SIGMA4 0.832, SIGMA5 0.834. Details and the
effect on counting in [`docs/model.md` §5](../../docs/model.md#5-quantization-and-export).

The quantized Aidge network is also usable by the evaluation tools of the
repository: `training/evaluate.py --model aidge:<run>`,
`tools/clip_replay.py --model name=aidge:<run>`,
`tools/calibrate_ofmap_layout.py <log> aidge:<run>` (shared code in
`aidge_model.py`, settings read from `<run>/aidge.json`).

The script also saves the Aidge graph before and after quantization as Mermaid
files (`runs/<arch>/aidge_graphs/fp32.mmd`, `ptq_int8.mmd`).

Note: with Aidge 0.10.1, the batch normalization of an imported PyTorch model
is not reproduced correctly (wrong outputs). The script therefore gives Aidge
the model with batch normalization already folded into the convolutions, which
computes the same function.

## 6. uint8 model for the board (TFLite route)

In the repository environment (`.venv`), after copying `runs/<arch>/` if
needed:

```bash
uv run python training/gpu/to_tflite.py runs/eg_v2 --compile
```

The script rebuilds the network in Keras from the folded weights and checks
that it matches PyTorch, applies cross-layer equalization (exact, the output
does not change), converts it to an **asymmetric per-tensor uint8** TFLite
model calibrated on the same 300 images, compiles it with `nnpa-compiler` and
measures the same metrics (`runs/<arch>/tflite.json`).

The model takes the raw camera bytes: the normalisation `x / 127.5 − 1` is
carried by the input quantization parameters (scale 2/255, zero point 127).

Deployment on the board is described in
[`docs/getting_started.md`](../../docs/getting_started.md#10-deploying-a-new-model).

## 7. Results to keep

`runs/` is not versioned. The repository keeps, for each trained architecture,
`results/archs/<arch>/` (training log and curves, metrics, ONNX graph, weights,
calibration images, Aidge log, metrics and graphs; for `eg_v2` and `eg_s` also
the uint8 models), plus:

- `results/compare_archs.md` / `.json`: architecture comparison and Pareto front;
- `results/arch_costs.json`: cycles, energy and memory of each architecture;
- `docs/figures/`: figures generated from these files by `plot_results.py`
  (`uv run --with matplotlib python training/gpu/plot_results.py`).

## Files

| File | Role |
|---|---|
| `models.py` | architectures (layer lists), PyTorch model, batch-norm folding |
| `data.py` | loading, augmentation, targets on the 30 × 40 grid |
| `loss.py` | loss (objectness with ignore zones and hard negatives, GIoU) |
| `metrics.py` | metrics with the firmware post-processing (Python copy verified against the C code) |
| `train.py` | GPU training, report and export |
| `export.py` | ONNX, folded weights, calibration images |
| `nnpa_cost.py` | cycles, energy and memory per architecture (`nnpa-compiler`) |
| `aidge_flow.py` | Aidge flow: FP32 → PTQ → ColibryNPU export, performance at each step |
| `aidge_model.py` | Aidge model of a run (import, NNPA input adaptation, PTQ, int8 inference), shared with the evaluation tools |
| `to_tflite.py` | Keras twin → TFLite uint8 per-tensor → `.nnpa` (firmware route) |
| `compare_archs.py` | comparison table, Pareto front, selection under an energy budget |
| `plot_results.py` | documentation figures (quantization, accuracy vs energy, training curves) |
| `sweep.sh` | trains and compares several architectures, one queue per GPU |
