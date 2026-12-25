# 翻译模块与自定义翻译器配置指南

本版的批量翻译入口是 `ai/translate_batch.py`，网页工作台与命令行共用它。默认参数来自代码内默认配置；如需切换模型或接入其他翻译服务，请将 [config.example.json](config.example.json) 复制为同目录的 `ai/config.json` 后编辑并重启工作台。密钥请仅放在项目根目录 `.env` 或系统环境变量中，切勿写入 JSON 或提交到 Git。

---

## 一、如何选择翻译模式

| 模式标识 | 工作台名称 | 适用场景与默认行为 |
| --- | --- | --- |
| `qwen_offline` | 本地 Qwen · Ollama | **默认离线模式**（未配置 OpenVINO 时自动选中）。调用本机 `http://127.0.0.1:11434` 的 Ollama，默认模型 `qwen3.5:4b`。 |
| `openvino` | 本地 Qwen · OpenVINO | 配置的独立 Python 与模型目录中的 `openvino_model.xml` 均存在时自动优先选中。详见[本地模型配置与实测](../docs/local-translation.md)。 |
| `deepseek` | 云端 API（默认 DeepSeek / OpenAI 兼容） | 显式选择并确认后调用云端接口。默认连接 DeepSeek，底层兼容任意 **OpenAI Chat Completions JSON** 接口。 |
| `hybrid` | 混合 · 云端优先 | 有云端密钥时优先走云端 API，单页输出格式或目标语言比例异常时自动回退本地 Ollama；鉴权或余额报错立即停止。 |

- **命令行防误上云**：CLI 默认仅跑 `qwen_offline`（或配置中的 `openvino`）。即使 `ai/config.json` 将 `mode` 改为云端，执行命令行翻译时仍须显式传入 `--mode deepseek` 或 `--mode hybrid` 才允许发送请求；仅重绘已有译文时无需确认。
- **词表与翻译记忆**：`ai/glossary.json` 为可选公共术语表（`glossary.example.json` 仅作格式参考）；每本漫画独立的角色、称呼、译风与前 0–5 页上下文保存在项目目录的 `translation_memory.json`，详见[翻译记忆说明](../docs/translation-memory.md)。
- **手动交换 JSON**：`build_request.py` 与 `merge_response.py` 可用于将待译文本导出给外部工具后再按页合并，合并后请重新渲染并校对。

---

## 二、切换本地 Ollama 模型

复制 `ai/config.example.json` 为 `ai/config.json`，修改 `qwen_local` 段中的 `model`（需先用 `ollama pull <模型名>` 拉取）：

```json
"qwen_local": {
  "model": "qwen3.5:4b",
  "endpoint": "http://127.0.0.1:11434",
  "models_dir": "",
  "temperature": 0.2,
  "num_ctx": 8192,
  "chunk_size": 6
}
```

- 默认仅允许连接本机回环地址（`127.0.0.1` / `localhost` / `::1`），确保 `qwen_offline` 严格离线。

---

## 三、切换或接入自定义云端翻译器（OpenAI 兼容接口）

云端通道底层通过 `call_openai_compat()` 发送标准 **OpenAI Chat Completions** 请求（自动在 `endpoint` 后拼接 `/chat/completions`，并启用 `response_format: {"type": "json_object"}`）。**因此并不限于 DeepSeek**，任何支持该协议的云端平台或自建本地推理服务都可以直接接入。

操作只需 3 步：
1. 复制项目根目录的 `.env.example` 为 `.env`，写入对应密钥变量；
2. 复制 `ai/config.example.json` 为 `ai/config.json`，修改 `deepseek` 段中的 `endpoint`、`model`、`api_key_env`；
3. 重启工作台，在翻译弹窗中选择 **云端 API（默认 DeepSeek / OpenAI 兼容）**（弹窗确认页会显示实际发送的目标域名，方便核对）。

### 示例 1：默认 DeepSeek API

`.env`：
```env
DEEPSEEK_API_KEY=sk-你的DeepSeek密钥
```

