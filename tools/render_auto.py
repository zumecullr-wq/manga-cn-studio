#!/usr/bin/env python
"""Upgraded automatic renderer: erases ONLY translated blocks and renders pro CJK.

P0 + P1 Typography Upgrades:
  1. Clean background brightness detection ON the inpainted image (fixes edge
     white bubbles clipped by black panel borders being misread as dark art).
  2. Peanut / 8-shaped double-bubble isolation: MIT OCR blocks are NEVER merged
     across shared white components; each block is rendered inside its own
     sub-bubble window clipped against sibling blocks and bubble borders.
  3. Font-weight layering: Noto Sans SC for normal
     dialogue, auto-switching to Medium when `!`/`?` or shout size.
  4. Crisp white bubbles (stroke_width=0) + proportional soft outline on dark art.
  5. Single-column vertical narration protection + top-aligned multi-column prose
     + Chinese Kinsoku (避头禁则) + glyph fallback (zero tofu □).

Usage:
    python tools/render_auto.py translations.json --config config.json
    python tools/render_auto.py translations.json --only 600 601 --inpaint lama --config config.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageFilter, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import book
import retouch
import block_style
import cover_title
import manga_layout as layout
import common as C  # noqa: E402

_TITLE_PATTERN_RE = re.compile(
    r"^(?:第\s*[0-9一二三四五六七八九十百千零〇]+\s*[话話章回卷节節幕部篇]"
    r"|(?:chapter|episode|prologue|epilogue|part|act|vol\.?)\s*\d*)",
    re.I,
)


def _is_title_block(
    block: dict,
    clean_text: str,
    in_paper: bool,
    page_median_size: float,
    bold_size_thr: float,
) -> bool:
    """Detect chapter titles / prominent display headings distinct from normal dialogue."""
    if not clean_text or block.get("manual"):
        return False
    sz = float(block.get("size", 22.0))
    if len(clean_text) <= 28 and _TITLE_PATTERN_RE.match(clean_text):
        return True
    if (not in_paper) and len(clean_text) <= 22 and sz >= max(bold_size_thr, page_median_size * 1.45):
        return True
    return False


def _is_complex_title_bg(src_rgb: np.ndarray, raw_mask: Optional[np.ndarray], box) -> bool:
    """Return True when a title sits on busy scenery/foliage/hair rather than a flat dark sky."""
    h, w = src_rgb.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in box]
    pad = 10
    rx0, ry0 = max(0, x0 - pad), max(0, y0 - pad)
    rx1, ry1 = min(w, x1 + pad), min(h, y1 + pad)
    if rx1 - rx0 < 12 or ry1 - ry0 < 12:
        return False
    crop = src_rgb[ry0:ry1, rx0:rx1]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    bg_mask = np.ones(gray.shape, dtype=bool)
    if raw_mask is not None:
        m = cv2.dilate((raw_mask[ry0:ry1, rx0:rx1] > 64).astype("uint8"), np.ones((9, 9), "uint8"))
        bg_mask = m == 0
    bg_pixels = gray[bg_mask]
    if bg_pixels.size < 40:
        bg_pixels = gray.reshape(-1)
    bg_std = float(np.std(bg_pixels))
    edges = cv2.Canny(gray, 60, 150) > 0
    edge_ratio = float(np.mean(edges[bg_mask])) if bg_mask.any() else float(np.mean(edges))
    return (bg_std >= 38.0) or (edge_ratio >= 0.12)


def _block_is_light_on_clean(clean_gray: np.ndarray, block: dict, light_thr: float) -> bool:
    """Measure true background brightness inside the block AFTER text erasure.

    Because the Japanese ink has already been removed by LaMa/median, sampling
    inside the block's own bbox never gets polluted by nearby black panel borders!
    """
    x0, y0, x1, y1 = [int(v) for v in block["bbox"]]
    x0 = max(0, x0); y0 = max(0, y0)
    x1 = min(clean_gray.shape[1], x1); y1 = min(clean_gray.shape[0], y1)
    patch = clean_gray[y0:y1, x0:x1]
    if patch.size == 0:
        return True
    # Use 60th percentile / median of clean interior pixels
    med = float(np.median(patch))
    p70 = float(np.percentile(patch, 70))
    return (med > light_thr) or (p70 > 225 and med > light_thr - 25)


def _load_raw_mask(mask_raw_path: Optional[str], shape_hw: tuple[int, int]) -> Optional[np.ndarray]:
    if not mask_raw_path or not os.path.exists(mask_raw_path):
        return None
    try:
        m = np.asarray(Image.open(mask_raw_path).convert("L"))
        if m.shape[:2] != shape_hw:
            m = np.asarray(Image.fromarray(m).resize((shape_hw[1], shape_hw[0]), Image.NEAREST))
        return m
    except Exception:
        return None


def _sample_stroke_color(
    src_rgb: np.ndarray,
    mask_raw: Optional[np.ndarray],
    block: dict,
    light: bool,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Sample vibrant original text-core stroke color using `mask_raw` (P2 upgrade).

    Excludes dark outline halos by taking the brightest/most-saturated 35% of
    text-stroke pixels inside the block, accurately preserving yellow, green,
    pink, and cyan narration/title colors (e.g. `数日前…`).
    """
    if light:
        return (15, 15, 15), (255, 255, 255)

    h, w = src_rgb.shape[:2]
    x0, y0, x1, y1 = [int(v) for v in block["bbox"]]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 > x0 and y1 > y0:
        crop = src_rgb[y0:y1, x0:x1]
        if mask_raw is not None:
            m_crop = mask_raw[y0:y1, x0:x1] > 100
            pixels = crop[m_crop]
        else:
            pixels = crop.reshape(-1, 3)

        if pixels.shape[0] >= 12:
            lum = 0.299 * pixels[:, 0] + 0.587 * pixels[:, 1] + 0.114 * pixels[:, 2]
            # Keep brightest 35% of stroke pixels (the actual ink core, not black outer border)
            thr = float(np.percentile(lum, 65))
            core = pixels[lum >= thr]
            if core.shape[0] >= 5:
                med = np.median(core, axis=0)
                r, g, b = int(round(med[0])), int(round(med[1])), int(round(med[2]))
                core_lum = 0.299 * r + 0.587 * g + 0.114 * b
                sat = max(r, g, b) - min(r, g, b)
                if sat >= 42 and core_lum >= 85:
                    stroke = (12, 12, 16) if core_lum > 95 else (255, 255, 255)
                    return (r, g, b), stroke
                if core_lum >= 150:
                    return (255, 255, 255), (12, 12, 16)

    # Fallback to OCR-reported foreground color
    fg = block.get("fg")
    if isinstance(fg, (list, tuple)) and len(fg) == 3:
        r, g, b = [int(v) for v in fg]
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        sat = max(r, g, b) - min(r, g, b)
        if sat >= 42 and lum >= 85:
            stroke = (12, 12, 16) if lum > 95 else (255, 255, 255)
            return (r, g, b), stroke
    return (255, 255, 255), (12, 12, 16)


