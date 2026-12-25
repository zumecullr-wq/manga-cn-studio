#!/usr/bin/env python
"""One-command hybrid & offline manga translation pipeline for manga-cn.

Runs:
  1. OCR       : MIT GPU manga detector + 48px OCR (default) or Windows WinRT OCR
  2. Translate : hybrid (DeepSeek primary + local Qwen fallback/audit),
                 deepseek (cloud only), or qwen_offline (100% local offline)
  3. Render    : LaMa Large GPU inpainting (default) or improved median erase +
                 auto vertical/horizontal CJK typography with stroke outlines

Examples:
    # Hybrid mode (DeepSeek + local Qwen fallback/vision-audit, GPU OCR + LaMa)
    python tools/run_pipeline.py --config config.json --mode hybrid --pages 001 003 005

    # 100% Offline local Qwen mode (zero network, zero API cost)
    python tools/run_pipeline.py --config config.json --mode qwen_offline --pages 001 003 005

    # Resume a full book safely
    python tools/run_pipeline.py --config config.json --mode hybrid --skip-existing
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "ai"))

import book
import common as C  # noqa: E402
import render_auto as R  # noqa: E402
import translate_batch as T  # noqa: E402


def _run_winrt_ocr(cfg: dict, image_paths: list[str], out_jsonl: str):
    list_path = os.path.join(os.path.dirname(os.path.abspath(out_jsonl)), "_winrt_list.txt")
    os.makedirs(os.path.dirname(list_path), exist_ok=True)
    with open(list_path, "w", encoding="utf-8") as f:
        for p in image_paths:
            f.write(p + "\n")
    ps1 = str(HERE / "ocr_json.ps1")
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            ps1,
            "-ListFile",
            list_path,
            "-OutFile",
            out_jsonl,
        ],
        check=False,
    )


    if result.returncode not in (0, 2):
        raise RuntimeError("Windows 日语 OCR 不可用，请安装日语 OCR 组件或切换漫画 OCR")
    records = C.load_ocr(cfg)
    for path in image_paths:
        name = Path(path).name
        if name not in records:
            raise RuntimeError(f"{name} 未生成识别记录")
        records[name].update(backend="winrt", source_stamp=book.stamp(cfg, name))
    book.save_ocr(cfg, records)


def recognize(cfg, pages, backend, resume=False, cpu=False, ai_cfg=None):
    imgs = [C.src_path(cfg, name) for name in pages]
    if backend == "mit":
        import ocr_mit
        asyncio.run(ocr_mit.run_ocr_batch(cfg, imgs, cfg["ocr_jsonl"], append=True,
                                         use_gpu=not cpu, skip_existing=resume))
    elif backend == "vlm":
        import ocr_vlm
        asyncio.run(ocr_vlm.run_ocr_vlm_batch(cfg, imgs, cfg["ocr_jsonl"], ai_cfg=ai_cfg or cfg.get("_ai_cfg"),
                                              use_gpu=not cpu, skip_existing=resume))
    elif backend == "winrt":
        if resume:
            records = C.load_ocr(cfg)
            imgs = [p for p in imgs if not (
                (rec := records.get(Path(p).name, {})).get("backend") == "winrt"
                and not rec.get("error") and rec.get("source_stamp") == book.stamp(cfg, Path(p).name))]
        if imgs:
            _run_winrt_ocr(cfg, imgs, cfg["ocr_jsonl"])
    else:
        raise ValueError(backend)


def render_batch(cfg, pages, target, backend, fmt=None, resume=False, cpu=False):
    trans = book.read_json(target)
    states = book.read_json(book.status_path(target))
    cfg = dict(cfg, _ocr_map=C.load_ocr(cfg))
    engine = R.build_inpaint_engine(cfg, backend, use_gpu=not cpu)
    effective = "lama" if engine is not None else "median"
    failures = []
    for name in pages:
        rec = cfg["_ocr_map"].get(name)
        entry = states.setdefault(name, {})
        values = book.lookup(trans, name)
        reason = book.issue(rec, cfg, name)
        if not reason and entry.get("state") == "error":
            reason = entry.get("message", "翻译失败")
        if not reason:
            blocks = C.blocks_of(rec, cfg)
            if entry.get("source_stamp") and entry["source_stamp"] != book.stamp(cfg, name):
                reason = "原图已变动，请重新翻译"
            elif entry.get("blocks") and entry["blocks"] != book.digest(blocks):
                reason = "识别记录已变动，请重新翻译"
            else:
                reason = book.check_blocks(blocks, values, entry.get("skipped", []))
        if not reason:
            path = Path(C.out_path(cfg, name, fmt=fmt))
            key = C.page_render_key(cfg,rec,blocks,values,effective,path.suffix,
                                    C.file_digest(C.src_path(cfg,name)))
            current = path.exists() and entry.get("output_stamp") == path.stat().st_mtime_ns
            if not (resume and current and entry.get("render_key") == key):
                warnings = []
                try:
                    R.render_page(cfg, name, values or {}, engine, effective, fmt, warnings)
                    entry.update(render_key=key, warnings=warnings, output_stamp=path.stat().st_mtime_ns, translated=book.digest(values))
                except Exception as exc:
                    reason = str(exc)
            if entry.get("warnings") or entry.get("review"):
                reason = reason or "；".join(entry.get("warnings") or ["视觉复核"])
        entry["render_error"] = reason
        book.write_json(book.status_path(target), states)
        if reason:
            failures.append(name)
            print(f"[待复核] {name} {reason}")
        else:
            print(f"[完成] {name} {effective}")
    return failures


def main():
    ap = argparse.ArgumentParser(description="Unified manga-cn translation pipeline", allow_abbrev=False)
    ap.add_argument("--config", default=None, help="path to config.json")
    ap.add_argument("--ai-config", default=str(ROOT / "ai" / "config.json"), help="path to ai/config.json")
    ap.add_argument("--pages", nargs="*", default=None, help="specific pages (e.g. 001 003 005)")
    ap.add_argument("--ocr", choices=["mit", "winrt", "vlm"], default=None, help="override ocr_backend")
    ap.add_argument("--inpaint", choices=["lama", "median"], default=None, help="override inpaint_backend")
    ap.add_argument("--format", choices=["png", "jpg", "webp"], default=None, help="override output_format")
    ap.add_argument("--mode", choices=["hybrid", "deepseek", "qwen_offline", "openvino"], default=None, help="AI translation mode")
    ap.add_argument("--translations", default=None, help="path to save/load translations.json")
    ap.add_argument("--skip-existing", action="store_true", help="resume without re-running completed pages")
    ap.add_argument("--skip-ocr", action="store_true", help="reuse existing ocr.jsonl")
    ap.add_argument("--skip-translate", action="store_true", help="reuse existing translations.json and only re-render")
    ap.add_argument("--vision-audit", action="store_true", help="audit 0-block/low-conf pages with local Qwen vision")
    ap.add_argument("--cpu", action="store_true", help="force CPU for OCR and LaMa inpainting")
    args = ap.parse_args()

    t_all = time.time()
    cfg = C.load_config(args.config)
    ai_cfg_path = args.ai_config if os.path.exists(args.ai_config) else str(ROOT / "ai" / "config.example.json")
    ai_cfg = T.load_ai_config(ai_cfg_path)

    ocr_backend = (args.ocr or cfg.get("ocr_backend", "mit")).lower()
    inpaint_backend = (args.inpaint or cfg.get("inpaint_backend", "lama")).lower()
    mode = T.cli_mode(ai_cfg, args.mode, skip_translate=args.skip_translate)

    pages = book.pages(cfg, args.pages)
    if not pages:
        raise SystemExit(f"No images found in {cfg['src_dir']}")

    trans_path = args.translations or os.path.join(
        os.path.dirname(os.path.abspath(cfg["ocr_jsonl"])), f"translations_{mode}.json"
    )

    print(
        f"=== manga-cn pipeline | pages={len(pages)} | ocr={ocr_backend} | "
        f"ai={mode} | inpaint={inpaint_backend} ==="
    )

    # 1. OCR
    if not args.skip_ocr:
        recognize(cfg, pages, ocr_backend, args.skip_existing, args.cpu, ai_cfg=ai_cfg)

    # 2. Translate
    if not args.skip_translate:
        audit_out = os.path.join(os.path.dirname(os.path.abspath(trans_path)), f"vision_audit_{mode}.json")
        T.translate_pages(
            cfg,
            ai_cfg,
            pages,
            trans_path,
            mode=mode,
            skip_existing=args.skip_existing,
            vision_audit=args.vision_audit,
            audit_out=audit_out,
        )

    # 3. Render
    failed = render_batch(cfg, pages, trans_path, inpaint_backend, args.format, args.skip_existing, args.cpu)
    print(f"共 {len(pages)} 页，待处理 {len(failed)} 页，耗时 {time.time()-t_all:.1f}s")
    if failed:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
