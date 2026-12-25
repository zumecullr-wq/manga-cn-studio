# 构建 Windows x64 便携版

默认成品位于 `dist/Manga-CN-Studio-Win64.zip`，解压后的顶层目录是 `Manga-CN`。从干净的工作目录构建，使用独立的 Windows x64 CPython 3.12 虚拟环境。先按[源码安装说明](../README.md#快速开始与安装)准备与 `requirements-tested.txt` 一致的依赖、模型、引擎和字体。打包程序收集实际安装的软件包，请勿使用日常开发环境或把私人资料放入收集目录。

## 先跑轻量测试

以下命令从仓库根目录执行。构建与旧项目回归测试各自在临时目录创建合成文件，无需复制模型或生成大包。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --check web/app.js
node --test tests/test_studio_web.cjs
```

## 在发行环境构建

真正发行前，另行运行原创样页模型测试，核对[第三方清单](third-party.md)和实际再分发权限。将示例中的路径替换为含有 `msvcp140.dll`、`msvcp140_atomic_wait.dll` 和 `vcruntime140_threads.dll` 的 Microsoft VC14 x64 运行库目录。

```powershell
.\.venv\Scripts\python.exe tests\models_smoke.py
.\.venv\Scripts\python.exe build_portable.py --runtime "D:\Build\VC14-x64" --variant standard --release
```

| 参数 | 行为 |
| --- | --- |
| `--runtime <目录>` | 从当前虚拟环境、基础解释器及指定 VC14 目录重建运行时缓存。单独执行只生成缓存 |
| `--release` | 从匹配的运行时缓存生成成品，先核对资源，再合并应用。可与 `--runtime` 一起使用 |
| `--out <路径>` | 指定成品 ZIP。相对路径以仓库根目录为基准，自动建立父目录。禁止使用 `..`、缓存路径以及待收集的源码和资源目录。仅传 `--out` 不生成成品 |
| `--variant <名称>` | 默认 `standard`，使用 1–48 位小写字母、数字、下划线或短横线，首位为字母或数字。仅区分缓存，不自动安装或启用功能 |

只改了应用时可复用同一环境的缓存，并给成品指定另一个文件名。

```powershell
.\.venv\Scripts\python.exe build_portable.py --release --variant standard --out "dist\preview\Manga-CN-Win64.zip"
```

## 缓存和审计

1. 缓存路径形如 `dist/portable-runtime-standard.zip`。ZIP 注释记录签名格式版本、变体名、Python 完整版本、平台、架构及 `requirements-tested.txt` 的 SHA-256。旧版无签名缓存或签名不符时必须重建。签名只检查构建条件，不能证明文件来源或检测所有手工替换。实际依赖、VC 运行库或解释器更新后，主动用 `--runtime` 重建。不同变体共用默认成品名，保留多份时分别指定 `--out`。
2. 应用仅从 `models`、`fonts`、`vendor`、`tools`、`ai`、`examples`、`tests`、`web`、`docs` 以及指定根文件和便携启动文件收集。排除实际配置、私人词表、环境文件、工作区、运行数据、缓存、日志和备份。保留 `.env.example` 和配置模板。运行时单独处理，保留 `runtime/pkgs/cv2/data/` 等必要资源。禁止链接和 Windows 联接点。
3. 缓存和成品分别落入目标目录内的唯一临时文件。程序检查路径、大小写重名、隐私及运行文件、ZIP CRC，输出文件数、未压缩总字节、ZIP 字节和 SHA-256。全部检查通过后才原子替换同名目标。失败时原目标保留。按路径审计无法发现写入普通文件或示例的真实凭据，发行前仍需人工核查最终清单。
4. 在全新可写目录解压，运行 `Start-Studio.cmd --check`，再双击启动。断网验证样页、保存、历史恢复与导出，记录机器、版本、包摘要和结果。真实模型、净机、许可与合成测试分别记录，不能相互替代。
