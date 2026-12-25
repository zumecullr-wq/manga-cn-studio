#!/usr/bin/env python
"""Build the file list that tools/ocr_json.ps1 should process.

Writes one absolute path per line for every page in the configured ranges
that is present in src_dir but has no record yet in ocr_jsonl.

Usage:
    python tools/make_ocr_list.py --config config.json --out data/list_new.txt
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import book
import common as C  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=None)
    ap.add_argument("--out", default="data/list_new.txt")
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    have = C.load_ocr(cfg)
    lines = [C.src_path(cfg, n) for n in book.pages(cfg) if book.issue(have.get(n), cfg, n)]
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"{len(lines)} pages need OCR -> {args.out}")
    print("Run in Windows PowerShell 5.1:")
    print(f'powershell.exe -File tools/ocr_json.ps1 -ListFile "{args.out}" -OutFile "{cfg["ocr_jsonl"]}"')


if __name__ == "__main__":
    main()
