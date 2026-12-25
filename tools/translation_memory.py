"""Project-scoped terminology, paired dialogue context and deterministic review."""
from pathlib import Path
from collections import Counter
from decimal import Decimal
import re
import unicodedata

import book

STYLES = {
    "自然口语": "像日常对话一样自然，保留人物的敬语、情绪和说话习惯。",
    "忠实原文": "准确保留原句信息、逻辑、称呼和语气，避免意译、增删和过度润色。",
    "漫画汉化": "用简练有节奏的中文对白，保留停顿、强调和笑点，兼顾气泡长度。",
}


def path(cfg):
    return Path(cfg["book_dir"]) / "translation_memory.json"


def validate(data):
    style, depth = data.get("style"), data.get("pages")
    if style not in STYLES or type(depth) is not int or not 0 <= depth <= 5:
        raise ValueError("请选择翻译风格和 0 至 5 页前文")
    entries = {}
    for word, row in data["entries"].items():
        src = word.strip()
        zh, kind = row["zh"].strip(), row["kind"]
        note = row.get("note", "").strip()
        if not 1 <= len(src) <= 60 or not 1 <= len(zh) <= 60 or len(note) > 160:
            raise ValueError("请填写原词和译名（各不超过 60 字），备注不超过 160 字")
        if kind not in ("character", "term") or src in entries:
            raise ValueError("请检查词条类型和重复的原词")
        entries[src] = dict(zh=zh, kind=kind, note=note, auto=bool(row.get("auto")))
        if is_candidate(src,entries[src]):
            entries[src]["kind"] = "character"
    return dict(style=style, pages=depth, entries=entries)


MAX_TERMS = 2000


def confirmed_terms(memory):
    return {"entries":{k:v for k,v in memory["entries"].items() if v["auto"] is False}}


def preview_terms(memory,entries):
    if isinstance(entries,dict) and isinstance(entries.get("entries"),dict) and "zh" not in entries["entries"]:
        entries = entries["entries"]
    if not isinstance(entries,dict) or len(entries)>MAX_TERMS:
        raise ValueError(f"词条须为 JSON 对象，最多 {MAX_TERMS} 条")
    if any(row.get("auto",False) is not False for row in entries.values()):
        raise ValueError("仅支持人工确认的词条")
    incoming = validate(dict(memory,entries=entries))["entries"]
    current = memory["entries"]
    if len(current.keys()|incoming.keys())>MAX_TERMS:
        raise ValueError(f"合并后最多 {MAX_TERMS} 条")
    result = dict(additions={},conflicts={},unchanged=[],revision=book.digest(memory))
    for word,row in incoming.items():
        if word not in current:
            result["additions"][word] = row
        elif row!=current[word]:
            result["conflicts"][word] = dict(current=current[word],incoming=row)
        else:
            result["unchanged"].append(word)
    return result


def load(cfg, ai):
    file = path(cfg)
    if file.exists():
        return validate(book.read_json(file))
    legacy = book.read_json(file.with_name("glossary_runtime.json"))
    # Runtime glossaries were learned automatically, without confirmation metadata.
    # Apply the same candidate filter as new books without rewriting the old file.
    entries = {k: dict(zh=v, kind="term", auto=True) for k,v in legacy.items()
               if isinstance(v, str) and 0 < len(k.strip()) <= 60 and 0 < len(v.strip()) <= 60}
    return validate(dict(style=ai.get("style", "自然口语"), pages=ai.get("context_pages", 3),
                         entries=entries))


# An honorific is not evidence of an occupation. Never turn a model's first
# guess about a person's role into mandatory terminology, including old books.
HONORIFIC = re.compile(r"(?:さん|くん|君|様|ちゃん|殿|さま|先生)$")
ZH_SUFFIX = re.compile(r"(?:先生|女士|小姐|同学|君|桑|酱|阁下)$")
ROLE = re.compile(r"(?:医生|大夫|医师|护士|院长|主任|教授|老师|警官|警察|律师|经理|社长|患者|病人)")
JP_ROLE = re.compile(r"医者|医師|医員|看護|院長|主任|教授|先生|教師|警察|刑事|弁護|部長|社長|患者|病人")
NEUTRAL = re.compile(r"(?:さん|くん|君|様|ちゃん|殿|さま)")


def is_candidate(src, row):
    if not row.get("auto"):
        return False
    return (row["kind"] == "character" or bool(HONORIFIC.search(src))
            or bool(ROLE.search(row["zh"]) and not JP_ROLE.search(src)
                    and not re.search(r"医|師|看護|警|職",src)))


def glossary(memory):
    """Only explicit names and ordinary terms can be mandatory."""
    return {k:row["zh"] for k,row in memory["entries"].items() if not is_candidate(k,row)}


