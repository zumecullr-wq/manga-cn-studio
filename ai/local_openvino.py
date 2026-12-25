"""Optional OpenVINO GenAI backend. Only trusted local model files, no HTTP service."""
from collections import deque
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time


class LocalModelError(RuntimeError):
    pass


PREFIX = "OVJSON:"
ROOT = Path(__file__).resolve().parents[1]


def emit(message):
    print(PREFIX + json.dumps(message), flush=True)


def model_paths(settings, *, default_python=None):
    directory = str(settings.get("model_dir") or "").strip()
    executable = settings.get("python") or default_python
    if not directory or not executable:
        return None
    python = ROOT / executable
    model = ROOT / directory
    if python.is_file() and (model/"openvino_model.xml").is_file():
        # Resolving an interpreter symlink can bypass its virtual environment.
        return python.absolute(), model.resolve()
    return None


def format_prompt(tok, data):
    messages = [{"role":"system","content":data["system"]},
                {"role":"user","content":data["user"]}]
    try:
        return tok.apply_chat_template(messages, add_generation_prompt=True,
                                       extra_context={"enable_thinking":False})
    except (TypeError, ValueError, RuntimeError):
        return tok.apply_chat_template(messages, add_generation_prompt=True)


def generation_options(temperature=0, seed=42):
    """Greedy on the first pass. Retry with bounded, reproducible sampling."""
    temp = float(temperature)
    if not math.isfinite(temp) or not 0 <= temp <= 1:
        raise ValueError("OpenVINO 温度须在 0 到 1 之间")
    if temp == 0:
        return dict(do_sample=False)
    return dict(do_sample=True, temperature=temp, top_k=20, top_p=0.9, rng_seed=int(seed))


def run(model, device):
    import openvino_genai as genai
    start = time.perf_counter()
    pipe = genai.LLMPipeline(model, device)
    tok = pipe.get_tokenizer()
    emit(dict(ready=True, seconds=time.perf_counter()-start))
    for raw in sys.stdin:
        try:
            data = json.loads(raw)
            prompt = format_prompt(tok, data)
            options = generation_options(data["temperature"], data["seed"])
            t = time.perf_counter()
            output = pipe.generate(prompt, max_new_tokens=data["limit"], **options,
                                   repetition_penalty=1.02, apply_chat_template=False)
            response = dict(text=str(output).strip(), seconds=time.perf_counter()-t,
                            sampling=options.get("temperature", 0))
        except Exception as e:
            response = dict(error=str(e)[:500])
        emit(response)


class LocalModel:
    def __init__(self, settings):
        self.settings = settings
        self.process = None
        self.stderr_tail = deque(maxlen=10)
        self.load_seconds = 0
        self.calls = []
        self.sampling = []

    def start(self):
        if self.process is not None:
            return
        cfg = self.settings
        # Explicit runs may use this interpreter. Auto-selection requires configured paths.
        paths = model_paths(cfg, default_python=sys.executable)
        device = cfg.get("device","GPU")
        if not paths or device not in ("CPU","GPU","NPU"):
            raise LocalModelError("请先配置本机 OpenVINO Python、模型目录和设备")
        python, model = paths
        self.stderr_tail.clear()
        responses = queue.Queue()
        self.responses = responses
        env = {k:v for k,v in os.environ.items() if k not in ("DEEPSEEK_API_KEY","OPENAI_API_KEY")}
        env.update(HF_HUB_OFFLINE="1", OPENVINO_TELEMETRY_DISABLED="1")
        try:
            p = subprocess.Popen([str(python),"-I","-B","-X","utf8","-u",str(Path(__file__).resolve()),
                                  str(model.resolve()),device], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, encoding="utf8", errors="replace",
                                 env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except OSError as exc:
            raise LocalModelError("OpenVINO Python 启动失败") from exc
        self.process = p

        def drain_errors():
            for line in p.stderr:
                if line.strip():
                    self.stderr_tail.append(line.strip()[-400:])

        def listen():
            try:
                for line in p.stdout:
                    if not line.startswith(PREFIX):
                        continue
                    try:
                        message = json.loads(line[len(PREFIX):])
                    except json.JSONDecodeError:
                        continue
                    if isinstance(message,dict) and ("error" in message or
                            ("seconds" in message and (message.get("ready") or
                             {"text","sampling"} <= message.keys()))):
                        responses.put(message)
            finally:
                responses.put({"error":"OpenVINO 子进程已退出，请检查运行库、设备和可用内存"})

        self.error_reader = threading.Thread(target=drain_errors,daemon=True)
        self.error_reader.start()
        self.reader = threading.Thread(target=listen,daemon=True)
        self.reader.start()
        result = self.receive()
        self.load_seconds = result["seconds"]

    def failure(self, message):
        self.close()
        tail = "\n".join(self.stderr_tail)[-1800:]
        return LocalModelError(str(message) + ("\nstderr:\n"+tail if tail else ""))

    def receive(self):
        try:
            result = self.responses.get(timeout=int(self.settings.get("timeout",180)))
        except queue.Empty:
            raise self.failure("OpenVINO 推理超时，请检查设备负载或切换 CPU") from None
        if "error" in result:
            raise self.failure(result["error"])
        return result

    def chat(self, system, user, temperature=0):
        self.start()
        req = dict(system=system, user=user, limit=int(self.settings.get("max_new_tokens",1024)),
                   temperature=temperature, seed=int(self.settings.get("seed",42)))
        try:
            self.process.stdin.write(json.dumps(req)+"\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as e:
            raise self.failure("本地模型连接已关闭") from e
        result = self.receive()
        self.calls.append(result["seconds"])
        self.sampling.append(result["sampling"])
        return result["text"], 0

    def close(self):
        p = self.process
        if p is None:
            return
        self.process = None
        try:
            p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            p.wait(timeout=4)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        self.reader.join(timeout=2)
        self.error_reader.join(timeout=2)
        p.stdout.close()
        p.stderr.close()

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()


if __name__ == "__main__":
    try:
        run(*sys.argv[1:])
    except Exception as e:
        emit({"error":str(e)[:500]})
        sys.exit(1)
