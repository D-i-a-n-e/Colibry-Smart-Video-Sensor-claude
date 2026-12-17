"""Read the global header of a ColibryNPU bitstream (.nnpa).

The NNPA compiler (colibry-npu, nnpa_compiler.py) writes a global configuration
at the start of the bitstream: model identifier, input and output sizes, the
input zero point, and the output quantization the firmware needs to decode the
raw output bytes (scale = scaling_out / 2**16, zero point = zero_out / 2**8).

    uv run python training/nnpa_bitstream.py model/edgeguard_v3_aidge.nnpa
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# (field, width in bits), in the order of nnpa_compiler.main() "Generate Global configuration"
GLOBAL_FIELDS = (
    ("model_id", 16), ("model_size_words", 20), ("input_words", 20), ("max_data_words", 20),
    ("n_layers", 10), ("input_width_m1", 10), ("input_height_m1", 10), ("input_depth_m1", 12),
    ("input_pack_level", 3), ("input_flattened", 1), ("input_zero_point", 8),
    ("output_width_m1", 10), ("output_height_m1", 10), ("output_depth_m1", 12),
    ("output_pack_level", 3), ("output_flattened", 1), ("scaling_out", 16), ("zero_out", 16),
    ("last_activation", 4), ("scaling_din", 16), ("offset_din", 16), ("weights_mem_offset", 16),
)
HEADER_BYTES = 64


def read_header(path: Path) -> dict:
    """Decode the global configuration fields (bit-packed, LSB first)."""
    value = int.from_bytes(Path(path).read_bytes()[:HEADER_BYTES], "little")
    fields, bit = {}, 0
    for name, width in GLOBAL_FIELDS:
        fields[name] = (value >> bit) & ((1 << width) - 1)
        bit += width
    return fields


def describe(path: Path) -> dict:
    """Header with the derived values used by the firmware and the tools."""
    h = read_header(path)
    return {
        "file": str(path),
        "model_id": f"0x{h['model_id']:04X}",
        "size_bytes": Path(path).stat().st_size,
        "layers": h["n_layers"],
        "input_shape": [h["input_height_m1"] + 1, h["input_width_m1"] + 1, h["input_depth_m1"] + 1],
        "input_zero_point": h["input_zero_point"],
        "output_shape": [h["output_height_m1"] + 1, h["output_width_m1"] + 1, h["output_depth_m1"] + 1],
        "output_scale": h["scaling_out"] / 2 ** 16,
        "output_zero_point": round(h["zero_out"] / 2 ** 8),
    }


def output_quantization(path: Path):
    d = describe(path)
    return d["output_scale"], d["output_zero_point"]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(f"usage: {sys.argv[0]} BITSTREAM.nnpa [...]")
    for arg in sys.argv[1:]:
        print(json.dumps(describe(Path(arg)), indent=1))
