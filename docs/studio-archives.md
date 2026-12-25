# Studio 整本漫画与项目管理

## 选择合适的文件

| 目的 | 选择 | 内容 |
|---|---|---|
| 导入一整本 | 导入漫画 → CBZ / ZIP | 只含单帧 JPG、JPEG、PNG、WebP 的漫画包，按完整路径自然排序 |
| 导入 PDF | 导入漫画 → PDF | 默认 150 DPI，可选 72–300。每页栅格化为 PNG，不支持加密文档 |
| 交付无损图片 | 导出 → PNG ZIP | 已完成及无文字页，附全书状态清单。这个 ZIP 含 JSON，不能作为纯图片包直接导入 |
| 在阅读器里阅读 | 导出 → CBZ | 按当前页序排列的无损 PNG，含已确认的空白页 |
| 多页文档 | 导出 → PDF | **采用 JPEG 有损编码，无损成品请选择 PNG ZIP 或 CBZ** |
| 在另一台电脑继续编辑 | 项目设置 → 导出可编辑工程包 | 在导入窗口选择恢复工程包，创建独立新项目。包含原图、文字框、译文、检测记录、当前译图和本书词表，不含旧版本、缓存或服务密钥 |

整包上传最多 1 GiB，解压累计最多 4 GiB，最多 1000 页，单页最多 64 MiB、5000 万像素。迁移前请确认工程包大小符合这些导入限制。工程包内有原作和译文，分享前请核对内容与授权。

PDF 导入单独使用本地串行子进程，超时为 10 分钟。源码环境可在启动工作台的 Python 环境运行 `python -m pip install pypdfium2`。该依赖为可选项，PDF 导出使用已有 Pillow。便携版缺少组件时仍可处理散图和漫画包。

项目和单页的归档删除分别移到 `workspace/.trash/` 和项目内的 `.trash/`，不会释放这些文件占用的磁盘空间。恢复项目时先退出工作台，将归档目录移回工作区并恢复原项目编号，避免覆盖同名项目。单页归档保留原有相对目录，恢复编辑数据时需同时核对页序和同名文件。清理旧版本会永久移除历史，操作前需要完整历史时请先备份整个项目目录。

## 本机接口

沿用 Studio 的同源校验和 `X-Studio: local` 请求头。写请求默认使用 JSON。页面和项目接口使用 `id` 指定项目。版本不符时请重新读取并确认，避免覆盖其他窗口的编辑。

- `POST /api/import?format=zip|cbz|pdf&title=书名&dpi=150` 直接发送二进制文件。成功返回新项目的 `id`。超限返回 413，缺少 PDF 组件返回 503。
- `GET /api/export?id=…&format=zip|cbz|pdf` 默认 ZIP。**PDF 导出采用 JPEG 有损编码，无损成品请选择 PNG ZIP 或 CBZ**。CBZ 和 PDF 缺页返回 409 和 `missing` 数组，用户确认后才加 `partial=1`，文件名附带 `-partial`。
- `GET /api/project/stats?id=…` 返回项目名、占用字节、可清理版本数、页序和两个版本号。`POST /api/project/rename` 提交 `meta_revision` 和 `title`，`POST /api/project/delete` 提交 `meta_revision` 与 `confirmed: true`。
- `POST /api/pages/reorder` 提交 `manifest_revision` 和所有文件名组成的 `order` 数组。`POST /api/page/delete` 提交 `manifest_revision`、`name`、`revision`。
- `GET /api/project/backup?id=…` 下载工程包。`POST /api/project/restore` 直接发送工程包二进制内容。摘要用于检查文件一致性，不能证明文件来源。
- `GET /api/terms/export?id=…` 下载已确认的 `entries`。`POST /api/terms/preview` 提交 `entries`，返回新增、冲突、不变项。冲突默认保留本书内容。合并后通过 `POST /api/memory` 提交预览返回的 `revision` 和完整 `memory`，词表合并上限 2000 条。
- `POST /api/plan` 使用 `action=replace`、`src_term`、`old_zh`、`new_zh` 和可选 `include_locked`。仅当日文原文命中且旧译名字面匹配才列为候选。保留原文的框始终跳过。通过 `POST /api/apply` 提交 `action=replace`、`plan_id`、`snapshot`、唯一 `request_id` 和选中项 `target_ids`。同页一次保存，空选择不写页面。修改过的译文按人工编辑保护，不自动改词表。跨页保存逐页完成，如渲染中断请核对已完成页后重新预览。
