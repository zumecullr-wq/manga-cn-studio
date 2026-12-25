"""Run only from the extracted distribution, with an isolated local Python."""
from pathlib import Path
import argparse
import os
import sys
import traceback

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime"
ASSETS = (
    "models/detection/detect-20241225.ckpt", "models/ocr/ocr_ar_48px.ckpt",
    "models/ocr/alphabet-all-v7.txt", "models/inpainting/lama_large_512px.ckpt",
    "fonts/NotoSansSC-Regular.otf", "fonts/NotoSansSC-Medium.otf",
    "fonts/NotoSansSC-Bold.otf", "web/index.html", "web/app.js", "web/style.css",
    "web/api.js", "web/canvas.js", "web/editor.js", "web/modals.js",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root_resolved = ROOT.resolve()
    runtime_resolved = RUNTIME.resolve()
    if not sys.flags.isolated or Path(sys.executable).resolve().parent != runtime_resolved:
        raise RuntimeError("请双击解压目录内的 Start-Studio.cmd 启动。")
    if any(not Path(p).resolve().is_relative_to(root_resolved) for p in sys.path):
        raise RuntimeError("运行环境路径异常，请重新完整解压。")
    os.chdir(ROOT)
    missing = [s for s in ASSETS if not (ROOT / s).is_file()]
    if missing:
        raise FileNotFoundError("请完整解压，缺少以下文件\n" + "\n".join(missing))
    import studio
    if args.check:
        import importlib
        import importlib.metadata
        print(sys.executable, sys.version)
        for line in (ROOT / "requirements-tested.txt").read_text("ascii").splitlines():
            name, version = line.split("==", 1)
            if importlib.metadata.version(name) != version:
                raise RuntimeError(f"依赖版本有误，{name} 应为 {version}")
        for name in ("PIL", "numpy", "cv2", "torch", "torchvision", "freetype", "dotenv", "scipy", "skimage"):
            module = importlib.import_module(name)
            if not Path(module.__file__).resolve().is_relative_to(RUNTIME):
                raise RuntimeError(f"{name} 加载路径不在软件包内")
        print("运行环境及资源检查通过。")
        return
    try:
        studio.serve(args.port, args.no_browser)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception:
        traceback.print_exc()
        print("请把整个文件夹解压到可写的短路径，并查看 README.md。")
        sys.exit(1)
