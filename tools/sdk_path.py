"""Where the ColibryNPU SDK is: $COLIBRY_SDK_PATH, else ~/colibryNPU_SDK, else
colibryNPU_SDK next to this project folder (same order as firmware/Makefile)."""
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
CANDIDATES = [Path.home() / "colibryNPU_SDK", PROJECT.parent / "colibryNPU_SDK"]


def default_sdk() -> str:
    env = os.environ.get("COLIBRY_SDK_PATH")
    if env:
        return env
    for p in CANDIDATES:
        if (p / "riscv_runtime").is_dir():
            return str(p)
    return str(CANDIDATES[0])


SDK_HELP = ("ColibryNPU SDK folder (default: $COLIBRY_SDK_PATH, else ~/colibryNPU_SDK, "
            "else colibryNPU_SDK next to the project)")


def check_sdk(sdk) -> None:
    """Exit with a clear message if the folder is not the SDK."""
    if not (Path(sdk).expanduser() / "riscv_runtime" / "tools").is_dir():
        raise SystemExit(f"ColibryNPU SDK not found in {sdk}.\n"
                         "Give its folder with --sdk / --sdk-root, or: export COLIBRY_SDK_PATH=/path/to/colibryNPU_SDK")
