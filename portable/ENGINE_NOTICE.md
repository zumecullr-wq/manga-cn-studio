# 漫画识别与修补引擎来源

Manga CN Studio 于 2026-12-25 整理这份精简引擎的发布说明。上游为 [zyddnys/manga-image-translator](https://github.com/zyddnys/manga-image-translator)，采用 [GNU GPL v3.0](../LICENSE)。原始贡献者及代码内各自的许可声明继续有效。压缩包随既有 Portable 工程提供，上游精确提交与各次修改日期尚待原维护者核对。

[engine-source.zip](engine-source.zip) 是可读 Python 源码。此快照未重新打包或改写模块。SHA-256 为 `2470a4f11de78f8814d704e107d063a46a065738140df9829c99af027720f475`，与 [assets.json](assets.json) 的 `engine` 一致。[准备脚本](../prepare_assets.py) 核验后按原相对路径展开到 `vendor/manga_translator/`。

## 28 个模块的范围与改动

| 相对 manga_translator 的目录 | 数量 | 保留内容及适配范围 |
| --- | ---: | --- |
| 根目录 | 2 | 包入口和配置，精简启动时的导入 |
| detection | 8 | 默认检测器、DBNet 与图像工具，精简后端注册和模型加载 |
| ocr | 4 | 48px OCR、位置编码、公共接口和注册入口 |
| inpainting | 3 | LaMa 修补接口、模型与选择入口 |
| mask_refinement | 2 | 文本区域掩膜细化及可选依赖处理 |
| textline_merge | 1 | 文本行合并 |
| utils | 8 | 图块、推理、气泡、日志和异步锁等共用工具 |

既有改动还涉及本地离线资源读取、设备映射和 torchvision 参数适配。上表依据打包文件及原工程记录归纳，尚未逐行对照上游特定提交。`utils/threading.py` 中 PriorityLock 的 MIT 署名按原样保留。分发前应逐项复核嵌入代码的许可、修改记录与通知，并向接收者提供对应源码。

检测和 OCR 权重、字符表、LaMa 权重、字体与漫画素材有各自的来源和条款，见[第三方清单](../docs/third-party.md)与[项目声明](../NOTICE)。