def name_hints(entries, locked):
    """Offer a spelling, without attaching title, gender or occupation to the name."""
    hints = {}
    for src,row in entries.items():
        if not is_candidate(src,row):
            continue
        name = HONORIFIC.sub("",src)
        zh = ZH_SUFFIX.sub("",row["zh"])
        if (not 2 <= len(name) <= 12 or not 1 <= len(zh) <= 12
                or ROLE.search(zh) or JP_ROLE.search(name)
                or any(k in src or name in k for k in locked)
                or name in ("あなた","わたし","オレ","オレさ","僕ら","みんな")):
            continue
        hints.setdefault(name,set()).add(zh)
    return {name:next(iter(values)) for name,values in hints.items() if len(values)==1}


def role_conflict(src, dst, locked):
    """Flag likely invented titles. A user-confirmed rendering has precedence."""
    if not NEUTRAL.search(src) or not ROLE.search(dst):
        return False
    remaining = dst
    for _,term in matches(src,locked):
        if ROLE.search(term):
            remaining = remaining.replace(term,"")
    if not ROLE.search(remaining):
        return False
    # A separate role word in the sentence does not endorse a title on a name.
    if not JP_ROLE.search(src):
        return True
    for match in re.finditer(r"([\u3400-\u9fffァ-ヺ]{2,8})(?:さん|くん|君|様|ちゃん|さま)",src):
        if re.search(re.escape(match[1][-1])+ROLE.pattern,remaining):
            return True
    return False


def safe_context(lines, locked, entries):
    suspect = {src:row["zh"] for src,row in entries.items()
               if is_candidate(src,row) and ROLE.search(row["zh"])}
    return [line for line in lines
            if not role_conflict(line["ja"],line["zh"],locked)
            and not any(key in line["ja"] and val in line["zh"] for key,val in suspect.items())
            and not any(val not in line["zh"] for _,val in matches(line["ja"],locked))]


def proposals(parsed, chunk, translated):
    """A suggested pair needs literal evidence in the same newly translated block."""
    entries = {}
    for field, kind in (("characters", "character"), ("new_terms", "term")):
        pairs = parsed.get(field)
        if not isinstance(pairs, dict):
            continue
        for src, zh in pairs.items():
            if not isinstance(zh, str):
                continue
            src, zh = src.strip(), zh.strip()
            if not (2 <= len(src) <= 24 and 1 <= len(zh) <= 24):
                continue
            if re.search(r"[\n。，、？！!?：:]", src+zh) or not re.search(r"\w", src):
                continue
            if any(src in item["text"] and zh in translated.get(str(item["i"]), "") for item in chunk):
                row = dict(zh=zh, kind=kind, note="", auto=True)
                if is_candidate(src,row):
                    row["kind"] = "character"
                entries.setdefault(src,row)
    return entries


def dialogue(blocks, offset, translations=None):
    lines = []
    for i,b in enumerate(blocks):
        ja = b.get("ja","").strip()
        zh = (translations.get(str(i),"") if translations is not None else b.get("zh","")).strip()
        if b.get("keep") or not ja or not zh:
            continue
        if b.get("review") and not b.get("checked"):
            continue
        if translations is None and b.get("translation_review") and not b.get("translation_checked"):
            continue
        line = dict(page=offset, ja=ja[:120], zh=zh[:120])
        if b.get("speaker"):
            line["speaker"] = b["speaker"]
        lines.append(line)
    return lines


