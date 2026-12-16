#!/usr/bin/env python3
"""Delete the clips whose annotation is not marked "done" (in progress or not annotated).

    uv run python tools/prune_clips.py            # list what would be deleted (nothing deleted)
    uv run python tools/prune_clips.py --delete   # delete them (folder = frames + logs + truth.json)
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from annotate_clip import CLIPS, clip_dirs  # noqa: E402


def status(d: Path):
    t = d / "truth.json"
    if not t.exists():
        return "not annotated"
    return "done" if json.loads(t.read_text()).get("done") else "in progress"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clips", type=Path, default=CLIPS)
    ap.add_argument("--delete", action="store_true", help="really delete (default: list only)")
    args = ap.parse_args()
    keep, drop = [], []
    for d in clip_dirs(args.clips):
        (keep if status(d) == "done" else drop).append(d)
    for d in keep:
        print(f"keep    {d.name}")
    for d in drop:
        print(f"{'DELETE ' if args.delete else 'delete?'} {d.name}  ({status(d)})")
        if args.delete:
            shutil.rmtree(d)
    print(f"{len(keep)} clips kept, {len(drop)} {'deleted' if args.delete else 'to delete (run again with --delete)'}")


if __name__ == "__main__":
    main()
