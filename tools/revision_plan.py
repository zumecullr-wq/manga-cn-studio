"""Read-only planning on page snapshots. Storage and providers belong to the caller."""
from datetime import datetime, timedelta, timezone
import secrets
from urllib.parse import urlsplit

import book
import translation_memory as M


def inspect_block(block, terms):
    ja, zh = block.get("ja",""), block.get("zh","")
    issues = [] if block.get("keep") else M.review_details(ja,zh,terms)
    if block.get("source_changed") and zh and not block.get("keep"):
        issues.append(dict(code="source_changed",severity="warn",message="原文已修改，请核对译文",
                           evidence=ja[:160],rule_version=M.RULE_VERSION))
    locked = dict(M.matches(ja,terms))
    key = book.digest([block.get("block_id"), ja, zh, bool(block.get("keep")),
                       block.get("speaker",""), locked,
                       [(i["code"],i["rule_version"]) for i in issues]])
    return issues, locked, key


def _skip(block, issues, key, include_locked):
    if block.get("keep"):
        return "keep"
    if not block.get("zh","").strip():
        return "empty_zh"
    if block.get("review") and not block.get("checked"):
        return "ocr_unreviewed"
    if block.get("translation_checked") and block.get("review_key",key) == key:
        return "checked"
    if block.get("locked") and not include_locked:
        return "locked"
    if not issues:
        return "clean"
    return None


CONSTRAINTS = {
    "age_exact":"保留年龄段与性别，勿译成确切岁数、年代或大岁",
    "number_or_unit_change":"保留原文数字和单位，不凭空添加秒等量词",
    "unexpected_english":"勿混入原文没有的英文",
    "role_conflict":"勿凭中性敬称添加职业",
    "kana_leftover":"译完日文假名",
    "negation_mismatch":"核对否定含义与反问语气",
    "term_mismatch":"使用指定译名",
    "source_changed":"按最新原文重译",
}


def refine_payload(target, style, entries):
    """Single allowlist for both preview and the actual request body."""
    lines = [{k:line[k] for k in ("ja","zh","speaker") if k in line}
             for line in target.get("context",[])[:4]]
    names = {line.get("speaker") for line in [target,*lines]}
    names.update(target.get("locked_terms",{}))
    notes = {k:v["note"] for k,v in entries.items() if k in names
             and v.get("kind")=="character" and v.get("note") and not M.is_candidate(k,v)}
    rules = dict.fromkeys(CONSTRAINTS.get(i["code"],"完整翻译，不漏掉原意") for i in target["issues"])
    return dict(ja=target["ja"],style=style,context=lines,locked_terms=target.get("locked_terms",{}),
                character_notes=notes,constraint="；".join(rules))


def _provider(cfg, action, mode, backend):
    if action == "rerender":
        return dict(backend=backend, is_cloud=False, endpoint_host=None, max_calls=0, send_preview=[])
    ai = cfg.get("ai",cfg)
    cloud = mode == "deepseek"
    settings = ai.get("deepseek" if cloud else "qwen_local",{})
    host = None
    if mode != "openvino":
        default = "https://api.deepseek.com" if cloud else "http://127.0.0.1:11434"
        parsed = urlsplit(settings.get("endpoint") or default)
        host = parsed.hostname
        if not host or parsed.scheme not in ("http","https"):
            raise ValueError("翻译服务地址无效")
        if not cloud and host not in ("127.0.0.1","localhost","::1"):
            raise ValueError("离线翻译只允许本机 Ollama")
    return dict(backend=mode, is_cloud=cloud, endpoint_host=host, max_calls=0, send_preview=[])


def replacement_plan(pid,pages,memory,request):
    options = {key:request[key].strip() for key in ("src_term","old_zh","new_zh")}
    if any(not 1<=len(v)<=60 for v in options.values()) or options["old_zh"]==options["new_zh"]:
        raise ValueError("请填写 1–60 字的原词及不同的新旧译名")
    include = request.get("include_locked",False)
    if type(include) is not bool:
        raise ValueError("保护框选项无效")
    options.update(action="replace",include_locked=include)
    old,new = options["old_zh"],options["new_zh"]
    rows = []
    for name,page in pages.items():
        row = dict(name=name,revision=page["revision"],selected=False,targets=[],skipped=[])
        for i,b in enumerate(page["blocks"]):
            base = dict(index=i,block_id=b["block_id"])
            if b.get("keep"):
                reason = "keep"
            elif b.get("locked") and not include:
                reason = "locked"
            elif not any(M.matches(b["ja"],{options["src_term"]:old})):
                reason = "source_miss"
            elif old not in b["zh"]:
                reason = "translation_miss"
            elif len(b["zh"].replace(old,new))>2000:
                reason = "too_long"
            else:
                row["selected"] = True
                row["targets"].append(dict(**base,target_id=book.digest([name,b["block_id"]])[:24],
                    ja=b["ja"],old_zh=b["zh"],new_zh=b["zh"].replace(old,new),locked=b["locked"]))
                continue
            row["skipped"].append(dict(**base,reason=reason))
        rows.append(row)
    revision = book.digest(memory)
    now = datetime.now(timezone.utc)
    return dict(plan_id="p_"+secrets.token_hex(12),action="replace",policy=options,
                created_at=now.isoformat(),expires_at=(now+timedelta(minutes=15)).isoformat(),
                snapshot=book.digest([pid,options,rows,revision]),memory_revision=revision,target_pages=rows)


