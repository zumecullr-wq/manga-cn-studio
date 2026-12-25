#!/usr/bin/env python
"""GPU manga OCR backend powered by manga-image-translator's detector + 48px OCR.

Uses the bundled local weights under model_dir. Outputs OCR JSONL with
an enriched `blocks` array (merged paragraphs, orientation, fg/bg colors, line
polygons, confidence) and saves per-page raw text masks in `cfg["mask_dir"]` for
precise LaMa inpainting later.

Usage:
    python tools/ocr_mit.py --config config.json
    python tools/ocr_mit.py --config config.json --pages 001 003 005
    python tools/ocr_mit.py --config config.json --list data/list_new.txt --append
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import book
import ocr_review
import manga_layout
import common as C  # noqa: E402


def _setup_mit_imports(mit_repo_dir: str, model_dir: str | None = None):
    mit_repo_dir = os.path.abspath(mit_repo_dir)
    if not os.path.isdir(mit_repo_dir):
        raise SystemExit(
            f"mit_repo_dir not found: {mit_repo_dir}\n"
            f"Ensure bundled 'vendor/manga_translator' exists, or set 'ocr_backend' to 'winrt'."
        )
    if mit_repo_dir not in sys.path:
        sys.path.insert(0, mit_repo_dir)
    import torch
    from manga_translator.config import Config, Detector, Ocr
    from manga_translator.detection import dispatch as dispatch_detection
    from manga_translator.ocr import dispatch as dispatch_ocr
    from manga_translator.textline_merge import dispatch as dispatch_textline_merge
    from manga_translator.utils import ModelWrapper, load_image

    eff_model_dir = (
        os.path.abspath(model_dir)
        if (model_dir and os.path.isdir(model_dir))
        else os.path.join(mit_repo_dir, "models")
    )
    ModelWrapper._MODEL_DIR = eff_model_dir
    return {
        "torch": torch,
        "Config": Config,
        "Detector": Detector,
        "Ocr": Ocr,
        "dispatch_detection": dispatch_detection,
        "dispatch_ocr": dispatch_ocr,
        "dispatch_textline_merge": dispatch_textline_merge,
        "load_image": load_image,
        "model_dir": eff_model_dir,
    }


def _block_is_vertical(region) -> bool:
    try:
        if hasattr(region, "vertical"):
            return bool(region.vertical)
    except Exception:
        pass
    pts_list = region.lines
    ws, hs = [], []
    for quad in pts_list:
        xs = quad[:, 0]
        ys = quad[:, 1]
        ws.append(float(xs.max() - xs.min()))
        hs.append(float(ys.max() - ys.min()))
    return bool(ws and np.median(ws) < np.median(hs) * 0.9)


async def run_ocr_batch(
    cfg: dict,
    image_paths: list[str],
    out_jsonl: str,
    append: bool = False,
    use_gpu: bool = True,
    skip_existing: bool = False,
) -> dict:
    mit = _setup_mit_imports(cfg["mit_repo_dir"], cfg.get("model_dir"))
    torch = mit["torch"]
    device = "cuda" if (use_gpu and torch.cuda.is_available()) else "cpu"

    mit_cfg = mit["Config"]()
    mit_cfg.detector.detector = mit["Detector"].default
    mit_cfg.detector.detection_size = int(cfg.get("detection_size", 2048))
    mit_cfg.ocr.ocr = mit["Ocr"].ocr48px
    mit_cfg.ocr.prob = 0.0  # review weak candidates before dropping them

    mask_dir = cfg.get("mask_dir") or os.path.join(os.path.dirname(os.path.abspath(out_jsonl)), "masks")
    os.makedirs(mask_dir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(out_jsonl)), exist_ok=True)

    existing: dict[str, dict] = {}
    if os.path.exists(out_jsonl):
        existing = C.load_ocr({**cfg, "ocr_jsonl": out_jsonl})

    records = dict(existing)

    t_start = time.time()
    processed = 0
    for img_path in image_paths:
        if not os.path.exists(img_path):
            print("SKIP missing:", img_path)
            continue
        fname = os.path.basename(img_path)
        if (skip_existing and existing.get(fname, {}).get("backend") == "mit"
                and existing[fname].get("source_stamp") == book.stamp(cfg, fname)
                and existing[fname].get("detection_size") == mit_cfg.detector.detection_size
                and existing[fname].get("review_version") == ocr_review.VERSION
                and existing[fname].get("layout_version") == manga_layout.VERSION
                and not existing[fname].get("error")):
            print(f"SKIP cached: {fname}")
            continue

        t0 = time.time()
        im = Image.open(img_path).convert("RGB")
        img_rgb, _ = mit["load_image"](im)
        h, w = img_rgb.shape[:2]

        textlines, mask_raw, _ = await mit["dispatch_detection"](
            mit_cfg.detector.detector,
            img_rgb,
            mit_cfg.detector.detection_size,
            mit_cfg.detector.text_threshold,
            mit_cfg.detector.box_threshold,
            mit_cfg.detector.unclip_ratio,
            mit_cfg.detector.det_invert,
            mit_cfg.detector.det_gamma_correct,
            mit_cfg.detector.det_rotate,
            mit_cfg.detector.det_auto_rotate,
            device,
            False,
        )

        mask_path = ""
        if mask_raw is not None:
            stem = os.path.splitext(fname)[0]
            mask_path = os.path.join(mask_dir, f"{stem}.png")
            # Use cv2.imencode to safely handle Unicode paths on Windows
            ok, buf = cv2.imencode(".png", mask_raw)
            if ok:
                with book.atomic_path(mask_path) as tmp:
                    tmp.write_bytes(buf.tobytes())

        blocks_out = []
        async def read(lines):
            return await mit["dispatch_ocr"](
                mit_cfg.ocr.ocr, img_rgb, lines, mit_cfg.ocr, device, False
            )
        active, protected, retried = await ocr_review.review(img_rgb,mask_raw,textlines,read)
        for group,keep in [(active,False)]+[([q],True) for q in protected]:
            if group:
                textlines = group
                sources = {tuple(t.pts.astype(int).ravel()):t for t in group}
                regions = await mit["dispatch_textline_merge"](textlines, w, h, verbose=False)
                for reg in regions:
                    ja = (getattr(reg, "text", "") or "").strip()
                    if not ja:
                        continue
                    pts_all = np.asarray(reg.lines, dtype=np.int32).reshape(-1, 2)
                    x0, y0 = int(pts_all[:, 0].min()), int(pts_all[:, 1].min())
                    x1, y1 = int(pts_all[:, 0].max()), int(pts_all[:, 1].max())
                    reg_lines = []
                    review = []
                    for quad, txt in zip(reg.lines, getattr(reg, "texts", [ja])):
                        q = np.asarray(quad, dtype=np.int32)
                        source = sources.get(tuple(q.ravel()))
                        review.extend(getattr(source,"review",[]))
                        lx0, ly0 = float(q[:, 0].min()), float(q[:, 1].min())
                        lx1, ly1 = float(q[:, 0].max()), float(q[:, 1].max())
                        line_item = {
                            "x": round(lx0, 1),
                            "y": round(ly0, 1),
                            "w": round(lx1 - lx0, 1),
                            "h": round(ly1 - ly0, 1),
                            "t": txt,
                            "prob": round(float(getattr(source,"prob",1)),4),
                            "pts": q.tolist(),
                        }
                        reg_lines.append(line_item)
                    fg = [int(round(v)) for v in getattr(reg, "fg_colors", (0, 0, 0))]
                    bg = [int(round(v)) for v in getattr(reg, "bg_colors", (255, 255, 255))]
                    blocks_out.append({
                        "ja": ja,
                        "keep": keep,
                        "review": list(dict.fromkeys(review)),
                        "bbox": [x0, y0, x1, y1],
                        "vert": _block_is_vertical(reg),
                        "size": float(getattr(reg, "font_size", 22) or 22),
                        "prob": round(float(getattr(reg, "prob", 1.0)), 4),
                        "fg": fg,
                        "bg": bg,
                        "lines": reg_lines,
                    })
        blocks_out = manga_layout.reading_order(blocks_out,img_rgb)
        lines_out = [line for b in blocks_out for line in b["lines"]]

        records[fname] = {
            "file": fname,
            "backend": "mit",
            "review_version": ocr_review.VERSION,
            "layout_version": manga_layout.VERSION,
            "retry_crops": retried,
            "detection_size": mit_cfg.detector.detection_size,
            "source_stamp": book.stamp(cfg, fname),
            "width": w,
            "height": h,
            "mask_raw_path": mask_path,
            "lines": lines_out,
            "blocks": blocks_out,
        }
        processed += 1
        print(f"OK {fname} blocks={len(blocks_out)} lines={len(lines_out)} ({time.time() - t0:.2f}s, {device})")

        book.save_ocr({**cfg, "ocr_jsonl": out_jsonl}, records)

    print(f"MIT OCR done: {processed} processed, {len(records)} total in {out_jsonl} ({time.time() - t_start:.2f}s)")
    return records


def collect_images(cfg: dict, list_file: str | None, pages: list[str] | None) -> list[str]:
    if list_file:
        with open(list_file, encoding="utf-8") as f:
            return [ln.strip() for ln in f if ln.strip()]
    return [C.src_path(cfg, n) for n in book.pages(cfg, pages)]


def main():
    ap = argparse.ArgumentParser(description="GPU manga OCR via manga-image-translator models")
    ap.add_argument("--config", default=None)
    ap.add_argument("--list", default=None, help="text file listing image paths")
    ap.add_argument("--pages", nargs="*", default=None, help="specific page names (e.g. 001 003)")
    ap.add_argument("--out", default=None, help="override output ocr.jsonl path")
    ap.add_argument("--append", action="store_true", help="legacy flag, merging is always enabled")
    ap.add_argument("--skip-existing", action="store_true", help="skip pages already OCRed with mit")
    ap.add_argument("--cpu", action="store_true", help="force CPU instead of CUDA")
    args = ap.parse_args()

    cfg = C.load_config(args.config)
    out_jsonl = args.out or cfg["ocr_jsonl"]
    imgs = collect_images(cfg, args.list, args.pages)
    if not imgs:
        raise SystemExit("No images found to OCR.")
    asyncio.run(
        run_ocr_batch(
            cfg,
            imgs,
            out_jsonl,
            append=args.append,
            use_gpu=not args.cpu,
            skip_existing=args.skip_existing,
        )
    )


if __name__ == "__main__":
    main()
