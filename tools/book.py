"""Shared page identity, book storage and crash-safe checkpoints."""
from __future__ import annotations
from pathlib import Path
import contextlib
import hashlib
import json
import os
import re
import tempfile

EXTS = {".jpg", ".jpeg", ".png", ".webp"}


@contextlib.contextmanager
def atomic_path(target):
    dest = Path(target)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=dest.suffix, prefix=".writing-")
    os.close(fd)
    try:
        yield Path(tmp)
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_json(target, value):
    with atomic_path(target) as tmp:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path):
    p = Path(path)
    if not p.exists():
        return {}
    obj = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError(f"需要 JSON 对象：{path}")
    return obj


def save_ocr(cfg, records):
    with atomic_path(cfg["ocr_jsonl"]) as tmp:
        with tmp.open("w", encoding="utf-8") as f:
            for name in sorted(records):
                f.write(json.dumps(records[name], ensure_ascii=False) + "\n")


def configure(cfg):
    src = Path(cfg["src_dir"]).resolve()
    base = Path(cfg["ocr_jsonl"]).parent
    # Legacy default paths were shared between all books. Keep user-defined paths.
    if cfg.get("isolate_books", True):
        key = hashlib.sha256(os.path.normcase(str(src)).encode()).hexdigest()[:16]
        base = base / "books" / key
        cfg["ocr_jsonl"] = str(base / "ocr.jsonl")
        cfg["mask_dir"] = str(base / "masks")
    cfg["book_dir"] = str(base)
    if (src / cfg["out_subdir"]).resolve() == src:
        raise ValueError("输出目录不能与原图目录相同")
    return cfg


def manifest(root):
    data = read_json(Path(root)/"manifest.json")
    if data and data.get("schema_version")!=1:
        raise ValueError("不支持的项目清单版本")
    return data or dict(schema_version=1,manifest_revision=0,pages=[])


def set_order(root,names):
    data = manifest(root)
    rows = {row["name"]:row for row in data["pages"]}
    data["pages"] = [rows.get(n,dict(name=n)) for n in names]
    data["manifest_revision"] += 1
    write_json(Path(root)/"manifest.json",data)
    return data


def pages(cfg, selected=None):
    src = Path(cfg["src_dir"])
    names = {}
    for p in src.iterdir():
        if p.is_file() and p.suffix.lower() in EXTS:
            key = p.stem.casefold()
            if key in names:
                raise ValueError(f"同名页面会覆盖输出，请先重命名：{names[key]}、{p.name}")
            names[key] = p.name
    if selected:
        return list(dict.fromkeys(resolve(cfg, n, names) for n in selected))
    ordered = sorted(names.values(), key=lambda n: [int(x) if x.isdecimal() else x.casefold()
                                                    for x in re.split(r"(\d+)", n)])
    if src.name=="images" and (src.parent/"manifest.json").is_file():
        rank = {p["name"]:i for i,p in enumerate(manifest(src.parent)["pages"])}
        ordered.sort(key=lambda n:rank.get(n,len(rank)))
    return ordered


def resolve(cfg, name, index=None):
    if not name or Path(name).name != name or name in (".", "..") or any(c in name for c in "/\\:"):
        raise ValueError(f"非法页面名称：{name}")
    path = Path(name)
    if index is None and path.suffix.lower() in EXTS and (Path(cfg["src_dir"]) / name).is_file():
        return name
    if index is None:
        index = {Path(n).stem.casefold(): n for n in pages(cfg)}
    key = path.stem if path.suffix.lower() in EXTS else name
    if key.casefold() not in index:
        raise FileNotFoundError(name)
    return index[key.casefold()]


def stamp(cfg, name):
    info = (Path(cfg["src_dir"]) / name).stat()
    return [info.st_size, info.st_mtime_ns]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def translation_path(cfg, mode):
    return str(Path(cfg["book_dir"]) / f"translations_{mode}.json")


def status_path(target):
    return Path(target).with_suffix(".status.json")


def lookup(data, name):
    return data.get(name, data.get(Path(name).stem))


def assign(data, name, values):
    data.pop(Path(name).stem, None)
    data[name] = values


def check_blocks(blocks, zh, skipped=()):
    expected = set(range(len(blocks)))
    done = {int(k) for k, v in (zh or {}).items() if str(k).isdigit() and isinstance(v, str) and v.strip()}
    missing = sorted(expected - done - set(skipped))
    if done - expected:
        return "译文块号越界"
    if missing:
        return "缺译文：" + ", ".join(str(i + 1) for i in missing)
    return ""


def issue(rec, cfg, name):
    if rec is None:
        return "缺少识别记录"
    if rec.get("error"):
        return "识别失败：" + str(rec["error"])
    if rec.get("source_stamp") and rec["source_stamp"] != stamp(cfg, name):
        return "原图已更新，请重新识别"
    return ""