def _compute_sub_bubble_clip_window(
    idx: int,
    blocks: list[dict],
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int]:
    """Compute a generous local search window around block `idx` clipped by neighbors.

    Prevents an 8-shaped connected double bubble from swallowing a neighboring
    sub-bubble's territory while still expanding comfortably to the sub-bubble walls.
    """
    b = blocks[idx]
    x0, y0, x1, y1 = [float(v) for v in b["bbox"]]
    bw = max(20.0, x1 - x0)
    bh = max(20.0, y1 - y0)
    sz = max(18.0, float(b.get("size", 22.0)))

    wx0 = max(0.0, x0 - max(22.0, bw * 0.35, sz * 1.1))
    wx1 = min(float(img_w), x1 + max(22.0, bw * 0.35, sz * 1.1))
    wy0 = max(0.0, y0 - max(22.0, bh * 0.30, sz * 1.0))
    wy1 = min(float(img_h), y1 + max(22.0, bh * 0.30, sz * 1.0))

    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    for j, nb in enumerate(blocks):
        if j == idx:
            continue
        nx0, ny0, nx1, ny1 = [float(v) for v in nb["bbox"]]
        # Only clip against neighbors that actually intrude into our expanded window
        if nx1 <= wx0 or nx0 >= wx1 or ny1 <= wy0 or ny0 >= wy1:
            continue
        ncx, ncy = (nx0 + nx1) / 2.0, (ny0 + ny1) / 2.0
        dx = ncx - cx
        dy = ncy - cy
        if abs(dx) >= abs(dy):
            # Horizontal neighbor (left/right peanut bubble)
            if dx > 0 and nx0 >= x1 - 4:
                mid = (x1 + nx0) / 2.0
                wx1 = min(wx1, mid - 2.0)
            elif dx < 0 and nx1 <= x0 + 4:
                mid = (nx1 + x0) / 2.0
                wx0 = max(wx0, mid + 2.0)
        else:
            # Vertical neighbor (top/bottom peanut bubble)
            if dy > 0 and ny0 >= y1 - 4:
                mid = (y1 + ny0) / 2.0
                wy1 = min(wy1, mid - 2.0)
            elif dy < 0 and ny1 <= y0 + 4:
                mid = (ny1 + y0) / 2.0
                wy0 = max(wy0, mid + 2.0)

    # Always guarantee at least the original OCR bbox itself is covered
    wx0 = min(wx0, x0)
    wy0 = min(wy0, y0)
    wx1 = max(wx1, x1)
    wy1 = max(wy1, y1)
    return (int(wx0), int(wy0), int(wx1), int(wy1))


