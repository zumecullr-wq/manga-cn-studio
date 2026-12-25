#!/usr/bin/env python
"""Redraw cover titles / subtitle blocks with Chinese text and original styling.

Cover art in this work uses three stacked lines (title, volume, story arc),
a chapter label, and a short blurb. This tool paints solid plates over the old
text, then draws Chinese lines with black stroke at the exact boxes, keeping
the original colours.

Config JSON:

{
  "plates": [ {"rect": [10, 168, 222, 306], "color": "#120612"} ],
  "lines": [
    {"text": "海边的末班车", "bbox": [18, 172, 214, 216], "color": "#e04be8", "stroke": 0.14},
    {"text": "第1卷",     "bbox": [60, 218, 174, 240], "color": "#3ce4f2", "stroke": 0.0, "keep_size": 13},
    {"text": "盛夏篇", "bbox": [14, 240, 218, 292], "color": "#f7ce44", "stroke": 0.14},
    {"text": "第1话",    "bbox": [64, 282, 168, 310], "color": "#eb78be", "stroke": 0.10}
  ]
}

`keep_size` draws the text without stretching (small labels). Anything
covered by a plate is assumed to be old artwork text.

Usage:
    python tools/cover_title.py 448.jpg cover_448.json --config config.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def hex_rgb(v: str, default=(255, 255, 255)):
    if not v:
        return default
    v = v.lstrip("#")
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    try:
        return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return default


def title_layer(text, color, font_path, stroke_ratio, target=None, *, size=200,
                stroke_color=(0, 0, 0), stroke_width=None, legacy=False):
    """Return transparent lettering. Preserve the original CLI canvas and offsets."""
    f = ImageFont.truetype(font_path, size)
    stroke = int(size * stroke_ratio) if stroke_width is None else stroke_width
    if legacy:
        pad = stroke + 20
        dims = (max(1, size * len(text)) + 2 * pad, size + 2 * pad)
        origin = (pad, pad)
    else:
        measure = ImageDraw.Draw(Image.new("L", (1, 1)))
        l, t, r, b = measure.textbbox((0, 0), text, font=f, stroke_width=stroke)
        dims = (max(1, r-l), max(1, b-t))
        if dims[0] * dims[1] > 16000000:
            raise ValueError("封面文字过长，请拆分文字框")
        origin = (-l, -t)
    tmp = Image.new("RGBA", dims)
    td = ImageDraw.Draw(tmp)
    td.text(origin, text, font=f, fill=color, stroke_width=stroke, stroke_fill=stroke_color)
    tmp = tmp.crop(tmp.getbbox())
    return tmp.resize(target, Image.LANCZOS) if target else tmp


def draw_fitted(im: Image.Image, text: str, bbox, color, font_path: str,
                stroke_ratio: float = 0.14, keep_size: int | None = None):
    x0, y0, x1, y1 = bbox
    target = (max(1, x1 - x0), max(1, y1 - y0))
    tmp = title_layer(text, color, font_path, stroke_ratio, None if keep_size else target, legacy=True)
    if keep_size:
        f2 = ImageFont.truetype(font_path, keep_size)
        w = int(ImageDraw.Draw(tmp).textlength(text, font=f2))
        layer = Image.new("RGBA", (w + 4, keep_size + 6), (0, 0, 0, 0))
        ld = ImageDraw.Draw(layer)
        ld.text((2, 0), text, font=f2, fill=color)
        layer = layer.crop(layer.getbbox())
        # centre inside bbox
        px = x0 + max(0, ((x1 - x0) - layer.width) // 2)
        py = y0 + max(0, ((y1 - y0) - layer.height) // 2)
        im.paste(layer, (px, py), layer)
        return
    im.paste(tmp, (x0, y0), tmp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("cover_cfg")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    name = C.book.resolve(cfg, args.page)
    with open(args.cover_cfg, encoding="utf-8") as f:
        cc = json.load(f)
    im = Image.open(C.src_path(cfg, name)).convert("RGB")
    d = ImageDraw.Draw(im)
    for p in cc.get("plates", []):
        x0, y0, x1, y1 = p["rect"]
        d.rectangle((x0, y0, x1, y1), fill=hex_rgb(p.get("color"), (12, 6, 18)))
    for ln in cc.get("lines", []):
        draw_fitted(im, ln["text"], ln["bbox"], hex_rgb(ln.get("color")),
                    cfg["font_title"], ln.get("stroke", 0.14), ln.get("keep_size"))
    out = C.out_path(cfg, name)
    im.save(out, quality=95)
    print("saved", out)


if __name__ == "__main__":
    main()
