# 第三方组件、素材来源与发行核查

[项目首页](../README.md) · [GPL-3.0 全文](../LICENSE) · [版权与历史许可](../NOTICE) · [引擎改动说明](../portable/ENGINE_NOTICE.md)

本页集中记录项目使用及调研过的组件。源码快照包含精简引擎源码和指定预览图，未随仓分发模型权重、字体、Python 环境或完整便携包。下表的许可对应所列上游项目。发布二进制包前，仍须核对实际版本、依赖、修改、素材与分发条件。

## 直接集成或按需调用

| 组件及出处 | 用途与边界 |
| --- | --- |
| [manga-image-translator](https://github.com/zyddnys/manga-image-translator) · GPL-3.0 | [精简引擎](../portable/ENGINE_NOTICE.md)保留 28 个 Python 模块，用于检测、48px OCR、合并文字行、掩膜和修补。权重和字符表另核。 |
| [LaMa](https://github.com/advimman/lama/blob/main/LICENSE) · Apache-2.0 | 复杂背景修补。`lama_large_512px.ckpt` 的来源记录为 [AnimeMangaInpainting](https://huggingface.co/dreMaz/AnimeMangaInpainting)，另核模型卡、具体文件与再分发权。 |
| [Noto Sans CJK SC](https://github.com/notofonts/noto-cjk/blob/main/Sans/LICENSE) · SIL OFL 1.1 | 中文对白与标题。核对 SC 字体实际版本、名称、版权文本、保留字体名及许可副本。 |
| [OpenVINO](https://github.com/openvinotoolkit/openvino) / [OpenVINO GenAI](https://github.com/openvinotoolkit/openvino.genai) · Apache-2.0 | 在独立环境加载本地模型。实测用的 [Qwen3-4B INT4](https://huggingface.co/OpenVINO/Qwen3-4B-int4-ov) 和其他转换版本分别核验。 |
| [Ollama](https://github.com/ollama/ollama) · MIT | 本机翻译服务与可选视觉复核。服务、模型和运行时依赖分别授权。 |
| [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) · Apache-2.0 | [Ollama 模型](https://ollama.com/library/qwen3.5) `qwen3.5:4b` 用于本地翻译及混合模式回退。使用前核对模型卡和实际量化版本。 |
| [pypdfium2](https://pypdfium2.readthedocs.io/en/stable/readme.html) · Apache-2.0 / BSD-3-Clause | 可选 PDF 导入通过独立进程调用。另核 [PDFium](https://pdfium.googlesource.com/pdfium/+/refs/heads/main/LICENSE) 的 BSD 许可和所含第三方声明。导出 PDF 由 Pillow 完成。 |
| [CPython 3.12](https://docs.python.org/3.12/license.html) · PSF 及附带条款 | 仅完整便携包需要分发解释器。保留随附许可及标准库的第三方通知。 |
| [Microsoft Visual C++ 运行库](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) | 按所用 Visual Studio 版本的许可和可再发行文件清单逐项检查 DLL。 |

### Python 库

[基础依赖](../requirements.txt) · [完整测试环境版本](../requirements-tested.txt) · [GPU 直接依赖](../requirements-gpu.txt)

- 推理和图像处理使用 PyTorch、torchvision、einops、NumPy、SciPy、scikit-image、OpenCV、Pillow、ImageIO、tifffile。
- 字体、几何和文本处理使用 freetype-py、Shapely、pyclipper、py3langid。配置与通信使用 OmegaConf、Pydantic、python-dotenv、PyYAML、requests、tqdm 等。
- 实际构建还包括上述依赖的传递依赖与原生库。按锁定版本核对 BSD、MIT、Apache-2.0、HPND 等条款，并单独核查字体渲染库及 wheel 内的许可和通知。版本清单用于复现，发行时还需归档许可文本。

## 外部接口、调研和测试工具

- [DeepSeek API](https://api-docs.deepseek.com/) 为商业云端服务。显式选择后可发送对白、上下文和术语，密钥仅由使用者本地配置。调用前检查费用、保密要求和服务条款。
- [Windows WinRT OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr) 为系统接口，工作台通过 [OCR 脚本](../tools/ocr_json.ps1)和 [WinRT 脚本](../tools/winocr.ps1)调用。语言组件由用户在 Windows 中安装。
- [LinguaGacha](https://github.com/neavo/LinguaGacha) 和 [SakuraLLM](https://github.com/SakuraLLM/SakuraLLM) 仅用于早期选型、译文和字体效果对照，未集成其代码或权重。
- [PyMuPDF](https://github.com/pymupdf/PyMuPDF)（`fitz`，开源版 AGPL-3.0）只在早期离线测试中辅助 PDF 拆图，未集成到 Studio 主流程，也未列为运行时依赖。

## 漫画原作与素材

《ブラックジャックによろしく》佐藤秀峰 · Give My Regards to Black Jack / SHUHO SATO · [原作与使用条款](https://densho810.com/free/)

`comparison/` 下第 1 卷和第 2 卷的原页与对照图取自上述作品。项目 GPL-3.0 不包含漫画图像，使用时须保留作品名、作者名，核对二次使用条款及画面中可能存在的第三方权利。严禁在 Issue 或 PR 中上传未授权商业漫画页。排查问题请优先使用自制样页、最小复现数据或已获授权的局部图。

## 便携包逐项核查表

表中源码路径从仓库根目录起算。包内路径从解压后的 `Manga-CN/` 起算。模型、字符表与字体由已有便携包导入，资源清单为源码中的 `portable/assets.json`。摘要一致只能证明与清单中的字节一致。

| 组件和用途 | 来源与落盘位置 | 发行前校验 | 授权状态 |
| --- | --- | --- | --- |
| vendor 引擎，文字检测、识别与修图 | 原包指向 [manga-image-translator](https://github.com/zyddnys/manga-image-translator)。`portable/engine-source.zip` → `vendor/manga_translator/` | 比对清单 engine 摘要及解出文件，补录上游提交、修改记录和许可文本 | 待权利人确认再分发许可 |
| 检测权重，定位文字区域 | [检测模型记录](https://github.com/zyddnys/manga-image-translator/releases/download/beta-0.3/detect-20241225.ckpt) → `models/detection/detect-20241225.ckpt` | 逐文件核对 SHA-256，确认版本和独立权重条款 | 待权利人确认再分发许可 |
| OCR 权重，读取日文文字 | [OCR 模型记录](https://github.com/zyddnys/manga-image-translator/releases/download/beta-0.3/ocr_ar_48px.ckpt) → `models/ocr/ocr_ar_48px.ckpt` | 核对 SHA-256、模型来源、版本和使用限制 | 待权利人确认再分发许可 |
| OCR 字符表，将模型输出映射为字符 | [字符表记录](https://github.com/zyddnys/manga-image-translator/releases/download/beta-0.3/alphabet-all-v7.txt) → `models/ocr/alphabet-all-v7.txt` | 核对 SHA-256、字符表版本与 OCR 权重配套关系、数据来源 | 待权利人确认再分发许可 |
| LaMa 权重，掩膜区域图像修复 | 原包指向 [AnimeMangaInpainting](https://huggingface.co/dreMaz/AnimeMangaInpainting) → `models/inpainting/lama_large_512px.ckpt` | 核对 SHA-256、上游具体文件及权重分发条件 | 待权利人确认再分发许可 |
| Noto Sans SC 字体，中文对白和标题 | 原包 `fonts/NotoSansSC-{Regular,Medium,Bold}.otf` | 分别核对清单 SHA-256、字体内部名称、版本、版权与随附许可 | 待权利人确认再分发许可 |
| CPython 3.12 x64，离线运行解释器与标准库 | 本机 `sys.base_prefix` → `runtime/python.exe`、`python312.dll`、`python3.dll`、`Lib/`、`DLLs/`、`LICENSE.txt` | 记录完整版本、来源与文件摘要，核对原发行许可及第三方声明，检查隔离路径 | 待权利人确认再分发许可 |
| Microsoft VC14 x64，原生扩展所需运行库 | `--runtime` 指定目录中的 `msvcp140.dll`、`msvcp140_atomic_wait.dll`、`vcruntime140_threads.dll` 及 Python 目录中的 `vcruntime140.dll`、`vcruntime140_1.dll` → `runtime/` | 核对来源、产品版本、签名、架构、SHA-256 和可再分发文件清单 | 待权利人确认再分发许可 |
| Python 依赖及内嵌动态库，推理、排版和图像处理 | 专用虚拟环境 `Lib/site-packages/` → `runtime/pkgs/` | 用 `requirements-tested.txt` 与实际包清单交叉核对，逐包收集版本、wheel 摘要、原生库、许可证及通知 | 待权利人确认再分发许可 |
| pypdfium2 与 PDFium，可选 PDF 导入 | [pypdfium2](https://pypi.org/project/pypdfium2/) 由 `tools/archive_io.py` 在独立进程按页调用，缺失时返回 503。PDF 导出走 Pillow | 若随包提供，锁定 wheel 与 PDFium 构建版本，核对摘要、随附 DLL、PDFium 和各依赖的许可证与通知 | 待权利人发行前确认 |
| 网页工作台，原生 ES Modules 与 Canvas 2D | `web/` 中的 HTML、CSS 和 5 个本地模块。字体选择和离线吸管均不使用 CDN | 核对静态白名单、便携包资源及原有图标来源，确认无外部脚本、在线字体与遥测 | 待权利人发行前确认 |
| 其他本机字体 | Studio 字体库枚举 `fonts/` 直属 OTF、TTF、TTC。Windows 系统字体只用作本机回退，工程包仅保存所选文件名 | 打包前核对实际字体目录，剔除私人或未授权字体，不能沿用三款 Noto 字体的核查结果 | 待权利人发行前确认 |
| 可选本地翻译和系统 OCR | OpenVINO GenAI 独立环境及用户选择的模型、Ollama 本机服务及模型、Windows 日语 OCR | 单独核对模型版本、权重条款与运行时来源，不将开发机模型目录、服务或系统组件当作默认打包资源 | 待权利人发行前确认 |
| 可选云端翻译 | DeepSeek 等兼容接口。密钥由使用者在本地管理 | 确认所用服务条款、发送文本与上下文的授权范围，发行包排除实际配置和密钥 | 待权利人发行前确认 |

## 发行与盲测材料边界

- [Phase 4 核查记录](release-verification.md)列出了本机资源比对和未验证项目。以上组件均待权利人发行前确认。引擎压缩包与本地代码一致、模型与字体摘要匹配，均不能代替发行授权。历史实验使用的 PDF 拆页工具未加入工作台依赖。

- 原包引擎精简了入口和后端注册，并涉及离线加载、设备映射、掩膜细化及 torchvision 参数调整。发行前保留这些差异和原始版权声明，逐项记录确认人、日期、适用版本、许可依据及随包文件位置。未核清的组件暂不纳入公开分发。
- `docs/samples/` 来自 `tools/sample.py` 与 `tests/models_smoke.py` 的原创样页流程。公开样页只用于功能回归，不能作为独立盲测集。
- 盲测另行准备有权使用的至少两部作品、合计至少 40 页。与开发样本、历史调参页及近重复页隔离。首次跑分前冻结匿名页号、页序、摘要、题材、金标、排除理由与授权范围。盲测原图、对白、答案及权利凭据放在构建收集范围之外，仅在授权允许时公布汇总结果。本表不代表样本已取得或已完成封存。
