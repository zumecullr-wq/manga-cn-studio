#!/usr/bin/env python
"""Merge one or more model responses into the translations file with bounds validation.

Usage:
    python ai/merge_response.py translations.json response_012.json [response_013.json ...]
    python ai/merge_response.py translations.json response_012.json --config config.json

`response_*.json` files may be either:
  {"012.jpg": {"0": "……"}}       (a single page object)
  {"0": "……", "2": "……"}         (a bare block map for the page named in the filename)
  a JSON list of such objects

When `--config` is provided (or `config.json` exists with `ocr_jsonl`), block
indices are checked against the page's actual OCR block count so hallucinated
out-of-range block IDs are caught and dropped instead of silently shifting lines.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
import book
import common as C  # noqa: E402


def load_any(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def normalise(obj, fallback_page=None):
    """Return {page: {index: text}} for whatever the model returned."""
    if isinstance(obj, list):
        out = {}
        for o in obj:
            out.update(normalise(o, fallback_page))
        return out
    if isinstance(obj, dict):
        keys = list(obj.keys())
        if keys and all(str(k).isdigit() and isinstance(obj[k], str) for k in keys):
            return {fallback_page: obj}
        out = {}
        for k, v in obj.items():
            if isinstance(v, dict) and (k.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) or k.isdigit()):
                page = C.normalise_name(k)
                out[page] = v
        if out:
            return out
    return {}


def canonical(page: str) -> str:
    """Store page keys without extension: '399.jpg' -> '399'."""
    return re.sub(r"\.(jpe?g|png|webp)$", "", page, flags=re.IGNORECASE)


def main():
    ap = argparse.ArgumentParser(description="Merge model responses into translations.json")
    ap.add_argument("target", help="target translations.json")
    ap.add_argument("responses", nargs="+", help="one or more response JSON files")
    ap.add_argument("--config", default=None, help="optional config.json for OCR block-count validation")
    args = ap.parse_args()

    ocr_map = {}
    cfg = None
    if args.config or os.path.exists("config.json"):
        try:
            cfg = C.load_config(args.config)
            ocr_map = C.load_ocr(cfg)
        except Exception:
            ocr_map = {}

    raw = load_any(args.target) if os.path.exists(args.target) else {}
    data = dict(raw)

    for resp in args.responses:
        obj = load_any(resp)
        page = re.sub(r"^response_?", "", os.path.basename(resp))
        page = re.sub(r"\.json$", "", page)
        page = C.normalise_name(page)
        got = normalise(obj, page)
        if not got:
            print("skip (no page found):", resp)
            continue
        for pg, blocks in got.items():
            fname = C.normalise_name(pg)
            if cfg:
                fname = book.resolve(cfg, fname)
            key = fname
            cleaned = {}
            max_blocks = None
            if cfg is not None and fname in ocr_map:
                max_blocks = len(C.blocks_of(ocr_map[fname], cfg))
            for k, v in blocks.items():
                ks = str(k).strip()
                if not isinstance(v, str) or not v.strip():
                    raise ValueError(f"{key} #{ks}: 需要非空译文")
                if not ks.isdigit():
                    print(f"  [WARN] {key}: ignoring non-numeric block key {k!r}")
                    continue
                if max_blocks is not None and int(ks) >= max_blocks:
                    print(f"  [WARN] {key}: dropping out-of-range block key {ks} (OCR has {max_blocks} blocks)")
                    continue
                cleaned[ks] = C.normalise_punctuation(str(v))
            previous = book.lookup(data, key) or {}
            book.assign(data, key, {**previous, **cleaned})
            print("merged", key, len(cleaned), "blocks")

    book.write_json(args.target, data)
    print("wrote", args.target, "pages:", len(data))


if __name__ == "__main__":
    main()