def previous(order, index, depth, get_lines):
    """Never consult later pages. Reserve space for each preceding page."""
    if not depth:
        return []
    result = []
    for j in range(max(0,index-depth), index):
        result.extend(get_lines(order[j], j-index)[-max(1, 15//depth):])
    return result


def matches(text, glossary):
    found = []
    for src in sorted(glossary, key=len, reverse=True):
        if not src or not glossary[src]:
            continue
        pattern = re.escape(src)
        if src.isascii() and src.isalnum():
            pattern = r"(?<![a-zA-Z0-9])" + pattern + r"(?![a-zA-Z0-9])"
        spans = [m.span() for m in re.finditer(pattern, text, re.I)]
        if spans and any(not any(a <= i and j <= b for a,b in found) for i,j in spans):
            found.extend(spans)
            yield src, glossary[src]


def _chinese_integer(word):
    digits = str.maketrans("零〇一二两三四五六七八九", "001223456789")
    units = {"十":10, "百":100, "千":1000, "万":10000, "萬":10000,
             "亿":100000000, "億":100000000}
    total = section = 0
    pending = ""
    last = 1
    for ch in word.translate(digits):
        if ch.isdigit():
            pending += ch
            continue
        last = units[ch]
        if last < 10000:
            section += int(pending or "1") * last
        else:
            section += int(pending or "0")
            if last == 10000:
                total += (section or 1) * last
            else:
                total = (total + section or 1) * last
            section = 0
        pending = ""
    # 三百五 = 350, 三百零五 = 305. An explicit zero suppresses shorthand.
    factor = last // 10 if last >= 100 and len(pending) == 1 else 1
    return total + section + int(pending or "0") * factor


def _numbers(text):
    """Compare explicit numbers across scripts, keeping 万/億 scale and repeated values."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub("半(?:个?小时|時間)", "30分", text)
    explicit, words = Counter(), Counter()
    for m in re.finditer(r"(\d+(?:\.\d+)?)([万萬亿億]?)|([一二两三四五六七八九十百千零〇][一二两三四五六七八九十百千零〇万萬亿億]*)",text):
        arabic,scale,chinese = m.groups()
        word = arabic or chinese
        if len(word)>32:
            continue
        if chinese:
            words[_chinese_integer(chinese)] += 1
        else:
            explicit[Decimal(arabic) * (10000 if scale in ("万","萬") else 100000000 if scale else 1)] += 1
    return explicit, words


def number_change(src,dst):
    a,b = _numbers(src)
    c,d = _numbers(dst)
    return bool(a-(c+d) or c-(a+b))


RULE_VERSION = 2


def _bad_age(src, dst):
    for age in re.findall(r"(?<!\d)([1-9]0|100)代(?!目)", src):
        tens = int(age) // 10
        written = "一百" if tens == 10 else ("" if tens == 1 else "零一二三四五六七八九"[tens]) + "十"
        pattern = rf"(?<![\d一二三四五六七八九百千])(?:{age}|{written})\s*(年代|大岁|岁(?!左右|上下|出头|多|前后))"
        for match in re.finditer(pattern, dst):
            if match[1] == "岁" and re.search(r"(?:约|大概|接近)\s*$", dst[:match.start()]):
                continue
            return match[0]
    return ""


def _extra_unit(src, dst):
    # A standalone 分 can mean a share, a score or a minute.
    if "秒" in dst and not re.search(r"秒|\bsec(?:onds?)?\b", src, re.I):
        return "秒"
    if re.search(r"分钟|(?<=[\d一二三四五六七八九十几])分(?!数|之|钱)", dst) and "分" not in src:
        return "分"
    if re.search(r"小时|钟头", dst) and not re.search(r"時|分", src):
        return "小时"
    return ""


def review_details(ja, zh, terms):
    """Report observable discrepancies. Codes are independent of UI wording."""
    src, dst = (unicodedata.normalize("NFKC", t).strip() for t in (ja,zh))
    issues = []

    def add(code, message, evidence, severity="warn"):
        issues.append(dict(code=code, severity=severity, message=message,
                           evidence=evidence[:160], rule_version=RULE_VERSION))

    if not dst:
        add("missing_zh","缺少中文译文",src,"error")
        return issues
    kana = re.search(r"[ぁ-ゖァ-ヺ]",dst)
    if kana:
        add("kana_leftover","疑似未翻译，译文中仍有日文假名",dst,"error")
    age = _bad_age(src,dst)
    if age:
        add("age_exact","年龄段可能被译成确切年龄",age,"error")
    source_words = set(re.findall(r"[a-z]+",src.lower()))
    extra = [word for word in re.findall(r"[A-Za-z]{3,}",dst) if word.lower() not in source_words]
    if extra:
        add("unexpected_english","译文中出现原文没有的英文短语"," ".join(extra))
    if role_conflict(src,dst,terms):
        add("role_conflict","敬称可能误译为职业或身份，请核对角色",dst)
    unit = _extra_unit(src,dst)
    if unit or number_change(src,dst):
        add("number_or_unit_change","数字有变化，请核对数量、时间或金额",
            unit or f"{src[:70]} → {dst[:70]}","error")
    if (re.search(r"(?:ない|ません|なかった|禁止|できず)[。！？!?…]*$", src)
            and not re.search(r"(?:少ない|危ない|幼い|つまらない|仕方ない|しか.{0,12}ない|"
                              r"申し訳ない|すまない|もったいない|たまらない|間違いない|"
                              r"かもしれない|じゃない(?:か|の|よ|ね)?)[。！？!?…]*$",src)
            and not re.search(r"[不未没无别非莫甭禁勿休难免]", dst)):
        add("negation_mismatch","原文可能含否定，请核对语义",src[-80:])
    if len(re.findall(r"\w",src)) >= 12 and len(re.findall(r"\w",dst))*4 < len(re.findall(r"\w",src)):
        add("too_short","译文明显偏短，可能漏译",dst)
    if re.search(r"\w{2,}",src) and not re.search(r"\w",dst):
        add("punct_only","译文只有符号，可能漏译",dst)
    for key, value in matches(ja,terms):
        if value not in zh:
            add("term_mismatch",f"译名不一致，{key} 应为「{value}」",f"{key} → {value}")
    return issues


def review(ja, zh, terms):
    return [issue["message"] for issue in review_details(ja,zh,terms)]
