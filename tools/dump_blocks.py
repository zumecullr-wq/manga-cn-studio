#!/usr/bin/env python
"""Dump OCR text blocks of one page.

Usage:
    python tools/dump_blocks.py 012.jpg
    python tools/dump_blocks.py 012.jpg --config config.json
    python tools/dump_blocks.py 012.jpg --json > blocks_012.json

Output (text mode): one line per block, index + orientation + bbox + text.
The index is what render_auto.py expects in its translations JSON:

    {"012": {"0": "……", "3": "……"}}

Blocks whose lines are pure sound effects are usually skipped (left in
Japanese) — that is a deliberate project convention, not a bug.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("--config", default=None)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--min-width", type=float, default=None)
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    if args.min_width is not None:
        cfg.setdefault("block_filter", {})["min_w"] = args.min_width
    name = C.book.resolve(cfg, args.page)
    rec = C.load_rec(cfg, name)
    blocks = C.blocks_of(rec, cfg)
    if args.json:
        out = [{"i": i, "vert": b["vert"], "size": b["size"], "bbox": b["bbox"], "ja": b["ja"]}
               for i, b in enumerate(blocks)]
        print(json.dumps({"page": name, "blocks": out}, ensure_ascii=False, indent=1))
        return
    for i, b in enumerate(blocks):
        x0, y0, x1, y1 = b["bbox"]
        print(f"[{i}] vert={b['vert']} size={b['size']:.0f} bbox=({x0:.0f},{y0:.0f})-({x1:.0f},{y1:.0f})")
        print("    " + b["ja"])


if __name__ == "__main__":
    main()
