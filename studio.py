"""Local-only web studio. Uploaded pages stay under workspace/<id>/images."""
from __future__ import annotations
import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import errno
import functools
import hashlib
from http.client import HTTPConnection, HTTPException
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit, parse_qs
import webbrowser
import zipfile
from PIL import Image

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import book
import archive_io as A
import retouch
import common as C
import block_style
import run_pipeline as P
import render_auto as R
import sample
import translate_batch as T
import translation_memory as M
import revision_plan as plans

BASE = ROOT / "workspace"
STATIC = ROOT / "web"
WEB_MODULES = ("app.js","api.js","canvas.js","editor.js","modals.js")
STATIC_ROUTES = {"/":("index.html","text/html"),"/style.css":("style.css","text/css"),
                 **{"/"+name:(name,"text/javascript") for name in WEB_MODULES}}
LOCK = threading.Lock()
SAVE_QUEUE = threading.Lock()
RECEIPT_LOCK = threading.Lock()
JOB = {"busy": False}
RECENT_JOBS = {}
AI = T.load_ai_config(str(ROOT / "ai" / "config.json"))


class ApiError(ValueError):
    def __init__(self, message, status=400, code="invalid_request", retryable=False):
        super().__init__(message)
        self.status, self.code, self.retryable = status, code, retryable


def writable(page):
    if page.get("schema_version",1) > 2:
        raise ApiError("页面版本高于当前支持的版本，只能读取，请升级工作台",409,"unsupported_schema")


def projects():
    return [book.read_json(p) for p in sorted(BASE.glob("*/info.json"),
            key=lambda p: p.stat().st_mtime_ns, reverse=True) if re.fullmatch("[0-9a-f]{16}",p.parent.name)]


def project(pid):
    if not re.fullmatch(r"[0-9a-f]{16}", pid) or not (BASE / pid / "info.json").is_file():
        raise ValueError("项目不存在")
    return BASE / pid


def create(title):
    pid = secrets.token_hex(8)
    dest = BASE / pid
    (dest / "images").mkdir(parents=True)
    book.write_json(dest / "config.json", A.CONFIG)
    book.write_json(dest / "info.json", {"id":pid, "title":title.strip()[:80] or "未命名漫画"})
    return pid


def config(pid):
    return C.load_config(str(project(pid) / "config.json"))


def add_file(pid, name, stream, length):
    if length > 64*1024**2:
        raise ApiError("图片超过 64 MiB",413,"payload_too_large")
    if (Path(name).name != name or Path(name).suffix.lower() not in book.EXTS or
            any(c in name for c in '/\\:') or not 0 < length <= 64*1024**2):
        raise ValueError("仅接受 64 MB 以内的 JPG、PNG、WebP 单页图片")
    folder = project(pid) / "images"
    if any(p.stem.casefold() == Path(name).stem.casefold() for p in folder.iterdir() if p.is_file()):
        raise ValueError("文件名重复：" + name)
    digest = hashlib.sha256()
    with book.atomic_path(folder / name) as tmp:
        with tmp.open("wb") as out:
            while length:
                chunk = stream.read(min(1024**2, length))
                if not chunk:
                    raise ValueError("上传已中断")
                out.write(chunk)
                digest.update(chunk)
                length -= len(chunk)
        with Image.open(tmp) as im:
            if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height > 50000000:
                raise ValueError("图片过大或格式不支持")
            im.verify()
    try:
        book.write_json(state_path(pid,name),dict(width=im.width,height=im.height,blocks=[],
                        revision=0,status="待识别",warnings=[],schema_version=2,
                        source_digest=digest.hexdigest(),render_key=None))
        if (folder.parent/"manifest.json").exists():
            book.set_order(folder.parent,book.pages(config(pid)))
    except Exception:
        state_path(pid,name).unlink(missing_ok=True)
        (folder/name).unlink(missing_ok=True)
        raise


def state_path(pid, name):
    return project(pid) / "pages" / (name + ".json")


def _read_identities(pid, name, page):
    if page.get("schema_version",1) > 2:
        return page
    seen = set()
    for i,b in enumerate(page.get("blocks",[])):
        if page.get("schema_version",1) < 2 or not b.get("block_id") or b["block_id"] in seen:
            b["block_id"] = "tmp_"+book.digest([pid,name,page["revision"],i])[:24]
            b.update(zh_source="unknown",locked=bool(b.get("zh")))
        seen.add(b["block_id"])
        b.setdefault("zh_source","unknown")
        b.setdefault("locked",bool(b.get("zh")))
    return page


def read_page(pid, name):
    page = book.read_json(state_path(pid, name))
    if not page:
        with Image.open(project(pid) / "images" / name) as im:
            page = dict(width=im.width, height=im.height, blocks=[], revision=0, status="待识别", warnings=[])
    if page.get("schema_version",1) <= 2:
        page.setdefault("render_key",None)
        if not page.get("source_digest"):
            page["source_digest"] = C.file_digest(project(pid)/"images"/name)
    return _read_identities(pid,name,page)


def terms_for(cfg):
    return {**T.base_terms(AI), **M.glossary(M.load(cfg,AI))}


def evaluate_page(page, terms):
    """Recheck the active text against today's glossary, never edit stored history."""
    if page.get("schema_version",1) > 2 or not page.get("blocks"):
        return page
    warnings = [v for v in page.get("warnings",[]) if not v.startswith("译文复核 · ")]
    flagged = []
    for i,b in enumerate(page["blocks"]):
        details,_,key = plans.inspect_block(b,terms)
        issues = [issue["message"] for issue in details]
        if (b.get("review_key",key) != key or
                ("review_key" not in b and issues != b.get("translation_review",[]))):
            b["translation_checked"] = False
        b["review_key"] = key
        b["translation_review"] = issues
        if issues and b.get("zh") and not b.get("translation_checked"):
            flagged.append(str(i+1))
    if flagged:
        warnings.append("译文复核 · " + "、".join(flagged))
    page.update(warnings=warnings,status="待复核" if warnings else "已完成")
    return page


def prior_lines(pid, order, index, memory):
    terms = {**T.base_terms(AI), **M.glossary(memory)}

    def read(n, offset):
        previous = evaluate_page(book.read_json(state_path(pid,n)), terms)
        return M.dialogue(previous.get("blocks",[]),offset)

    return M.previous(order,index,memory["pages"],read)


def inventory(pid):
    cfg = config(pid)
    terms = terms_for(cfg)
    out = []
    for name in book.pages(cfg):
        page = evaluate_page(book.read_json(state_path(pid,name)),terms)
        out.append(dict(name=name, status=page.get("status","待识别"), revision=page.get("revision",0)))
    return out


def clean_block(b, w, h, *, check_font=True):
    x,y,r,d = [int(i) for i in b["bbox"]]
    if not (0 <= x < r <= w and 0 <= y < d <= h and r-x>=4 and d-y>=4):
        raise ValueError("请检查文字框范围")
    if b.get("direction") not in ("auto","horizontal","vertical"):
        raise ValueError("文字方向有误")
    size = int(b.get("fixed_size") or 0)
    if not (size == 0 or 10 <= size <= 100):
        raise ValueError("字号须在 10 至 100 之间，0 表示自动")
    rsz = b.get("rendered_size")
    rsz_clean = int(round(rsz)) if isinstance(rsz, (int, float)) and 8 <= rsz <= 200 else None
    weight = b.get("weight", "")
    is_bold = bool(b.get("bold")) if weight != "regular" else False
    out = dict(bbox=[x,y,r,d], ocr_id=str(b.get("ocr_id") or "")[:64], ja=str(b.get("ja",""))[:2000], zh=str(b.get("zh","")).strip()[:2000],
               direction=b["direction"], fixed_size=size, bold=is_bold,
               fill="white" if b.get("fill")=="white" else "auto", keep=bool(b.get("keep")),
               review=[str(v)[:100] for v in (b.get("review") or [])[:8]],
               checked=bool(b.get("checked",False)), speaker=str(b.get("speaker",""))[:60],
               translation_review=b.get("translation_review",[]),
               translation_checked=bool(b.get("translation_checked",False)),
               manual=bool(b.get("manual",True)), vert=bool(b.get("vert",True)),
               size=min(100,max(10,float(b.get("size",28)))), prob=float(b.get("prob",1)),
               **block_style.clean(b, check_font=check_font))
    if rsz_clean is not None:
        out["rendered_size"] = rsz_clean
    return out