def build_plan(cfg, pages_data, memory, base_terms, *, action, name=None, mode=None, backend=None,
               context_each_side=2, max_calls=None, include_locked=False):
    """pages_data is an ordered name -> page mapping or a list of pages with names.
    For rerender the caller supplies expected_render_key and render_state per page.
    """
    if action not in ("refine","rerender"):
        raise ValueError("计划仅支持 refine 或 rerender")
    if type(context_each_side) is not int or not 0 <= context_each_side <= 3:
        raise ValueError("前后文条数须在 0 到 3 之间")
    if max_calls is not None and (type(max_calls) is not int or max_calls < 0):
        raise ValueError("调用上限须为非负整数")
    if type(include_locked) is not bool:
        raise ValueError("include_locked 必须为布尔值")
    mode = "qwen_offline" if mode is None else mode
    backend = "median" if backend is None else backend
    if mode not in ("openvino","qwen_offline","deepseek") or backend not in ("median","lama"):
        raise ValueError("无效的翻译或重绘后端")
    context_each_side = min(context_each_side,2)
    pages = list(pages_data.items()) if isinstance(pages_data,dict) else [(p["name"],p) for p in pages_data]
    if name:
        pages = [(n,p) for n,p in pages if n == name]
    if not pages:
        raise ValueError("未找到计划所需的页面")
    terms = {**base_terms, **M.glossary(memory)}
    provider = _provider(cfg,action,mode,backend)
    rows = []
    for page_name,page in pages:
        row = dict(name=page_name, revision=page["revision"], targets=[], skipped=[], selected=False)
        rows.append(row)
        if action == "rerender":
            key = page.get("expected_render_key")
            state = page.get("render_state","missing")
            if not page["revision"]:
                row["skipped"].append(dict(reason="unprocessed"))
            elif state == "ok" and key and page.get("render_key") == key:
                row["skipped"].append(dict(reason="render_up_to_date"))
            else:
                row.update(selected=True,reason="render_changed" if state=="ok" else "render_"+state)
            row["render_key"] = key
            continue
        blocks = page.get("blocks",[])
        reviewed = [inspect_block(b,terms) for b in blocks]
        for i,b in enumerate(blocks):
            issues,locked,key = reviewed[i]
            reason = _skip(b,issues,key,include_locked)
            if not reason and max_calls is not None and provider["max_calls"] >= max_calls:
                reason = "max_calls"
            ident = dict(index=i,block_id=b["block_id"])
            if reason:
                row["skipped"].append(dict(**ident,reason=reason))
                continue
            # Never reach outside the selected page or send a context line as a target.
            lines = []
            for j in range(max(0,i-context_each_side),min(len(blocks),i+context_each_side+1)):
                if j == i:
                    continue
                other = blocks[j]
                if reviewed[j][0] and not (other.get("translation_checked") and
                                            other.get("review_key",reviewed[j][2]) == reviewed[j][2]):
                    continue
                lines.extend(M.dialogue([other],0))
            context = M.safe_context(lines,terms,memory["entries"])
            content = dict(ja=b["ja"],zh=b["zh"],issues=issues,context=context,locked_terms=locked,
                           speaker=b.get("speaker",""),locked=bool(b.get("locked")))
            row["targets"].append(dict(**ident,**content))
            row["selected"] = True
            provider["max_calls"] += 1
            provider["send_preview"].append(refine_payload(content,memory["style"],memory["entries"]))
    revision = book.digest(memory)
    policy = dict(action=action, name=name, mode=mode, backend=backend,
                  context_each_side=context_each_side, max_calls=max_calls,
                  include_locked=include_locked, rule_version=M.RULE_VERSION)
    if action == "refine":
        ai = cfg.get("ai",cfg)
        section = {"qwen_offline":"qwen_local","openvino":"openvino"}.get(mode,"deepseek")
        settings = ai.get(section,{})
        # Bind the destination/model without persisting credentials or local paths.
        policy["provider_digest"] = book.digest({k:str(settings.get(k,"")) for k in
            ("endpoint","model","model_dir","device","temperature","seed","max_new_tokens")})
    snapshot = book.digest([cfg.get("pid"), rows, revision, base_terms, policy, provider])
    now = datetime.now(timezone.utc)
    return dict(plan_id="p_"+secrets.token_hex(12), action=action, snapshot=snapshot,
                created_at=now.isoformat(), expires_at=(now+timedelta(minutes=15)).isoformat(),
                memory_revision=revision, policy=policy, target_pages=rows, provider=provider)
