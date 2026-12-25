"""Read-only local preflight. Never display secrets or call a cloud endpoint."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT / "ai"))
import translate_batch as T


def inspect_openvino(settings):
    paths = T.OV.model_paths(settings)
    if not paths:
        return "未配置或 Python、模型文件缺失"
    python, _ = paths
    try:
        result = subprocess.run(
            [str(python), "-I", "-B", "-c", "import openvino_genai"],
            timeout=12, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "openvino_genai 导入检查超时"
    except OSError:
        return "无法启动配置的 Python"
    return "openvino_genai 可导入" if result.returncode == 0 else "无法导入 openvino_genai，请检查配置的 Python 环境"


def inspect_env(ai):
    T._load_env_keys(ai,{})
    deps = ["torch","torchvision","cv2","einops","networkx","shapely","pyclipper","py3langid",
            "requests","skimage","pydantic","omegaconf","colorama","tqdm"]
    absent = [d for d in deps if importlib.util.find_spec(d) is None]
    assets = ["models/ocr/alphabet-all-v7.txt","models/ocr/ocr_ar_48px.ckpt",
              "models/detection/detect-20241225.ckpt","models/inpainting/lama_large_512px.ckpt",
              "fonts/NotoSansSC-Regular.otf","fonts/NotoSansSC-Medium.otf","fonts/NotoSansSC-Bold.otf"]
    missing = [a for a in assets if not (ROOT/a).is_file()]
    device = "未安装"
    if not absent:
        try:
            import torch
            device = torch.cuda.get_device_name() if torch.cuda.is_available() else "CPU"
        except Exception as exc:
            device = str(exc)
    winrt = False
    if sys.platform=="win32":
        try:
            langs = subprocess.check_output(["powershell.exe","-NoProfile","-Command",
                "[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]::AvailableRecognizerLanguages.LanguageTag"],
                timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
            winrt = b"ja" in langs.lower()
        except (subprocess.SubprocessError,OSError):
            pass
    endpoint = ai["qwen_local"]["endpoint"]
    model = ai["qwen_local"]["model"]
    local = "未检测到本地服务"
    if urlsplit(endpoint).hostname in ("127.0.0.1","localhost","::1"):
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(endpoint.rstrip("/")+"/api/tags",timeout=1) as res:
                installed = [m["name"] for m in json.load(res)["models"]]
            local = "已就绪" if model in installed else "缺少模型"
        except Exception:
            pass
    ov = ai.get("openvino",{})
    return {"OpenVINO · "+ov.get("device","GPU"):inspect_openvino(ov),
            "Python":sys.version.split()[0], "计算设备":device, "漫画识别依赖":"缺少 "+", ".join(absent) if absent else "已安装",
            "模型与字体":"缺少 "+", ".join(missing) if missing else "文件齐全", "Windows 日语 OCR":"已安装" if winrt else "未检测到",
            "Ollama · "+model:local, "DeepSeek 密钥":"已配置" if os.getenv(ai["deepseek"]["api_key_env"]) else "未配置"}


if __name__=="__main__":
    print(json.dumps(inspect_env(T.load_ai_config(str(ROOT/"ai"/"config.json"))),ensure_ascii=False,indent=2))
