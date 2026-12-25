#!/usr/bin/env python
"""Hand-tuned renderer for pages that the auto renderer cannot handle well.

Config schema (JSON):

{
  "size": 20,                      // starting font size for bubbles
  "bubbles": [
    {"seed": [x, y], "text": "…"},          // seed = a white pixel inside the
    "rect": [x0, y0, x1, y1],               //   bubble; or give rect directly
    "horiz": true                           //   narrow bubble -> horizontal text
  ],
  "bars": [
    {"bbox": [x0, y0, x1, y1], "text": "…",
     "style": "whitefill" | "auto" | "white" | "bar"}
  ],
  "add": [
    {"bbox": [x0, y0, x1, y1], "text": "…", "light": true, "size": 16}
  ]
}

Styles:
  whitefill  white rounded rect, dark text (covers a white bubble or a bright
             patch of art)
  auto       pick whitefill vs. bar by the median brightness of the 8px ring
             around the box (recommended for boxes on unknown backgrounds)
  white      white rect with black outline
  bar        dark rounded rect, white text (covers vertical narration on art)
  add        free-floating post-pass text (used for missed bubbles later)

Usage:
    python tools/render_manual.py 012.jpg cfg/p012.json --config config.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def bubble_bbox(base: Image.Image, seed, white_thr=225):
    g = np.asarray(base.convert("L"))
    white = g > white_thr
    h, w = white.shape
    sx, sy = seed
    if not (0 <= sy < h and 0 <= sx < w):
        return None
    if not white[sy, sx]:
        found = False
        for rad in range(1, 40):
            for dx in range(-rad, rad + 1):
                for dy in (-rad, rad):
                    x, y = sx + dx, sy + dy
                    if 0 <= x < w and 0 <= y < h and white[y, x]:
                        sx, sy = x, y
                        found = True
                        break
                if found:
                    break
            if found:
                break
        if not found:
            return None
    seen = np.zeros((h, w), dtype=bool)
    stack = [(sy, sx)]
    seen[sy, sx] = True
    minx = maxx = sx
    miny = maxy = sy
    cnt = 0
    while stack and cnt < 300000:
        y, x = stack.pop()
        cnt += 1
        if x < minx: minx = x
        if x > maxx: maxx = x
        if y < miny: miny = y
        if y > maxy: maxy = y
        for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if 0 <= ny < h and 0 <= nx < w and white[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                stack.append((ny, nx))
    return (minx, miny, maxx, maxy)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("cfg")
    ap.add_argument("--config", default=None)
    ap.add_argument("--out", default=None, help="output path (default: out_subdir/page)")
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    font_path = cfg["font_body"]
    name = C.book.resolve(cfg, args.page)
    with open(args.cfg, encoding="utf-8") as f:
        page_cfg = json.load(f)
    size0 = page_cfg.get("size", 20)

    base = Image.open(C.src_path(cfg, name)).convert("RGBA")
    d = ImageDraw.Draw(base)

    def fit(w, h, text, pad=8):
        top = min(int(size0), 20)
        for size in range(top, 8, -1):
            pitch = size * 1.06
            cap = max(1, int((h - 2 * pad) / pitch))
            ncols = -(-len(text) // cap)
            if ncols * pitch <= w - 2 * pad:
                return cap, ncols, size, pitch
        size = 9
        pitch = size * 1.06
        cap = max(1, int((h - 16) / pitch))
        ncols = -(-len(text) // cap)
        return cap, ncols, size, pitch

    def draw_cols(text, left, right, y0, cap, pitch, size, color):
        f = ImageFont.truetype(font_path, size)
        ncols = max(1, -(-len(text) // cap))
        per = max(1, -(-len(text) // ncols))
        cs = [text[i:i + per] for i in range(0, len(text), per)]
        px = max(size * 1.02, (right - left) / len(cs))
        cx = right - px / 2
        for col in cs:
            cy = y0
            for ch in col:
                cw = d.textlength(ch, font=f)
                d.text((cx - cw / 2, cy), ch, font=f, fill=color)
                cy += pitch
            cx -= px

    def draw_horiz(text, x0, y0, x1, y1, size, color):
        f = ImageFont.truetype(font_path, size)
        maxw = x1 - x0
        lines, cur = [], ""
        for ch in text:
            if d.textlength(cur + ch, font=f) <= maxw:
                cur += ch
            else:
                lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
        lh = size * 1.2
        total = len(lines) * lh
        cy = y0 + max(0, ((y1 - y0) - total) / 2)
        for line in lines:
            lw = d.textlength(line, font=f)
            d.text(((x0 + x1 - lw) / 2, cy), line, font=f, fill=color)
            cy += lh

    # ---- bubbles ---------------------------------------------------------
    for b in page_cfg.get("bubbles", []):
        text = b["text"]
        if b.get("rect"):
            x0, y0, x1, y1 = b["rect"]
        else:
            bb = bubble_bbox(base, tuple(b["seed"]))
            if not bb or not (25 < bb[2] - bb[0] < 420 and 25 < bb[3] - bb[1] < 420):
                print("skip bubble", b.get("seed"))
                continue
            x0, y0, x1, y1 = bb
        w, h = x1 - x0, y1 - y0
        d.ellipse((x0, y0, x1, y1), fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), width=3)
        if b.get("horiz"):
            size = size0
            while size > 12:
                f = ImageFont.truetype(font_path, size)
                if d.textlength(text, font=f) < w * (len(text) ** 0.5):
                    break
                size -= 1
            draw_horiz(text, x0 + 10, y0 + 8, x1 - 10, y1 - 8, size, (10, 10, 10, 255))
            continue
        ix0 = int(x0 + 0.15 * w); ix1 = int(x1 - 0.15 * w)
        iy0 = int(y0 + 0.06 * h); iy1 = int(y1 - 0.06 * h)
        cap, ncols, size, pitch = fit(ix1 - ix0, iy1 - iy0, text, 4)
        draw_cols(text, ix0 + 2, ix1 - 2, iy0 + 2, cap, pitch, size, (10, 10, 10, 255))

    # ---- bars (subtitle strips / overpainting) ---------------------------
    for b in page_cfg.get("bars", []):
        x0, y0, x1, y1 = b["bbox"]
        text = b["text"]
        bx0, by0, bx1, by1 = x0 - 8, y0 - 8, x1 + 8, y1 + 8
        w, h = bx1 - bx0, by1 - by0
        pad = 8
        cap, ncols, size, pitch = fit(w, h, text, pad)
        style = b.get("style")
        if style == "auto":
            g2 = np.asarray(base.convert("L"))
            m = 8
            oy0, oy1 = max(0, by0 - m), min(g2.shape[0], by1 + m)
            ox0, ox1 = max(0, bx0 - m), min(g2.shape[1], bx1 + m)
            outer = g2[oy0:oy1, ox0:ox1]
            ring = list(outer[0, :]) + list(outer[-1, :]) + list(outer[:, 0]) + list(outer[:, -1])
            style = "whitefill" if ring and float(np.median(ring)) > 165 else "bar"
        if style == "whitefill":
            iw = bx1 - bx0; ih = by1 - by0
            d.rounded_rectangle((bx0, by0, bx1, by1), radius=4, fill=(255, 255, 255, 255))
            if iw < ih * 0.62:
                tx0, tx1 = bx0 + int(0.10 * iw), bx1 - int(0.10 * iw)
                ty0, ty1 = by0 + int(0.12 * ih), by1 - int(0.12 * ih)
                maxw = tx1 - tx0
                for size in range(13, 8, -1):
                    f = ImageFont.truetype(font_path, size)
                    lines, cur = [], ""
                    for ch in text:
                        if d.textlength(cur + ch, font=f) <= maxw:
                            cur += ch
                        else:
                            lines.append(cur)
                            cur = ch
                    if cur:
                        lines.append(cur)
                    lh = size * 1.25
                    if len(lines) * lh <= ty1 - ty0:
                        break
                total = len(lines) * lh
                cy = ty0 + max(0, ((ty1 - ty0) - total) / 2)
                for line in lines:
                    lw = d.textlength(line, font=f)
                    d.text((tx0 + (maxw - lw) / 2, cy), line, font=f, fill=(10, 10, 10, 255))
                    cy += lh
                continue
            tx0, tx1 = bx0 + int(0.18 * iw), bx1 - int(0.18 * iw)
            ty0, ty1 = by0 + int(0.10 * ih), by1 - int(0.10 * ih)
            cap, ncols, size, pitch = fit(tx1 - tx0, ty1 - ty0, text, 4)
            draw_cols(text, tx0, tx1, ty0, cap, pitch, size, (10, 10, 10, 255))
            continue
        if style == "white":
            d.rounded_rectangle((bx0, by0, bx1, by1), radius=6, fill=(255, 255, 255, 255),
                                outline=(0, 0, 0, 255), width=3)
            draw_cols(text, bx0 + pad, bx1 - pad, by0 + pad, cap, pitch, size, (10, 10, 10, 255))
        else:
            d.rounded_rectangle((bx0, by0, bx1, by1), radius=8, fill=(10, 10, 10, 255))
            draw_cols(text, bx0 + pad, bx1 - pad, by0 + pad, cap, pitch, size, (255, 255, 255, 255))

    # ---- free-floating post-pass text ------------------------------------
    for a in page_cfg.get("add", []):
        x0, y0, x1, y1 = [int(v) for v in a["bbox"]]
        light = a.get("light", True)
        fill = (255, 255, 255) if light else (12, 12, 18)
        col = (15, 15, 15) if light else (255, 255, 255)
        d.rectangle([x0, y0, x1, y1], fill=fill)
        s = a.get("size", 16)
        text = a["text"]
        f = ImageFont.truetype(font_path, s)
        per = max(1, int((x1 - x0 - 16) / (s * 1.02)))
        lines = [text[i:i + per] for i in range(0, len(text), per)]
        cy = y0 + 8
        for ln in lines:
            lw = d.textlength(ln, font=f)
            d.text((x0 + (x1 - x0 - lw) / 2, cy), ln, font=f, fill=col)
            cy += int(s * 1.2)

    out = args.out or C.out_path(cfg, name)
    base.convert("RGB").save(out, quality=95)
    print("saved", out)


if __name__ == "__main__":
    main()