def _expand_dark_narration_box(
    b: dict,
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int]:
    """Expand dark-artwork narration boxes slightly so single-column captions stay single-column."""
    x0, y0, x1, y1 = [int(v) for v in b["bbox"]]
    sz = max(18, int(round(float(b.get("size", 22)))))
    is_single_vert = bool(b.get("vert", True)) and len(b.get("lines") or []) <= 1
    if is_single_vert:
        # Allow modest vertical headroom & width so short 1-col captions like 几天前…… / 那里是入口……？
        # don't shrink or awkwardly wrap into 2 columns
        pad_x = max(12, int(sz * 0.55))
        pad_y = max(18, int(sz * 1.0))
    else:
        pad_x = max(12, int(sz * 0.5))
        pad_y = max(12, int(sz * 0.5))
    return (
        max(0, x0 - pad_x),
        max(0, y0 - pad_y),
        min(img_w - 1, x1 + pad_x),
        min(img_h - 1, y1 + pad_y),
    )


def render_page(
    cfg: dict,
    page: str,
    zh: dict,
    inpaint_engine=None,
    inpaint_backend: Optional[str] = None,
    output_format: Optional[str] = None,
    warnings=None,
    rendered_sizes: Optional[dict[int, int]] = None,
) -> str:
    name = book.resolve(cfg, page)
    if warnings is None:
        warnings = []
    zh_map = {int(k): str(v).strip() for k, v in zh.items() if str(k).isdigit() and str(v).strip()}
    rec = C.load_rec(cfg, name)
    reason = book.issue(rec, cfg, name)
    if reason:
        raise ValueError(reason)
    blocks = C.blocks_of(rec, cfg)
    protected_terms = C.page_protected_terms(cfg,blocks,zh_map)

    with Image.open(C.src_path(cfg, name)) as source:
        src_im = source.convert("RGB")
    masks = rec.get("_retouch_masks")
    if masks is None:
        masks = retouch.rasterize(rec.get("retouch_strokes",[]),*src_im.size)
    repair,restore = masks.get("repair"),masks.get("restore")
    if any(mask.shape!=(src_im.height,src_im.width) for mask in masks.values()):
        raise ValueError("修图掩膜尺寸与原图不符")
    has_repair = repair is not None and repair.any()

    # Filter ONLY blocks that have valid translations (skipped SFX stays 100% untouched)
    active_items = [(i, blocks[i], zh_map[i]) for i in sorted(zh_map.keys())
                    if 0 <= i < len(blocks) and not blocks[i].get("keep")]
    if not active_items and not has_repair:
        out = C.out_path(cfg, name, fmt=output_format)
        return C.save_output_image(src_im, out, quality=95)

    src_rgb = np.asarray(src_im)
    raw_mask = _load_raw_mask(rec.get("mask_raw_path"), src_rgb.shape[:2])
    is_mit_ocr = rec.get("backend") == "mit"
    light_thr = float(cfg.get("bg_light_threshold", 165))
    white_thr = int(cfg.get("white_threshold", 222))
    backend = (inpaint_backend or cfg.get("inpaint_backend", "lama")).lower()
    paper = layout.balloons(np.asarray(src_im.convert("L")),blocks,white_thr) if is_mit_ocr else {}
    active_ids = {i for i,_,_ in active_items}

    def _paper_misses_strokes(idx: int, b: dict) -> bool:
        """True if paper[idx] leaves part of the block's text strokes uncovered (e.g. shaded tail or dark collar)."""
        if idx not in paper:
            return True
        p = paper[idx]
        l, t, u, v = p["roi"]
        x, y, r, d = map(int, b["bbox"])
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(src_rgb.shape[1], r), min(src_rgb.shape[0], d)
        if x1 <= x0 or y1 <= y0:
            return False
        cov = np.zeros((y1 - y0, x1 - x0), dtype=bool)
        ix0, iy0 = max(x0, l), max(y0, t)
        ix1, iy1 = min(x1, u), min(y1, v)
        if ix1 > ix0 and iy1 > iy0:
            cov[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0] = p["cover"][iy0 - t:iy1 - t, ix0 - l:ix1 - l]
        uncov = ~cov
        if not np.any(uncov):
            return False
        if raw_mask is not None:
            rm = raw_mask[y0:y1, x0:x1] > 80
            return int(np.count_nonzero(rm & uncov)) >= 18
        gray_crop = cv2.cvtColor(src_rgb[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
        return int(np.count_nonzero((gray_crop < 140) & uncov)) >= 25

    # Step 1: Erase ONLY translated blocks
    if backend=="lama" and has_repair and inpaint_engine is None:
        raise RuntimeError("重修笔需要可用的 LaMa 后端")
    if backend == "lama" and inpaint_engine is not None:
        translated_blocks = [
            b for i, b, _ in active_items
            if b.get("fill") != "white" and _paper_misses_strokes(i, b)
        ]
        im = inpaint_engine.inpaint(
            src_im.copy(),
            translated_blocks,
            mask_raw_path=rec.get("mask_raw_path"),
            mask_dilation_offset=int(cfg.get("mask_dilation_offset", 20)),
            **({"extra_repair_mask":repair} if has_repair else {}),
        )
        for i, b, _ in active_items:
            if b.get("fill") == "white" and i not in paper:
                x, y, r, d = map(int, b["bbox"])
                ImageDraw.Draw(im).rectangle((x,y,r-1,d-1), fill="white")
        transparent_bg = True
    else:
        im = src_im.copy()
        # Filter only the affected tiles including the 7px kernel border.
        erase_pad = int(cfg.get("erase_pad", 6))
        for i, b, _ in active_items:
            if i in paper:
                continue
            if is_mit_ocr and not b.get("manual") and b.get("fill")!="white":
                x,y,r,d=map(int,b["bbox"])
                pad=max(12,min(60,round(b.get("size",24)*.6)))
                l,t,u,v=max(0,x-pad),max(0,y-pad),min(im.width,r+pad),min(im.height,d+pad)
                raw=None if raw_mask is None else raw_mask[t:v,l:u]
                tile=src_rgb[t:v,l:u]
                clean=layout.erase_art(tile,b,(l,t),raw)
                im.paste(Image.fromarray(clean),(l,t),Image.fromarray(np.any(clean!=tile,axis=2).astype("uint8")*255))
                continue
            for line in b.get("lines") or [None]:
                if line:
                    x, y = line["x"], line["y"]
                    coords = [x, y, x + line["w"], y + line["h"]]
                else:
                    coords = b["bbox"]
                x, y, r, d = map(int, coords)
                if b.get("fill") == "white":
                    ImageDraw.Draw(im).rectangle((x, y, r-1, d-1), fill="white")
                    continue
                x, y = max(0, x-erase_pad), max(0, y-erase_pad)
                r, d = min(im.width, r+erase_pad), min(im.height, d+erase_pad)
                # On uniform paper the median filter leaves grey remnants of thick glyphs.
                # Only fill a line rectangle when its entire perimeter is bright and flat.
                region = src_rgb[y:d, x:r]
                if min(region.shape[:2]) >= 8:
                    rim = np.concatenate((region[:2].reshape(-1,3),region[-2:].reshape(-1,3),
                                          region[:,:2].reshape(-1,3),region[:,-2:].reshape(-1,3)))
                    rim_color = np.median(rim,axis=0)
                    if rim_color.min() >= 240 and np.mean(np.max(abs(rim-rim_color),axis=1)<10) > .97:
                        im.paste(tuple(map(int,rim_color)), (x,y,r,d))
                        continue
                a, c = max(0, x-7), max(0, y-7)
                tile = src_im.crop((a, c, min(im.width, r+7), min(im.height, d+7)))
                im.paste(tile.filter(ImageFilter.MedianFilter(15)).crop((x-a, y-c, r-a, d-c)), (x,y))
        transparent_bg = False

    for i in active_ids & paper.keys():
        p=paper[i]
        color=(255,255,255) if blocks[i].get("fill")=="white" else (p["paper"],)*3
        im.paste(color,p["roi"],Image.fromarray(p["cover"].astype("uint8")*255))
    if has_repair and backend=="median":
        x,y,w,h = cv2.boundingRect(repair)
        roi = (max(0,x-8),max(0,y-8),min(im.width,x+w+8),min(im.height,y+h+8))
        local = repair[roi[1]:roi[3],roi[0]:roi[2]]
        clean = cv2.inpaint(np.asarray(im.crop(roi)),local,3,cv2.INPAINT_NS)
        im.paste(Image.fromarray(clean),roi,Image.fromarray(local))
    # Measure true background lightness AFTER text erasure (fixes edge-bubble panel-border bug!)
    clean_gray = np.asarray(im.convert("L"))

    # Step 2: Compute isolated render boxes
    render_jobs = []
    region_cache = {}
    bubble_group_idx: dict[int, int] = {}

    for i, b, text in active_items:
        light = _block_is_light_on_clean(clean_gray, b, light_thr)
        bubble_mask = None
        cid = None
        custom = block_style.clean(b, check_font=False)
        if custom:
            box = tuple(b["bbox"])
            if custom.get("plate_color"):
                rgb = cover_title.hex_rgb(custom["plate_color"])
                light = sum(a*k for a,k in zip(rgb,(.299,.587,.114))) > light_thr
        elif i in paper:
            box=paper[i]["box"]
            cid=paper[i]["cid"]
            light=True
        elif b.get("manual"):
            box = tuple(b["bbox"])
        elif is_mit_ocr:
            box=layout.chamber(b["bbox"],[other["bbox"] for j,other in enumerate(blocks) if i!=j],
                               clean_gray.shape, max(4,int(b.get("size",22)*.18)))
        elif light:
            clip_win = _compute_sub_bubble_clip_window(i, blocks, im.width, im.height) if is_mit_ocr else None
            box, bubble_mask, cid = C.expand_white_region(
                im, b["bbox"], pad=8, white_threshold=white_thr, clip_window=clip_win, cache=region_cache
            )
            # Only merge sibling blocks by white component in WinRT fragmented mode;
            # MIT blocks are already cleanly segmented per sub-bubble!
            if (not is_mit_ocr) and cid is not None and cid in bubble_group_idx:
                prev = render_jobs[bubble_group_idx[cid]]
                prev["text"] = prev["text"].rstrip() + " " + text.lstrip()
                prev["size"] = max(prev["size"], float(b.get("size", 22)))
                continue
        else:
            box = _expand_dark_narration_box(b, im.width, im.height)

        fg_col, stroke_col = _sample_stroke_color(src_rgb, raw_mask, b, light)
        job = {
            "box": box, "index": i, "style": b, "custom": custom,
            "text": text,
            "light": light,
            "cid": cid if light else None,
            "bubble_mask": bubble_mask,
            "fg_color": fg_col,
            "stroke_color": stroke_col,
            "vert_hint": bool(b.get("vert", True)),
            "is_single_col": bool(b.get("vert", True)) and len(b.get("lines") or []) <= 1,
            "size": max(10.,min(100.,float(b.get("size",22)))),
        }
        if (not is_mit_ocr) and cid is not None:
            bubble_group_idx[cid] = len(render_jobs)
        render_jobs.append(job)

    # Step 3: Prepare per-job layout params & unify font weight + font size inside each connected bubble
    font_scale = float(cfg.get("font_size_scale", 1.05))
    font_offset = int(cfg.get("font_size_offset", 2))
    font_min = int(cfg.get("font_size_minimum", 16))
    font_max = int(cfg.get("font_size_maximum", 36))
    stroke_w = int(cfg.get("stroke_width", 0))
    cfg_dir = cfg.get("render_direction", "auto")
    fallbacks = cfg.get("font_fallback")
    body_font = cfg.get("font_body", C.DEFAULT_CONFIG["font_body"])
    bold_font = cfg.get("font_bold", C.DEFAULT_CONFIG["font_bold"])
    title_font = cfg.get("font_title", C.DEFAULT_CONFIG["font_title"])
    bold_size_thr = float(cfg.get("bold_size_threshold", 34))
    title_complex_bg_bubble = bool(cfg.get("title_complex_bg_bubble", True))
    unify_page_dialogue = bool(cfg.get("unify_page_dialogue_size", True))
    page_sizes = [j["size"] for j in render_jobs] or [22.0]
    page_median_size = float(np.median(page_sizes))
    # Prevent minor OCR size jitter (e.g. 32 vs 35px) from flipping normal dialogue to bold
    eff_bold_size_thr = bold_size_thr if len(render_jobs) <= 1 else max(bold_size_thr, page_median_size * 1.25)

    fonts = block_style.font_files() if any(j["custom"].get("font") for j in render_jobs) else {}
    for job in render_jobs:
        custom = job["custom"]
        clean_text = C.normalise_punctuation(job["text"])
        job["clean_text"] = clean_text
        in_paper = job["index"] in paper
        job["is_title"] = _is_title_block(job["style"], clean_text, in_paper, page_median_size, bold_size_thr)
        if job["is_title"] and title_font and os.path.exists(title_font):
            job["font_path"] = title_font
        else:
            sel_cfg = cfg if eff_bold_size_thr == bold_size_thr else {**cfg, "bold_size_threshold": eff_bold_size_thr}
            job["font_path"] = C.select_body_font(clean_text, sel_cfg, base_size=job["size"])
        job["title_bubble"] = (
            job["is_title"] and not custom.get("plate_color") and not custom.get("cover_mode")
            and (not in_paper)
            and (not job["light"])
            and title_complex_bg_bubble
            and _is_complex_title_bg(src_rgb, raw_mask, job["box"])
        )
        if job["title_bubble"]:
            job["light"] = True
            job["fg_color"] = (15, 15, 15)
            job["stroke_color"] = (255, 255, 255)

        bw = job["box"][2] - job["box"][0]
        bh = job["box"][3] - job["box"][1]
        direction = job["style"].get("direction", cfg_dir)
        if direction == "auto":
            if is_mit_ocr and not job["style"].get("manual"):
                direction="vertical" if job["vert_hint"] else "horizontal"
            elif job["is_single_col"] and bh >= bw * 1.05:
                direction = "vertical"
            elif job["vert_hint"] and bh >= bw * 1.10 and bw >= max(16, font_min):
                direction = "vertical"
            elif bh >= bw * 1.40 and bw >= max(16, font_min):
                direction = "vertical"
            else:
                direction = "horizontal"
        job["direction"] = direction
        job["target_sz"] = int(round(job["size"] * font_scale)) + font_offset
        job["pad_ratio"] = 0.08 if job["light"] else 0.03
        job["v_align"] = "center" if job["light"] else "top"
        job["fixed_sz"] = job["style"].get("fixed_size") or None
        if is_mit_ocr and not job["style"].get("manual"):
            job["pad_ratio"] = 0.07 if job["title_bubble"] else 0.035
            scale_k = 1.04 if (job["is_title"] and not job["title_bubble"]) else 0.94
            job["target_sz"] = max(font_min, min(96, round(job["size"] * scale_k)))
        if job["style"].get("bold") or job["style"].get("weight") == "bold":
            job["font_path"] = bold_font
        elif job["style"].get("weight") == "regular":
            job["font_path"] = body_font
        if custom.get("cover_mode"):
            job["font_path"] = title_font
        if custom.get("font"):
            chosen = fonts.get(custom["font"])
            if chosen is None:
                warnings.append(f"文字块 {job['index']+1} 缺少字体 {custom['font']}，已回退到正文字体")
            job["font_path"] = str(chosen) if chosen else body_font
        for field, color in (("text_color","fg_color"), ("stroke_color","stroke_color")):
            if field in custom:
                job[color] = cover_title.hex_rgb(custom[field])
        job["page_cap_sz"] = None

    # Unify normal dialogue font size across independent bubbles on the same page (Direction A + C):
    # - Anchor to page median OCR size so minor OCR jitter (e.g. 32 vs 35px) doesn't cause drift
    # - Keep short exclamations (<=4 chars with !/！), shouts (>=1.25x median), whispers (<=0.78x),
    #   titles, manual fixed_size, and custom cover/font styles exempt
    # - Bubbles with redundant room align down to the page's unified base size; ultra-long bubbles
    #   still shrink independently without dragging short/normal bubbles down
    if unify_page_dialogue and len(render_jobs) >= 2:
        normal_jobs = []
        for job in render_jobs:
            ct = job["clean_text"]
            is_short_exclaim = len(ct) <= 4 and ("！" in ct or "!" in ct)
            in_normal_size_band = (page_median_size * 0.78) <= job["size"] <= (page_median_size * 1.25)
            custom_visual = {k: v for k, v in job["custom"].items() if k != "weight"}
            if (
                job["light"]
                and not job["is_title"]
                and not job["fixed_sz"]
                and not custom_visual
                and not job["style"].get("bold")
                and not is_short_exclaim
                and in_normal_size_band
            ):
                normal_jobs.append(job)
        if len(normal_jobs) >= 2:
            if is_mit_ocr:
                page_cap = max(font_min, min(font_max, round(page_median_size * 0.94)))
            else:
                page_cap = max(font_min, min(font_max, int(round(page_median_size * font_scale)) + font_offset))
            fitted_pairs = []
            for job in normal_jobs:
                eff_max = max(font_max, page_cap) if (is_mit_ocr and not job["style"].get("manual")) else font_max
                fsz = C.compute_auto_box_font_size(
                    job["box"],
                    job["clean_text"],
                    font_path=job["font_path"],
                    pad_ratio=job["pad_ratio"],
                    maxsize=eff_max,
                    minsize=font_min,
                    direction=job["direction"],
                    target_font_size=page_cap,
                    fallback_paths=fallbacks,
                    protected_terms=protected_terms,
                )
                fitted_pairs.append((job, fsz))
            med_len = float(np.median([len(j["clean_text"]) for j in normal_jobs]))
            core = [
                fsz for j, fsz in fitted_pairs
                if len(j["clean_text"]) <= max(14.0, med_len * 1.8)
                and fsz >= max(font_min, round(page_cap * 0.72))
            ]
            if len(core) >= 2:
                page_base_sz = min(core)
            else:
                page_base_sz = max(font_min, int(round(float(np.percentile([f for _, f in fitted_pairs], 25)))))
            for job, fsz in fitted_pairs:
                if fsz >= page_base_sz:
                    job["target_sz"] = page_base_sz
                    job["page_cap_sz"] = page_base_sz

    # Unify font weight & exact pixel font size across all sub-chambers of the same speech bubble (same `cid`)
    cid_groups: dict[int, list[dict]] = {}
    for job in render_jobs:
        if job["cid"] is not None:
            cid_groups.setdefault(job["cid"], []).append(job)

    for cid_val, group in cid_groups.items():
        if len(group) < 2 or len(group)>3 or any(j["fixed_sz"] for j in group):
            continue
        # 1) Unify font weight across the entire connected bubble:
        #    Bold if any chamber has an exclamation shout (! / ！) or oversized shout text,
        #    OR if >= 50% of total characters belong to bold-triggered chambers; otherwise Regular.
        has_shout = any(
            ("！" in j["clean_text"] or "!" in j["clean_text"] or j["size"] >= bold_size_thr)
            for j in group
        )
        total_chars = sum(len(j["clean_text"]) for j in group)
        bold_chars = sum(len(j["clean_text"]) for j in group if j["font_path"] == bold_font)
        use_bold = bool(bold_font and os.path.exists(bold_font)) and (
            has_shout or (total_chars > 0 and bold_chars >= total_chars * 0.5)
        )
        unified_font = bold_font if use_bold else body_font
        for j in group:
            if j["style"].get("bold") or j["style"].get("weight") == "bold":
                j["font_path"] = bold_font
            elif j["style"].get("weight") == "regular":
                j["font_path"] = body_font
            else:
                j["font_path"] = unified_font

        # 2) Unify font size across all chambers in the same bubble using min(fitted_sizes)
        fitted = [
            C.compute_auto_box_font_size(
                j["box"],
                j["clean_text"],
                font_path=j["font_path"],
                pad_ratio=j["pad_ratio"],
                maxsize=font_max,
                minsize=font_min,
                direction=j["direction"],
                target_font_size=j["target_sz"],
                fallback_paths=fallbacks,
                protected_terms=protected_terms,
            )
            for j in group
        ]
        unified_sz = min(fitted)
        for j in group:
            j["fixed_sz"] = unified_sz

    def draw_background(job):
        x, y, r, d = map(int, job["box"])
        if min(r-x,d-y) < 12:
            return
        if job["custom"].get("plate_color"):
            im.paste(job["custom"]["plate_color"], (x,y,r,d))
            return
        if job.get("title_bubble"):
            pad_b = max(6, min(14, round(job["size"] * 0.22)))
            bx0, by0 = max(0, x - pad_b), max(0, y - pad_b)
            bx1, by1 = min(im.width - 1, r + pad_b), min(im.height - 1, d + pad_b)
            ImageDraw.Draw(im).rounded_rectangle(
                (bx0, by0, bx1, by1), radius=12, fill=(255, 255, 255), outline=(28, 28, 28), width=2
            )
        elif (not job["custom"] and not is_mit_ocr and not transparent_bg
              and job["light"] and not job["style"].get("manual")):
            mask = job["bubble_mask"]
            if mask is not None:
                im.paste("white", (0, 0, im.width, im.height), Image.fromarray(mask))
            else:
                ImageDraw.Draw(im).rounded_rectangle((x,y,r-1,d-1), radius=6, fill="white")
    # Finish plates before lettering, including when a plate overlaps an earlier
    # title. Preserve the original ordering for legacy pages without overrides.
    backgrounds_first = restore is not None or any(j["custom"].get("plate_color") for j in render_jobs)
    if backgrounds_first:
        for job in render_jobs:
            draw_background(job)
    if restore is not None:
        im.paste(src_im,(0,0),Image.fromarray(restore))

    def lettering(job, w, h):
        custom = job["custom"]
        if custom.get("cover_mode"):
            fixed = job["fixed_sz"]
            if rendered_sizes is not None:
                rendered_sizes[job["index"]] = int(round(fixed or max(12, min(100, h * 0.78))))
            width = custom.get("stroke_width")
            # Stretch first for an explicit pixel outline. A proportional outline
            # instead stretches with the letters, like cover_title's CLI.
            border = width if width and not fixed else 0
            target = (max(1,w-2*border), max(1,h-2*border))
            title = cover_title.title_layer(
                job["clean_text"], job["fg_color"], job["font_path"], custom.get("stroke_ratio", .14),
                None if fixed else target, size=fixed or 200, stroke_color=job["stroke_color"],
                stroke_width=0 if border else width)
            if not border:
                return title
            alpha = np.pad(np.asarray(title.getchannel("A")), border)
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*border+1,)*2)
            outlined = Image.new("RGBA", (alpha.shape[1],alpha.shape[0]), job["stroke_color"])
            outlined.putalpha(Image.fromarray(cv2.dilate(alpha,kernel)))
            outlined.alpha_composite(title,(border,border))
            return outlined
        margin = 112
        layer = Image.new("RGBA", (w+2*margin, h+2*margin))
        cap_max = max(font_max, job["target_sz"]) if is_mit_ocr and not job["style"].get("manual") else font_max
        if job.get("page_cap_sz"):
            cap_max = min(cap_max, job["page_cap_sz"])
        if rendered_sizes is not None:
            used_fs = job["fixed_sz"] or C.compute_auto_box_font_size(
                (margin, margin, margin + w, margin + h),
                job["clean_text"],
                font_path=job["font_path"],
                pad_ratio=job["pad_ratio"],
                maxsize=cap_max,
                minsize=font_min,
                direction=job["direction"],
                target_font_size=job["target_sz"],
                fallback_paths=fallbacks,
                protected_terms=protected_terms,
            )
            rendered_sizes[job["index"]] = int(round(used_fs))
        C.draw_auto_box(
            layer,
            (margin, margin, margin+w, margin+h),
            job["clean_text"],
            light=job["light"],
            font_path=job["font_path"],
            pad_ratio=job["pad_ratio"],
            maxsize=cap_max,
            minsize=font_min,
            direction=job["direction"],
            transparent_bg=True,
            bubble_mask=job["bubble_mask"],
            fg_color=job["fg_color"],
            stroke_color=job["stroke_color"],
            stroke_width=stroke_w,
            explicit_stroke=custom.get("stroke_width"),
            target_font_size=job["target_sz"],
            fixed_font_size=job["fixed_sz"],
            v_align=job["v_align"],
            fallback_paths=fallbacks,
            protected_terms=protected_terms,
        )

        return layer

    # Chinese glyphs are always composited above restored pixels.
    for job in render_jobs:
        x,y,r,d = map(int,job["box"])
        w,h = r-x,d-y
        if min(w,h)<12:
            warnings.append(f"文字块 {job['index']+1} 太小")
            continue
        if not backgrounds_first:
            draw_background(job)
        layer = lettering(job,w,h)
        bounds = layer.getbbox()
        if not bounds:
            warnings.append(f"文字块 {job['index']+1} 无法排版")
            continue
        ink=layer.crop(bounds)
        angle = job["custom"].get("angle",0)
        oversized = ink.width>w or ink.height>h
        if angle:
            ink = ink.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=True)
        elif not job["custom"].get("cover_mode") and oversized:
            scale=min(w/ink.width,h/ink.height)
            if scale>=.88 and not job["style"].get("fixed_size"):
                ink=ink.resize((max(1,int(ink.width*scale)),max(1,int(ink.height*scale))),Image.Resampling.LANCZOS)
            else:
                warnings.append(f"文字块 {job['index']+1} 超出边界，请缩短译文或放大文字框")
                left = max(0,ink.width-w) if job["direction"] == "vertical" else 0
                ink=ink.crop((left,0,min(left+w,ink.width),min(h,ink.height)))
        ix=x+(w-ink.width)//2
        iy=y+(h-ink.height)//2
        if angle or job["custom"].get("cover_mode"):
            # Rotation may intentionally extend beyond the axis-aligned frame.
            # Count actual visible ink, not the transparent corners added by expand.
            l,t,u,v = ink.getbbox() or (0,0,0,0)
            if oversized or ix+l<0 or iy+t<0 or ix+u>im.width or iy+v>im.height:
                warnings.append(f"文字块 {job['index']+1} 超出边界，请移动文字框或缩小字号")
        im.paste(ink, (ix,iy), ink)
        if "_layout_log" in cfg:
            cfg["_layout_log"].append(dict(index=job["index"],box=list(map(int,job["box"])),
                ink=[ix,iy,ix+ink.width,iy+ink.height],paper=job["index"] in paper,
                group=job["cid"],direction=job["direction"]))
    # Text that was excluded from translation must survive all repair methods.
    for i,b in enumerate(blocks):
        if i not in active_ids:
            box=tuple(map(int,b["bbox"]))
            im.paste(src_im.crop(box),box)
    out = C.out_path(cfg, name, fmt=output_format)
    return C.save_output_image(im, out, quality=95)


