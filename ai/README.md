# 翻译模块

本版的批量入口是 `translate_batch.py`，工作台和命令行共用它。默认参数来自代码中的默认配置。需要修改时复制 `config.example.json` 为 `config.json`。请在项目根目录的 `.env` 或进程环境中提供密钥，避免写入 JSON 和日志。

- 工作台默认使用本机 Ollama。仅当配置的 Python 和模型目录中的 `openvino_model.xml` 均存在时，才优先选择 OpenVINO。相对路径从项目根目录算起。详见[本地模型设置与实测](../docs/local-translation.md)。
- 命令行默认使用 `qwen_offline`，也可在配置中指定 `openvino`。即使旧配置选择了云端服务，执行翻译时仍需显式传入 `--mode deepseek` 或 `--mode hybrid` 才允许上云。仅重绘已有译文时无需确认。
- `glossary.json` 为可选公共术语表，`glossary.example.json` 只作格式参考。项目专属角色、术语、风格与前文范围存于书本目录的 `translation_memory.json`。兼容读取旧词表。详见[翻译记忆](../docs/translation-memory.md)。初次自动翻译的名称可能有误，请抽查。
- `build_request.py` 和 `merge_response.py` 用于手动交换 JSON。按页合并后请重新渲染和校对。
- [主说明](../README.md) 包含模型准备、数据发送范围及测试结果。
