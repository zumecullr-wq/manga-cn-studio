"""Original-pixel brush strokes and revision-local, disposable mask files."""
from functools import lru_cache
import hashlib
import io
import math
from pathlib import Path

import numpy as np
from PIL import Image

import book

MODES = ("repair","restore")
MAX_STROKES,MAX_POINTS,MAX_STAMPS = 512,20000,300000


def validate(strokes,width,height):
    if not isinstance(strokes,list) or len(strokes)>MAX_STROKES:
        raise ValueError(f"每页最多 {MAX_STROKES} 笔")
    total = stamps = 0
    for stroke in strokes:
        if not isinstance(stroke,dict) or set(stroke)!={"mode","size","points"} or stroke["mode"] not in MODES:
            raise ValueError("修图笔画格式或类型无效")
        size,points = stroke["size"],stroke["points"]
        if type(size) is not int or not 4<=size<=120:
            raise ValueError("笔刷直径须为 4–120 像素的整数")
        if not isinstance(points,list) or not points:
            raise ValueError("笔画不能为空")
        total += len(points)
        if total>MAX_POINTS:
            raise ValueError(f"每页最多 {MAX_POINTS} 个笔画点")
        previous = None
        stamps += 1
        for p in points:
            if (not isinstance(p,list) or len(p)!=2 or any(type(v) is not int for v in p)
                    or not 0<=p[0]<=width or not 0<=p[1]<=height):
                raise ValueError("笔画坐标须为原图范围内的整数")
            if previous is not None:
                stamps += _steps(previous,p,size)
            previous = p
        if stamps>MAX_STAMPS:
            raise ValueError("笔画总长度超限，请缩短笔画")
    return strokes


def _steps(a,b,size):
    return math.ceil(max(abs(b[0]-a[0]),abs(b[1]-a[1]))/(size//4))


@lru_cache(maxsize=117)
def _disc(size):
    # Pixel centers inside an integer-diameter disc. Mirrored in canvas.js.
    radius = size/2
    offset = 0 if size%2 else .5
    rows = []
    for y in range(-(size//2),size-size//2):
        span = math.sqrt(radius**2-(y+offset)**2)
        rows.append((y,math.ceil(-span-offset),math.floor(span-offset)+1))
    return rows


def rasterize(strokes,width,height):
    validate(strokes,width,height)
    if not strokes:
        return {}
    labels = np.zeros((height,width),np.uint8)
    for stroke in strokes:
        size,points = stroke["size"],stroke["points"]
        label = MODES.index(stroke["mode"])+1
        rows = _disc(size)
        def stamp(x,y):
            for dy,l,r in rows:
                if 0<=y+dy<height:
                    labels[y+dy,max(0,x+l):min(width,x+r)] = label
        stamp(*points[0])
        for a,b in zip(points,points[1:]):
            n = _steps(a,b,size)
            for i in range(1,n+1):
                stamp(math.floor(a[0]+(b[0]-a[0])*i/n+.5),
                      math.floor(a[1]+(b[1]-a[1])*i/n+.5))
    return {mode:(labels==i).astype(np.uint8)*255 for i,mode in enumerate(MODES,1)}


def relative(name,revision,mode):
    return f"overrides/{revision}/{Path(name).stem}.{mode}.png"


def refs(name,page):
    strokes = validate(page.get("retouch_strokes",[]),page["width"],page["height"])
    if strokes and (page["revision"]<=0 or page.get("retouch_digest")!=book.digest(strokes)):
        raise ValueError("修图笔画摘要或版本不符")
    data = page.get("overrides",{})
    if not isinstance(data,dict) or set(data)!=(set(MODES) if strokes else set()):
        raise ValueError("修图掩膜与笔画不匹配")
    for mode,item in data.items():
        if (not isinstance(item,dict) or set(item)!={"path","sha256"} or
                item["path"]!=relative(name,page["revision"],mode)):
            raise ValueError("修图掩膜路径越界或版本不符")
    return data


def checked_path(root,rel):
    p = root/rel
    if p.resolve()!=root.resolve()/rel or p.is_symlink():
        raise ValueError("修图掩膜路径越界")
    return p


def files(root,name):
    for directory in (root/"overrides").glob("*"):
        if directory.name.isdecimal() and directory.is_dir():
            for mode in MODES:
                path = checked_path(root,relative(name,directory.name,mode))
                if path.is_file():
                    yield path


def load(root,name,page,*,verify_pixels=False):
    data = refs(name,page)
    masks,encoded = {},{}
    if not data:
        return masks,encoded
    width,height = page["width"],page["height"]
    expected = rasterize(page["retouch_strokes"],width,height) if verify_pixels else None
    for mode,item in data.items():
        path = checked_path(root,item["path"])
        if path.stat().st_size>64*1024**2:
            raise ValueError("修图掩膜过大")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=item["sha256"]:
            raise ValueError("修图掩膜摘要不符")
        with Image.open(io.BytesIO(raw),formats=["PNG"]) as im:
            if im.size!=(width,height) or im.mode!="L" or im.n_frames!=1:
                raise ValueError("修图掩膜尺寸或格式不符")
            mask = np.asarray(im)
        if np.any((mask!=0)&(mask!=255)) or (expected is not None and not np.array_equal(expected[mode],mask)):
            raise ValueError("修图掩膜内容不符")
        encoded[mode],masks[mode] = raw,mask
    if np.any(masks["repair"] & masks["restore"]):
        raise ValueError("修图掩膜重叠")
    return masks,encoded


def prepare(root,name,current,strokes):
    if strokes and strokes==current.get("retouch_strokes") and current.get("retouch_digest")==book.digest(strokes):
        try:
            return load(root,name,current)
        except (ValueError,OSError,SyntaxError):
            pass  # Rebuild a missing or damaged cache from the authoritative strokes.
    masks = rasterize(strokes,current["width"],current["height"])
    encoded = {}
    for mode,mask in masks.items():
        with io.BytesIO() as buffer:
            Image.fromarray(mask).save(buffer,"PNG")
            encoded[mode] = buffer.getvalue()
    return masks,encoded


def attach(page,name,strokes,encoded):
    for key in ("retouch_strokes","retouch_digest","overrides"):
        page.pop(key,None)
    if strokes:
        page.update(retouch_strokes=strokes,retouch_digest=book.digest(strokes),
                    overrides={mode:dict(path=relative(name,page["revision"],mode),
                                         sha256=hashlib.sha256(raw).hexdigest())
                               for mode,raw in encoded.items()})


def persist(root,page,encoded):
    for mode,raw in encoded.items():
        target = checked_path(root,page["overrides"][mode]["path"])
        with book.atomic_path(target) as tmp:
            tmp.write_bytes(raw)