@functools.lru_cache(maxsize=1)
def lama():
    from inpaint_mit import LamaInpaintEngine
    return LamaInpaintEngine(str(ROOT/"vendor"),str(ROOT/"models"),inpainting_size=1536)


def _require_lama():
    try:
        engine = lama()
        if engine is None:
            raise RuntimeError("LaMa 未就绪")
        return engine
    except Exception as exc:
        raise ApiError("无法加载 LaMa 修图后端，请检查模型和运行环境",503,"backend_unavailable",True) from exc


def _match_blocks(previous, incoming):
    """Only a single claimant can inherit a saved identity and its sign-off."""
    existing = {b["block_id"]:b for b in previous}
    matched = {}
    used = set()
    for bid,old in existing.items():
        indices = [i for i,b in enumerate(incoming) if b.get("block_id") == bid]
        if indices:
            owner = next((i for i in indices if incoming[i]["bbox"] == old["bbox"]),indices[0])
            matched[owner] = old
            used.add(bid)
    # An old client has no identity. Do not match by text or list position.
    missing = [(i,b) for i,b in enumerate(incoming) if not b.get("block_id")]
    for i,b in missing:
        candidates = []
        for field in ("ocr_id","bbox"):
            value = b.get(field)
            if not value:
                continue
            found = [p for p in previous if p.get(field) == value]
            if len(found)==1 and sum(other.get(field)==value for _,other in missing)==1:
                candidates.append(found[0])
        if candidates and len({p["block_id"] for p in candidates})==1:
            old = candidates[0]
            if old["block_id"] not in used:
                matched[i] = old
                used.add(old["block_id"])
    return matched


def _assign_blocks(current, blocks, terms, translated):
    matched = _match_blocks(current["blocks"],blocks)
    cleaned = []
    for i,raw in enumerate(blocks):
        old = matched.get(i,{})
        # An existing selection may have disappeared since the last successful save.
        b = clean_block(raw,current["width"],current["height"],
                        check_font=raw.get("font") != old.get("font"))
        bid = old.get("block_id","")
        b["block_id"] = bid if bid and not bid.startswith("tmp_") else "b_"+secrets.token_hex(12)
        changed = old.get("zh","") != b["zh"]
        source_changed = bool(old and old.get("ja") != b["ja"])
        if i in translated or not b["zh"]:
            b.update(zh_source=translated.get(i,"unknown") if b["zh"] else "unknown",locked=False)
        elif changed:
            # A previously unlocked value echoed by the editor is not an unlock of a new edit.
            unlock = raw.get("locked") is False and (not old or raw.get("unlock") is True)
            b.update(zh_source="manual",locked=not unlock)
        else:
            b.update(zh_source=old.get("zh_source","unknown"),
                     locked=bool(raw.get("locked",old.get("locked",True))))
        if b["zh"] and (source_changed or (old.get("source_changed") and not changed and i not in translated)):
            b["source_changed"] = True
        _,_,key = plans.inspect_block(b,terms)
        unchanged = (old and not changed and not source_changed and i not in translated
                     and bool(old.get("keep"))==b["keep"] and old.get("speaker","")==b["speaker"])
        # A refreshed editor can acknowledge new constraints using the current review key.
        prior = raw.get("review_key") or old.get("review_key")
        comparison = key
        if bid.startswith("tmp_") and prior:
            comparison = plans.inspect_block(dict(b,block_id=bid),terms)[2]
        if not unchanged or not b["zh"] or not prior or prior != comparison:
            b["translation_checked"] = False
        if not old or source_changed:
            b["checked"] = False
        b["review_key"] = key
        cleaned.append(b)
    return cleaned


def _render_record(pid,name,cfg,cleaned):
    detected = book.read_json(project(pid)/"detections"/(name+".json"))
    for field in ("mask_raw_path","overlay_path"):
        if detected.get(field)==A.asset_name(name,field):
            detected[field] = str(project(pid)/detected[field])
    originals = C.blocks_of(detected,cfg) if detected else []
    # Anchor legacy (including fractional WinRT) boxes before independent edits.
    by_id = {book.digest([i,b["bbox"]]):b for i,b in enumerate(originals)}
    by_box = {tuple(map(int,b["bbox"])):key for key,b in by_id.items()}
    render_blocks = []
    for b in cleaned:
        key = b["ocr_id"] or (by_box.get(tuple(b["bbox"])) if not b["manual"] else "")
        match = by_id.get(key)
        if match:
            b["ocr_id"] = key
            for field in ("fg","bg"):
                if field in match:
                    b[field] = match[field]
            if list(map(int,match["bbox"])) != b["bbox"]:
                b["manual"] = True
        elif originals:
            b["manual"] = True
        lines = match.get("lines",[]) if match and not b["manual"] else []
        render_blocks.append(dict(b,lines=lines))
    rec = dict(file=name, backend=detected.get("backend","winrt"), blocks=render_blocks,
               mask_raw_path=detected.get("mask_raw_path"),overlay_path=detected.get("overlay_path"))
    return rec


def _render_key(cfg,rec,values,backend,digest):
    return C.page_render_key(cfg,rec,rec["blocks"],values,backend,"png",digest)


_PRESERVE_STROKES = object()


def commit(pid, name, blocks, revision, backend="median", recognized=False, learned=None, *,
           translated=None, engine=None, retouch_strokes=_PRESERVE_STROKES):
    cfg = config(pid)
    current = read_page(pid,name)
    writable(current)
    if revision != current["revision"]:
        raise ApiError("页面已经更新，请刷新后重试",409,"revision_conflict")
    if backend not in ("median","lama"):
        raise ApiError("修图方式无效")
    strokes = current.get("retouch_strokes",[]) if retouch_strokes is _PRESERVE_STROKES else retouch_strokes
    masks,encoded = retouch.prepare(project(pid),name,current,strokes)
    rev = revision+1
    page = dict(current,schema_version=2,revision=rev,backend=backend)
    retouch.attach(page,name,strokes,encoded)
    memory = M.load(cfg,AI)
    cfg["protected_terms"] = C.confirmed_layout_terms(memory)
    terms = {**T.base_terms(AI), **M.glossary(memory)}
    if learned:
        terms.update(M.glossary({"entries":learned}))
    cleaned = _assign_blocks(current,blocks,terms,translated or {})
    values = {str(i):b["zh"] for i,b in enumerate(cleaned) if b["zh"] and not b["keep"]}
    missing = [str(i+1) for i,b in enumerate(cleaned) if not b["zh"] and not b["keep"]]
    warnings = []
    if missing:
        warnings.append("缺译文 · " + "、".join(missing))
    pending = [str(i+1) for i,b in enumerate(cleaned) if b["review"] and not b["checked"]]
    if pending:
        warnings.append("请核对标记框 " + "、".join(pending) + "，确认后勾选已核对")
    rec = _render_record(pid,name,cfg,cleaned)
    rec.update(retouch_strokes=strokes,overrides=page.get("overrides",{}),_retouch_masks=masks)
    digest = C.file_digest(project(pid)/"images"/name)
    render_key = _render_key(cfg,rec,values,backend,digest)
    cfg["_ocr_map"] = {name:rec}
    if backend=="lama" and (values or (masks and masks["repair"].any())) and engine is None:
        engine = _require_lama()
    # Commit a version pointer only after the complete PNG and its metadata exist.
    cfg["out_subdir"] = str(project(pid)/"renders"/str(rev))
    rendered_sizes = {}
    try:
        R.render_page(cfg,name,values,engine,backend,"png",warnings,rendered_sizes=rendered_sizes)
    except (ImportError,FileNotFoundError,RuntimeError) as exc:
        # The local inpainter may defer loading weights until the first inpaint.
        if backend!="lama" or engine is None:
            raise
        raise ApiError("LaMa 修复失败，请检查本地模型和运行环境",503,"backend_unavailable",True) from exc
    for idx, b in enumerate(cleaned):
        if idx in rendered_sizes:
            b["rendered_size"] = rendered_sizes[idx]
        elif b.get("fixed_size"):
            b["rendered_size"] = int(b["fixed_size"])
    status = ("待复核" if warnings else "已完成") if cleaned else ("待复核" if recognized else "无文字")
    if recognized and not cleaned:
        warnings.append("未识别到文字，请检查后确认无文字或手动画框")
    page.update(render_key=render_key,source_digest=digest,blocks=cleaned,status=status,warnings=warnings)
    evaluate_page(page,terms)
    retouch.persist(project(pid),page,encoded)
    book.write_json(project(pid)/"history"/name/f"{rev}.json",page)
    book.write_json(state_path(pid,name), page)
    return page


