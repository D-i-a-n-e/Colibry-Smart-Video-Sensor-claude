#!/usr/bin/env python3
"""Verify on-board inference and find the NNPA output memory layout.

1. After writing the .nnpa to flash, build and run the firmware with
   `make all board=EVBTINY mode=calibrate`, capturing UART to a log (see
   docs/getting_started.md). The model ID printed at boot (EG_NNPA model_id=)
   is checked against the bitstream of the model given below. The firmware grabs one camera frame,
   runs the NNPA, and dumps the raw NNPA input and output memory.
2. Run, with the model whose .nnpa is in flash:
     .venv-gpu/bin/python tools/calibrate_ofmap_layout.py uart_calib.log aidge:results/archs/eg_v2
     uv run python tools/calibrate_ofmap_layout.py uart_calib.log model/edgeguard_v3_uint8.tflite

The script rebuilds the exact camera frame the NNPA saw, runs the same frame
through the quantized model on the PC (Aidge network or TFLite model, see
training/model_runner.py), and compares the board output with the PC output
for every supported memory layout. A match proves end-to-end inference on the
board is correct (roadmap step 3); the best layout name goes into
model_params.h via `gen_model_params.py --layout <NAME>`.
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nnpa_image import descramble_nnpa_image  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from model_runner import AIDGE_PREFIX, load_detector, model_path, resolve  # noqa: E402
from nnpa_bitstream import read_header  # noqa: E402

GRID_H, GRID_W, CH = 30, 40, 5


HEX = set("0123456789abcdefABCDEF")
_HEXB = b"0123456789abcdef"


def _build_repair():
    """Map each byte to the hex digit it was before a single bit flip.

    The UART link flips single high bits: bit 7 on letters ('f'->0xE6), bit 6 on
    digits ('2'->'r'), rarely bit 5 ('f'->'F'). Bytes like 'r' are one bit away
    from both '2' (bit 6) and 'b' (bit 4), so flips are tried in that observed
    order of likelihood (7, 6, 5, then the rest). Anything else stays None.
    """
    table = [None] * 256
    for b in range(256):
        if b in _HEXB:
            table[b] = chr(b)
            continue
        for bit in (7, 6, 5, 4, 3, 2, 1, 0):
            if (b ^ (1 << bit)) in _HEXB:
                table[b] = chr(b ^ (1 << bit))
                break
    return table


_REPAIR = _build_repair()


def repair_hex(line: str) -> str:
    """Repair single-bit flips in a hex line read as latin-1 (1 char == 1 byte)."""
    return "".join(_REPAIR[ord(c)] or "?" if ord(c) < 256 else "?" for c in line)


def parse_blocks(text: str):
    """Return [(declared_len, bytes, valid_mask)] for every *_BEGIN ... *_END block.

    The UART flips single bits in ~5% of characters; repair_hex() undoes those
    (see _build_repair). Markers are matched loosely, and each 64-byte hex line is decoded on its own: a line of the right
    length with a bad character loses only that byte; a line of the wrong length
    is masked as a whole. Nothing shifts, so one bad character cannot corrupt the
    rest of the dump.
    """
    lines = text.splitlines()
    blocks, i = [], 0
    while i < len(lines):
        m = re.search(r"_BEGIN (\d+)", lines[i])
        if not m:
            i += 1
            continue
        n = int(m.group(1))
        data = np.zeros(n, np.uint8)
        valid = np.zeros(n, bool)
        pos = 0
        i += 1
        while i < len(lines) and "_END" not in lines[i] and "END" not in lines[i][-6:] and pos < n:
            ln = repair_hex(lines[i].strip())
            want = min(128, 2 * (n - pos))
            if len(ln) == want:
                for k in range(want // 2):
                    pair = ln[2 * k: 2 * k + 2]
                    if pair[0] in HEX and pair[1] in HEX:
                        data[pos + k] = int(pair, 16)
                        valid[pos + k] = True
            pos += want // 2
            i += 1
        blocks.append((n, data, valid))
    return blocks


def layout_views(raw: np.ndarray):
    need = {"HWC": GRID_H * GRID_W * CH, "CHW": GRID_H * GRID_W * CH,
            "HWC_PAD8": GRID_H * GRID_W * 8, "HWC_PAD16": GRID_H * GRID_W * 16}
    out = {}
    if len(raw) >= need["HWC"]:
        out["HWC"] = raw[: need["HWC"]].reshape(GRID_H, GRID_W, CH)
        out["CHW"] = raw[: need["CHW"]].reshape(CH, GRID_H, GRID_W).transpose(1, 2, 0)
    if len(raw) >= need["HWC_PAD8"]:
        out["HWC_PAD8"] = raw[: need["HWC_PAD8"]].reshape(GRID_H, GRID_W, 8)[..., :CH]
    if len(raw) >= need["HWC_PAD16"]:
        out["HWC_PAD16"] = raw[: need["HWC_PAD16"]].reshape(GRID_H, GRID_W, 16)[..., :CH]
    return out


def expected_bitstream(model: str, nnpa: Path | None) -> Path | None:
    if nnpa:
        return nnpa
    spec = resolve(model)
    if spec.startswith(AIDGE_PREFIX):
        cands = sorted((model_path(spec) / "aidge_export").rglob("*.nnpa"))
        return cands[0] if cands else None
    p = Path(spec + ".nnpa")
    return p if p.exists() else None


def check_model_id(text: str, model: str, nnpa: Path | None) -> bool:
    """Compare the model ID printed at boot (EG_NNPA model_id=) with the bitstream's header."""
    ids = re.findall(r"EG_NNPA model_id=0x([0-9a-fA-F]{4})", text)
    bitstream = expected_bitstream(model, nnpa)
    if not ids:
        print("Model ID: not in the log (firmware older than the model ID print); not checked")
        return True
    board = int(ids[-1], 16)
    if bitstream is None:
        print(f"Model ID in flash: 0x{board:04X} (no bitstream given with --nnpa; not checked)")
        return True
    expected = read_header(bitstream)["model_id"]
    if board != expected:
        print(f"ERROR: the log was recorded with the bitstream 0x{board:04X} in flash, but {bitstream} "
              f"is 0x{expected:04X}.\nFlash it (make -C firmware nnpa bitstream=...), then record the "
              f"calibration log again, or give the model that was in flash.")
        return False
    print(f"Model ID: 0x{board:04X} in flash = {bitstream}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", type=Path)
    ap.add_argument("model", help="model compiled into the .nnpa in flash: path.tflite or aidge:<run folder>")
    ap.add_argument("--nnpa", type=Path, default=None,
                    help="bitstream flashed (default: <model>.nnpa for TFLite, the Aidge export of the run "
                         "for aidge:); its model ID is compared with the one printed by the board")
    ap.add_argument("--save-frame", type=Path, default=Path("calib_frame.png"))
    args = ap.parse_args()

    text = args.log.read_bytes().decode("latin-1")   # 1 char per byte, for repair
    if not check_model_id(text, args.model, args.nnpa):
        return 3
    blocks = [b for b in parse_blocks(text) if b[2].mean() > 0.9]
    if len(blocks) < 2:
        raise SystemExit("Need a complete EG_INPUT and EG_OFMAP block in the log (found %d)." % len(blocks))
    (_, inp, inp_ok), (_, ofm, ofm_ok) = blocks[-2], blocks[-1]   # last INPUT then OFMAP
    print(f"UART check: input {inp_ok.mean():.2%} bytes intact, output {ofm_ok.mean():.2%} intact")
    inp = inp.copy()
    for k in np.flatnonzero(~inp_ok):            # patch the few lost input bytes
        inp[k] = inp[k - 1] if k else 0
    inp = bytes(inp)

    img = descramble_nnpa_image(inp, 120, 160)
    try:
        from PIL import Image
        Image.fromarray(img, mode="L").resize((640, 480)).save(args.save_frame)
        print(f"Camera frame seen by NNPA -> {args.save_frame} "
              f"(min={img.min()} max={img.max()} mean={img.mean():.1f})")
    except Exception as exc:  # pragma: no cover
        print(f"(could not save frame: {exc})")
    if img.max() < 20:
        print("WARNING: frame is almost black. Fix the camera first (lighting, exposure, FPS).")

    det = load_detector(args.model)
    ref = det.predict_uint8(img[None])[0].astype(np.int16)
    if ref.shape != (GRID_H, GRID_W, CH):
        print(f"ERROR: model output shape {ref.shape}, expected {(GRID_H, GRID_W, CH)}")
        return 1

    print("\nLayout       exact   within±2   within±5   mean|diff|")
    results = {}
    masks = layout_views(ofm_ok.astype(np.uint8))
    views = layout_views(ofm)
    for name, view in views.items():
        ok = masks[name].astype(bool)
        diff = np.abs(view.astype(np.int16) - ref)[ok]
        results[name] = diff.mean()
        print(f"{name:<11} {float((diff == 0).mean()):7.1%}   {float((diff <= 2).mean()):7.1%}"
              f"    {float((diff <= 5).mean()):7.1%}   {diff.mean():8.2f}")
    ranked = sorted(results, key=results.get)
    best, best_err = ranked[0], results[ranked[0]]
    runner_up = results[ranked[1]] if len(ranked) > 1 else np.inf

    # The NNPA requantizes slightly differently from the PC model, so a few LSB of
    # noise is expected. What matters: (1) one layout is clearly right, and
    # (2) the person decisions (objectness > 0.5) agree.
    o_scale, o_zp = det.output_scale, det.output_zero_point
    sig = lambda q: 1.0 / (1.0 + np.exp(-(q.astype(np.float32) - o_zp) * o_scale))
    ref_hit = sig(ref[..., 0]) > 0.5
    brd_hit = sig(views[best][..., 0]) > 0.5
    agree = float((ref_hit == brd_hit).mean())
    print(f"\nObjectness>0.5 cells: PC model {int(ref_hit.sum())}, board {int(brd_hit.sum())}, "
          f"cell agreement {agree:.2%}")

    print()
    if best_err <= 3.0 and runner_up >= 5 * best_err and agree >= 0.98:
        print(f"MATCH: board inference agrees with the PC model using layout {best} "
              f"(mean|diff| {best_err:.2f} LSB vs {runner_up:.2f} for the next layout).")
        print(f"Next: python training/gen_model_params.py {args.model} --layout {best} (add --nnpa <bitstream>)")
        return 0
    print("No layout matches well. Possible causes:")
    print("  - the log was recorded before the current .nnpa was flashed (record it again after "
          "make nnpa bitstream=...), or the .nnpa in flash is not compiled from this model")
    print("  - the output uses a different NNPA memory packing: send the log + model for analysis")
    first = ref.reshape(-1)[:16]
    print("  reference first 16 values (HWC):", " ".join(f"{v:02x}" for v in first))
    print("  board dump first 32 bytes      :", " ".join(f"{v:02x}" for v in ofm[:32]))
    return 2


if __name__ == "__main__":
    sys.exit(main())