`ai/config.json`（默认配置，无需修改 `endpoint`）：
```json
"deepseek": {
  "model": "deepseek-chat",
  "endpoint": "https://api.deepseek.com",
  "api_key_env": "DEEPSEEK_API_KEY",
  "temperature": 0.25,
  "max_output_tokens": 4096,
  "chunk_size": 24
}
```

### 示例 2：接入 OpenAI / OpenRouter / 硅基流动 / 阿里百炼等兼容服务

`.env`：
```env
CUSTOM_LLM_API_KEY=sk-你的第三方平台密钥
```

`ai/config.json`（以 OpenAI 兼容接口为例，按所用平台填写 Base URL 与模型名）：
```json
"deepseek": {
  "model": "gpt-4o-mini",
  "endpoint": "https://api.openai.com/v1",
  "api_key_env": "CUSTOM_LLM_API_KEY",
  "temperature": 0.25,
  "max_output_tokens": 4096,
  "chunk_size": 24
}
```

> 常见兼容地址示例（实际模型名与是否支持 `json_object` 请以各平台文档为准）：
> - OpenAI：`https://api.openai.com/v1`
> - OpenRouter：`https://openrouter.ai/api/v1`
> - 硅基流动：`https://api.siliconflow.cn/v1`
> - 阿里百炼（兼容模式）：`https://dashscope.aliyuncs.com/compatible-mode/v1`

### 示例 3：接入自建 SakuraLLM / llama.cpp / vLLM（OpenAI 兼容接口）

若本机或局域网运行了兼容 `/v1/chat/completions` 的自建服务，可将 `endpoint` 指向服务地址，`api_key_env` 填一个占位环境变量（在 `.env` 中设为任意非空值如 `LOCAL_API_KEY=local`）：

```json
"deepseek": {
  "model": "sakura-14b-qwen2.5-v1.0",
  "endpoint": "http://127.0.0.1:8080/v1",
  "api_key_env": "LOCAL_API_KEY",
  "temperature": 0.2,
  "max_output_tokens": 2048,
  "chunk_size": 12
}
```

---

## 四、VLM 手写体 OCR 配置（`vlm_ocr`）

针对作者手写体、连笔同人本或艺术字导致传统 48px OCR 漏列/错字的情况，工作台与命令行支持 **`vlm`（视觉大模型 OCR · 手写体专用）** 模式（CLI 参数 `--ocr vlm`）：
- 自动复用内置检测模型定位文字，并将白底气泡扩展合并至完整手写多列区域、同步补全擦字掩膜，同时尝试发现遗漏的封闭白气泡；
- **默认 100% 离线**：直接复用本机 Ollama 视觉模型（`qwen_local.model`，默认 `qwen3.5:4b`），无需额外配置即可使用；
- **可选云端高精 VLM**：若需更高手写体精度，可在 `ai/config.json` 的 `vlm_ocr` 段切为任意 OpenAI 兼容视觉接口（如 GPT-4o / Qwen-VL / Gemini）：

```json
"vlm_ocr": {
  "provider": "openai_compat",
  "model": "qwen-vl-max",
  "endpoint": "https://dashscope.aliyuncs.com/compatible-mode/v1",
  "api_key_env": "VLM_OCR_API_KEY",
  "max_side": 768,
  "num_predict": 160,
  "timeout": 45
}
```

---

## 五、开发者：新增独立的非 OpenAI 兼容翻译后端

如需接入不兼容 OpenAI `chat/completions` 协议的自定义翻译器，可按以下 3 处扩展：
1. 在 `ai/translate_batch.py` 中新增 provider 调用函数（接收 `system_prompt, user_prompt, temperature` 并返回 `(raw_text, token_count)`），并在 `DEFAULT_AI` 与 `translate_pages()` 中注册新模式名；
2. 在 `studio.py` 的 `_process()` 和 `tools/revision_plan.py` 中放行新模式名及发往远端前的域名展示；
3. 在 `web/modals.js` 的 `engineLabels` 与 `engines` 列表中加入对应的下拉项，并补充 `tests/test_studio_web.cjs` 与 `tests/test_offline_config.py` 用例。