def restore(pid,name,revision,version):
    current = read_page(pid,name)
    writable(current)
    if current["revision"] != revision or not 0 < version < revision:
        raise ApiError("页面已变更，请刷新后选择历史版本",409,"revision_conflict")
    history = project(pid)/"history"/name
    old = book.read_json(history/f"{version}.json")
    if not old:
        raise ValueError("未找到该版本")
    writable(old)
    _read_identities(pid,name,old)
    for block in old["blocks"]:
        block_style.clean(block)
        if block["block_id"].startswith("tmp_"):
            block["block_id"] = "b_"+secrets.token_hex(12)
    old.setdefault("render_key",None)
    old.update(schema_version=2,source_digest=C.file_digest(project(pid)/"images"/name))
    rev = revision+1
    if old.get("revision")!=version:
        raise ApiError("历史版本不匹配")
    _,encoded = retouch.load(project(pid),name,old,verify_pixels=True)
    page = evaluate_page(dict(old,revision=rev),terms_for(config(pid)))
    retouch.attach(page,name,old.get("retouch_strokes",[]),encoded)
    with book.atomic_path(rendered(pid,name,rev)) as tmp:
        shutil.copyfile(rendered(pid,name,version),tmp)
    retouch.persist(project(pid),page,encoded)
    book.write_json(history/f"{rev}.json",page)
    book.write_json(state_path(pid,name),page)
    return page


def rendered(pid, name, revision):
    if not revision:
        return project(pid)/"images"/name
    return project(pid)/"renders"/str(revision)/(Path(name).stem+".png")


def thumbnail(pid,path):
    info = path.stat()
    key = book.digest([str(path),info.st_size,info.st_mtime_ns])
    target = project(pid)/"thumbs"/(key+".jpg")
    if not target.is_file():
        with Image.open(path) as im, book.atomic_path(target) as tmp:
            im.thumbnail((132,180))
            im.convert("RGB").save(tmp,"JPEG",quality=85)
    return target.read_bytes()


def versions(pid,name,revision):
    root = project(pid)/"history"/name
    return sorted((int(p.stem) for p in root.glob("*.json") if p.stem.isdecimal()
                   and 0 < int(p.stem) < revision and rendered(pid,name,int(p.stem)).is_file()),reverse=True)


def prune_history(pid,name,revision):
    page = read_page(pid,name)
    writable(page)
    if page["revision"] != revision:
        raise ApiError("页面已变更，请刷新后再清理",409,"revision_conflict")
    root = project(pid)
    active = {item["path"] for item in retouch.refs(name,page).values()}
    removed = 0
    for v in range(1,revision):
        image = rendered(pid,name,v)
        record = project(pid)/"history"/name/f"{v}.json"
        if image.is_file() or record.is_file():
            image.unlink(missing_ok=True)
            record.unlink(missing_ok=True)
            removed += 1
        try:
            image.parent.rmdir()
        except OSError as exc:
            # A revision directory can contain current images of other pages.
            if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.EEXIST):
                raise
    for path in retouch.files(root,name):
        if path.relative_to(root).as_posix() not in active:
            path.unlink(missing_ok=True)
            try:
                path.parent.rmdir()
            except OSError as exc:
                if exc.errno not in (errno.ENOENT,errno.ENOTEMPTY,errno.EEXIST):
                    raise
    return removed


def prune_project(pid,revisions):
    current = {}
    for n in book.pages(config(pid)):
        page = read_page(pid,n)
        writable(page)
        current[n] = page["revision"]
    if current != revisions:
        raise ValueError("项目已变更，请刷新后重新确认")
    return sum(prune_history(pid,n,rev) for n,rev in current.items())


def seed():
    if projects():
        return
    pid = create("海边的末班车 · 示例")
    for i, script in enumerate(sample.SCRIPT):
        name = f"{i+1:03}.png"
        sample.draw(project(pid)/"images"/name, i, ROOT/"fonts")
        blocks = [dict(ja=ja, zh=zh, bbox=box, fill="white", direction="vertical",
                       fixed_size=30, manual=True) for (ja,zh),box in zip(script,sample.BOXES)]
        commit(pid,name,blocks,0)


def process(pid, names, options):
    if options.get("mode") == "openvino" and options["action"] != "ocr":
        with T.OV.LocalModel(AI["openvino"]) as model:
            return _process(pid, names, options, model)
    if options.get("mode","qwen_offline") in ("qwen_offline","hybrid") and options["action"] != "ocr":
        manager = T.OllamaManager.from_config(AI["qwen_local"])
        try:
            return _process(pid, names, options, ollama=manager)
        finally:
            manager.close()
    return _process(pid, names, options)


