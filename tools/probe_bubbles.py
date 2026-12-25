#!/usr/bin/env python
"""List white blobs on a page (candidate speech bubbles).

Useful for pages where OCR missed a bubble: the blob bbox tells you where to
put a `bubbles` entry with `rect`, or where to seed the bubble detector.

Usage:
    python tools/probe_bubbles.py 012.jpg --config config.json
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import deque

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402


def white_blobs(im: Image.Image, thr: int = 228, min_area: int = 2500,
                min_side: int = 45):
    g = np.asarray(im.convert("L"))
    white = g > thr
    h, w = white.shape
    seen = np.zeros((h, w), bool)
    out = []
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            if not white[y, x] or seen[y, x]:
                continue
            q = deque([(y, x)])
            seen[y, x] = True
            minx = maxx = x
            miny = maxy = y
            cnt = 0
            while q:
                cy, cx = q.popleft()
                cnt += 1
                minx = min(minx, cx); maxx = max(maxx, cx)
                miny = min(miny, cy); maxy = max(maxy, cy)
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < h and 0 <= nx < w and white[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
            if cnt > min_area and (maxx - minx) > min_side and (maxy - miny) > min_side:
                out.append((minx, miny, maxx, maxy, cnt))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("--config", default=None)
    ap.add_argument("--thr", type=int, default=228)
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    name = C.book.resolve(cfg, args.page)
    im = Image.open(C.src_path(cfg, name)).convert("RGB")
    for o in sorted(white_blobs(im, args.thr), key=lambda t: t[1]):
        print(o)


if __name__ == "__main__":
    main()
