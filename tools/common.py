"""Shared helpers for the manga translation pipeline.

Everything here is generic: OCR record loading, text-block grouping, original
text erasing, bubble detection, CJK vertical/horizontal typography with Kinsoku
(避头禁则), glyph fallback (zero tofu □), font-weight switching, and stroke
rendering. No page-specific logic lives in this file.

Configuration is resolved from (first hit wins):
  1. --config <path> on the command line
  2. environment variable MANGA_CN_CONFIG
  3. config.json in the current working directory
  4. config.json in the repository root
  5. DEFAULT_CONFIG below, relative to the repository root

See config.example.json for every key.
"""

from __future__ import annotations

import book
import block_style
import translation_memory
from functools import lru_cache
import hashlib
from pathlib import Path
import json
import os
import re
from typing import Iterable, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:
    import cv2
except ImportError:  # keep zero-GPU Pillow+NumPy compatibility
    cv2 = None

try:
    import freetype
except ImportError:
    freetype = None

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_CONFIG = {
    # Folder that holds the source pages, e.g. "000.jpg", "001.jpg", ...
    "src_dir": "images",
    # All output goes here (created if missing). Same filenames as source.
    "out_subdir": "中文版",
    # The OCR result (one JSON object per line)
    "ocr_jsonl": "data/ocr.jsonl",
    # Raw text mask cache directory (used by MIT GPU OCR + LaMa inpainting)
    "mask_dir": "data/masks",
    # OCR backend: "mit" (GPU detect + 48px OCR) or "winrt" (Windows OCR)
    "ocr_backend": "mit",
    # Inpainting backend: "lama" (GPU LaMa large) or "median" (fast CPU)
    "inpaint_backend": "lama",
    # Self-contained bundled engine & GPU model paths (relative to manga-cn root)
    "mit_repo_dir": "vendor",
    "model_dir": "models",
    # Language placeholders (kept configurable for future multilingual support)
    "source_lang": "ja",
    "target_lang": "zh-CN",
    # Fonts: bundled Noto Sans SC Regular + Medium for !/? emphasis (portable out of the box)
    "font_body": "fonts/NotoSansSC-Regular.otf",
    "font_bold": "fonts/NotoSansSC-Medium.otf",
    "font_title": "fonts/NotoSansSC-Bold.otf",
    "font_fallback": [
        "fonts/NotoSansSC-Regular.otf",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\seguisym.ttf",
    ],
    # Output image format: "png" (lossless, zero text noise) or "jpg" (compact, quality=95)
    "output_format": "png",
    # Characters that trigger automatic bold switching for emphatic/shout dialogue
    # (calm single '?' questions stay Regular; '!?' / '！' switch to Medium)
    "bold_triggers": ["！", "!", "？！", "！？", "?!", "!?"],
    "bold_size_threshold": 34,
    # Rendering typography controls (inspired by manga-image-translator & Sakura reference)
    "font_size_scale": 1.05,
    "font_size_offset": 2,
    "font_size_minimum": 16,
    "font_size_maximum": 36,
    "render_direction": "auto",  # "auto" | "vertical" | "horizontal"
    "stroke_width": 0,           # 0 = proportional auto stroke on dark art, none on white bubbles
    "erase_pad": 6,
    "mask_dilation_offset": 20,
    # Page ranges of the work, used by verify_output.py
    "ranges": [],
    # A block is kept if its width/height fall in these ranges (pixels, WinRT mode).
    "block_filter": {"min_w": 10, "max_w": 70, "min_h": 15, "max_h": 500},
    # Grouping tolerance between two OCR lines of the same block (WinRT mode).
    "group_gap": 11,
    "group_gap_ratio": 1.15,
    "group_overlap": 0.45,
    # Brightness threshold: white bubble vs. dark artwork background.
    "white_threshold": 222,
    "bg_light_threshold": 165,
}

# Vertical CJK punctuation substitution table (adapted from manga-image-translator)
CJK_H2V = {
    "‥": "︰",
    "—": "︱",
    "―": "︱",
    "–": "︲",
    "-": "︲",
    "−": "︲",
    "_": "︳",
    "(": "︵",
    ")": "︶",
    "（": "︵",
    "）": "︶",
    "{": "︷",
    "}": "︸",
    "〔": "︹",
    "〕": "︺",
    "【": "︻",
    "】": "︼",
    "《": "︽",
    "》": "︾",
    "〈": "︿",
    "〉": "﹀",
    "「": "﹁",
    "」": "﹂",
    "『": "﹃",
    "』": "﹄",
    "[": "﹇",
    "]": "﹈",
    "［": "﹇",
    "］": "﹈",
    "“": "﹁",
    "”": "﹂",
    "‘": "﹃",
    "’": "﹄",
    "…": "︙",
    "⋯": "︙",
    "!": "！",
    "?": "？",
    "。": "︒",
    "；": "︔",
    "：": "︓",
    "，": "︐",
    "、": "︑",
    "～": "︴",
    "~": "︱",
}

# Punctuation characters centered by actual glyph ink bbox in vertical columns
_VERT_CENTER_PUNCT = set(
    "，。、！？：；…︙︐︒︑︓︔︱︲︴～~—─!?.,:;"
)
_DIGIT_CONT_CH = "\ue8ff"

# Characters forbidden at the start of a new line/column (Chinese Kinsoku 避头禁则)
_NO_LINE_START = set(
    "，。、！？：；…︙,.!?:;）」』】》〉）］｝"
    "︐︒︑︓︔︶﹂﹄︺︼︾﹀﹈︸︱︲"
)
# Characters forbidden at the end of a line/column (避尾禁则)
_NO_LINE_END = set("（「『【《〈（［｛︵﹁﹃︹︻︽︿﹇︷")

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_FT_FACE_CACHE: dict[str, Optional[object]] = {}
_GLYPH_INK_CACHE: dict[tuple[str, int, str], Optional[tuple[int, int, int, int]]] = {}


def _glyph_ink_bbox(cf: ImageFont.FreeTypeFont, ch: str) -> Optional[tuple[int, int, int, int]]:
    """Measure true rasterized pixel ink bounds relative to (0, 0) draw origin.

    Pillow's ImageDraw.textbbox() returns the full-em advance box for CJK punctuation
    (e.g. U+FF1F '？' or U+FE10 '︐'), hiding large horizontal sidebearings.
    """
    key = (str(getattr(cf, "path", "")), int(getattr(cf, "size", 0)), ch)
    if key in _GLYPH_INK_CACHE:
        return _GLYPH_INK_CACHE[key]
    sz = max(16, int(getattr(cf, "size", 24)))
    pad = sz
    canvas = Image.new("L", (sz * 3, sz * 3), 0)
    ImageDraw.Draw(canvas).text((pad, pad), ch, font=cf, fill=255)
    bb = canvas.getbbox()
    res = (bb[0] - pad, bb[1] - pad, bb[2] - pad, bb[3] - pad) if bb else None
    _GLYPH_INK_CACHE[key] = res
    return res


