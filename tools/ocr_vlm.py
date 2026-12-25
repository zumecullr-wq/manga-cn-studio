#!/usr/bin/env python
"""VLM Handwritten Manga OCR backend for manga-cn.

Combines MIT manga text detection + enclosed white speech-bubble expansion with
per-bubble cropped Vision-Language Model (VLM) recognition:
  - Default (100% offline): local Ollama multimodal model (e.g. qwen3.5:4b)
  - Optional: any OpenAI-compatible Vision API (GPT-4o, Qwen-VL, Gemini, etc.)

Designed specifically for handwritten doujinshi / stylized comics where
traditional 48px print-font OCR drops columns or misreads connected strokes.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

import cv2
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(ROOT / "ai") not in sys.path:
    sys.path.insert(0, str(ROOT / "ai"))

import book
import common as C
import manga_layout
import ocr_mit
import translate_batch as T

VERSION = 1

_VLM_SYSTEM_PROMPT = (
    "あなたは日本語漫画の手書き文字・印刷文字の専門OCRです。"
    "与えられた1つの吹き出し・枠内の日本語テキストを、原文のまま正確に文字起こししてください。"
    "翻訳・解説・推測による創作は禁止です。"
    "記号（…、！、？、♡、～、っ、■）も読み取れる範囲で忠実に保持してください。"
    "縦書きの場合は右の列から左の列へ、各列は上から下へ読んで1つの文字列に連結してください。"
    "絵や背景だけで読める文字が無い場合は text を空文字にしてください。"
    '必ず次のJSONのみを出力: {"text": "日本語テキスト", "is_sfx": false}'
)


def find_enclosed_bubbles(gray: np.ndarray) -> list[dict]:
    """Locate enclosed white speech-bubble interiors (including edge-touching ones)."""
    h, w = gray.shape[:2]
    page_area = max(1, h * w)
    white = (gray >= 235).astype(np.uint8) * 255
    # Frame the page with 1px black border so edge-touching speech bubbles stay enclosed.
    framed = white.copy()
    framed[0, :] = 0
    framed[-1, :] = 0
    framed[:, 0] = 0
    framed[:, -1] = 0

    n, labels, stats, _ = cv2.connectedComponentsWithStats(framed, connectivity=4)
    bubbles: list[dict] = []
    for cid in range(1, n):
        x, y, bw, bh, area = [int(v) for v in stats[cid]]
        if area < page_area * 0.0018 or area > page_area * 0.28:
            continue
        if bw > w * 0.78 or bh > h * 0.78 or bw < 28 or bh < 28:
            continue

        comp = (labels[y : y + bh, x : x + bw] == cid).astype(np.uint8) * 255
        pad = np.pad(comp, 1, mode="constant", constant_values=0)
        ff = pad.copy()
        ff_mask = np.zeros((bh + 4, bw + 4), np.uint8)
        cv2.floodFill(ff, ff_mask, (0, 0), 255)
        holes = cv2.bitwise_not(ff)[1:-1, 1:-1]
        filled = cv2.bitwise_or(comp, holes)

        solid = int(cv2.countNonZero(filled)) / max(1, bw * bh)
        if solid < 0.42:
            continue

        ksize = max(5, min(11, int(min(bw, bh) * 0.05) | 1))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
        interior = cv2.erode(filled, kernel, iterations=1)
        interior_area = int(cv2.countNonZero(interior))
        if interior_area < page_area * 0.001:
            continue

        roi_gray = gray[y : y + bh, x : x + bw]
        ink = ((roi_gray < 175) & (interior > 0)).astype(np.uint8) * 255
        ink_pixels = int(cv2.countNonZero(ink))
        ink_ratio = ink_pixels / max(1, interior_area)
        if ink_pixels < 60 or ink_ratio < 0.012 or ink_ratio > 0.55:
            continue

        ys, xs = np.where(ink > 0)
        ix0 = int(x + xs.min())
        iy0 = int(y + ys.min())
        ix1 = int(x + xs.max()) + 1
        iy1 = int(y + ys.max()) + 1

        touches_edge = (x <= 2) or (y <= 2) or (x + bw >= w - 2) or (y + bh >= h - 2)
        bubbles.append(
            {
                "id": len(bubbles),
                "bubble_bbox": [x, y, x + bw, y + bh],
                "ink_bbox": [ix0, iy0, ix1, iy1],
                "interior_mask": interior,
                "ink_mask": ink,
                "area": area,
                "interior_area": interior_area,
                "ink_pixels": ink_pixels,
                "ink_ratio": round(ink_ratio, 4),
                "solid": round(solid, 4),
                "touches_edge": touches_edge,
            }
        )
    return bubbles


def _match_bubble(bbox: list[int], bubbles: list[dict]) -> Optional[int]:
    """Return index of the enclosed white bubble containing bbox, if any."""
    x0, y0, x1, y1 = [int(v) for v in bbox]
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    box_area = max(1, (x1 - x0) * (y1 - y0))
    best_idx = None
    best_score = 0.0
    for idx, b in enumerate(bubbles):
        bx0, by0, bx1, by1 = b["bubble_bbox"]
        ix0, iy0 = max(x0, bx0), max(y0, by0)
        ix1, iy1 = min(x1, bx1), min(y1, by1)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        sub = b["interior_mask"][iy0 - by0 : iy1 - by0, ix0 - bx0 : ix1 - bx0]
        overlap = int(cv2.countNonZero(sub)) / box_area
        center_in = (
            bx0 <= cx < bx1
            and by0 <= cy < by1
            and bool(b["interior_mask"][cy - by0, cx - bx0])
        )
        if center_in or overlap >= 0.45:
            score = overlap + (0.5 if center_in else 0.0)
            if score > best_score:
                best_score = score
                best_idx = idx
    return best_idx


def paint_bubble_ink_into_mask(mask_raw: np.ndarray, bubble: dict) -> None:
    """Ensure mask_raw covers all handwritten ink inside an expanded speech bubble."""
    bx0, by0, bx1, by1 = bubble["bubble_bbox"]
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    dilated = cv2.dilate(bubble["ink_mask"], k, iterations=1)
    # Keep mask strictly inside the bubble interior so borders aren't damaged.
    safe_mask = cv2.bitwise_and(dilated, bubble["interior_mask"])
    roi = mask_raw[by0:by1, bx0:bx1]
    mask_raw[by0:by1, bx0:bx1] = np.maximum(roi, safe_mask)


def build_vlm_candidates(
    img_rgb: np.ndarray,
    mask_raw: Optional[np.ndarray],
    mit_blocks: list[dict],
) -> tuple[list[dict], np.ndarray]:
    """Expand MIT detections to full enclosed white bubbles and discover missed bubbles."""
    h, w = img_rgb.shape[:2]
    page_area = max(1, h * w)
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)
    if mask_raw is None:
        mask_out = np.zeros((h, w), dtype=np.uint8)
    elif mask_raw.shape[:2] != (h, w):
        mask_out = cv2.resize(mask_raw, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        mask_out = mask_raw.copy()

    bubbles = find_enclosed_bubbles(gray)
    grouped: dict[int, list[dict]] = {}
    unmatched: list[dict] = []

    for blk in mit_blocks:
        bid = _match_bubble(blk["bbox"], bubbles)
        if bid is not None:
            grouped.setdefault(bid, []).append(blk)
        else:
            x0, y0, x1, y1 = [int(v) for v in blk["bbox"]]
            ja = (blk.get("ja") or "").strip()
            # Drop tiny isolated 1-char stray SFX specks outside bubbles
            if max(x1 - x0, y1 - y0) < 55 and len(ja) <= 1 and float(blk.get("prob", 0)) < 0.70:
                continue
            unmatched.append(blk)

    candidates: list[dict] = []
    # 1. Expanded & merged MIT-anchored white bubbles
    for bid, members in grouped.items():
        bub = bubbles[bid]
        ix0, iy0, ix1, iy1 = bub["ink_bbox"]
        bw, bh = max(1, ix1 - ix0), max(1, iy1 - iy0)
        vert = bh > bw * 0.85
        sizes = [float(m.get("size", 28) or 28) for m in members]
        est_size = max(24.0, min(64.0, float(np.median(sizes)) if sizes else 32.0))
        mit_hint = " ".join((m.get("ja") or "").strip() for m in members if (m.get("ja") or "").strip())
        mit_prob = float(np.mean([float(m.get("prob", 0.5)) for m in members]))
        paint_bubble_ink_into_mask(mask_out, bub)
        candidates.append(
            {
                "bbox": [ix0, iy0, ix1, iy1],
                "vert": vert,
                "size": round(est_size, 1),
                "fg": [0, 0, 0],
                "bg": [255, 255, 255],
                "keep": False,
                "mit_hint": mit_hint,
                "mit_prob": round(mit_prob, 4),
                "discovered": False,
                "bubble": bub,
                "lines": [line for m in members for line in m.get("lines", [])],
            }
        )

    # 2. Unmatched MIT blocks (printed titles, narration boxes, dark-bg text)
    for blk in unmatched:
        x0, y0, x1, y1 = [int(v) for v in blk["bbox"]]
        candidates.append(
            {
                "bbox": [x0, y0, x1, y1],
                "vert": bool(blk.get("vert", (y1 - y0) > (x1 - x0) * 0.9)),
                "size": float(blk.get("size", 28) or 28),
                "fg": blk.get("fg", [0, 0, 0]),
                "bg": blk.get("bg", [255, 255, 255]),
                "keep": bool(blk.get("keep", False)),
                "mit_hint": (blk.get("ja") or "").strip(),
                "mit_prob": round(float(blk.get("prob", 0.5)), 4),
                "discovered": False,
                "bubble": None,
                "lines": list(blk.get("lines", [])),
            }
        )

    # 3. High-solidity enclosed white speech bubbles missed completely by MIT detector
    matched_bids = set(grouped.keys())
    for bid, bub in enumerate(bubbles):
        if bid in matched_bids:
            continue
        bx0, by0, bx1, by1 = bub["bubble_bbox"]
        bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)
        aspect = bw / bh
        if (
            bub["touches_edge"]
            or bub["solid"] < 0.56
            or not (0.28 <= aspect <= 3.6)
            or not (page_area * 0.003 <= bub["area"] <= page_area * 0.16)
            or not (0.022 <= bub["ink_ratio"] <= 0.35)
            or bub["ink_pixels"] < 120
        ):
            continue
        ix0, iy0, ix1, iy1 = bub["ink_bbox"]
        # Skip if heavily overlapping any existing candidate
        if any(_iou([ix0, iy0, ix1, iy1], c["bbox"]) > 0.25 for c in candidates):
            continue
        ibw, ibh = max(1, ix1 - ix0), max(1, iy1 - iy0)
        candidates.append(
            {
                "bbox": [ix0, iy0, ix1, iy1],
                "vert": ibh > ibw * 0.85,
                "size": round(max(24.0, min(52.0, min(ibw, ibh) * 0.45)), 1),
                "fg": [0, 0, 0],
                "bg": [255, 255, 255],
                "keep": False,
                "mit_hint": "",
                "mit_prob": 0.0,
                "discovered": True,
                "bubble": bub,
                "lines": [],
            }
        )

    candidates = manga_layout.reading_order(candidates, img_rgb)
    return candidates, mask_out


def _iou(a: list[int], b: list[int]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    ua = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    ub = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1, ua + ub - inter)


def _prepare_crop(im: Image.Image, bbox: list[int], max_side: int = 768) -> str:
    x0, y0, x1, y1 = [int(v) for v in bbox]
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    pad = max(14, int(min(bw, bh) * 0.14))
    crop = im.crop(
        (max(0, x0 - pad), max(0, y0 - pad), min(im.width, x1 + pad), min(im.height, y1 + pad))
    )
    cw, ch = crop.size
    longest = max(cw, ch)
    if longest < 300:
        scale = 300.0 / max(1, longest)
        crop = crop.resize((max(16, int(cw * scale)), max(16, int(ch * scale))), Image.LANCZOS)
    elif longest > max_side:
        scale = float(max_side) / longest
        crop = crop.resize((max(16, int(cw * scale)), max(16, int(ch * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def parse_vlm_ocr_response(raw: str) -> tuple[str, bool]:
    """Parse VLM JSON or fallback text into clean single-line Japanese text + is_sfx flag."""
    raw = (raw or "").strip()
    if not raw:
        return "", False
    is_sfx = False
    text = ""
    try:
        parsed = T._extract_json(raw)
        if isinstance(parsed, dict):
            text = str(parsed.get("text", "") or "")
            is_sfx = bool(parsed.get("is_sfx", False))
    except Exception:
        text = raw
    # Remove any leaked reasoning tags or markdown fences
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = text.strip().strip('"\'「」')
    # Collapse line breaks cleanly so manga columns join smoothly
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    text = "".join(lines)
    # Guard against runaway character repetition
    if len(text) > 120 and len(set(text)) <= 4:
        return "", is_sfx
    return text, is_sfx


def call_openai_compat_vision(
    endpoint: str,
    api_key: str,
    model: str,
    b64_png: str,
    user_prompt: str,
    max_tokens: int = 160,
    timeout: int = 45,
) -> str:
    """Call an OpenAI-compatible Vision chat/completions endpoint with a base64 PNG crop."""
    url = endpoint.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": _VLM_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_png}"}},
                ],
            },
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:300]
        if e.code in (401, 402, 403):
            raise T.ProviderError(f"VLM 云端接口鉴权或余额失败 (HTTP {e.code}): {body}") from e
        raise RuntimeError(f"VLM HTTP {e.code}: {body}") from e
    return str(data["choices"][0]["message"]["content"])


def build_vlm_reader(ai_cfg: dict, cfg: dict) -> tuple[Callable[[Image.Image, list[int], bool], tuple[str, bool]], Optional[T.OllamaManager]]:
    """Build a per-bubble VLM OCR reader from ai_cfg['vlm_ocr'] (defaults to local Ollama)."""
    vlm_cfg = dict(ai_cfg.get("vlm_ocr") or {})
    provider = str(vlm_cfg.get("provider") or "ollama").lower()
    max_side = int(vlm_cfg.get("max_side") or 768)
    num_predict = int(vlm_cfg.get("num_predict") or 160)
    timeout = int(vlm_cfg.get("timeout") or 45)

    if provider == "openai_compat":
        T._load_env_keys(ai_cfg, cfg)
        endpoint = str(vlm_cfg.get("endpoint") or "").strip()
        model = str(vlm_cfg.get("model") or "").strip()
        key_env = str(vlm_cfg.get("api_key_env") or "VLM_OCR_API_KEY").strip()
        api_key = os.getenv(key_env, "").strip()
        if not endpoint or not model:
            raise T.ProviderError("vlm_ocr 已设为 openai_compat，请在 ai/config.json 填写 endpoint 与 model")
        if not api_key:
            raise T.ProviderError(f"未配置 VLM 视觉接口密钥环境变量 {key_env}")

        def read_cloud(im: Image.Image, bbox: list[int], vert: bool) -> tuple[str, bool]:
            b64 = _prepare_crop(im, bbox, max_side=max_side)
            orient = "縦書き（右→左、上→下）" if vert else "横書き（左→右）"
            usr = f"想定文字方向: {orient}。この切り抜き画像内の日本語をそのままJSONで文字起こししてください。"
            raw = call_openai_compat_vision(endpoint, api_key, model, b64, usr, max_tokens=num_predict, timeout=timeout)
            return parse_vlm_ocr_response(raw)

        return read_cloud, None

    if provider != "ollama":
        raise T.ProviderError(f"不支持的 vlm_ocr provider: {provider}（仅支持 ollama 或 openai_compat）")

    qwen_cfg = ai_cfg.get("qwen_local") or {}
    endpoint = str(vlm_cfg.get("endpoint") or qwen_cfg.get("endpoint") or "http://127.0.0.1:11434").strip()
    model = str(vlm_cfg.get("model") or qwen_cfg.get("model") or "qwen3.5:4b").strip()
    if urlsplit(endpoint).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("本地 VLM 手写识别只允许连接本机 Ollama（127.0.0.1 / localhost）")

    existing_mgr = cfg.get("_ollama")
    owned = existing_mgr is None
    mgr = existing_mgr or T.OllamaManager(endpoint, qwen_cfg.get("models_dir") or os.getenv("OLLAMA_MODELS", ""))
    if not mgr.ensure_running():
        raise T.ProviderError(
            f"本机 Ollama 不可用，请启动 Ollama 并拉取视觉模型（{model}），或在 ai/config.json 配置兼容 VLM"
        )

    def read_local(im: Image.Image, bbox: list[int], vert: bool) -> tuple[str, bool]:
        b64 = _prepare_crop(im, bbox, max_side=max_side)
        orient = "縦書き（右→左、上→下）" if vert else "横書き（左→右）"
        usr = f"想定文字方向: {orient}。この切り抜き画像内の日本語をそのままJSONで文字起こししてください。"
        raw, _ = mgr.chat(
            model,
            _VLM_SYSTEM_PROMPT,
            usr,
            temperature=0.0,
            json_format=True,
            num_ctx=4096,
            images_b64=[b64],
            timeout=timeout,
            num_predict=num_predict,
            repeat_penalty=1.15,
        )
        return parse_vlm_ocr_response(raw)

    return read_local, (mgr if owned else None)


async def run_ocr_vlm_batch(
    cfg: dict,
    image_paths: list[str],
    out_jsonl: str,
    ai_cfg: Optional[dict] = None,
    use_gpu: bool = True,
    skip_existing: bool = False,
    reader: Optional[Callable[[Image.Image, list[int], bool], tuple[str, bool]]] = None,
) -> dict:
    """Run MIT detection + speech-bubble expansion + VLM handwritten OCR on a batch of pages."""
    if ai_cfg is None:
        ai_cfg = T.load_ai_config(str(ROOT / "ai" / "config.json"))

    owned_mgr = None
    if reader is None:
        reader, owned_mgr = build_vlm_reader(ai_cfg, cfg)

    try:
        # Step 1: Run MIT detector + 48px OCR into an in-memory/temp baseline pass to reuse
        # the exact same detector weights and raw text masks.
        mit_tmp = out_jsonl + ".mit_tmp.jsonl"
        mit_records = await ocr_mit.run_ocr_batch(
            cfg,
            image_paths,
            mit_tmp,
            append=False,
            use_gpu=use_gpu,
            skip_existing=False,
        )
        try:
            Path(mit_tmp).unlink(missing_ok=True)
        except OSError:
            pass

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
                continue
            fname = os.path.basename(img_path)
            if (
                skip_existing
                and existing.get(fname, {}).get("backend") == "vlm"
                and existing[fname].get("vlm_version") == VERSION
                and existing[fname].get("source_stamp") == book.stamp(cfg, fname)
                and not existing[fname].get("error")
            ):
                print(f"SKIP cached VLM: {fname}")
                continue

            t0 = time.time()
            im = Image.open(img_path).convert("RGB")
            img_rgb = np.array(im)
            h, w = img_rgb.shape[:2]
            page_area = max(1, h * w)

            mit_rec = mit_records.get(fname, {})
            mit_blocks = list(mit_rec.get("blocks", []))
            mask_path = mit_rec.get("mask_raw_path", "")
            mask_raw = None
            if mask_path and os.path.isfile(mask_path):
                data = np.fromfile(mask_path, dtype=np.uint8)
                mask_raw = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)

            candidates, mask_out = build_vlm_candidates(img_rgb, mask_raw, mit_blocks)
            blocks_out: list[dict] = []
            for cand in candidates:
                bbox = cand["bbox"]
                vert = bool(cand["vert"])
                mit_hint = cand["mit_hint"]
                review = []
                keep = bool(cand["keep"])
                prob = 0.90
                try:
                    ja, is_sfx = reader(im, bbox, vert)
                except T.ProviderError:
                    raise
                except Exception as exc:
                    if mit_hint:
                        ja, is_sfx = mit_hint, False
                        prob = float(cand["mit_prob"] or 0.45)
                        review.append(f"VLM 回退原识别（{type(exc).__name__}）")
                    else:
                        continue

                ja = ja.strip()
                if not ja:
                    if cand["discovered"]:
                        continue
                    if mit_hint:
                        ja = mit_hint
                        prob = float(cand["mit_prob"] or 0.45)
                        review.append("VLM 未读出文字，沿用基础识别")
                    else:
                        continue

                bw, bh = max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])
                if is_sfx and (bw * bh) < page_area * 0.015:
                    if cand["discovered"]:
                        continue
                    keep = True

                # Paint discovered bubble's ink into erasure mask only after VLM confirms real text
                if cand["discovered"] and cand.get("bubble") is not None and not keep:
                    paint_bubble_ink_into_mask(mask_out, cand["bubble"])

                x0, y0, x1, y1 = [int(v) for v in bbox]
                quad = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
                blocks_out.append(
                    {
                        "ja": ja,
                        "keep": keep,
                        "review": review,
                        "bbox": [x0, y0, x1, y1],
                        "vert": vert,
                        "size": float(cand["size"]),
                        "prob": round(prob, 4),
                        "fg": cand["fg"],
                        "bg": cand["bg"],
                        "lines": [
                            {
                                "x": float(x0),
                                "y": float(y0),
                                "w": float(x1 - x0),
                                "h": float(y1 - y0),
                                "t": ja,
                                "prob": round(prob, 4),
                                "pts": quad,
                            }
                        ],
                    }
                )

            blocks_out = manga_layout.reading_order(blocks_out, img_rgb)
            lines_out = [line for b in blocks_out for line in b["lines"]]

            stem = os.path.splitext(fname)[0]
            out_mask_path = mask_path or os.path.join(mask_dir, f"{stem}.png")
            ok, buf = cv2.imencode(".png", mask_out)
            if ok:
                with book.atomic_path(out_mask_path) as tmp:
                    tmp.write_bytes(buf.tobytes())

            records[fname] = {
                "file": fname,
                "backend": "vlm",
                "vlm_version": VERSION,
                "layout_version": manga_layout.VERSION,
                "source_stamp": book.stamp(cfg, fname),
                "width": w,
                "height": h,
                "mask_raw_path": out_mask_path,
                "lines": lines_out,
                "blocks": blocks_out,
            }
            processed += 1
            print(f"OK [VLM] {fname} blocks={len(blocks_out)} ({time.time() - t0:.2f}s)")
            book.save_ocr({**cfg, "ocr_jsonl": out_jsonl}, records)

        print(f"VLM OCR done: {processed} processed, {len(records)} total in {out_jsonl} ({time.time() - t_start:.2f}s)")
        return records
    finally:
        if owned_mgr is not None:
            owned_mgr.close()