def _process(pid, names, options, model=None, ollama=None):
    cfg = config(pid)
    order = book.pages(cfg)
    position = {n:i for i,n in enumerate(order)}
    errors = []
    action = options["action"]
    mode = options.get("mode","qwen_offline")
    if mode not in ("deepseek","hybrid","qwen_offline","openvino"):
        raise ValueError("请选择翻译模式")
    if mode == "qwen_offline" and urlsplit(AI["qwen_local"]["endpoint"]).hostname not in ("127.0.0.1","localhost","::1"):
        raise ValueError("离线翻译只允许本机 Ollama")
    target = book.translation_path(cfg,mode)
    for i,name in enumerate(names):
        if JOB.get("cancel"):
            break
        JOB.update(current=name, number=i+1)
        memory = M.load(cfg,AI)
        pending_ocr = None
        try:
            page = read_page(pid,name)
            writable(page)
            page = evaluate_page(page,{**T.base_terms(AI), **M.glossary(memory)})
            blocks = page["blocks"]
            if options.get("batch") and page["status"] in ("已完成","无文字"):
                continue
            if action=="ocr" or (action=="auto" and not blocks):
                single = dict(cfg,ocr_jsonl=str(project(pid)/"detections"/(name+".jsonl")),_ai_cfg=AI)
                if ollama is not None:
                    single["_ollama"] = ollama
                P.recognize(single,[name],options["ocr"])
                records = C.load_ocr(single)
                rec = records.get(name)
                reason = book.issue(rec,cfg,name)
                if reason:
                    raise ValueError(reason)
                book.write_json(project(pid)/"detections"/(name+".json"),rec)
                blocks = [dict(b, direction="auto", manual=False, ocr_id=book.digest([j,b["bbox"]]))
                          for j,b in enumerate(C.blocks_of(rec,cfg))]
                blocks = [clean_block(b,page["width"],page["height"]) for b in blocks]
                for b in blocks:
                    if b["prob"] < .55 and "识别置信度较低" not in b["review"]:
                        b["review"] = ["识别置信度较低", *b["review"][:7]]
                if action=="ocr" or not any(not b.get("keep") and not b.get("zh") for b in blocks):
                    commit(pid,name,blocks,page["revision"],recognized=True)
                    continue
                # The detector JSON is durable. Render once, or save OCR alone on failure.
                pending_ocr = [dict(b) for b in blocks]
            if action in ("translate","auto") and blocks:
                chosen = [j for j,b in enumerate(blocks) if not b.get("keep") and
                          (action=="translate" or not b.get("zh"))]
                if not chosen:
                    continue
                if any(not blocks[j]["ja"].strip() for j in chosen):
                    raise ValueError("请先补齐原文")
                # Keep editable OCR separate from the detector cache.
                context = prior_lines(pid,order,position[name],memory)
                if action=="auto" and memory["pages"]:
                    context += M.dialogue(blocks,0)[-6:]
                local = dict(cfg, _context=context, _learned={}, _ov=model, _ollama=ollama,
                             ocr_jsonl=str(Path(cfg["book_dir"])/"edited.jsonl"))
                book.save_ocr(local,{name:dict(file=name,blocks=[blocks[j] for j in chosen])})
                settings = dict(AI,skip_sfx_by_rule=False) if action=="translate" else AI
                results = T.translate_pages(local,settings,[name],target,mode=mode)
                state = book.read_json(book.status_path(target))[name]
                if state["state"]=="error":
                    raise ValueError(state["message"])
                for j,k in enumerate(chosen):
                    blocks[k]["translation_checked"] = False
                    blocks[k]["zh"] = results[name].get(str(j),"")
                    blocks[k]["keep"] = j in state.get("skipped",[])
                learned = local["_learned"]
                commit(pid,name,blocks,page["revision"],options["backend"],learned=learned,
                       translated={k:state.get("zh_source","unknown") for k in chosen})
                pending_ocr = None
                if learned:
                    memory["entries"].update(learned)
                    book.write_json(M.path(cfg),memory)
                    JOB["learned"] = JOB.get("learned",0)+len(learned)
            elif action=="translate" and not blocks:
                raise ValueError("请先识别或手动画框")
        except (Exception,SystemExit) as exc:
            errors.append(name+" · "+str(exc))
            if pending_ocr is not None:
                try:
                    commit(pid,name,pending_ocr,page["revision"],recognized=True)
                except Exception as save_error:
                    errors.append(name+" · 保存识别结果失败 · "+str(save_error))
            if isinstance(exc,(ImportError,SystemExit,ConnectionError,T.ProviderError,T.OV.LocalModelError)):
                break
    return errors


def worker(pid,names,opts):
    start = time.monotonic()
    JOB["stage"] = opts["action"]
    try:
        errors = process(pid,names,opts)
        JOB.update(errors=errors)
    except (Exception,SystemExit) as e:
        JOB.update(errors=[str(e)])
    finally:
        JOB.update(busy=False,cancelled=JOB.get("cancel",False),failed=len(JOB["errors"]),
                   done=max(0,JOB.get("number",0)-len(JOB["errors"])),
                   elapsed_ms=round((time.monotonic()-start)*1000),
                   stage="cancelled" if JOB.get("cancel") else "failed" if JOB["errors"] else "done")
        LOCK.release()


def project_stats(pid):
    root = project(pid)
    info = book.read_json(root/"info.json")
    manifest = book.manifest(root)
    sizes = dict(images=0,renders=0,thumbs=0)
    total = 0
    for p in root.rglob("*"):
        if A.local_file(root,p):
            size = p.stat().st_size
            part = p.relative_to(root).parts[0]
            if part in sizes:
                sizes[part] += size
            total += size
    pages = inventory(pid)
    count = sum(len(versions(pid,p["name"],p["revision"])) for p in pages)
    current = sum(f.stat().st_size for p in pages if p["revision"] and
                  A.local_file(root,f:=rendered(pid,p["name"],p["revision"])))
    return dict(title=info["title"],meta_revision=info.get("meta_revision",0),
                manifest_revision=manifest["manifest_revision"],original_bytes=sizes["images"],
                render_bytes=sizes["renders"],historical_render_bytes=sizes["renders"]-current,
                thumbnail_bytes=sizes["thumbs"],total_bytes=total,
                cleanable_versions=count,order=[p["name"] for p in pages])


def manage(pid,route,q):
    root = project(pid)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    if route.startswith("/api/project/"):
        info = book.read_json(root/"info.json")
        rev = info.get("meta_revision",0)
        if type(q.get("meta_revision")) is not int or rev!=q["meta_revision"]:
            raise _conflict("项目资料已更新，请刷新后重试")
        if route.endswith("/rename"):
            title = q["title"].strip()
            if not 1<=len(title)<=80:
                raise ApiError("项目名称须为 1–80 字")
            info.update(title=title,meta_revision=rev+1)
            book.write_json(root/"info.json",info)
            return info
        if q.get("confirmed") is not True:
            raise ApiError("请确认归档删除项目")
        dest = BASE/".trash"/(pid+"-"+stamp)
        dest.parent.mkdir(exist_ok=True)
        root.rename(dest)
        return dict(ok=True,archive=dest.name)

    if (type(q.get("manifest_revision")) is not int or
            q["manifest_revision"]!=book.manifest(root)["manifest_revision"]):
        raise _conflict("页面顺序已变化，请刷新后重试")
    names = book.pages(config(pid))
    if route.endswith("/reorder"):
        order = q.get("order",q.get("pages"))
        if not isinstance(order,list) or sorted(order)!=sorted(names):
            raise _conflict("须提供全部且不重复的页名")
        return book.set_order(root,order)
    name = q["name"]
    if name not in names:
        raise _conflict("页面已移除")
    page = read_page(pid,name)
    writable(page)
    if type(q.get("revision")) is not int or q["revision"]!=page["revision"]:
        raise _conflict("页面已更新，请刷新后重试")
    trash = root/".trash"/(stamp+"-"+name)
    paths = [root/"images"/name,state_path(pid,name),root/"history"/name,
             root/"detections"/(name+".json"),root/"detections"/(name+".jsonl"),
             root/"data"/"masks"/(Path(name).stem+".png")]
    paths.extend(root/A.asset_name(name,k) for k in ("mask_raw_path","overlay_path"))
    paths.extend(retouch.files(root,name))
    paths.extend(folder/(Path(name).stem+".png") for folder in (root/"renders").glob("*")
                 if folder.name.isdecimal())
    moved = []
    try:
        book.write_json(trash/"page_archive.json",dict(name=name,index=names.index(name),
                        manifest=book.manifest(root)))
        for path in paths:
            if path.exists():
                if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
                    raise ApiError("项目文件路径无效")
                target = trash/path.relative_to(root)
                target.parent.mkdir(parents=True,exist_ok=True)
                path.rename(target)
                moved.append((path,target))
        names.remove(name)
        result = book.set_order(root,names)
    except Exception:
        for path,target in reversed(moved):
            target.rename(path)
        raise
    return dict(ok=True,archive=trash.name,manifest_revision=result["manifest_revision"])


def _slice_rows(rows, start, end):
    if start is None and end is None:
        return rows, ""
    total = len(rows)
    if not total:
        raise ApiError("当前项目没有可导出的页面")
    try:
        s = int(start) if start not in (None, "") else 1
        e = int(end) if end not in (None, "") else total
    except (TypeError, ValueError) as exc:
        raise ApiError("导出页码须为正整数") from exc
    if not (1 <= s <= e <= total):
        raise ApiError(f"导出页码范围无效，须满足 1 ≤ 起始页 ≤ 结束页 ≤ {total}")
    return rows[s - 1 : e], f"-p{s}-{e}"


