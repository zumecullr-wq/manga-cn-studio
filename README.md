# Manga CN Studio · 漫画汉化工作台

面向 Windows 的离线优先漫画汉化与嵌字工作台，从散图、ZIP、CBZ 或 PDF（可选）导入，经过 OCR 识别、本地翻译或显式确认的云端翻译、中文排版、双画笔修图与封面艺术字制作，导出 PNG ZIP、CBZ 或 PDF。

[快速开始](#快速开始与安装) · [核心功能](#核心功能) · [效果预览](#效果预览) · [版本与回退](#版本分支与一键回退) · [验证状态](#验证状态) · [更新日志 (CHANGELOG.md)](CHANGELOG.md) · [文档索引](#文档索引)

## 核心功能

- **整本工程与交付**　导入散图、ZIP、CBZ 或可选的 PDF，调整页序、归档删除、备份和恢复 `.mcn.zip` 可编辑工程。支持词表交换和受限全局替换，交付时可选无损 PNG ZIP、CBZ 或有损 PDF。
- **识别、翻译记忆与精修**　支持漫画 OCR（48px 印刷体）、**视觉大模型 VLM OCR（手写体专用，默认本机 Ollama `qwen3.5:4b` 或兼容云端 VLM）**以及 Windows OCR（WinRT）。默认离线使用 OpenVINO 或 Ollama，显式确认后可用 DeepSeek 或其他 OpenAI 兼容接口。按书管理角色、专词与前文，精修按 `plan → run → candidates → apply` 逐框对比采纳，也可批量仅重绘。
- **中文漫画排版**　按分格与气泡分析从右到左的阅读顺序，去除注音。横排用动态规划均衡断行，横竖排尽量保持已确认的专名完整。同页常规对白统一基准字号与字重，平淡问句保持常规，短感叹和显著大字豁免。竖排标点按可见像素居中，短数字可横放，连续 3 位及以上阿拉伯数字顺时针旋转 90°。大字号采用紧凑行距。
- **网页工作台与封面工具**　原生 ES Modules，无需外部 CDN。双栏独立裁切、同步缩放平移，支持键盘操作、50 步页内撤销、重修笔（`R`）与原图恢复笔（`E`）。经合作讨论，封面标题、旋转、离线画布吸管与多字体库已正式纳入网页 UI，继续兼容 `tools/cover_title.py` 和 `tools/overlay.py`。

## 效果预览

**原创样页实测（v2.2 最终版）**　同一张 850 × 1200 原创样页用当前 v2.2 引擎（CPU + 48px MIT OCR）识别，两种修图方式使用相同的三条参考译文，展示像素居中竖排标点、同页常规对白字号统一、感叹句自动加粗，以及快速擦除与 LaMa 修补的细节对比。

| 日文原图 | 快速擦除（v2.2） | LaMa 修补（v2.2） |
| --- | --- | --- |
| [![日文原图](docs/samples/source.png)](docs/samples/source.png) | [![快速擦除 v2.2](docs/samples/median.png)](docs/samples/median.png) | [![LaMa 修补 v2.2](docs/samples/lama.png)](docs/samples/lama.png) |

**真实漫画第 16 页（v2.2 最终版）**　与旧版使用同一套 7 条参考译文。点击图片放大，对照顶部「急诊入口」自动粗体标题、「床位 120 张」中 `120` 顺时针旋转 90°、竖排逗号像素居中以及全页常规对白统一字号与字重的效果。

| 日文原图 | P1 旧版排版 | v2.2 最终版排版 |
| --- | --- | --- |
| [![第 16 页日文原图](comparison/ja/016.jpg)](comparison/ja/016.jpg) | [![第 16 页 P1 旧版](comparison/p1/016.png)](comparison/p1/016.png) | [![第 16 页 v2.2 最终版](comparison/v2/016.png)](comparison/v2/016.png) |

原作《ブラックジャックによろしく》　佐藤秀峰 · Give My Regards to Black Jack / SHUHO SATO · [原作与使用说明](https://densho810.com/free/)

[第 2 卷 26 页双模式对照](CHANGELOG.md#p3--本地翻译与排版改进2026-12-25) · [第 1 卷 30 页复测指标](docs/benchmark.md)

<a id="安装与环境"></a>
## 快速开始与安装

### 方式 A · 源码运行最新版（推荐）

Windows x64 安装 Python 3.12 后，在仓库根目录打开 PowerShell，按需求任选一组。源码 ZIP 不含 Python 环境、字体、模型权重、Ollama 或个人工作区。

**手动校对、快速排版或 WinRT OCR**　缺少随包字体时使用系统微软雅黑。识别日文还需安装 Windows 日语 OCR 组件。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\Start-Studio.cmd
```

**完整漫画 OCR 与 LaMa**　准备有权使用且与清单匹配的本地资源（如已有完整便携包，可先解压），把示例路径改为含 `models` 和 `fonts` 的目录。脚本按[资源清单与 SHA-256](portable/assets.json)核验并补齐三款 Noto 字体、检测与识别模型、字符表和修补模型，解包随附的 28 个引擎模块。版本冲突时停止，资源已齐可省略路径。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-tested.txt
.\.venv\Scripts\python.exe prepare_assets.py "D:\Comics\Manga-CN"
.\.venv\Scripts\python.exe tools\doctor.py
.\Start-Studio.cmd
```

**日常启动**　双击 [Start-Studio.cmd](Start-Studio.cmd)，保留命令窗口，结束时按 `Ctrl+C`。脚本依次尝试项目内、上级目录的 `.venv` 和系统 Python。首次启动创建三页原创示例。「环境」可查依赖、字体、设备和服务状态，密钥只显示是否配置。

服务仅监听 `127.0.0.1`，从 8765 开始自动避让占用端口，以窗口显示的地址为准。同一工作区重复启动会核验并复用已有实例。可运行 `.\Start-Studio.cmd --port 8781 --no-browser` 或设置 `MANGA_CN_PORT`，命令行优先，指定端口不可用时会报错。

- 可选 PDF 导入需先运行 `.\.venv\Scripts\python.exe -m pip install pypdfium2`。导出 PDF 只需 Pillow。
- 已测环境为 Python 3.12.14 和 CPU 推理。CUDA 尚未验证，依赖见 `requirements-gpu.txt`，需匹配 PyTorch 和 torchvision。缺少可选的 pydensecrf 时保留连通域掩膜。

### 方式 B · 已有 Windows 免安装便携包

本仓发布源码，未提供预装模型的 Windows 下载包。已有 `Manga-CN-Studio-Win64.zip` 的用户可完整解压到可写目录，双击 `Manga-CN\Start-Studio.cmd`，无需另装 Python。自动翻译另配 Ollama、OpenVINO 或云端服务。详见[使用说明](portable/使用说明.md)与[历史净机测试](docs/release-verification.md)。

### 一分钟上手

1. 打开《海边的末班车 · 示例》，点击左侧原图上的第 1 个框，或在右侧按编号切换气泡。
2. 把第一句译文改为“夏天快要过去了。”，按 **Ctrl+S**，检查右侧成图和页脚版本号。
3. 切换横排或竖排，拖动框或右下角手柄。字号留空或填 0 表示自动，保存后查看效果。
4. 点「历史」恢复旧版。工作台会复制该版的 PNG、文本和框位，生成新版本。
5. 点「导出」选择成品格式。想在另一台机器继续编辑，请在「项目设置」导出可编辑工程包。

### 工作台操作与快捷键速查

| 操作 | 用法 |
| --- | --- |
| 导入与追加 | 命名项目后导入漫画。散图复制入项目，原件不变，按文件名自然排序。同一项目不允许同名不同扩展名。每页上限 64 MiB、5000 万像素。 |
| 识别与校对 | 推荐漫画 OCR。重新识别会替换本页文字框和译文。筛选待处理页，检查低置信度、漏译、译名不一致和排版溢出。深色背景、手写字、复杂网点和跨框台词需目视校对。识别失败需重试，无文字页需人工确认。 |
| 画框与顺序 | 按 `B` 后拖动画框，`Tab` / `Shift+Tab` 切框，`Delete` 删除，`Esc` 退出。用「前移」「后移」改阅读顺序，拟声词可勾选「保留原文」。 |
| 擦字与双画笔 | 快速模式按浅色区域及边缘颜色限制填充，复杂背景可试 LaMa。白色填充会覆盖框内画面。原图上用 `R` 重修残字（暖红）、`E` 恢复线稿（青绿），重叠以最后一笔为准，`Esc` 退出后保存。 |
| 翻译与记忆 | 可直接输入中文。「翻译本页」重译所有未保留的框，包括受精修保护的框。「翻译记忆」可选自然口语、忠实原文、漫画汉化，参考前 0–5 页已保存的对白。 |
| 精修与批量 | 「精修待复核框」先预览，再查看候选并逐框采纳。「识别并补译」复用已有框、补未完成页的缺译，可在当前页结束后停止。「仅重新渲染」跳过 OCR 和翻译。 |
| 封面标题与旋转 | 「排版设置」选字体和角度，自动模式沿用字重与标题判断。正角度绕框中心顺时针旋转，两栏同步预览，拖动与底板仍按原矩形定位。勾选封面标题可拉伸至框内，指定字号则居中绘制。 |
| 吸管与字体 | 文字、描边、底板均可点「吸管」再点左侧原图，`Esc` 退出，「自动」清除颜色。描边像素优先于比例，0 关闭。将 OTF、TTF、TTC 放在 `fonts/` 直属目录后刷新。工程包保存样式，不附字体。 |
| 翻页与缩放 | `←` / `→` 翻页，可切换对照、原图、译图。`Ctrl+滚轮` 围绕指针缩放，空格拖动或中键平移，点击百分比恢复适应窗口（100%）。选框后译图同步标记。 |
| 保存与撤销 | `Ctrl+S` 保存，`Ctrl+Enter` 保存并循环跳到下一待处理页。`Ctrl+Z` 撤销，`Ctrl+Y` 或 `Ctrl+Shift+Z` 重做。输入框保留原生撤销，切页、重新识别、翻译覆盖或恢复历史会重置页内记录。 |
| 导出 | PNG ZIP 附全书状态清单，仅含已保存的已完成页和无文字页。CBZ、PDF 默认要求全书完成，核对缺页后可选部分导出。PDF 使用 JPEG 有损编码。 |

每个项目独立保存在 `workspace/<项目编号>/`，含原图（`images/`）、当前编辑（`pages/`）、历史与成图（`history/`、`renders/`）、识别记录（`detections/`）和词表等数据（`data/`），每次保存新增一张 PNG，保留完整历史请备份整个目录。

### 翻译服务与数据流

| 选项 | 准备与行为 |
| --- | --- |
| 手动 | 直接改译文并保存，无需翻译服务。 |
| 本地 Qwen · OpenVINO | 配置的 Python 与模型目录下的 `openvino_model.xml` 均存在时默认选中。仅使用本地模型，详见[配置说明](docs/local-translation.md)。 |
| 本地 Qwen · Ollama | OpenVINO 未就绪时默认选中。需在本机准备 Ollama 和 `qwen3.5:4b`，或在 `ai/config.json` 修改模型名。默认使用 `http://127.0.0.1:11434`。 |
| 云端 API（默认 DeepSeek / OpenAI 兼容） | 将 `.env.example` 复制为 `.env`，在本机设置 `DEEPSEEK_API_KEY` 并重启。底层采用标准 OpenAI 兼容协议，可在 `ai/config.json` 中切换为 OpenAI、OpenRouter、硅基流动、阿里百炼或自建 SakuraLLM 等接口。显式选择并确认后，文字块、最近上下文、相关备注和术语表会发送给配置的服务，可能产生费用。 |
| 混合（显式选择） | 有云端密钥时优先调用配置的云端 API，输出异常时尝试本地 Ollama。鉴权或余额错误会立即停止。没有密钥时使用本地模型。 |

自定义模型、切换其他 OpenAI 兼容云端服务商或新增翻译后端，请复制 `ai/config.example.json` 为 `ai/config.json`，完整配置示例见**[翻译器选择与自定义接入指南](ai/README.md)**。公共术语可以放在 `ai/glossary.json`，默认不加载示例人名，运行时词表分项目保存。CLI 的 `--vision-audit` 会将可疑整页图像送给本机 Ollama 生成复核记录。请勿将私有图片、`.env`、个人配置和工作记录打进分享包。

<details><summary>展开原命令行工作流（CLI）</summary>

工作台和命令行各自维护工作记录。命令行处理自己的原图目录时，先复制 `config.example.json` 为 `config.json`，将 `src_dir` 指向图片文件夹。配置中相对路径相对配置文件解析。以下示例假设当前使用已安装依赖的 Python，且已准备本地翻译模型。默认离线，云端调用需显式传入 `--mode deepseek` 或 `--mode hybrid`。

```powershell
python tools/run_pipeline.py --config config.json --mode qwen_offline --skip-existing
python tools/run_pipeline.py --config config.json --mode qwen_offline --pages 002 --skip-ocr
python tools/verify_output.py --config config.json --mode qwen_offline
```

- 首行断点续跑，第二行只重翻第 002 页并复用该页已有 OCR。也可填写完整文件名。仅调整字体或排版时同时指定 `--skip-ocr --skip-translate`。
- 默认将 OCR、掩膜、译文、状态及术语表放入 `data/books/<按源目录生成的编号>/`，成品在原图目录下的 `中文版/`。不同书不要手动指定同一个 `--translations` 文件。
- 旧版共用目录不会自动迁移。确认旧记录只对应当前书后，才可将 `isolate_books` 设置为 `false` 并指定旧路径。旧译文支持页码键，新译文保留扩展名。建议先备份。
- `ranges` 留空时依据真实源文件核对。设置数字范围后会额外报告原图缺号。改变输出格式时给校验脚本传入相同的 `--format`。指定 `--translations` 可以检查自定义译文。异常时返回非零状态。

</details>

## 版本分支与一键回退

| 版本 | 用途 |
| --- | --- |
| [`v2.2`](https://github.com/zumecullr-wq/manga-cn-studio/tree/v2.2) / [`main`](https://github.com/zumecullr-wq/manga-cn-studio/tree/main) | 完整版源码，含封面标题、旋转、画布吸管、多字体库、对白字号统一与竖排标点居中。 |
| [`v2.0-core-before-cover-ui`](https://github.com/zumecullr-wq/manga-cn-studio/tree/v2.0-core-before-cover-ui) / [`rollback/before-cover-ui`](https://github.com/zumecullr-wq/manga-cn-studio/tree/rollback/before-cover-ui) | 纯净核心版，未加入网页封面标题、旋转、吸管和多字体 UI。 |

先备份整个项目目录。在 Git 克隆的仓库根目录执行以下命令，确保相邻的 `manga-cn-core` 目录尚不存在。

```powershell
git fetch origin --tags
git worktree add --detach ../manga-cn-core v2.0-core-before-cover-ui
```

在新目录按方式 A 准备环境和资源，原目录保持不变。Git 不会复制本地模型、字体和工作区。请用工程副本试用，旧版保存时可能丢失新增样式。

<a id="验证记录"></a>
## 验证状态

本仓 v2.2 源码在[备齐三款测试字体](docs/release-verification.md#源码快照验证)后通过 Python 180 项与 Node 33 项测试，零跳过。下表保留 `zumecullr-wq` 记录的原 v2.2 Windows 构建与净机实测，便携包未在本仓重新构建。

| 自动化快测 | 真模型与独立盲测 | 真实浏览器与干净机器 | 合规与隐私 |
| --- | --- | --- | --- |
| 独立 CPython 3.12.10 构建环境通过 Python 180/180、Node 33/33（零跳过），`pip check` 无冲突；7 类故障与 5 类越界零漏报。 | CPU 真模型冒烟 3 块 6 行 3/3 匹配（3.31s / 3.68s），并在干净沙盒实测真实日漫 `025.png` CPU MIT OCR（7 块）。至少 40 页独立授权冻结盲测尚未执行。 | **无 Python 干净 Windows 11 沙盒完整便携包实测通过**（中文路径解压、`--check`、冷启动、median/封面样式/历史恢复/CPU LaMa、ZIP/CBZ/PDF 导出、备份恢复与真实日漫 OCR）。真实交互浏览器人工逐项手测仍待补充。 | 静态核查未发现个人密钥、私密配置入库、外部工作室通信或 PyMuPDF 运行时依赖；根许可已署名 `zumecullr-wq` 和 `Haley10032`。代码采用 GPL-3.0，分发便携包前仍须逐项核对第三方授权。 |

v2.1 的 200 页合成项目从改字保存至读回 PNG 的 p50 / p95 为 126.68 / 141.82 毫秒。[验收记录与复现命令](docs/release-verification.md)另列验证范围。历史 30 页调参和第 2 卷 26 页对照均不计入新盲测。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [更新日志](CHANGELOG.md) | 版本改动、贡献者与 Git 提交 |
| [整本工程](docs/studio-archives.md) | 导入导出、备份恢复、项目管理与接口 |
| [验收报告](docs/release-verification.md) | 测试范围、实测数据、复现命令与回退 |
| [本地翻译](docs/local-translation.md) | OpenVINO 配置与三种译风实测 |
| [翻译记忆](docs/translation-memory.md) | 角色、称呼、术语与上下文 |
| [30 页复测](docs/benchmark.md) | OCR、阅读顺序、排版速度与困难样例 |
| [便携包构建](docs/build.md) | 构建环境、资源与打包步骤 |
| [第三方组件](docs/third-party.md) | 组件来源、许可与发行核查表 |
| [免安装版使用说明](portable/使用说明.md) | 启动、校对、保存与故障排查 |
| [翻译配置与 CLI](ai/README.md) | 模型、服务、术语与隐私设置 |

### 来源与许可

Manga CN Studio 基于既有 Portable 工程开发，版权署名为 `zumecullr-wq` 和 `Haley10032`。本发行版代码采用 [GNU GPL-3.0](LICENSE)。原有许可声明见 [NOTICE](NOTICE)，引擎、模型、字体等分别遵循[第三方组件清单](docs/third-party.md)所列条款。

- 请仅使用原创、已获授权或可依法使用的作品开展学习、研究和汉化，并自行核对使用与传播权限。
- 代码许可不含漫画图像。请勿在 Issue 或 PR 上传未授权的商业漫画页。
