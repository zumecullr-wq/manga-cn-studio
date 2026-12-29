"""Studio lettering options. Only non-default values enter legacy render keys."""
from pathlib import Path
import math
import re
import stat

FONTS = Path(__file__).resolve().parents[1] / "fonts"
EXTENSIONS = {".otf", ".ttf", ".ttc"}


def _plain(path):
    info = path.lstat()
    return not (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def font_files():
    """Never join a client-provided path. Exclude links, junctions and nested files."""
    result = {}
    try:
        if not _plain(FONTS) or not FONTS.is_dir():
            return result
        fonts_dir = FONTS.resolve()
        for p in sorted(FONTS.iterdir(), key=lambda f: (f.name.casefold(), f.name)):
            if p.suffix.lower() not in EXTENSIONS or re.search(r"[/\\:]", p.name):
                continue
            try:
                if _plain(p) and p.is_file() and p.resolve().parent == fonts_dir:
                    result[p.name] = p
            except OSError:
                continue
    except OSError:
        pass
    return result


def catalogue(cfg):
    files = font_files()
    defaults = {}
    for role in ("body", "bold", "title"):
        name = Path(cfg["font_"+role]).name
        defaults[role] = name if name in files else ""
    return dict(fonts=[dict(id=name, label=p.stem, path="fonts/"+name)
                       for name, p in files.items()], defaults=defaults)


def clean(b, *, check_font=True):
    style = {}
    font = b.get("font", "")
    if not isinstance(font, str) or (font and (
            re.search(r"[/\\:\x00]", font) or Path(font).suffix.lower() not in EXTENSIONS
            or (check_font and font not in font_files()))):
        raise ValueError("请选择字体库中的字体文件")
    if font:
        style["font"] = font
    for key, low, high, default in (("angle", -180, 180, 0), ("stroke_ratio", 0, .30, .14)):
        v = b.get(key, default)
        if type(v) not in (int, float) or not low <= v <= high or not math.isfinite(v):
            raise ValueError(f"{key} 须为 {low} 至 {high} 的有限数")
        if v != default:
            style[key] = float(v)
    for key in ("text_color", "stroke_color", "plate_color"):
        v = b.get(key, "")
        if not isinstance(v, str) or (v and not re.fullmatch("#[0-9A-Fa-f]{6}", v)):
            raise ValueError(f"{key} 须为 #RRGGBB 或空字符串")
        if v:
            style[key] = v
    width = b.get("stroke_width")
    if width not in (None, ""):
        if type(width) is not int or not 0 <= width <= 20:
            raise ValueError("描边宽度须为 0 至 20 的整数")
        style["stroke_width"] = width
    if type(b.get("cover_mode", False)) is not bool:
        raise ValueError("封面模式须为布尔值")
    if b.get("cover_mode"):
        style["cover_mode"] = True
    weight = b.get("weight", "")
    if weight not in ("", None, "auto", "regular", "bold"):
        raise ValueError("字重须为 auto、regular 或 bold")
    if weight == "regular":
        style["weight"] = "regular"
    return style