def _write_archive_page(z, path, arcname, grayscale):
    if not grayscale:
        z.write(path, arcname)
        return
    import io as _io
    with Image.open(path) as im, im.convert("L") as gray, _io.BytesIO() as buf:
        gray.save(buf, "PNG")
        z.writestr(arcname, buf.getvalue())


def export_snapshot(pid,stream,fmt,partial,start=None,end=None,grayscale=False):
    """ZIP retains original names. CBZ is lossless. PDF uses lossy JPEG pages."""
    if fmt not in ("zip","cbz","pdf"):
        raise ApiError("不支持的导出格式")
    all_rows = inventory(pid)
    rows, range_tag = _slice_rows(all_rows, start, end)
    bw_tag = "-bw" if grayscale else ""
    if fmt=="zip":
        write_export(pid,stream,rows=rows,grayscale=grayscale)
        return f"manga-cn{range_tag}{bw_tag}.zip","application/zip"
    missing = [p["name"] for p in rows if p["status"] not in ("已完成","无文字")]
    if missing and not partial:
        error = ApiError(f"有 {len(missing)} 页未完成",409,"incomplete")
        error.missing = missing
        raise error
    paths = [rendered(pid,p["name"],p["revision"]) for p in rows if p["name"] not in missing]
    if not paths:
        raise ApiError("所选范围内没有已完成的页面")
    if fmt=="pdf":
        A.write_pdf(paths,stream,grayscale=grayscale)
    else:
        with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_STORED) as z:
            for i,path in enumerate(paths,1):
                A.check_image(path)
                _write_archive_page(z, path, f"{i:06d}.png", grayscale)
    return ("manga-cn"+range_tag+bw_tag+("-partial" if partial else "")+"."+fmt,
            "application/pdf" if fmt=="pdf" else "application/vnd.comicbook+zip")


def write_export(pid,stream,rows=None,grayscale=False):
    pages = inventory(pid) if rows is None else rows
    ready = [p for p in pages if p["status"] in ("已完成","无文字")]
    if not ready:
        raise ValueError("所选范围内没有可导出的已完成页面")
    with zipfile.ZipFile(stream,"w",allowZip64=True) as z:
        for page in ready:
            n = page["name"]
            path = rendered(pid,n,page["revision"])
            with Image.open(path) as im:
                im.verify()
            _write_archive_page(z, path, Path(n).stem+".png", grayscale)
        z.writestr("manifest.json",json.dumps(pages,ensure_ascii=False,indent=2))


def _render_state(pid,name,page):
    path = rendered(pid,name,page["revision"])
    if not path.is_file():
        return "missing"
    try:
        if page.get("retouch_strokes") or page.get("overrides"):
            retouch.load(project(pid),name,page)
        with Image.open(path) as im:
            if im.format != "PNG" or im.size != (page["width"],page["height"]):
                return "corrupt"
            im.verify()
        with Image.open(path) as im:
            im.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return "corrupt"
    return "ok"


def _preview(pid, request):
    action = request["action"]
    if request.get("name") is not None and not isinstance(request["name"],str):
        raise ApiError("页名须为字符串")
    name = request.get("name") or None
    if action not in ("refine","rerender","replace"):
        raise ApiError("计划仅支持精修、重绘或译名替换")
    if action=="replace" and name:
        raise ApiError("译名替换请预览全书")
    cfg = config(pid)
    memory = M.load(cfg,AI)
    cfg["protected_terms"] = C.confirmed_layout_terms(memory)
    base = T.base_terms(AI)
    terms = {**base,**M.glossary(memory)}
    names = book.pages(cfg)
    if name is not None:
        if name not in names:
            raise ApiError("页面不存在")
        names = [name]
    pages = {}
    backend = request.get("backend","median")
    for n in names:
        page = read_page(pid,n)
        writable(page)
        if action == "rerender" and page["revision"]:
            blocks = [clean_block(b,page["width"],page["height"],check_font=False) for b in page["blocks"]]
            values = {str(i):b["zh"] for i,b in enumerate(blocks) if b["zh"] and not b["keep"]}
            rec = _render_record(pid,n,cfg,blocks)
            rec.update(retouch_strokes=page.get("retouch_strokes",[]),overrides=page.get("overrides",{}))
            digest = C.file_digest(project(pid)/"images"/n)
            page["expected_render_key"] = _render_key(cfg,rec,values,backend,digest)
            page["render_state"] = _render_state(pid,n,page)
        pages[n] = evaluate_page(page,terms)
    options = {k:request[k] for k in ("mode","context_each_side","max_calls","include_locked")
               if k in request}
    if action=="replace":
        plan = plans.replacement_plan(pid,pages,memory,request)
    else:
        plan = plans.build_plan({"pid":pid,"ai":AI},pages,memory,base,action=action,
                                name=name,backend=backend,**options)
    if (("snapshot" in request and request["snapshot"] != plan["snapshot"]) or
            ("memory_revision" in request and request["memory_revision"] != plan["memory_revision"]) or
            ("revision" in request and (not name or pages[name]["revision"] != request["revision"]))):
        raise ApiError("页面或词表已变更，请重新预览计划",409,"snapshot_conflict")
    return plan


def _expired(plan):
    try:
        return datetime.fromisoformat(plan["expires_at"]) <= datetime.now(timezone.utc)
    except (KeyError,TypeError,ValueError):
        return True


def create_plan(pid, request):
    plan = _preview(pid,request)
    folder = project(pid)/"plans"
    for old in folder.glob("p_*.json"):
        if not re.fullmatch(r"p_[0-9a-f]{24}",old.stem) or old.is_symlink():
            continue
        try:
            if _expired(book.read_json(old)):
                old.unlink(missing_ok=True)
        except (OSError,ValueError):
            continue
    book.write_json(folder/(plan["plan_id"]+".json"),plan)
    return plan


def _valid_id(value, prefix):
    if not isinstance(value,str) or not re.fullmatch(prefix+r"_[0-9a-f]{24}",value):
        raise ApiError("无效的计划、任务或候选编号")
    return value


def _conflict(message):
    return ApiError(message,409,"state_conflict")


def _confirmed_plan(pid,q):
    plan_id = _valid_id(q.get("plan_id"),"p")
    stored = book.read_json(project(pid)/"plans"/(plan_id+".json"))
    if not stored or _expired(stored):
        raise _conflict("计划已过期或不存在，请重新预览")
    if q.get("snapshot") != stored.get("snapshot") or stored.get("plan_id") != plan_id or q["action"] != stored["action"]:
        raise _conflict("计划与提交内容不一致")
    policy = stored["policy"]
    request = {k:policy[k] for k in ("action","name","mode","backend","context_each_side","max_calls","include_locked")}
    try:
        fresh = _preview(pid,request)
    except (ValueError,KeyError,FileNotFoundError) as exc:
        raise _conflict("计划已失效，请重新预览") from exc
    if any(fresh[k]!=stored.get(k) for k in ("snapshot","target_pages","provider","policy","memory_revision","action")):
        raise _conflict("页面、译名或后端已变更，请重新预览")
    provider = fresh["provider"]
    for key in ("name","mode","backend","context_each_side","include_locked"):
        if key in q and q[key] != policy[key]:
            raise _conflict("执行参数与预览不一致")
    if "provider" in q and q["provider"]!=provider:
        raise _conflict("服务配置与预览不一致")
    if "max_calls" in q and (type(q["max_calls"]) is not int or q["max_calls"] != provider["max_calls"]):
        raise _conflict("调用上限与预览不一致")
    if provider["is_cloud"]:
        confirm = q.get("cloud_confirm")
        if not isinstance(confirm,dict) or confirm.get("confirmed") is not True:
            raise ApiError("请先确认发送至云端")
        if (confirm.get("plan_id")!=plan_id or confirm.get("snapshot")!=fresh["snapshot"]
                or confirm.get("endpoint_host")!=provider["endpoint_host"]
                or type(confirm.get("max_calls")) is not int or confirm["max_calls"]!=provider["max_calls"]):
            raise _conflict("云端确认与当前预览不一致")
    return stored