def get_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    key = (font_path, int(size))
    f = _FONT_CACHE.get(key)
    if f is None:
        f = ImageFont.truetype(font_path, int(size))
        _FONT_CACHE[key] = f
    return f


def _font_has_glyph(font_path: str, ch: str) -> bool:
    if freetype is None or not ch or ch.isspace():
        return True
    if font_path not in _FT_FACE_CACHE:
        try:
            with open(font_path, "rb") as fp:
                _FT_FACE_CACHE[font_path] = freetype.Face(fp)
        except Exception:
            _FT_FACE_CACHE[font_path] = None
    face = _FT_FACE_CACHE[font_path]
    if face is None:
        return True
    try:
        return face.get_char_index(ch) != 0
    except Exception:
        return True


def pick_font_for_char(
    ch: str,
    primary_path: str,
    size: int,
    fallback_paths: Optional[list[str]] = None,
) -> ImageFont.FreeTypeFont:
    """Return a PIL font guaranteed to contain glyph `ch` if any fallback has it."""
    if _font_has_glyph(primary_path, ch):
        return get_font(primary_path, size)
    for fb in fallback_paths or DEFAULT_CONFIG["font_fallback"]:
        if fb and fb != primary_path and os.path.exists(fb) and _font_has_glyph(fb, ch):
            return get_font(fb, size)
    return get_font(primary_path, size)


def deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _resolve_portable_path(p: Optional[str], base: str) -> Optional[str]:
    """Resolve relative paths against config dir first, then against manga-cn repo root."""
    if not p:
        return p
    if os.path.isabs(p):
        return os.path.normpath(p)
    cand_base = os.path.normpath(os.path.join(base, p))
    if os.path.exists(cand_base):
        return cand_base
    cand_root = os.path.normpath(os.path.join(_REPO_ROOT, p))
    if os.path.exists(cand_root):
        return cand_root
    return cand_base


def load_config(path: Optional[str] = None) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    candidate = path if path is not None else os.environ.get("MANGA_CN_CONFIG")
    if candidate is None:
        candidate = next((p for p in (Path.cwd()/"config.json", Path(_REPO_ROOT)/"config.json")
                          if p.is_file()), None)
    base = _REPO_ROOT
    if candidate is not None:
        if not os.path.isfile(candidate):
            raise FileNotFoundError(candidate)
        base = os.path.dirname(os.path.abspath(candidate))
        with open(candidate, encoding="utf-8") as f:
            cfg = deep_merge(cfg, json.load(f))
    for key in ("src_dir", "ocr_jsonl", "mask_dir"):
        p = cfg.get(key)
        if p and not os.path.isabs(p):
            cfg[key] = os.path.normpath(os.path.join(base, p))
    for key in ("mit_repo_dir", "model_dir", "font_body", "font_bold", "font_title"):
        if cfg.get(key):
            cfg[key] = _resolve_portable_path(cfg[key], base)
    # A source checkout may have no packaged fonts. Keep custom paths intact.
    for key, system_face in (("font_body", "msyh.ttc"), ("font_bold", "msyhbd.ttc"), ("font_title", "msyhbd.ttc")):
        font = cfg.get(key)
        system_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / system_face
        if (font and Path(font).name == Path(DEFAULT_CONFIG[key]).name
                and not Path(font).is_file() and system_path.is_file()):
            cfg[key] = str(system_path)
    if isinstance(cfg.get("font_fallback"), list):
        cfg["font_fallback"] = [_resolve_portable_path(fp, base) for fp in cfg["font_fallback"] if fp]
    out_sub = cfg.get("out_subdir", "中文版")
    if out_sub and os.path.isabs(out_sub):
        cfg["out_subdir"] = os.path.normpath(out_sub)
    rng = cfg.get("ranges", [])
    if rng and all(isinstance(v, int) for v in rng):
        cfg["ranges"] = [list(pair) for pair in zip(rng[0::2], rng[1::2])]
    return book.configure(cfg)


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=64)
def _font_digest(path, size, mtime, ctime):
    return file_digest(path)


