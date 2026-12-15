#!/usr/bin/env python3
"""Train one architecture on a GPU (PyTorch), then export it for Aidge and the NNPA.

    uv run python training/gpu/train.py --arch eg_m --data ~/edgeguard_data/full/processed

What it does
  1. trains with BatchNorm, AdamW, warm-up + cosine learning rate, mixed
     precision and an exponential moving average (EMA) of the weights;
  2. every --eval-every epochs, evaluates the EMA weights on the COCO validation
     split with the firmware post-processing, at several thresholds; keeps the
     epoch with the best F1 (best.pt);
  3. at the end, reports the best model on COCO validation and, for information
     only, on the repository's own test set (dataset/, never used for training
     or for choosing anything);
  4. exports what the next steps need (export.py): BatchNorm folded, ONNX,
     weights .npz for the Keras/TFLite route, calibration images.

Outputs in --out (default runs/<arch>): best.pt, last.pt, log.csv,
metrics.json, <arch>.onnx, <arch>_deploy.npz, calib.npz.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import models as M          # noqa: E402
from data import DetectionSet, load_split   # noqa: E402
from loss import detection_loss              # noqa: E402
import metrics as MT        # noqa: E402


class EMA:
    def __init__(self, model, decay):
        import copy
        self.model = copy.deepcopy(model).eval()
        self.decay, self.updates = decay, 0
        for p in self.model.parameters():
            p.requires_grad_(False)

    @torch.no_grad()
    def update(self, model):
        self.updates += 1
        d = self.decay * (1 - math.exp(-self.updates / 2000))      # ramp-up
        for e, m in zip(self.model.state_dict().values(), model.state_dict().values()):
            if e.dtype.is_floating_point:
                e.mul_(d).add_(m.detach(), alpha=1 - d)
            else:
                e.copy_(m)


@torch.no_grad()
def predict(model, imgs_u8, device, batch=512):
    """uint8 [N,120,160] -> logits [N,30,40,5] (numpy, HWC like the TFLite model)."""
    model.eval()
    out = []
    for i in range(0, len(imgs_u8), batch):
        x = M.normalize(torch.from_numpy(imgs_u8[i:i + batch])[:, None].to(device))
        out.append(model(x).float().permute(0, 2, 3, 1).cpu().numpy())
    return np.concatenate(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arch", required=True, choices=sorted(M.ARCHS))
    ap.add_argument("--data", type=Path, nargs="+",
                    default=[Path.home() / "edgeguard_data" / "full" / "processed"],
                    help="one or more folders with images/{train,val} + labels/{train,val}")
    ap.add_argument("--test", type=Path, default=ROOT / "dataset",
                    help="own test set, report only (images/ + labels/)")
    ap.add_argument("--out", type=Path, default=None, help="default: runs/<arch>")
    ap.add_argument("--epochs", type=int, default=150)
    ap.add_argument("--batch", type=int, default=256)
    ap.add_argument("--lr", type=float, default=3e-3)
    ap.add_argument("--wd", type=float, default=5e-4)
    ap.add_argument("--warmup", type=float, default=3, help="warm-up epochs")
    ap.add_argument("--ema", type=float, default=0.999, help="EMA decay (0 = off)")
    ap.add_argument("--aug", type=float, default=1.0, help="augmentation strength (photometric/sensor)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--eval-every", type=int, default=5)
    ap.add_argument("--init", type=Path, default=None, help="start from this best.pt (fine-tuning)")
    ap.add_argument("--resume", action="store_true", help="continue from <out>/last.pt")
    ap.add_argument("--no-amp", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="use only N train images (quick test)")
    ap.add_argument("--no-export", action="store_true")
    args = ap.parse_args()

    out = args.out or ROOT / "runs" / args.arch
    out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    amp = device.type == "cuda" and not args.no_amp
    torch.backends.cudnn.benchmark = True
    print(f"device {device}" + (f" ({torch.cuda.get_device_name()})" if device.type == "cuda" else
                                " -- no GPU found, this will be slow"), flush=True)

    xtr, btr = load_split(args.data, "train")
    xva, bva = load_split(args.data, "val")
    if args.limit:
        xtr, btr = xtr[:args.limit], btr[:args.limit]
        xva, bva = xva[:max(args.limit // 5, 32)], bva[:max(args.limit // 5, 32)]
    gva = MT.gts_px(bva)
    print(f"train {len(xtr)} images / {sum(len(b) for b in btr)} people; "
          f"val {len(xva)} / {sum(len(b) for b in bva)}", flush=True)

    spec = M.ARCHS[args.arch]()
    params, macs = M.cost(spec)
    model = M.build(spec).to(device)
    if args.init:
        model.load_state_dict(torch.load(args.init, map_location="cpu")["model"])
    model = model.to(memory_format=torch.channels_last)
    print(f"arch {args.arch}: {params} parameters, {macs / 1e6:.1f} M MAC per image", flush=True)

    train_set = DetectionSet(xtr, btr, aug=True, seed=args.seed, strength=args.aug)
    loader_kw = dict(batch_size=args.batch, num_workers=args.workers, pin_memory=device.type == "cuda",
                     drop_last=True)
    decay, no_decay = [], []
    for n, p in model.named_parameters():
        (no_decay if p.ndim == 1 else decay).append(p)
    opt = torch.optim.AdamW([{"params": decay, "weight_decay": args.wd},
                             {"params": no_decay, "weight_decay": 0}], lr=args.lr)
    steps_per_epoch = max(len(xtr) // args.batch, 1)
    total, warm = args.epochs * steps_per_epoch, int(args.warmup * steps_per_epoch)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: (s + 1) / max(warm, 1) if s < warm else
                                              0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * (s - warm) / max(total - warm, 1))))
    scaler = torch.amp.GradScaler("cuda", enabled=amp)
    ema = EMA(model, args.ema) if args.ema else None
    start, best = 0, {"f1": -1}
    if args.resume and (out / "last.pt").exists():
        ck = torch.load(out / "last.pt", map_location="cpu")
        model.load_state_dict(ck["model"])
        opt.load_state_dict(ck["opt"])
        sched.load_state_dict(ck["sched"])
        scaler.load_state_dict(ck["scaler"])
        if ema:
            ema.model.load_state_dict(ck["ema"])
            ema.updates = ck["ema_updates"]
        start, best = ck["epoch"] + 1, ck["best"]
        print(f"resumed at epoch {start}", flush=True)

    log_f = open(out / "log.csv", "a", newline="")
    log = csv.writer(log_f)
    if start == 0:
        log.writerow(["epoch", "loss", "obj", "giou", "coord", "lr", "val_f1", "val_thr", "val_precision",
                      "val_recall", "seconds"])
    for ep in range(start, args.epochs):
        t0 = time.time()
        model.train()
        train_set.epoch = ep
        sums, n = np.zeros(4), 0
        for x, y in torch.utils.data.DataLoader(train_set, shuffle=True, **loader_kw):
            x = M.normalize(x.to(device, non_blocking=True)).contiguous(memory_format=torch.channels_last)
            y = y.to(device, non_blocking=True)
            with torch.autocast(device.type, dtype=torch.float16 if device.type == "cuda" else torch.bfloat16,
                                enabled=amp):
                pred = model(x)
            loss, parts = detection_loss(pred.float(), y)
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 10.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            if ema:
                ema.update(model)
            sums += [loss.item(), parts["obj"].item(), parts["giou"].item(), parts["coord"].item()]
            n += 1
        sums /= max(n, 1)
        row = [ep, *np.round(sums, 4), f"{sched.get_last_lr()[0]:.2e}"]
        evaluated = (ep + 1) % args.eval_every == 0 or ep + 1 == args.epochs
        if evaluated:
            net = ema.model if ema else model
            rows = MT.evaluate_logits(predict(net, xva, device), gva)
            b = MT.best_row(rows)
            row += [b["f1"], b["threshold"], b["precision"], b["recall"]]
            if b["f1"] > best["f1"]:
                best = dict(b, epoch=ep)
                torch.save({"model": net.state_dict(), "arch": args.arch, "spec": spec, "epoch": ep,
                            "val": rows}, out / "best.pt")
        else:
            row += ["", "", "", ""]
        row.append(round(time.time() - t0, 1))
        log.writerow(row)
        log_f.flush()
        print(f"epoch {ep + 1}/{args.epochs} loss {sums[0]:.4f} (obj {sums[1]:.3f} giou {sums[2]:.3f}) "
              f"lr {row[5]}" + (f" | val F1 {row[6]} @ {row[7]} (best {best['f1']} at epoch {best['epoch'] + 1})"
                                if evaluated else "") + f" | {row[-1]} s", flush=True)
        torch.save({"model": model.state_dict(), "opt": opt.state_dict(), "sched": sched.state_dict(),
                    "scaler": scaler.state_dict(), "ema": ema.model.state_dict() if ema else None,
                    "ema_updates": ema.updates if ema else 0, "epoch": ep, "best": best}, out / "last.pt")
    log_f.close()

    # ---------------------------------------------------------------- final report
    ck = torch.load(out / "best.pt", map_location="cpu")
    net = M.build(spec).to(device)
    net.load_state_dict(ck["model"])
    report = {"arch": args.arch, "params": params, "mmac": round(macs / 1e6, 2), "best_epoch": ck["epoch"] + 1,
              "epochs": args.epochs, "train_images": len(xtr), "data": [str(d) for d in args.data],
              "args": {k: str(v) for k, v in vars(args).items()},
              "postprocessing": MT.fw_settings(), "val": ck["val"]}
    bv = MT.best_row(ck["val"])
    report["chosen_threshold"] = bv["threshold"]
    print(f"\nbest epoch {ck['epoch'] + 1}: COCO val F1 {bv['f1']} at threshold {bv['threshold']} "
          f"(precision {bv['precision']}, recall {bv['recall']})")
    if args.test and (args.test / "images").exists():
        names, imgs, gts = MT.own_test_set(args.test)
        rows = MT.evaluate_logits(predict(net, imgs, device), gts)
        report["test"] = {"set": str(args.test), "images": len(imgs), "rows": rows}
        t = next(r for r in rows if r["threshold"] == bv["threshold"])
        print(f"own test set ({len(imgs)} images, report only) at threshold {bv['threshold']}: "
              f"F1 {t['f1']}, exact count {t['exact']}, within 1 {t['within_1']}, MAE {t['mae']}")
    (out / "metrics.json").write_text(json.dumps(report, indent=1))
    print(f"wrote {out / 'metrics.json'}")

    if not args.no_export:
        import export
        export.export_run(out, xtr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