def _receipt(pid,route,q):
    request_id = q.get("request_id")
    if not isinstance(request_id,str) or not request_id.strip() or len(request_id)>128:
        raise ApiError("请提供有效的 request_id")
    path = project(pid)/"requests"/(book.digest(request_id)+".json")
    fingerprint = book.digest([route,q])
    data = book.read_json(path)
    if data and data["fingerprint"]!=fingerprint:
        raise _conflict("request_id 已用于另一请求")
    previous = data.get("response")
    if previous and route=="/api/run":
        jid = previous["job_id"]
        active = JOB
        state = active if jid==active.get("job_id") else RECENT_JOBS.get(jid,{})
        previous["status"] = state.get("stage","unknown")
    return path, fingerprint, previous


def _tracked_request(route,q):
    # A concurrent retry waits for the first receipt, never for the model worker.
    with RECEIPT_LOCK:
        pid = q["id"]
        receipt,fingerprint,previous = _receipt(pid,route,q)
        if previous is not None:
            return previous
        if not LOCK.acquire(False):
            raise ApiError("后台任务进行中，请稍后再试",423,"busy",True)
        transferred = False
        try:
            if route=="/api/run":
                result = _start_plan(pid,q,receipt,fingerprint)
                transferred = True
                return result
            result = apply_replacements(pid,q) if q.get("action")=="replace" else apply_candidates(pid,q)
            book.write_json(receipt,dict(fingerprint=fingerprint,response=result))
            return result
        finally:
            if not transferred:
                LOCK.release()


def _candidate_path(pid,job_id):
    return project(pid)/"candidates"/(_valid_id(job_id,"j")+".json")


def _candidates(pid,job_id,name=None):
    data = book.read_json(_candidate_path(pid,job_id))
    if not data or data.get("id")!=pid or data.get("job_id")!=job_id:
        raise _conflict("未找到本项目的候选记录")
    if name:
        data["candidates"] = [c for c in data["candidates"] if c["name"]==name]
    return data


def apply_replacements(pid,q):
    plan_id = _valid_id(q.get("plan_id"),"p")
    plan = book.read_json(project(pid)/"plans"/(plan_id+".json"))
    if (not plan or plan.get("plan_id")!=plan_id or plan.get("action")!="replace" or
            _expired(plan) or q.get("snapshot")!=plan["snapshot"]):
        raise _conflict("替换计划失效，请重新预览")
    fresh = _preview(pid,plan["policy"])
    if fresh["snapshot"]!=plan["snapshot"]:
        raise _conflict("页面或词表已变化，请重新预览")
    ids = q.get("target_ids")
    allowed = {b["target_id"] for row in fresh["target_pages"] for b in row["targets"]}
    if not isinstance(ids,list) or len(set(ids))!=len(ids) or not set(ids)<=allowed:
        raise ApiError("替换项不属于当前预览")
    selected = set(ids)
    revisions = {}
    for row in fresh["target_pages"]:
        targets = [b for b in row["targets"] if b["target_id"] in selected]
        if not targets:
            continue
        name = row["name"]
        page = read_page(pid,name)
        if page["revision"]!=row["revision"]:
            raise _conflict("页面已变更，请重新预览")
        for item in targets:
            b = page["blocks"][item["index"]]
            if (b["block_id"],b["ja"],b["zh"])!=(item["block_id"],item["ja"],item["old_zh"]):
                raise _conflict("文字框已变更，请重新预览")
            b.update(zh=item["new_zh"],translation_checked=False,locked=True)
        updated = commit(pid,name,page["blocks"],row["revision"],page.get("backend","median"))
        revisions[name] = updated["revision"]
    return dict(ok=True,revisions=revisions,changed=len(ids))


def apply_candidates(pid,q):
    data = _candidates(pid,q["job_id"])
    name, ids = q["name"], q["candidate_ids"]
    if not isinstance(ids,list) or not all(isinstance(cid,str) for cid in ids) or len(ids)!=len(set(ids)):
        raise ApiError("请选择有效且不重复的候选编号")
    group = [c for c in data["candidates"] if c["name"]==name]
    if not group or name not in book.pages(config(pid)):
        raise _conflict("该任务没有此页候选")
    page = read_page(pid,name)
    writable(page)
    if type(q["revision"]) is not int or page["revision"]!=q["revision"] or any(
            c["revision"]!=page["revision"] for c in group):
        raise _conflict("页面已更新，请重新精修")
    if any(c.get("decision") for c in group):
        raise _conflict("本页候选已处理")
    by_id = {c["candidate_id"]:c for c in group}
    blocks = {b["block_id"]:(i,b) for i,b in enumerate(page["blocks"])}
    changed = {}
    for cid in ids:
        c = by_id.get(cid)
        if not c or c["block_id"] not in blocks:
            raise _conflict("候选不属于本页或文字框不存在")
        if c["status"] not in ("improved","needs_review"):
            raise _conflict("不能采纳已拦截或生成失败的候选")
        i,b = blocks[c["block_id"]]
        if (b.get("locked") or b.get("keep") or b.get("translation_checked") or
                book.digest([b["ja"],b["zh"]])!=c["input_digest"]):
            raise _conflict("文字框已更新或受保护，请重新精修")
        b.update(zh=c["candidate_zh"],translation_checked=False,locked=False)
        changed[i] = c["source"]
    if changed:
        page = commit(pid,name,page["blocks"],page["revision"],page.get("backend","median"),translated=changed)
    for c in group:
        c["decision"] = "accepted" if c["candidate_id"] in ids else "rejected"
    book.write_json(_candidate_path(pid,q["job_id"]),data)
    return page


def _new_job(pid,action,total):
    if JOB.get("job_id"):
        RECENT_JOBS[JOB["job_id"]] = JOB.copy()
        if len(RECENT_JOBS)>32:
            del RECENT_JOBS[next(iter(RECENT_JOBS))]
    return dict(id=pid,job_id="j_"+secrets.token_hex(12),action=action,busy=True,cancel=False,
                _started=time.monotonic(),
                stage="starting",current="",number=0,total=total,errors=[],done=0,skipped=0,
                failed=0,cancelled=False,calls=0,elapsed_ms=0)


def _job_status(job_id=None):
    active = JOB
    if job_id and job_id!=active.get("job_id"):
        active = RECENT_JOBS.get(_valid_id(job_id,"j"))
        if active is None:
            raise _conflict("未找到任务")
    result = active.copy()
    started = result.pop("_started",None)
    if started is not None and result["busy"]:
        result["elapsed_ms"]=round((time.monotonic()-started)*1000)
    return result


