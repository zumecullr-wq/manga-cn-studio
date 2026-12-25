"""Build from the validated CPython 3.12 x64 environment, without its venv paths."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import stat
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
RELEASE = ROOT / "dist" / "Manga-CN-Studio-Win64.zip"
TOP = "Manga-CN"
APP_DIRS = ("models", "fonts", "vendor", "tools", "ai", "examples", "tests", "web", "docs")
APP_FILES = ("studio.py", "LICENSE", "requirements.txt", "requirements-tested.txt",
             "requirements-gpu.txt", "config.example.json", ".env.example")
LAUNCH_FILES = ("Start-Studio.cmd", "launch.py", "README.md", "使用说明.md")
WEB_FILES = ("web/index.html", "web/style.css", "web/app.js", "web/api.js",
             "web/canvas.js", "web/editor.js", "web/modals.js")
PRIVATE_DIRS = {"data", "workspace", "dist", "tmp", "verification", "comparison", "thumbs"}
RUNTIME_FILES = ("python.exe", "python312.dll", "python3.dll", "LICENSE.txt",
                 "vcruntime140.dll", "vcruntime140_1.dll")
CRT_FILES = ("msvcp140.dll", "msvcp140_atomic_wait.dll", "vcruntime140_threads.dll")


def _check_link(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"拒绝链接或重解析点：{path.name}")


def _check_path(path):
    # Check parents before resolving so a junction cannot disappear via resolve().
    for parent in (*reversed(path.parents), path):
        try:
            _check_link(parent)
        except FileNotFoundError:
            break
    return path


def cache_path(variant="standard"):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", variant):
        raise ValueError("变体名须为 1–48 位小写字母、数字、下划线或短横线，首位须为字母或数字")
    return ROOT / "dist" / f"portable-runtime-{variant}.zip"


def output_path(out=None, variant="standard"):
    cache = cache_path(variant)
    path = ROOT / out if out is not None else RELEASE
    if ".." in path.parts or path.suffix.casefold() != ".zip" or ":" in str(path)[len(path.drive):]:
        raise ValueError("输出必须是无越界路径的 .zip 文件")
    _check_path(path)
    resolved = path.resolve()
    if (resolved == cache.resolve() or
            (resolved.parent == cache.parent.resolve() and
             re.fullmatch(r"portable-runtime(?:-.*)?\.zip", resolved.name, re.I))):
        raise ValueError("输出路径与运行时缓存冲突")
    sources = [ROOT / d for d in (*APP_DIRS, "portable", ".git", ".venv")]
    sources.extend([Path(sys.prefix)/"Lib", Path(sys.base_prefix)/"Lib", Path(sys.base_prefix)/"DLLs"])
    if any(resolved.is_relative_to(src.resolve()) for src in sources):
        raise ValueError("输出不能位于待收集目录内")
    if resolved.is_dir():
        raise ValueError("输出必须是文件")
    return resolved


@contextmanager
def _staging(target):
    _check_path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as stream:
        tmp = Path(stream.name)
    try:
        yield tmp
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def runtime_signature(variant):
    lock = _check_path(ROOT / "requirements-tested.txt")
    return {"schema": 1, "variant": variant, "python": platform.python_version(),
            "platform": sys.platform, "machine": platform.machine().lower(),
            "requirements_sha256": _sha256(lock)}


def _parts(name):
    parts = name.split("/")
    if (parts[0] != TOP or len(parts) < 2 or "\\" in name or ":" in name
            or any(not part or part.endswith((" ", ".")) or "\x00" in part for part in parts)):
        raise RuntimeError("ZIP 条目路径非法或越界")
    return tuple(part.casefold() for part in parts[1:])


def _excluded(parts):
    # Scope the policy to the destination. In particular, pkgs/cv2/data is required.
    if any(p in {".git", ".venv", "__pycache__", "workspace", "thumbs"}
           or p == ".env" or (p.startswith(".env.") and p != ".env.example") for p in parts):
        return True
    if parts[-1].endswith((".pyc", ".pyo", ".log", ".bak", ".whl", ".part")):
        return True
    if parts[0] == "runtime":
        return False
    return (any(p in PRIVATE_DIRS for p in parts)
            or parts[-1] in {"config.json", "glossary.json", "glossary_runtime.json", "translation_memory.json"}
            or parts[-1].endswith((".key", ".pem", ".jsonl")))


def _walk(source):
    for path in sorted(source.iterdir()):
        _check_link(path)
        yield path


def add_dir(z, source, target, skip=()):
    skip = {item.casefold() for item in skip}

    def visit(directory, prefix):
        for path in _walk(directory):
            name = f"{prefix}/{path.name}"
            if path.relative_to(source).as_posix().casefold() in skip or _excluded(_parts(name)):
                continue
            if path.is_dir():
                visit(path, name)
            elif path.is_file():
                z.write(path, name)
            else:
                raise ValueError("拒绝非普通文件")

    visit(_check_path(Path(source)), target)


def _audit_members(z, *, runtime_only=False):
    allowed = {s.casefold() for s in (*APP_FILES, *LAUNCH_FILES)}
    seen = set()
    if not z.filelist:
        raise RuntimeError("压缩包为空")
    for info in z.infolist():
        parts = _parts(info.orig_filename)
        if parts in seen:
            raise RuntimeError("ZIP 存在忽略大小写后的重复条目")
        seen.add(parts)
        if stat.S_ISLNK(info.external_attr >> 16) or info.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError("ZIP 包含链接或重解析点")
        if _excluded(parts):
            raise RuntimeError("ZIP 包含隐私或运行态文件")
        if parts[0] == "runtime":
            if len(parts) < 2:
                raise RuntimeError("运行时路径错误")
        elif runtime_only or not ((len(parts) == 1 and parts[0] in allowed)
                                  or (len(parts) > 1 and parts[0] in APP_DIRS)):
            raise RuntimeError("ZIP 包含白名单外条目")


def audit_zip(path, *, runtime_only=False):
    path = _check_path(Path(path))
    try:
        with zipfile.ZipFile(path) as z:
            _audit_members(z, runtime_only=runtime_only)
            if z.testzip() is not None:
                raise RuntimeError("ZIP CRC 校验失败")
            if not runtime_only:
                missing = [f for f in WEB_FILES if f"{TOP}/{f}" not in z.NameToInfo]
                if missing:
                    raise RuntimeError("便携包缺少前端文件 " + ", ".join(missing))
            count = len(z.filelist)
            size = sum(i.file_size for i in z.infolist())
    except zipfile.BadZipFile as exc:
        raise RuntimeError("ZIP 格式或 CRC 校验失败") from exc
    return dict(files=count, uncompressed_bytes=size, zip_bytes=path.stat().st_size,
                sha256=_sha256(path))


def _write_runtime(z, base, packages, crt):
    dst = TOP + "/runtime"
    for directory, files in ((base, RUNTIME_FILES), (crt, CRT_FILES)):
        for name in files:
            z.write(_check_path(directory/name), f"{dst}/{name}")
    z.writestr(dst+"/python312._pth", ".\nDLLs\nLib\npkgs\n..\n..\\tools\n")
    for p in _walk(_check_path(base/"DLLs")):
        if p.suffix in {".dll",".pyd"} and not p.name.startswith(("_test","_ctypes_test","_tkinter","tcl","tk86")):
            z.write(p,dst+"/DLLs/"+p.name)
    add_dir(z,base/"Lib",dst+"/Lib",{"site-packages","ensurepip","venv","turtledemo","tkinter",
                                    "idlelib","test","sitecustomize.py","usercustomize.py"})
    skip = {"pip","torch/include","torch/share","torch/lib/cmake","distutils-precedence.pth"}
    skip.update(p.name for p in packages.glob("pip-*.dist-info"))
    add_dir(z,packages,dst+"/pkgs",skip)


def build_runtime(crt, variant="standard"):
    cache = cache_path(variant)
    if sys.version_info[:2] != (3,12) or platform.machine().lower() != "amd64":
        raise RuntimeError("Run from the validated Windows x64 CPython 3.12 venv")
    base = Path(sys.base_prefix)
    packages = Path(sys.prefix)/"Lib"/"site-packages"
    if sys.prefix == sys.base_prefix or not (packages/"torch").is_dir():
        raise RuntimeError("Build only from the project's dedicated venv")
    signature = runtime_signature(variant)
    with _staging(cache) as tmp:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            _write_runtime(z, base, packages, Path(crt))
            # The ZIP comment travels atomically with the cache it describes.
            z.comment = json.dumps(signature, sort_keys=True).encode("ascii")
        report = audit_zip(tmp, runtime_only=True)
    print("Runtime CRC OK", cache, report, flush=True)
    return cache


def _check_cache(z, variant):
    if z.comment != json.dumps(runtime_signature(variant), sort_keys=True).encode("ascii"):
        raise RuntimeError("运行时缓存签名不匹配，请用对应 --variant 和 --runtime 重新生成")
    _audit_members(z, runtime_only=True)


def _write_app(z):
    for folder in APP_DIRS:
        add_dir(z, ROOT/folder, f"{TOP}/{folder}")
    for name in APP_FILES:
        z.write(_check_path(ROOT/name), f"{TOP}/{name}")
    for name in LAUNCH_FILES:
        source = _check_path(ROOT/"portable"/name)
        if name.endswith(".md"):
            z.writestr(f"{TOP}/{name}", source.read_text("utf8").replace("](../", "]("))
        else:
            z.write(source, f"{TOP}/{name}")


def release(out=None, variant="standard"):
    target = output_path(out, variant)
    cache = _check_path(cache_path(variant))
    with zipfile.ZipFile(cache) as z:
        _check_cache(z, variant)
    import prepare_assets
    for folder in (*APP_DIRS, "portable"):
        _check_path(ROOT/folder)
    for name in ("assets.json", "engine-source.zip"):
        _check_path(ROOT/"portable"/name)
    prepare_assets.prepare(None)
    with _staging(target) as tmp:
        shutil.copyfile(cache, tmp)
        with zipfile.ZipFile(tmp, "a", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            _check_cache(z, variant)
            _write_app(z)
        report = audit_zip(tmp)
    print("CRC OK", target, report, flush=True)
    return target


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime",type=Path,help="directory containing the Microsoft x64 VC14 runtime")
    ap.add_argument("--release",action="store_true")
    ap.add_argument("--out",type=Path,help="release ZIP path, relative to repository root")
    ap.add_argument("--variant",default="standard",help="runtime cache variant (default: standard)")
    args=ap.parse_args()
    if args.release or args.out is not None:
        output_path(args.out, args.variant)
    if args.runtime:
        build_runtime(args.runtime, args.variant)
    if args.release:
        release(args.out, args.variant)


if __name__=="__main__":
    main()
