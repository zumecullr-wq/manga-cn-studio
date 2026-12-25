"""Prepare the private P1 build offline, only importing explicitly listed files."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parent


def check(path, expected):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(f"文件版本不符，未覆盖 {path.name}")


def prepare(source=None):
    cfg = json.loads((ROOT/"portable/assets.json").read_text("utf8"))
    engine = ROOT/"portable/engine-source.zip"
    check(engine, cfg["engine"])
    root_resolved = ROOT.resolve()
    allowed_dirs = {
        (root_resolved / "fonts"),
        (root_resolved / "models/detection"),
        (root_resolved / "models/ocr"),
        (root_resolved / "models/inpainting"),
    }
    todo = []
    for name, sha in cfg["assets"].items():
        dest = ROOT / name
        if dest.resolve().parent not in allowed_dirs:
            raise ValueError(name)
        if dest.exists():
            check(dest, sha)
        elif source:
            check(source / name, sha)
            todo.append((source / name, dest))
        else:
            raise FileNotFoundError(f"缺少 {name}，请先按 README 准备本地资源")
    vendor_pkg = (root_resolved / "vendor/manga_translator")
    with zipfile.ZipFile(engine) as z:
        pending = []
        for file in z.namelist():
            dest = ROOT/"vendor"/file
            if dest.suffix != ".py" or not dest.resolve().is_relative_to(vendor_pkg):
                raise ValueError(file)
            raw = z.read(file)
            if dest.exists():
                if dest.read_bytes() != raw:
                    raise ValueError(f"保留已有文件，请先核对本地改动 {file}")
            else:
                pending.append((dest, raw))
    for src, dest in todo:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with src.open("rb") as f, dest.open("xb") as g:
            shutil.copyfileobj(f, g)
    for dest, raw in pending:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as g:
            g.write(raw)
    print("资源校验通过，已准备漫画识别和 LaMa 引擎。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?", help="已解压的 P1 便携版根目录")
    prepare(parser.parse_args().source)
