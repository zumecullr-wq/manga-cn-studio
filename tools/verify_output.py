"""Validate real page names, decoded images, OCR and translation coverage."""
from pathlib import Path
import argparse
from PIL import Image
import book
import common as C


def verify(cfg, target=None, fmt=None):
    records = C.load_ocr(cfg)
    data = book.read_json(target) if target else {}
    states = book.read_json(book.status_path(target)) if target else {}
    names = book.pages(cfg)
    errors = {}
    def report(name, message):
        errors.setdefault(name, []).append(message)
    if not names:
        report("目录", "没有源图")
    present = {int(Path(n).stem) for n in names if Path(n).stem.isdigit()}
    for lo, hi in cfg.get("ranges", []):
        for i in range(lo, hi+1):
            if i not in present:
                report(str(i), "缺少原图")
    for n in names:
        try:
            with Image.open(C.src_path(cfg, n)) as src, Image.open(C.out_path(cfg, n, fmt)) as out:
                src.load()
                out.load()
                if src.size != out.size:
                    report(n, "尺寸不匹配")
        except (OSError, ValueError) as e:
            report(n, str(e))
        if target:
            entry = states.get(n, {})
            rec = records.get(n)
            issue = book.issue(rec, cfg, n)
            if not issue:
                blocks = C.blocks_of(rec, cfg)
                issue = book.check_blocks(blocks, book.lookup(data, n), entry.get("skipped", []))
                if entry.get("blocks") and entry["blocks"] != book.digest(blocks):
                    issue = "识别记录已变动"
            if entry.get("translated") and entry["translated"] != book.digest(book.lookup(data, n)):
                issue = "译文已变更，请重新渲染"
            if entry.get("source_stamp") and entry["source_stamp"] != book.stamp(cfg,n):
                issue = "原图已变更"
            if issue or entry.get("render_error") or entry.get("state") == "error":
                report(n, issue or entry.get("render_error") or "翻译失败")
    return errors


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--format", choices=["png", "jpg", "webp"])
    ap.add_argument("--translations")
    ap.add_argument("--mode", default="hybrid", choices=["hybrid", "deepseek", "qwen_offline"])
    args = ap.parse_args()
    cfg = C.load_config(args.config)
    target = args.translations or book.translation_path(cfg, args.mode)
    if not args.translations and not Path(target).exists():
        print("仅检查图像，如需核对翻译请指定 --translations 或 --mode")
        target = None
    errors = verify(cfg, target, args.format)
    for name, reasons in errors.items():
        print(name, *reasons)
    print(f"检查 {len(book.pages(cfg))} 页，有 {len(errors)} 项待处理")
    raise SystemExit(2 if errors else 0)
