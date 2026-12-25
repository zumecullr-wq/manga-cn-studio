#!/usr/bin/env python
"""Post-pass overlay: paint extra text boxes onto an already rendered page.

Useful for bubbles missed by OCR / block filters. Operates on the rendered
file (not the source), so everything already translated stays untouched.

Input JSON is a list of items:

    [
      {"bbox": [x0, y0, x1, y1], "text": "……", "size": 16, "light": true}
    ]

`light: true` -> white plate with dark text; false -> dark plate, light text.

Usage:
    python tools/overlay.py path/to/中文版/012.jpg items.json [--config config.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def draw(img_path: str, items: list, font_path: str) -> None:
    im = Image.open(img_path).convert("RGB")
    d = ImageDraw.Draw(im)
    for it in items:
        x0, y0, x1, y1 = [int(v) for v in it["bbox"]]
        light = it.get("light", True)
        d.rectangle([x0, y0, x1, y1], fill=(255, 255, 255) if light else (12, 12, 18))
        text = it["text"]
        col = (15, 15, 15) if light else (255, 255, 255)
        size = it.get("size", 16)
        f = ImageFont.truetype(font_path, size)
        per = max(1, int((x1 - x0 - 16) / (size * 1.02)))
        lines = [text[i:i + per] for i in range(0, len(text), per)]
        cy = y0 + 8
        for ln in lines:
            lw = d.textlength(ln, font=f)
            d.text((x0 + (x1 - x0 - lw) / 2, cy), ln, font=f, fill=col)
            cy += int(size * 1.2)
    im.save(img_path, quality=95)
    print("saved", img_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("items")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    with open(args.items, encoding="utf-8") as f:
        items = json.load(f)
    draw(args.image, items, cfg["font_body"])


if __name__ == "__main__":
    main()