def _asset_digest(path, *, font=False):
    if not path or not Path(path).is_file():
        return None
    if font:
        info = Path(path).stat()
        return _font_digest(str(path),info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    return file_digest(path)


LAYOUT_VERSION = "balloon-layout-2"
RENDER_FIELDS = ("bbox","lines","vert","size","manual","fg","bg","keep","direction",
                 "fixed_size","fill","bold","color","stroke","rotation")
RENDER_SETTINGS = ("bg_light_threshold","white_threshold","mask_dilation_offset","erase_pad",
                   "font_size_scale","font_size_offset","font_size_minimum","font_size_maximum",
                   "stroke_width","render_direction","bold_size_threshold","bold_triggers",
                   "title_complex_bg_bubble","unify_page_dialogue_size","inpainting_size")


def compute_render_key(source_digest, blocks, values, backend, fmt, *, mask_digest=None,
                       overlay_digest=None, font_digests=(), settings=None, detector=None,
                       retouch_digest=None, protected_terms=None):
    """Pure pixel-input fingerprint shared by CLI and Studio. Order is significant."""
    values = {str(i):v for i,v in (values or {}).items()}
    visible = [({k:b[k] for k in RENDER_FIELDS if k in b} | block_style.clean(b,check_font=False),
                values.get(str(i),""))
               for i,b in enumerate(blocks)]
    options = {k:v for k,v in (settings or {}).items() if k in RENDER_SETTINGS}
    inputs = [LAYOUT_VERSION, source_digest, mask_digest, overlay_digest, detector,
              visible, font_digests, options, backend, fmt.lower().lstrip(".")]
    if retouch_digest:
        inputs.append(retouch_digest)  # Never invalidate untouched legacy pages.
    if protected_terms:
        inputs.append(["protected_terms", sorted(protected_terms)])
    return book.digest(inputs)


def confirmed_layout_terms(memory):
    names = (row["zh"].strip() for row in memory.get("entries",{}).values()
             if row.get("auto") is False and isinstance(row.get("zh"),str))
    return frozenset(normalise_punctuation(name) for name in names
                     if 2 <= len(name) <= 8 and any(c.isalnum() for c in name))


def page_protected_terms(cfg, blocks, values, protected_terms=None):
    """Use the same project snapshot for measurement, lettering and cache keys."""
    if protected_terms is None:
        protected_terms = cfg.get("protected_terms")
    if protected_terms is None and cfg.get("book_dir"):
        # CLI rendering may run without Studio's in-memory glossary.
        protected_terms = confirmed_layout_terms(book.read_json(translation_memory.path(cfg)))
    if not protected_terms:
        return frozenset()
    terms = frozenset(protected_terms)
    hits = set()
    for i,b in enumerate(blocks):
        if b.get("keep") or b.get("cover_mode"):
            continue
        text = normalise_punctuation((values or {}).get(str(i),(values or {}).get(i,"")))
        hits.update(_term_spans(text,terms).values())
    return frozenset(hits)


def page_render_key(cfg, rec, blocks, values, backend, fmt, source_digest, protected_terms=None):
    fonts = [cfg.get(k) for k in ("font_body","font_bold","font_title")]
    fonts.extend(cfg.get("font_fallback") or [])
    selected = sorted({b["font"] for b in blocks if b.get("font")})
    if selected:
        files = block_style.font_files()
        fonts.extend(files.get(name) for name in selected)
    strokes = rec.get("retouch_strokes",[])
    masks = {k:v["sha256"] for k,v in rec.get("overrides",{}).items()}
    return compute_render_key(
        source_digest, blocks, values, backend, fmt, settings=cfg, detector=rec.get("backend"),
        protected_terms=page_protected_terms(cfg,blocks,values,protected_terms),
        font_digests=[_asset_digest(p,font=True) for p in fonts],
        mask_digest=_asset_digest(rec.get("mask_raw_path")),
        retouch_digest=book.digest(["brush-1",strokes,masks]) if strokes or masks else None,
        overlay_digest=_asset_digest(rec.get("overlay_path")))


def out_path(cfg: dict, name: str, fmt: Optional[str] = None) -> str:
    out_sub = cfg["out_subdir"]
    out_dir = out_sub if os.path.isabs(out_sub) else os.path.join(cfg["src_dir"], out_sub)
    os.makedirs(out_dir, exist_ok=True)
    eff_fmt = (fmt or cfg.get("output_format", "") or "").lower().lstrip(".")
    if eff_fmt in ("png", "jpg", "jpeg", "webp"):
        stem = os.path.splitext(name)[0]
        ext = "jpg" if eff_fmt == "jpeg" else eff_fmt
        name = f"{stem}.{ext}"
    return os.path.join(out_dir, name)


def save_output_image(im: Image.Image, path: str, quality: int = 95) -> str:
    with book.atomic_path(path) as tmp:
        _save_image(im, str(tmp), quality)
    return path


def _save_image(im, path, quality):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        im.save(path, format="PNG", compress_level=6)
    elif ext == ".webp":
        im.save(path, format="WEBP", quality=quality)
    else:
        im.convert("RGB").save(path, format="JPEG", quality=quality)
    return path


def src_path(cfg: dict, name: str) -> str:
    return os.path.join(cfg["src_dir"], name)


def normalise_punctuation(text: str) -> str:
    """Clean up OCR artifacts and expand compound glyphs missing in common CJK fonts."""
    if not text:
        return text
    t = text.strip()
    # Expand Unicode compound exclamation/question marks that render as tofu □ in msyh
    t = t.replace("⁉", "！？").replace("⁈", "？！").replace("‼", "！！").replace("⁇", "？？")
    t = re.sub(r"\.{3,}", "…", t)
    t = re.sub(r"…{3,}", "……", t)
    t = re.sub(r"·{2,}", "…", t)
    # Convert half-width !/? next to CJK to crisp full-width
    t = re.sub(r"(?<=[\u4e00-\u9fff…！？])!", "！", t)
    t = re.sub(r"(?<=[\u4e00-\u9fff…！？])\?", "？", t)
    return t


def select_body_font(text: str, cfg: dict, base_size: float = 22.0) -> str:
    """Use Regular font for normal dialogue; auto-switch to Bold on !/? or shout size."""
    body = cfg.get("font_body", DEFAULT_CONFIG["font_body"])
    bold = cfg.get("font_bold", DEFAULT_CONFIG["font_bold"])
    if not bold or not os.path.exists(bold):
        return body
    triggers = cfg.get("bold_triggers", DEFAULT_CONFIG["bold_triggers"])
    size_thr = float(cfg.get("bold_size_threshold", 34))
    if base_size >= size_thr or any(tr in text for tr in triggers):
        return bold
    return body


# --------------------------------------------------------------------------
# OCR records
# --------------------------------------------------------------------------

def load_ocr(cfg: dict) -> dict:
    """Return {filename: record_dict}."""
    recs = {}
    path = cfg["ocr_jsonl"]
    if not os.path.exists(path):
        return recs
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if "file" in r:
                recs[r["file"]] = r
    return recs


def load_rec(cfg: dict, name: str) -> dict:
    records = cfg.get("_ocr_map")
    rec = (records if records is not None else load_ocr(cfg)).get(name)
    if rec is None:
        raise ValueError(
            f"no OCR record for {name} in {cfg['ocr_jsonl']}\n"
            f"run tools/ocr_mit.py or tools/ocr_json.ps1 first, or check the filename"
        )
    if rec.get("error"):
        raise ValueError(str(rec["error"]))
    return rec


# --------------------------------------------------------------------------
# Block grouping (OCR lines -> logical text blocks)
# --------------------------------------------------------------------------

def is_vertical(lines) -> bool:
    return bool(np.median([l["w"] for l in lines]) < np.median([l["h"] for l in lines]) * 0.8)


def _group(lines, gap: float, overlap: float) -> list:
    n = len(lines)
    vert = is_vertical(lines)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        for j in range(i + 1, n):
            a, b = lines[i], lines[j]
            if vert:
                g = max(a["x"], b["x"]) - min(a["x"] + a["w"], b["x"] + b["w"])
                ov = min(a["y"] + a["h"], b["y"] + b["h"]) - max(a["y"], b["y"])
                ovr = ov / max(1, min(a["h"], b["h"]))
                local_gap = max(gap, min(a["w"], b["w"]) * 1.15)
            else:
                g = max(a["y"], b["y"]) - min(a["y"] + a["h"], b["y"] + b["h"])
                ov = min(a["x"] + a["w"], b["x"] + b["w"]) - max(a["x"], b["x"])
                ovr = ov / max(1, min(a["w"], b["w"]))
                local_gap = max(gap, min(a["h"], b["h"]) * 1.15)
            if g < local_gap and ovr > overlap:
                union(i, j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return [sorted(v) for v in groups.values()]


def blocks_of(rec: dict, cfg: Optional[dict] = None) -> list:
    """Return logical text blocks sorted top-to-bottom, right-to-left.

    If `rec` already contains pre-merged `blocks` (e.g. from GPU `ocr_mit.py`),
    return them directly; otherwise group WinRT `lines` using adaptive gap logic.
    """
    cfg = cfg or DEFAULT_CONFIG
    if rec.get("blocks"):
        out = []
        for b in rec["blocks"]:
            item = dict(b)
            item.setdefault("lines", [])
            item.setdefault("vert", True)
            item.setdefault("size", 22.0)
            out.append(item)
        return out

    f = cfg["block_filter"]
    lines = [
        l for l in rec.get("lines", [])
        if l.get("t", "").strip()
        and f["min_h"] < l["h"] < f["max_h"]
        and f["min_w"] < l["w"] < f["max_w"]
    ]
    out = []
    if not lines:
        return out
    vert = is_vertical(lines)
    median_size = float(np.median([l["w"] if vert else l["h"] for l in lines]))
    adaptive_gap = max(float(cfg.get("group_gap", 11)), median_size * float(cfg.get("group_gap_ratio", 1.15)))
    for idxs in _group(lines, adaptive_gap, float(cfg.get("group_overlap", 0.45))):
        ls = [lines[i] for i in idxs]
        if vert:
            ordered = sorted(ls, key=lambda l: -l["x"])
        else:
            ordered = sorted(ls, key=lambda l: (round(l["y"] / 12), l["x"]))
        ja = "".join(l["t"] for l in ordered)
        x0 = min(l["x"] for l in ls)
        y0 = min(l["y"] for l in ls)
        x1 = max(l["x"] + l["w"] for l in ls)
        y1 = max(l["y"] + l["h"] for l in ls)
        size = float(np.median([l["w"] if vert else l["h"] for l in ls]))
        out.append({
            "lines": ls,
            "ja": ja,
            "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
            "vert": bool(vert),
            "size": round(size, 1),
        })
    out.sort(key=lambda b: (round(b["bbox"][1] / 60), -b["bbox"][0]))
    return out


# --------------------------------------------------------------------------
# Pixel helpers & fast bubble detection
# --------------------------------------------------------------------------

def sample_median(im: Image.Image, box: Iterable[float]) -> tuple:
    x0, y0, x1, y1 = [int(v) for v in box]
    x0 = max(0, x0); y0 = max(0, y0)
    x1 = min(im.width - 1, x1); y1 = min(im.height - 1, y1)
    if x1 <= x0 or y1 <= y0:
        return (0, 0, 0)
    sub = np.asarray(im.crop((x0, y0, x1, y1))).reshape(-1, 3)
    return tuple(int(v) for v in np.median(sub, axis=0))


def erase(im: Image.Image, block: dict, med: Image.Image, pad: int = 6) -> Image.Image:
    """Paint the original text lines over with the page's median background."""
    arr = np.asarray(im).copy()
    median_arr = np.asarray(med)
    lines = block.get("lines") or []
    if not lines:
        x0, y0, x1, y1 = [int(v) for v in block["bbox"]]
        lines = [{"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}]
    for l in lines:
        x0 = max(0, int(l["x"]) - pad)
        y0 = max(0, int(l["y"]) - pad)
        x1 = min(im.width, int(l["x"] + l["w"]) + pad)
        y1 = min(im.height, int(l["y"] + l["h"]) + pad)
        if x1 <= x0 or y1 <= y0:
            continue
        arr[y0:y1, x0:x1] = median_arr[y0:y1, x0:x1]
    return Image.fromarray(arr)


def expand_white_region(
    im: Image.Image,
    box,
    pad: int = 8,
    white_threshold: int = 222,
    clip_window: Optional[tuple[int, int, int, int]] = None,
    cache=None,
) -> tuple[tuple[int, int, int, int], Optional[np.ndarray], Optional[int]]:
    """Find the connected white speech-bubble region around `box`.

    When `clip_window` is provided (for MIT sub-bubble isolation inside 8-shaped
    connected double bubbles), the flood-fill mask is intersected with `clip_window`
    so each dialogue block stays strictly centred inside its own sub-bubble.
    """
    x0, y0, x1, y1 = [int(v) for v in box]
    h, w = im.height, im.width
    fallback = (max(0, x0 - pad), max(0, y0 - pad), min(w - 1, x1 + pad), min(h - 1, y1 + pad))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    if cache is None:
        cache = {}
    if "white" not in cache:
        cache["white"] = (np.asarray(im.convert("L")) > white_threshold).astype(np.uint8)
    white = cache["white"]

    sx = sy = -1
    for r in range(0, 26):
        for dx in range(-r, r + 1):
            for dy in (-r, r):
                x, y = cx + dx, cy + dy
                if 0 <= x < w and 0 <= y < h and white[y, x]:
                    sx, sy = x, y
                    break
            if sx >= 0:
                break
        if sx >= 0:
            break
    if sx < 0:
        return fallback, None, None

    if cv2 is not None:
        if "components" not in cache:
            cache["components"] = cv2.connectedComponentsWithStats(white, connectivity=4)
        num_labels, labels, stats, _ = cache["components"]
        cid = int(labels[sy, sx])
        if cid <= 0 or cid >= num_labels:
            return fallback, None, None
        area = int(stats[cid, cv2.CC_STAT_AREA])
        if area > 450000:
            return fallback, None, None
        mask = labels == cid
        # Erode slightly by 2px so white fill never eats the bubble's black border
        kernel = np.ones((5, 5), np.uint8)
        mask_eroded = cv2.erode(mask.astype(np.uint8), kernel, iterations=1).astype(bool)
        if not mask_eroded.any():
            mask_eroded = mask

        if clip_window is not None:
            wx0, wy0, wx1, wy1 = [int(v) for v in clip_window]
            wx0, wy0 = max(0, wx0), max(0, wy0)
            wx1, wy1 = min(w, wx1), min(h, wy1)
            clipped = np.zeros_like(mask_eroded)
            clipped[wy0:wy1, wx0:wx1] = mask_eroded[wy0:wy1, wx0:wx1]
            # Keep only the sub-component touching (sy, sx) inside clip_window
            if clipped[sy, sx]:
                n2, l2 = cv2.connectedComponents(clipped.astype(np.uint8), connectivity=4)
                sub_id = int(l2[sy, sx])
                if sub_id > 0:
                    mask_eroded = l2 == sub_id

        ys, xs = np.where(mask_eroded)
        if ys.size == 0:
            return fallback, None, None
        minx, maxx = int(xs.min()), int(xs.max())
        miny, maxy = int(ys.min()), int(ys.max())
        bw, bh = maxx - minx, maxy - miny
        if bw > 650 or bh > 650 or bw < 10 or bh < 10:
            return fallback, None, None
        inner_box = (
            max(0, minx + 4),
            max(0, miny + 4),
            min(w - 1, maxx - 4),
            min(h - 1, maxy - 4),
        )
        return inner_box, mask_eroded, cid

    # Pure-Python fallback when OpenCV is not installed
    seen = np.zeros((h, w), dtype=bool)
    seen[sy, sx] = True
    stack = [(sy, sx)]
    seen[sy, sx] = True
    minx = maxx = sx; miny = maxy = sy
    count = 0
    while stack and count < 400000:
        y, x = stack.pop()
        count += 1
        if x < minx: minx = x
        if x > maxx: maxx = x
        if y < miny: miny = y
        if y > maxy: maxy = y
        for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
            if 0 <= ny < h and 0 <= nx < w and white[ny, nx] and not seen[ny, nx]:
                if clip_window is not None:
                    wx0, wy0, wx1, wy1 = clip_window
                    if not (wx0 <= nx < wx1 and wy0 <= ny < wy1):
                        continue
                seen[ny, nx] = True
                stack.append((ny, nx))
    bw, bh = maxx - minx, maxy - miny
    if bw > 650 or bh > 650 or bw < 10 or bh < 10:
        return fallback, None, None
    inner_box = (max(0, minx + 4), max(0, miny + 4), min(w - 1, maxx - 4), min(h - 1, maxy - 4))
    return inner_box, seen, None


def expand_white(im: Image.Image, box, pad: int = 8) -> tuple:
    """Backwards-compatible wrapper returning only the expanded white bubble bbox."""
    inner_box, _, _ = expand_white_region(im, box, pad=pad)
    return inner_box


# --------------------------------------------------------------------------
# Typography: Kinsoku line-breaking + horizontal/vertical CJK with glyph fallback
# --------------------------------------------------------------------------

_AMOUNT = re.compile(r"\d+(?:[.,]\d+)*(?:[%％‰]|日元|元|点|岁)?")
_SENTENCE_BREAKS = frozenset("，。！？、；：…︐︒︑︓︔︙")


def _term_spans(text, terms, digits=None):
    """Leftmost longest match, indexed in the original (possibly compacted) string."""
    spans = {}
    if not terms:
        return spans
    digits = digits or {}
    i = 0
    while i < len(text):
        name = ""
        end = i
        for j in range(i,min(i+8,len(text))):
            part = digits.get(text[j],text[j])
            name += part[0] if isinstance(part,tuple) else part
            if len(name)>8:
                break
            if len(name)>=2 and name in terms:
                end = j+1
        if end>i:
            spans[i] = text[i:end]
            i = end
        else:
            i += 1
    return spans


def _layout_tokens(text, spans, measure, limit, digits=None):
    """Keep names and amounts whole if they fit. Always advance at least one glyph."""
    tokens = []
    i = 0
    while i<len(text):
        token = spans.get(i)
        if not token or measure(token)>limit:
            amount = _AMOUNT.match(text,i)
            if amount:
                token = amount.group()
            elif digits and text[i] in digits and text[i+1:i+2] in ("元","日","点","岁","%","％","‰"):
                token = text[i:i+3] if text.startswith("日元",i+1) else text[i:i+2]
            else:
                token = text[i]
        if len(token)>1 and measure(token)>limit:
            tokens.extend(token)
        else:
            tokens.append(token)
        i += len(token)
    return tokens


def _balanced_lines(tokens, widths, limit, hang, em):
    """Exact suffix DP. For fixed line count and total width, minimizing sum(w²)
    minimizes variance. Use a small sentence-break bonus and prefer longer first
    lines on ties. Illegal boundaries are only used when no legal layout exists.
    """
    n = len(tokens)
    if not n:
        return []
    if sum(widths)<=limit:
        return ["".join(tokens)]
    best = [None]*(n+1)
    best[n] = (0,0,0,0.0)
    following = [n]*n
    for i in range(n-1,-1,-1):
        width = 0.0
        for j in range(i,n):
            width += widths[j]
            last = tokens[j][-1]
            if j>i and width>limit and not (
                    len(tokens[j])==1 and last in _NO_LINE_START and width<=limit+hang):
                break
            end = j+1
            violations, lines, runt, cost = best[end]
            if end<n:
                violations += int(last in _NO_LINE_END or tokens[end][0] in _NO_LINE_START)
                if last in _SENTENCE_BREAKS:
                    cost -= 4.5*em*em
            elif i and j==i and len(tokens[i])==1:
                runt = 1
            score = (violations,lines+1,runt,cost+width*width)
            if best[i] is None or score<=best[i]:
                best[i] = score
                following[i] = end
            if width>limit:
                break
    lines = []
    i = 0
    while i<n:
        lines.append("".join(tokens[i:following[i]]))
        i = following[i]
    return lines


def _wrap_vertical_kinsoku(vtext: str, cap: int, protected_terms=None, digits=None) -> list[str]:
    """Split vertical CJK text into balanced columns obeying Chinese Kinsoku (避头禁则)."""
    if not vtext:
        return []
    cap = max(1, cap)
    if protected_terms:
        terms = {"".join(CJK_H2V.get(ch,ch) for ch in term) for term in protected_terms}
        spans = _term_spans(vtext,terms,digits)
        if spans:
            cells = {ch:v[2] for ch,v in (digits or {}).items() if isinstance(v,tuple)}
            def units(token):
                return sum(cells.get(ch,1) for ch in token)
            tokens = _layout_tokens(vtext,spans,units,cap,digits)
            return _balanced_lines(tokens,[units(t) for t in tokens],cap,1,1)
    if len(vtext) <= cap:
        return [vtext]

    # Tokenize paired ellipses (︙︙), ！？/？！, and rotated-digit cell spans so they never split across columns
    tokens: list[str] = []
    i = 0
    while i < len(vtext):
        if i + 1 < len(vtext) and vtext[i + 1] == _DIGIT_CONT_CH:
            end = i + 2
            while end < len(vtext) and vtext[end] == _DIGIT_CONT_CH:
                end += 1
            tokens.append(vtext[i:end])
            i = end
            continue
        if vtext[i].isdecimal():
            end=i+1
            while end<len(vtext) and vtext[end].isdecimal():end+=1
            if end<len(vtext) and vtext[end] in "%％‰":end+=1
            if end-i<=cap:
                tokens.append(vtext[i:end])
                i=end
                continue
        if i + 1 < len(vtext) and vtext[i:i + 2] in ("︙︙", "！？", "？！", "！！", "？？", "︱︱"):
            tokens.append(vtext[i:i + 2])
            i += 2
        else:
            tokens.append(vtext[i])
            i += 1

    ncols = max(1, -(-len(vtext) // cap))
    target = max(1, -(-len(vtext) // ncols))

    cols: list[str] = []
    cur = ""
    for idx, tok in enumerate(tokens):
        is_no_start = tok[0] in _NO_LINE_START
        # Allow a Kinsoku hang onto current column if it prevents punct at start of next column
        if cur and (len(cur) + len(tok) > target):
            if is_no_start and len(cur) + len(tok) <= cap + 1:
                cur += tok
                continue
            # Avoid leaving an opening bracket alone at the end of a column
            if len(cur) > 1 and cur[-1] in _NO_LINE_END:
                carry = cur[-1]
                cols.append(cur[:-1])
                cur = carry + tok
                continue
            cols.append(cur)
            cur = tok
        else:
            cur += tok
    if cur:
        cols.append(cur)

    # Second pass: keep leading punctuation clusters (e.g. ︙︙, ！？) intact and never at column start
    fixed: list[str] = []
    for col in cols:
        if fixed and col and col[0] in _NO_LINE_START:
            lead_end = 1
            while lead_end < len(col) and col[lead_end] in _NO_LINE_START:
                lead_end += 1
            lead = col[:lead_end]
            rest = col[lead_end:]
            if len(fixed[-1]) + len(lead) <= cap + 1:
                fixed[-1] += lead
                if rest:
                    fixed.append(rest)
            elif len(fixed[-1]) > 1 and fixed[-1][-1] != _DIGIT_CONT_CH:
                moved = fixed[-1][-1]
                fixed[-1] = fixed[-1][:-1]
                fixed.append(moved + col)
            else:
                fixed.append(col)
        else:
            fixed.append(col)
    return [c for c in fixed if c]


def _wrap_horizontal_kinsoku(
    text: str,
    max_w: float,
    font_path: str,
    size: int,
    fallback_paths: Optional[list[str]] = None,
    protected_terms=None,
) -> list[str]:
    if not text:
        return []
    # The renderer positions glyphs individually, including fallback faces.
    advances = {ch:pick_font_for_char(ch,font_path,size,fallback_paths).getlength(ch)
                for ch in set(text)}

    def width(token):
        return sum(advances[ch] for ch in token)

    if width(text)<=max_w:
        return [text]
    spans = _term_spans(text,protected_terms)
    tokens = _layout_tokens(text,spans,width,max_w)
    return _balanced_lines(tokens,[width(t) for t in tokens],max_w,.12*max_w,size)


def _horizontal_line_factor(size):
    """Keep dialogue spacing through 34 px and tighten display text up to 52 px."""
    if size<=34:
        return 1.22
    if size>=52:
        return 1.08
    return 1.22 - (size-34)*.14/18


def text_fit(
    text: str,
    w: float,
    h: float,
    font_path: str,
    maxsize: int = 34,
    minsize: int = 12,
    fallback_paths: Optional[list[str]] = None,
    protected_terms=None,
):
    """Largest font size at which `text` wraps into w x h with Kinsoku. Returns (size, lines)."""
    for s in range(maxsize, minsize - 1, -1):
        lines = _wrap_horizontal_kinsoku(text, w, font_path, s, fallback_paths, protected_terms)
        if len(lines) * s * _horizontal_line_factor(s) <= h and all(
            sum(pick_font_for_char(c,font_path,s,fallback_paths).getlength(c) for c in ln)
            <= w*(1.12 if ln[-1] in _NO_LINE_START else 1.04)
            for ln in lines):
            return s, lines
    return minsize, _wrap_horizontal_kinsoku(text, w, font_path, minsize, fallback_paths, protected_terms)


def compute_vertical_layout(
    text: str,
    w: float,
    h: float,
    font_size: int,
    min_size: int = 12,
    fixed_size: Optional[int] = None,
    digits: Optional[dict] = None,
    protected_terms=None,
) -> tuple[int, list[str]]:
    """Solve vertical CJK font size and Kinsoku columns without drawing."""
    vtext = "".join(CJK_H2V.get(ch, ch) for ch in text)

    def wrap(cap):
        return _wrap_vertical_kinsoku(vtext,cap,protected_terms,digits)

    def _col_units(col: str) -> int:
        if not digits:
            return len(col)
        total = 0
        for ch in col:
            ent = digits.get(ch)
            total += ent[2] if isinstance(ent, tuple) else 1
        return total

    if fixed_size is not None and fixed_size > 0:
        sz = max(10, int(fixed_size))
        py = sz * 1.03
        cols = wrap(max(1, int(h / py)))
        # Only shrink below fixed_size if it physically cannot fit inside the box
        while sz > 10:
            py = sz * 1.03
            px = sz * 1.16
            cols = wrap(max(1, int(h / py)))
            max_col_len = max((_col_units(col) for col in cols), default=1)
            if len(cols) * px <= w * 1.08 and max_col_len * py <= h * 1.06:
                break
            sz -= 1
        return sz, cols

    floor_sz = max(10, min(min_size, font_size))
    size = max(floor_sz, int(font_size))
    cols: list[str] = []

    narrow_bubble = w < h * 0.42

    def _layout_fits(sz: int, allow_tight: bool = False) -> tuple[bool, list[str]]:
        py = sz * 1.03
        px = sz * (1.14 if allow_tight else (1.18 if narrow_bubble else 1.28))
        cap = max(1, int(h / py))
        c = wrap(cap)
        max_col_len = max((_col_units(col) for col in c), default=1)
        fits_w = len(c) * px <= w * (1.08 if allow_tight else 1.04)
        fits_h = max_col_len * py <= h * 1.06
        return (fits_w and fits_h), c

    found = False
    while size >= floor_sz:
        ok, cols = _layout_fits(size, allow_tight=False)
        if ok:
            found = True
            break
        size -= 1

    if not found:
        size = floor_sz
        while size > 10:
            ok, cols = _layout_fits(size, allow_tight=True)
            if ok:
                found = True
                break
            size -= 1
        if not found:
            py = size * 1.03
            cols = wrap(max(1, int(h / py)))

    return size, cols


def compact_digits(text):
    """Prepare ASCII Arabic digit runs for vertical CJK layout.

    - 2-digit Arabic runs (e.g. 10, 12): horizontal tate-chu-yoko in 1 cell.
    - >=3-digit Arabic runs (e.g. 860, 250): rotated 90 deg clockwise along the column.
    Chinese numerals (e.g. 三万) are untouched.
    """
    digits = {}
    def compact(m):
        num = m.group()
        key = chr(0xe000 + len(digits))
        if key in text or len(digits) >= 0x800:
            return num
        if len(num) == 2:
            digits[key] = (num, "tcy", 1)
            return key
        cells = max(2, int(-(-(len(num) * 58) // 100)))
        digits[key] = (num, "rot90", cells)
        return key
    text = re.sub(r"(?<![0-9])[0-9]{2,}(?![0-9])", compact, text)
    return text, digits


def compute_auto_box_font_size(
    box,
    text: str,
    font_path: str,
    pad_ratio: float = 0.06,
    maxsize: int = 36,
    minsize: int = 16,
    direction: str = "auto",
    target_font_size: Optional[int] = None,
    fallback_paths: Optional[list[str]] = None,
    protected_terms=None,
) -> int:
    """Dry-run layout solver returning the exact font size `draw_auto_box` will pick."""
    text = normalise_punctuation(text)
    if not text:
        return minsize
    x0, y0, x1, y1 = [int(v) for v in box]
    W, H = x1 - x0, y1 - y0
    if W < 12 or H < 12:
        return minsize
    ix, iy = int(W * pad_ratio), int(H * pad_ratio)
    w, h = max(16, (x1 - ix) - (x0 + ix)), max(16, (y1 - iy) - (y0 + iy))
    use_vert = (
        True if direction == "vertical"
        else False if direction == "horizontal"
        else ((h >= w * 1.12) and (w >= max(16, minsize * 0.85)))
    )
    cap_max = maxsize
    if target_font_size is not None and target_font_size > 0:
        cap_max = max(minsize, min(maxsize, int(round(target_font_size))))
    if use_vert:
        ctext, cdigits = compact_digits(text)
        sz, _ = compute_vertical_layout(ctext, w, h, font_size=cap_max, min_size=minsize, digits=cdigits,
                                        protected_terms=protected_terms)
        return sz
    sz, _ = text_fit(
        text, w, h, font_path, maxsize=cap_max, minsize=min(minsize, 12), fallback_paths=fallback_paths,
        protected_terms=protected_terms
    )
    return sz


def draw_auto_box(
    im: Image.Image,
    box,
    text: str,
    light: bool,
    font_path: str,
    pad_ratio: float = 0.06,
    maxsize: int = 36,
    minsize: int = 16,
    direction: str = "auto",
    transparent_bg: bool = False,
    bubble_mask: Optional[np.ndarray] = None,
    fg_color: Optional[tuple[int, int, int]] = None,
    stroke_color: Optional[tuple[int, int, int]] = None,
    stroke_width: int = 0,
    target_font_size: Optional[int] = None,
    fixed_font_size: Optional[int] = None,
    v_align: str = "auto",
    fallback_paths: Optional[list[str]] = None,
    explicit_stroke: Optional[int] = None,
    protected_terms=None,
) -> Image.Image:
    """Render translated Chinese text cleanly inside `box`."""
    text = normalise_punctuation(text)
    if not text:
        return im
    x0, y0, x1, y1 = [int(v) for v in box]
    W, H = x1 - x0, y1 - y0
    if W < 12 or H < 12:
        return im

    if not transparent_bg:
        if light and bubble_mask is not None:
            arr = np.asarray(im).copy()
            arr[bubble_mask] = (255, 255, 255)
            im.paste(Image.fromarray(arr))
        elif light:
            d_bg = ImageDraw.Draw(im)
            d_bg.rounded_rectangle([x0, y0, x1, y1], radius=6, fill=(255, 255, 255))

    ix = int(W * pad_ratio)
    iy = int(H * pad_ratio)
    tx0, ty0, tx1, ty1 = x0 + ix, y0 + iy, x1 - ix, y1 - iy
    w, h = max(16, tx1 - tx0), max(16, ty1 - ty0)

    if fg_color is None:
        fg_color = (15, 15, 15) if light else (255, 255, 255)
    if stroke_color is None:
        stroke_color = (255, 255, 255) if light else (12, 12, 16)

    use_vert = False
    if direction == "vertical":
        use_vert = True
    elif direction == "horizontal":
        use_vert = False
    else:
        use_vert = (h >= w * 1.12) and (w >= max(16, minsize * 0.85))

    cap_max = maxsize
    if fixed_font_size is not None and fixed_font_size > 0:
        cap_max = int(round(fixed_font_size))
    elif target_font_size is not None and target_font_size > 0:
        cap_max = max(minsize, min(maxsize, int(round(target_font_size))))

    # White bubbles look sharpest with NO redundant stroke; dark art gets proportional soft outline
    def _calc_stroke(sz: int) -> int:
        if explicit_stroke is not None:
            return explicit_stroke
        if light:
            return 0
        if stroke_width > 0:
            return stroke_width
        return max(2, min(4, int(round(sz * 0.11))))

    if use_vert:
        # Multi-column narration on artwork looks cleanest top-aligned; bubbles look cleanest centered
        eff_valign = v_align if v_align != "auto" else ("center" if light else "top")
        return draw_vertical_text(
            im,
            text,
            (tx0, ty0, tx1, ty1),
            color=fg_color,
            font_path=font_path,
            font_size=cap_max,
            min_size=minsize,
            stroke_width=_calc_stroke(cap_max),
            stroke_fill=stroke_color,
            v_align=eff_valign,
            proportional_stroke=(explicit_stroke is None and not light and stroke_width <= 0),
            fallback_paths=fallback_paths,
            fixed_size=fixed_font_size,
            protected_terms=protected_terms,
        )

    s, lines = text_fit(
        text, w, h, font_path, maxsize=cap_max,
        minsize=cap_max if fixed_font_size else min(minsize, 12), fallback_paths=fallback_paths,
        protected_terms=protected_terms
    )
    eff_stroke = _calc_stroke(s)
    d = ImageDraw.Draw(im)
    lh = s * _horizontal_line_factor(s)
    total = len(lines) * lh
    cy = ty0 + max(0.0, (h - total) / 2.0)
    for ln in lines:
        # Compute line width with per-char fallback font so glyphs align cleanly
        char_fonts = [pick_font_for_char(ch, font_path, s, fallback_paths) for ch in ln]
        lw = sum(d.textlength(ch, font=cf) for ch, cf in zip(ln, char_fonts))
        cx = tx0 + (w - lw) / 2.0
        for ch, cf in zip(ln, char_fonts):
            d.text(
                (cx, cy),
                ch,
                font=cf,
                fill=fg_color,
                stroke_width=eff_stroke,
                stroke_fill=stroke_color if eff_stroke > 0 else None,
            )
            cx += d.textlength(ch, font=cf)
        cy += lh
    return im


def draw_vertical_text(
    im: Image.Image,
    text: str,
    box,
    color,
    font_path: str,
    font_size: int,
    min_size: int = 12,
    stroke_width: int = 0,
    stroke_fill=None,
    v_align: str = "center",
    proportional_stroke: bool = False,
    fallback_paths: Optional[list[str]] = None,
    fixed_size: Optional[int] = None,
    protected_terms=None,
) -> Image.Image:
    """Draw vertical CJK columns inside box, right-to-left, with Kinsoku & glyph fallback."""
    x0, y0, x1, y1 = [int(v) for v in box]
    d = ImageDraw.Draw(im)
    h = max(14, y1 - y0)
    w = max(14, x1 - x0)

    text, digits = compact_digits(text)
    size, cols = compute_vertical_layout(
        text, w, h, font_size=font_size, min_size=min_size, fixed_size=fixed_size, digits=digits,
        protected_terms=protected_terms
    )

    eff_stroke = max(2, min(4, int(round(size * 0.11)))) if proportional_stroke else stroke_width
    pitch_y = size * 1.03
    if len(cols) == 1:
        col_step = size * 1.28
    else:
        col_step = min(size * 1.38, max(size * 1.18, w / len(cols)))
    total_w = col_step * len(cols)
    right_edge = x0 + (w + total_w) / 2.0
    cx = right_edge - col_step / 2.0

    def _col_units(c: str) -> int:
        return sum(digits[ch][2] if (ch in digits and isinstance(digits[ch], tuple)) else 1 for ch in c)

    max_col_h = max((_col_units(col) * pitch_y for col in cols), default=pitch_y)
    # In top-aligned multi-column narration, align all column tops evenly!
    block_top = y0 + max(0.0, (h - max_col_h) / 2.0) if v_align == "top" else y0

    for col in cols:
        col_h = _col_units(col) * pitch_y
        if v_align == "top":
            cy = block_top
        else:
            cy = y0 + max(0.0, (h - col_h) / 2.0)
        for ch in col:
            if ch == _DIGIT_CONT_CH:
                continue
            if ch in digits:
                entry = digits[ch]
                if isinstance(entry, tuple):
                    number, dmode, cells = entry
                else:
                    number, dmode, cells = entry, "tcy", 1
                if dmode == "rot90":
                    span_h = cells * pitch_y
                    num_sz = max(10, round(size * 0.90))
                    cf = pick_font_for_char(number[0], font_path, num_sz, fallback_paths)
                    pad = max(6, eff_stroke * 2 + 4)
                    lb, tb, rb, bb = d.textbbox((0, 0), number, font=cf, stroke_width=eff_stroke)
                    tw, th = max(1, int(rb - lb) + pad * 2), max(1, int(bb - tb) + pad * 2)
                    patch = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
                    pd = ImageDraw.Draw(patch)
                    fill_rgba = (*color, 255) if isinstance(color, tuple) and len(color) == 3 else color
                    sfill_rgba = (
                        (*stroke_fill, 255)
                        if isinstance(stroke_fill, tuple) and len(stroke_fill) == 3
                        else stroke_fill
                    )
                    pd.text(
                        (pad - lb, pad - tb),
                        number,
                        font=cf,
                        fill=fill_rgba,
                        stroke_width=eff_stroke,
                        stroke_fill=sfill_rgba if eff_stroke > 0 else None,
                    )
                    pb = patch.getbbox()
                    if pb:
                        rot = patch.crop(pb).transpose(Image.Transpose.ROTATE_270)
                        max_rh = max(10.0, span_h * 0.94)
                        max_rw = max(10.0, size * 0.94)
                        if rot.height > max_rh or rot.width > max_rw:
                            sc = min(max_rh / rot.height, max_rw / rot.width)
                            rot = rot.resize(
                                (max(1, int(round(rot.width * sc))), max(1, int(round(rot.height * sc)))),
                                Image.Resampling.LANCZOS,
                            )
                        px = int(round(cx - rot.width / 2.0))
                        py = int(round(cy + span_h / 2.0 - rot.height / 2.0))
                        im.paste(rot, (px, py), rot)
                    cy += span_h
                    continue
                cf = pick_font_for_char(number[0], font_path, max(8, round(size * 0.86)), fallback_paths)
                left, top, right, bottom = d.textbbox((0, 0), number, font=cf)
                d.text(
                    (cx - (left + right) / 2.0, cy + pitch_y / 2.0 - (top + bottom) / 2.0),
                    number,
                    font=cf,
                    fill=color,
                    stroke_width=eff_stroke,
                    stroke_fill=stroke_fill if eff_stroke > 0 else None,
                )
                cy += pitch_y
                continue
            cf = pick_font_for_char(ch, font_path, size, fallback_paths)
            if ch in _VERT_CENTER_PUNCT:
                ink = _glyph_ink_bbox(cf, ch)
                if ink is not None:
                    left, top, right, bottom = ink
                    dx = cx - (left + right) / 2.0
                    dy = cy + pitch_y / 2.0 - (top + bottom) / 2.0
                else:
                    cw = d.textlength(ch, font=cf)
                    dx = cx - cw / 2.0
                    dy = cy + (pitch_y - sum(cf.getmetrics())) / 2.0
            else:
                cw = d.textlength(ch, font=cf)
                dx = cx - cw / 2.0
                dy = cy + (pitch_y - sum(cf.getmetrics())) / 2.0
            d.text(
                (dx, dy),
                ch,
                font=cf,
                fill=color,
                stroke_width=eff_stroke,
                stroke_fill=stroke_fill if eff_stroke > 0 else None,
            )
            cy += pitch_y
        cx -= col_step
    return im


def normalise_name(name: str) -> str:
    return name if name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) else name + ".jpg"
