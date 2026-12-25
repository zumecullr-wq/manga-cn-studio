#!/usr/bin/env python
"""GPU generative text erasure (LaMa Large) reusing manga-image-translator models.

Only erases the blocks that actually have translations — skipped sound effects
and untouched regions remain 100% pixel-identical to the original artwork.
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import Optional

import cv2
import numpy as np
from PIL import Image


class LamaInpaintEngine:
    """Persistent LaMa Large inpainter that keeps GPU weights loaded across pages."""

    def __init__(
        self,
        mit_repo_dir: str,
        model_dir: Optional[str] = None,
        use_gpu: bool = True,
        inpainting_size: int = 2048,
    ):
        mit_repo_dir = os.path.abspath(mit_repo_dir)
        if not os.path.isdir(mit_repo_dir):
            raise RuntimeError(f"mit_repo_dir not found: {mit_repo_dir}")
        if mit_repo_dir not in sys.path:
            sys.path.insert(0, mit_repo_dir)

        import torch
        from manga_translator.config import Config, Inpainter, InpaintPrecision
        from manga_translator.inpainting import (
            clean_balloon_residue,
            dispatch as dispatch_inpainting,
        )
        from manga_translator.mask_refinement import dispatch as dispatch_mask_refinement
        from manga_translator.utils import ModelWrapper, TextBlock

        eff_model_dir = (
            os.path.abspath(model_dir)
            if (model_dir and os.path.isdir(model_dir))
            else os.path.join(mit_repo_dir, "models")
        )
        ModelWrapper._MODEL_DIR = eff_model_dir

        self.torch = torch
        self.device = "cuda" if (use_gpu and torch.cuda.is_available()) else "cpu"
        self.cfg = Config()
        self.cfg.inpainter.inpainter = Inpainter.lama_large
        self.cfg.inpainter.inpainting_size = int(inpainting_size)
        self.cfg.inpainter.inpainting_precision = (
            InpaintPrecision.bf16 if self.device == "cuda" else InpaintPrecision.fp32
        )
        self._dispatch_mask_refinement = dispatch_mask_refinement
        self._dispatch_inpainting = dispatch_inpainting
        self._clean_balloon_residue = clean_balloon_residue
        self._TextBlock = TextBlock

    def _to_textblocks(self, blocks: list[dict]):
        regions = []
        for b in blocks:
            quads = []
            texts = []
            for ln in b.get("lines") or []:
                if "pts" in ln and len(ln["pts"]) == 4:
                    quads.append(ln["pts"])
                else:
                    x, y, w, h = ln["x"], ln["y"], ln["w"], ln["h"]
                    quads.append([[x, y], [x + w, y], [x + w, y + h], [x, y + h]])
                texts.append(ln.get("t", ""))
            if not quads:
                x0, y0, x1, y1 = b["bbox"]
                quads = [[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]]
                texts = [b.get("ja", "")]
            fg = tuple(b.get("fg", (0, 0, 0)))
            bg = tuple(b.get("bg", (255, 255, 255)))
            reg = self._TextBlock(
                lines=quads,
                texts=texts,
                font_size=float(b.get("size", 22)),
                fg_color=fg,
                bg_color=bg,
                prob=float(b.get("prob", 1.0)),
            )
            regions.append(reg)
        return regions

    def _load_mask_raw(self, mask_raw_path: Optional[str], shape_hw: tuple[int, int]) -> Optional[np.ndarray]:
        if not mask_raw_path or not os.path.exists(mask_raw_path):
            return None
        data = np.fromfile(mask_raw_path, dtype=np.uint8)
        m = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
        if m is None:
            return None
        return m

    def _build_fallback_mask(self, blocks: list[dict], h: int, w: int, pad: int = 8) -> np.ndarray:
        mask = np.zeros((h, w), dtype=np.uint8)
        for b in blocks:
            lines = b.get("lines") or []
            if lines:
                for ln in lines:
                    if "pts" in ln and len(ln["pts"]) == 4:
                        pts = np.asarray(ln["pts"], dtype=np.int32)
                        cv2.fillPoly(mask, [pts], 255)
                    else:
                        x0 = max(0, int(ln["x"]) - pad)
                        y0 = max(0, int(ln["y"]) - pad)
                        x1 = min(w, int(ln["x"] + ln["w"]) + pad)
                        y1 = min(h, int(ln["y"] + ln["h"]) + pad)
                        mask[y0:y1, x0:x1] = 255
            else:
                x0, y0, x1, y1 = [int(v) for v in b["bbox"]]
                mask[max(0, y0 - pad):min(h, y1 + pad), max(0, x0 - pad):min(w, x1 + pad)] = 255
        if pad > 0:
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad * 2 + 1, pad * 2 + 1))
            mask = cv2.dilate(mask, k, iterations=1)
        return mask

    async def inpaint_async(
        self,
        im: Image.Image,
        translated_blocks: list[dict],
        mask_raw_path: Optional[str] = None,
        mask_dilation_offset: int = 20,
        kernel_size: int = 3,
        extra_repair_mask: Optional[np.ndarray] = None,
    ) -> Image.Image:
        if not translated_blocks and extra_repair_mask is None:
            return im
        img_rgb = np.asarray(im.convert("RGB"))
        h, w = img_rgb.shape[:2]
        auto = [b for b in translated_blocks if not b.get("manual")]
        manual = [b for b in translated_blocks if b.get("manual")]
        regions = self._to_textblocks(auto)
        mask_raw = self._load_mask_raw(mask_raw_path, (h, w)) if auto else None
        mask = None
        if mask_raw is not None and regions:
            mask = await self._dispatch_mask_refinement(
                regions,
                img_rgb,
                mask_raw,
                "fit_text",
                mask_dilation_offset,
                0,
                False,
                kernel_size,
            )
        if auto and (mask is None or not mask.any()):
            mask = self._build_fallback_mask(auto, h, w, pad=max(6, mask_dilation_offset // 2))
        if manual:
            # A moved box may still have detector lines at the old coordinates.
            rectangles = self._build_fallback_mask([{"bbox":b["bbox"]} for b in manual], h, w, pad=0)
            # Expand once by three pixels. The fallback helper's pad would
            # expand the rectangle and then dilate it a second time.
            rectangles = cv2.dilate(rectangles, cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(7,7)))
            mask = rectangles if mask is None else np.maximum(mask, rectangles)

        if extra_repair_mask is not None:
            if extra_repair_mask.shape!=(h,w):
                raise ValueError("重修掩膜尺寸与原图不符")
            extra = (extra_repair_mask>0).astype(np.uint8)*255
            mask = extra if mask is None else np.maximum(mask,extra)
        if mask is None or not np.any(mask > 0):
            return im

        inpainted = await self._dispatch_inpainting(
            self.cfg.inpainter.inpainter,
            img_rgb,
            mask,
            self.cfg.inpainter,
            self.cfg.inpainter.inpainting_size,
            self.device,
            False,
        )
        try:
            self._clean_balloon_residue(inpainted, mask, regions)
        except Exception:
            pass
        return Image.fromarray(inpainted)

    def inpaint(
        self,
        im: Image.Image,
        translated_blocks: list[dict],
        mask_raw_path: Optional[str] = None,
        mask_dilation_offset: int = 20,
        kernel_size: int = 3,
        extra_repair_mask: Optional[np.ndarray] = None,
    ) -> Image.Image:
        return asyncio.run(
            self.inpaint_async(
                im,
                translated_blocks,
                mask_raw_path=mask_raw_path,
                mask_dilation_offset=mask_dilation_offset,
                kernel_size=kernel_size,
                extra_repair_mask=extra_repair_mask,
            )
        )
