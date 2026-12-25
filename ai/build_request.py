#!/usr/bin/env python
"""Build the model-agnostic translation request for one page (or many).

Output is a JSON file that can be pasted into any chat model, or sent by a
small client script you write for your provider. No model is assumed here.

Example:
    python ai/build_request.py 012.jpg --out requests/012.json
    python ai/build_request.py 012.jpg --prompt-file ai/translate_prompt.md

The request contains:
  page      : "012.jpg"
  config    : filled from ai/config.json (model left as-is, may be "")
  glossary  : from ai/glossary.json (or config.glossary_file)
  blocks    : [{i, vert, text}] — only blocks worth translating (all of them
              for now; skip sound-effect blocks yourself or with --skip-sfx)
  rules     : the translation rules as a short list (also in translate_prompt.md)
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import common as C  # noqa: E402

RULES = [
    "只翻译台词、旁白、内心独白；拟声词/喘息保留日文原样，不输出。",
    "每个块一个字符串，不换行。",
    "人名与称谓按 glossary 统一。",
    "块序号与输入一致，不合并、不拆分。",
    "残句只做最可能的短译，不补全整句。",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("page")
    ap.add_argument("--config", default=None)
    ap.add_argument("--ai-config", default=os.path.join(HERE, "config.json"))
    ap.add_argument("--glossary", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = C.load_config(args.config)
    ai_cfg = {}
    ai_path = args.ai_config if os.path.isabs(args.ai_config) else os.path.join(HERE, args.ai_config)
    if os.path.exists(ai_path):
        with open(ai_path, encoding="utf-8") as f:
            ai_cfg = json.load(f)
    glossary_path = args.glossary or os.path.join(HERE, ai_cfg.get("glossary_file", "glossary.json"))
    glossary = {}
    if os.path.exists(glossary_path):
        with open(glossary_path, encoding="utf-8") as f:
            glossary = json.load(f)

    name = C.book.resolve(cfg, args.page)
    blocks = C.blocks_of(C.load_rec(cfg, name), cfg)
    req = {
        "page": name,
        "config": {k: v for k, v in ai_cfg.items() if not k.startswith("_")},
        "glossary": glossary,
        "rules": RULES,
        "blocks": [{"i": i, "vert": b["vert"], "text": b["ja"]} for i, b in enumerate(blocks)],
        "output_schema": {name: {str(i): "中文" for i in range(min(2, len(blocks)))}},
    }
    out = args.out or os.path.join(ROOT, "requests", name.replace(".jpg", ".json"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(req, f, ensure_ascii=False, indent=1)
    print("wrote", out)


if __name__ == "__main__":
    main()