def build_inpaint_engine(cfg: dict, backend: str, use_gpu: bool = True):
    if backend != "lama":
        return None
    try:
        from inpaint_mit import LamaInpaintEngine

        return LamaInpaintEngine(
            cfg["mit_repo_dir"],
            model_dir=cfg.get("model_dir"),
            use_gpu=use_gpu,
            inpainting_size=int(cfg.get("inpainting_size", 2048)),
        )
    except Exception as e:
        print(f"[WARN] LaMa inpaint unavailable ({e}); falling back to improved median erase.")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("translations")
    ap.add_argument("--config", default=None)
    ap.add_argument("--only", nargs="*", default=None, help="re-render only these pages")
    ap.add_argument("--inpaint", choices=["lama", "median"], default=None, help="override inpaint_backend")
    ap.add_argument("--format", choices=["png", "jpg", "webp"], default=None, help="override output_format")
    ap.add_argument("--cpu", action="store_true", help="force CPU for LaMa inpainting")
    args = ap.parse_args()

    cfg = C.load_config(args.config)
    backend = (args.inpaint or cfg.get("inpaint_backend", "lama")).lower()
    engine = build_inpaint_engine(cfg, backend, use_gpu=not args.cpu)
    eff_backend = "lama" if engine is not None else "median"

    with open(args.translations, encoding="utf-8") as f:
        data = json.load(f)

    cfg["_ocr_map"] = C.load_ocr(cfg)
    states = book.read_json(book.status_path(args.translations))
    only_set = set(book.pages(cfg, args.only)) if args.only else None
    failed = False
    for page, zh in data.items():
        try:
            name = book.resolve(cfg, page)
            if only_set and name not in only_set:
                continue
            rec = cfg["_ocr_map"].get(name)
            issue = book.issue(rec,cfg,name)
            if issue:
                raise ValueError(issue)
            entry = states.get(name,{})
            if entry.get("state") == "error":
                raise ValueError(entry.get("message","上次翻译失败"))
            blocks = C.blocks_of(rec,cfg)
            if entry.get("blocks") and entry["blocks"] != book.digest(blocks):
                raise ValueError("识别记录已变更，请重新翻译")
            warnings = []
            missing = book.check_blocks(blocks,zh,entry.get("skipped",[]))
            if missing:
                warnings.append(missing)
            out = render_page(
                cfg,
                page,
                zh,
                inpaint_engine=engine,
                inpaint_backend=eff_backend,
                output_format=args.format, warnings=warnings,
            )
            print(f"saved [{eff_backend}] {out}", *warnings)
            failed |= bool(warnings)
        except Exception as e:
            failed = True
            print("FAIL", page, repr(e))
    if failed:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