def _refine_job(pid,plan,job):
    cfg = config(pid)
    memory = M.load(cfg,AI)
    base = T.base_terms(AI)
    mode = plan["policy"]["mode"]
    data = dict(id=pid,job_id=job["job_id"],plan_id=plan["plan_id"],candidates=[])
    path = _candidate_path(pid,job["job_id"])
    book.write_json(path,data)
    limit = plan["provider"]["max_calls"]
    if not limit:
        return
    if book.digest(memory)!=plan["memory_revision"]:
        raise _conflict("翻译记忆有变更，请重新预览")
    preview = plan["provider"]["send_preview"]
    offset = 0
    with ExitStack() as stack:
        if mode=="openvino":
            cfg["_ov"] = stack.enter_context(T.OV.LocalModel(AI["openvino"]))
        elif mode=="qwen_offline":
            cfg["_ollama"] = T.OllamaManager.from_config(AI["qwen_local"])
            stack.callback(cfg["_ollama"].close)
        for i,row in enumerate(plan["target_pages"],1):
            if job["cancel"] or job["calls"]>=limit:
                break
            if not row["selected"]:
                continue
            job.update(current=row["name"],number=i)
            end = offset+len(row["targets"])
            if [plans.refine_payload(t,memory["style"],memory["entries"]) for t in row["targets"]] != preview[offset:end]:
                raise _conflict("发送内容有变更，请重新预览")
            offset = end
            results = T.propose_lines(cfg,AI,row["targets"],mode=mode,style=memory["style"],
                                      memory_entries=memory["entries"],base_terms=base,
                                      progress=job,max_calls=limit)
            for item in results:
                item.update(name=row["name"],revision=row["revision"])
                if item["status"]=="error":
                    job["failed"]+=1
                    job["errors"].append(row["name"]+" · "+item["reason"])
                else:
                    job["done"]+=1
            data["candidates"].extend(results)
            book.write_json(path,data)


def _rerender_job(pid,plan,job):
    backend = plan["policy"]["backend"]
    engine = None
    for i,row in enumerate(plan["target_pages"],1):
        if job["cancel"]:
            break
        if not row["selected"]:
            continue
        name = row["name"]
        job.update(current=name,number=i)
        try:
            page = read_page(pid,name)
            if backend=="lama" and engine is None:
                engine = _require_lama()
            if job["cancel"]:
                break
            commit(pid,name,page["blocks"],row["revision"],backend,engine=engine)
            job["done"]+=1
        except Exception as exc:
            job["failed"]+=1
            job["errors"].append(name+" · "+str(exc))
            if isinstance(exc,ApiError) and exc.status==503:
                job["status"]=503
                break


def _plan_worker(pid,plan,job):
    start = time.monotonic()
    try:
        job["stage"]=plan["action"]
        if plan["action"]=="refine":
            _refine_job(pid,plan,job)
        else:
            _rerender_job(pid,plan,job)
    except (Exception,SystemExit) as exc:
        job["failed"]+=1
        job["errors"].append(str(exc))
    finally:
        job.update(cancelled=job["cancel"],elapsed_ms=round((time.monotonic()-start)*1000),
                   stage="cancelled" if job["cancel"] else "failed" if job["failed"] else "done",busy=False)
        LOCK.release()


def _start_plan(pid,q,receipt,fingerprint):
    global JOB
    plan = _confirmed_plan(pid,q)
    job = _new_job(pid,plan["action"],len(plan["target_pages"]))
    job["skipped"]=sum(len(p["skipped"]) for p in plan["target_pages"])
    result = {"ok":True,"job_id":job["job_id"]}
    # Reserve the id before any model request, including when the HTTP reply is lost.
    book.write_json(receipt,dict(fingerprint=fingerprint,response=result))
    JOB = job
    try:
        threading.Thread(target=_plan_worker,args=(pid,plan,job),daemon=True).start()
    except Exception:
        job.update(busy=False,stage="failed",failed=1)
        receipt.unlink(missing_ok=True)
        raise
    return result


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
        # Public instance identifier, rotated on each launch. Never a credential.
        self.workspace_id = secrets.token_hex(16)


def requested_port(cli_port=None, env=None):
    if cli_port is None:
        cli_port = (os.environ if env is None else env).get("MANGA_CN_PORT")
    if cli_port is None:
        return None
    if not re.fullmatch(r"[0-9]{1,5}", str(cli_port)) or not 1 <= int(cli_port) <= 65535:
        raise ValueError("端口无效，请为 --port 或 MANGA_CN_PORT 指定 1–65535 的整数")
    return int(cli_port)


def open_server(handler, cli_port=None, env=None):
    explicit = requested_port(cli_port, env)
    ports = [explicit] if explicit is not None else [*range(8765, 8781), 0, 0]
    for port in ports:
        if explicit is None and port == 8865:
            continue
        try:
            server = LocalServer(("127.0.0.1", port), handler)
        except OSError as exc:
            if (exc.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013)
                    and getattr(exc, "winerror", None) not in (10048, 10013)):
                raise
            if explicit is not None:
                raise RuntimeError(f"端口 {port} 已被占用或无权绑定，请指定其他端口") from exc
            continue
        if explicit is None and server.server_port == 8865:
            server.server_close()
            continue
        return server
    raise RuntimeError("没有可用的本机端口，请使用 --port 指定空闲端口")


def _try_lock(lock):
    # Only byte zero is locked. A second process can still read the metadata.
    lock.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise
        return False
    return True


def _verified_port(lock, explicit):
    try:
        lock.seek(1)
        record = json.loads(lock.read(512))
        port, identity = record["port"], record["workspace"]
        if type(port) is not int or not 1 <= port <= 65535 or not re.fullmatch(r"[a-f0-9]{32}", identity):
            raise ValueError
        # Direct loopback only. Never follow redirects or use system proxies.
        conn = HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("GET", "/api/health", headers={"Host":f"127.0.0.1:{port}"})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError
            payload = json.loads(response.read(512))
            if payload.get("ok") is not True or payload.get("workspace") != identity:
                raise ValueError
        finally:
            conn.close()
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise RuntimeError("工作区已锁定，无法验证运行实例。请稍后重试或检查原启动窗口。") from exc
    if explicit is not None and explicit != port:
        raise RuntimeError(f"工作台已在端口 {port} 运行，不能用端口 {explicit} 重复打开同一工作区")
    return port


