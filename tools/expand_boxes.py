#!/usr/bin/env python
"""Grow or shrink every bbox in a render_manual config by N pixels.

Hand-tuned configs often cramp the Chinese inside an oval. Expanding the
clip box usually restores legibility; shrinking the clip box can hide white
corners that stick out of an oval bubble. Both are one number away here.

Usage:
    python tools/expand_boxes.py cfg/p012.json 12 --out cfg/p012_expanded.json
    python tools/expand_boxes.py cfg/p012.json -8 --out cfg/p012_inset.json
    python tools/expand_boxes.py cfg/p012.json 12 --render 012.jpg
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cfg")
    ap.add_argument("pad", type=int, help="positive grows, negative shrinks")
    ap.add_argument("--out", default=None)
    ap.add_argument("--size", type=int, default=None, help="also override 'size'")
    ap.add_argument("--render", default=None, help="render this page after editing")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    with open(args.cfg, encoding="utf-8") as f:
        cfg = json.load(f)
    for group in ("bubbles", "bars", "add"):
        for b in cfg.get(group, []):
            if "bbox" in b:
                x0, y0, x1, y1 = b["bbox"]
                b["bbox"] = [x0 - args.pad, y0 - args.pad, x1 + args.pad, y1 + args.pad]
            elif "rect" in b:
                x0, y0, x1, y1 = b["rect"]
                b["rect"] = [x0 - args.pad, y0 - args.pad, x1 + args.pad, y1 + args.pad]
    if args.size:
        cfg["size"] = args.size
    out = args.out or args.cfg.replace(".json", f"_{args.pad}.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("wrote", out)
    if args.render:
        here = os.path.dirname(os.path.abspath(__file__))
        cmd = [sys.executable, os.path.join(here, "render_manual.py"), args.render, out]
        if args.config:
            cmd += ["--config", args.config]
        subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