@contextmanager
def workspace_server(cli_port=None, env=None):
    explicit = requested_port(cli_port, env)
    BASE.mkdir(parents=True, exist_ok=True)
    # No truncation before ownership. Closing the handle releases the OS lock
    # even after an exception; an unlocked record left by a crash is obsolete.
    with (BASE / ".studio.lock").open("a+b", buffering=0) as lock:
        if not _try_lock(lock):
            yield None, _verified_port(lock, explicit)
            return
        lock.truncate(1)
        with open_server(Handler, explicit, env={}) as server:
            seed()
            record = {"port":server.server_port, "workspace":server.workspace_id}
            lock.write(json.dumps(record).encode("ascii"))
            try:
                yield server, server.server_port
            finally:
                lock.truncate(1)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send_body(self, data, mime, status=200, attachment=False, *, immutable=False):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","private, max-age=3600" if immutable else "no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        if attachment:
            download = "manga-cn.zip" if attachment is True else attachment
            self.send_header("Content-Disposition",f'attachment; filename="{download}"')
        self.end_headers()
        if isinstance(data,bytes):
            self.wfile.write(data)
        else:
            shutil.copyfileobj(data,self.wfile)

    def reply(self, data, status=200):
        self.send_body(json.dumps(data,ensure_ascii=False).encode(),"application/json; charset=utf-8",status)

    def handle_request(self, post):
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}",f"localhost:{port}") or (post and (self.headers.get("Origin") != "http://"+host
                or self.headers.get("X-Studio")!="local")):
            return self.send_error(403)
        u=urlsplit(self.path)
        route=u.path
        q={k:v[0] for k,v in parse_qs(u.query).items()}
        if not post:
            if route=="/api/health":
                return self.reply({"ok":True, "workspace":self.server.workspace_id})
            if route in STATIC_ROUTES:
                file,mime=STATIC_ROUTES[route]
                return self.send_body((STATIC/file).read_bytes(),mime+"; charset=utf-8")
            if not route.startswith("/api/"):
                return self.send_error(404)
            if not post and route=="/api/fonts":
                return self.reply(block_style.catalogue(C.DEFAULT_CONFIG))
            if route=="/api/projects":
                return self.reply(projects())
            if route=="/api/job":
                return self.reply(_job_status(q.get("job_id")))
            if route=="/api/env":
                from doctor import inspect_env
                return self.reply(inspect_env(AI))
        if post:
            length=int(self.headers.get("Content-Length","0"))
            if length < 0:
                raise ApiError("无效的数据长度")
            if route not in ("/api/upload","/api/import","/api/project/restore"):
                if length>2**21:
                    raise ApiError("数据量超限",413,"payload_too_large")
                q=json.loads(self.rfile.read(length)) if length else {}
                if not isinstance(q,dict):
                    raise ApiError("请求须为 JSON 对象")
            if route=="/api/cancel":
                active=JOB
                if "job_id" in q and q["job_id"]!=active.get("job_id"):
                    raise _conflict("任务已切换，未取消其他任务")
                if active.get("busy"):
                    active["cancel"]=True
                return self.reply({})
            planned = route=="/api/run" and q.get("action") in ("refine","rerender")
            if planned or route=="/api/apply":
                return self.reply(_tracked_request(route,q),202 if planned else 200)
            # Serialize competing saves only after reading the request body. The
            # next tab must compare its revision against the newly published page.
            if route=="/api/save":
                with SAVE_QUEUE:
                    return self._dispatch(post,route,q,length)
        return self._dispatch(post,route,q,length if post else 0)

    def _dispatch(self,post,route,q,length):
        global JOB
        if post:
            if not LOCK.acquire(False):
                raise ApiError("后台任务进行中，请稍后再试",423,"busy",True)
        transferred=False
        try:
            if post and route in ("/api/import","/api/project/restore"):
                fmt = "backup" if route=="/api/project/restore" else q.get("format")
                title = q.get("title","").strip() or "导入漫画"
                if len(title)>80:
                    raise ApiError("项目名称不能超过 80 字")
                return self.reply(A.import_book(BASE,self.rfile,length,fmt,secrets.token_hex(8),
                                                title,int(q.get("dpi",150))))
            if post and route=="/api/new":
                return self.reply({"id":create(q["title"])})
            pid=q["id"]
            project(pid)
            if not post and route=="/api/project/stats":
                return self.reply(project_stats(pid))
            if post and route in ("/api/project/rename","/api/project/delete","/api/pages/reorder","/api/page/delete"):
                return self.reply(manage(pid,route,q))
            if not post and route=="/api/terms/export":
                data = M.confirmed_terms(M.load(config(pid),AI))
                return self.send_body(json.dumps(data,ensure_ascii=False,indent=2).encode(),
                                      "application/json; charset=utf-8",attachment="manga-terms.json")
            if post and route=="/api/terms/preview":
                return self.reply(M.preview_terms(M.load(config(pid),AI),q.get("entries",q.get("terms"))))
            if not post and route=="/api/candidates":
                return self.reply(_candidates(pid,q["job_id"],q.get("name")))
            if post and route=="/api/plan":
                return self.reply(create_plan(pid,q))
            if route=="/api/memory":
                cfg = config(pid)
                memory = M.load(cfg,AI)
                if post:
                    if q.get("revision") != book.digest(memory):
                        raise ApiError("本书词表已更新，请重新打开后编辑",409,"memory_conflict")
                    memory = M.validate(q["memory"])
                    book.write_json(M.path(cfg),memory)
                return self.reply(dict(memory=memory,revision=book.digest(memory),styles=list(M.STYLES),
                                       local=T.OV.model_paths(AI.get("openvino",{})) is not None))
            if post and route=="/api/upload":
                add_file(pid,q["name"],self.rfile,length)
                return self.reply({})
            if not post and route=="/api/pages":
                return self.reply(inventory(pid))
            if post and route=="/api/prune-project":
                return self.reply(prune_project(pid,q["revisions"]))
            if not post and route in ("/api/export","/api/project/backup"):
                with tempfile.TemporaryFile() as f:
                    with LOCK:
                        if route=="/api/project/backup":
                            A.backup(project(pid),book.pages(config(pid)),f)
                            download,mime = "manga-cn.mcn.zip","application/zip"
                        else:
                            download,mime = export_snapshot(
                                pid,f,q.get("format","zip"),q.get("partial")=="1",
                                start=q.get("start"),end=q.get("end"),
                                grayscale=q.get("grayscale")=="1",
                            )
                    f.seek(0)
                    return self.send_body(f,mime,attachment=download)
            if post and route=="/api/run":
                names=book.pages(config(pid))
                if q.get("name"):
                    names=[book.resolve(config(pid),q["name"])]
                if not names or q["action"] not in ("ocr","translate","auto"):
                    raise ValueError("请先导入页面")
                q["batch"] = not bool(q.get("name"))
                JOB = _new_job(pid,q["action"],len(names))
                threading.Thread(target=worker,args=(pid,names,q),daemon=True).start()
                transferred=True
                return self.reply({"ok":True})
            name=q["name"]
            if (Path(name).name != name or any(c in name for c in "/\\:") or
                    Path(name).suffix.lower() not in book.EXTS or
                    not (project(pid)/"images"/name).is_file()):
                raise ValueError("页面不存在")
            page=read_page(pid,name)
            if not post and route=="/api/history":
                return self.reply(versions(pid,name,page["revision"]))
            if post and route=="/api/prune":
                return self.reply(prune_history(pid,name,q["revision"]))
            if not post and route=="/api/page":
                return self.reply(evaluate_page(page,terms_for(config(pid))))
            if not post and route=="/api/image":
                output = q.get("out")=="1"
                revision = page["revision"] if output else 0
                versioned = output and "v" in q
                if versioned:
                    version = int(q["v"])
                    if not 0 <= version <= revision:
                        raise ValueError("页面版本不存在")
                    revision = version
                path=rendered(pid,name,revision)
                immutable = not output or (versioned and revision > 0)
                if q.get("thumb"):
                    return self.send_body(thumbnail(pid,path),"image/jpeg",immutable=immutable)
                with Image.open(path) as im:
                    mime=im.get_format_mimetype()
                with path.open("rb") as f:
                    return self.send_body(f,mime,immutable=immutable)
            if post and route in ("/api/save","/api/restore"):
                if route=="/api/restore":
                    return self.reply(restore(pid,name,q["revision"],int(q["version"])))
                return self.reply(commit(pid,name,q["blocks"],q["revision"],q["backend"],
                                         retouch_strokes=q.get("retouch_strokes",_PRESERVE_STROKES)))
            self.send_error(404)
        finally:
            if post and not transferred:
                LOCK.release()

    def request_safe(self,post):
        try:
            self.handle_request(post)
        except (BrokenPipeError,ConnectionResetError):
            pass
        except A.ArchiveError as exc:
            self.reply(dict(error=str(exc),code="archive_error",retryable=False),exc.status)
        except ApiError as exc:
            if hasattr(exc,"missing"):
                return self.reply(dict(error=str(exc),code=exc.code,missing=exc.missing,retryable=False),exc.status)
            self.reply(dict(error=str(exc),code=exc.code,retryable=exc.retryable),exc.status)
        except (T.ProviderError,T.OV.LocalModelError,ImportError,ConnectionError,TimeoutError) as exc:
            self.reply(dict(error=str(exc),code="backend_unavailable",retryable=True),503)
        except (Exception,SystemExit) as exc:
            self.reply(dict(error=str(exc),code="invalid_request",retryable=False),400)

    def do_GET(self):
        self.request_safe(False)

    def do_POST(self):
        self.request_safe(True)


def serve(cli_port=None, no_browser=False):
    with workspace_server(cli_port) as (server, port):
        url = f"http://127.0.0.1:{port}/"
        print("请保留此窗口，工作台地址" if server else "工作台已在运行", url, flush=True)
        if not no_browser:
            try:
                if os.name == "nt":
                    os.startfile(url)
                else:
                    webbrowser.open(url)
            except OSError:
                print("无法打开默认浏览器，请手动复制上方地址。")
        if server is None:
            return
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        serve(args.port, args.no_browser)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__=="__main__":
    main()
