"""Bounded Studio archive I/O. No PDF renderer is imported by the server."""
from __future__ import annotations

import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import unicodedata
import zipfile

from PIL import Image
import book
import retouch
import block_style

MAX_PAGES = 1000
MAX_INPUT = 1024**3
MAX_TOTAL = 4*1024**3
MAX_PAGE = 64*1024**2
MAX_PIXELS = 50_000_000
PDF_TIMEOUT = 600
CHUNK = 1024**2
TYPES = {".jpg":"JPEG",".jpeg":"JPEG",".webp":"WEBP",".png":"PNG"}
CONFIG = dict(src_dir="images",output_format="png",isolate_books=False,
              detection_size=1536,inpainting_size=1536)


class ArchiveError(ValueError):
    def __init__(self,message,status=400):
        super().__init__(message)
        self.status = status


def limit(actual,maximum,name,what):
    if actual>maximum:
        raise ArchiveError(f"{name} 超过{what}上限 {maximum}",413)


def check_space(root,count):
    if shutil.disk_usage(root).free<count:
        raise ArchiveError(f"磁盘空间不足，至少需要 {count} 字节",413)


def copy_member(stream,path,length):
    path.parent.mkdir(parents=True,exist_ok=True)
    digest = hashlib.sha256()
    with path.open("xb") as out:
        while length:
            data = stream.read(min(CHUNK,length))
            if not data:
                raise ArchiveError(f"{path.name} 数据不完整")
            digest.update(data)
            out.write(data)
            length -= len(data)
    return digest.hexdigest()


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def natural(name):
    key = unicodedata.normalize("NFKC",name).casefold()
    return ([int(s) if s.isdecimal() else s for s in re.split(r"(\d+)",key)],name)


def safe_path(name):
    if not isinstance(name,str) or not name or len(name)>1024:
        raise ArchiveError("无效的归档路径")
    normal = unicodedata.normalize("NFKC",name)
    for part in normal.split("/"):
        if (not part or part.endswith((" ",".")) or len(part)>255 or
                re.search(r'[\x00-\x1f<>:"\\|?*]',part) or
                re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]|CONIN\$|CONOUT\$",
                             part.split(".")[0].rstrip(),re.I)):
            raise ArchiveError(f"不安全的归档路径 {name}")
    if normal.count("/")!=name.count("/"):
        raise ArchiveError("路径分隔符无效")
    return normal.casefold()


def members(z,backup=False):
    seen,items,total = set(),[],0
    limit(len(z.filelist),12000,"归档","成员数")
    for entry in z.infolist():
        name = entry.filename
        key = safe_path(name.removesuffix("/"))
        if entry.orig_filename!=name or key in seen:
            raise ArchiveError(f"成员重名或路径无效 {name}")
        seen.add(key)
        kind = stat.S_IFMT(entry.external_attr>>16)
        if (entry.flag_bits & 0x41 or entry.external_attr & 0x400 or
                kind not in (0,stat.S_IFDIR if entry.is_dir() else stat.S_IFREG) or
                entry.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)):
            raise ArchiveError(f"不支持加密、链接或特殊成员 {name}")
        if entry.is_dir():
            if backup or entry.file_size:
                raise ArchiveError(f"异常的目录成员 {name}")
            continue
        if not backup and Path(name).suffix.lower() not in TYPES:
            raise ArchiveError(f"漫画包仅接受 JPG、PNG、WebP 图片，发现 {name}")
        total += entry.file_size
        limit(entry.file_size,MAX_PAGE,name,"单文件字节")
        limit(total,MAX_TOTAL,name,"解压总字节")
        items.append(entry)
        if not backup:
            limit(len(items),MAX_PAGES,name,"页数")
    if not items:
        raise ArchiveError("归档中没有页面")
    return items,total


def check_directory(path):
    # ZipFile loads the central directory before infolist() can enforce our quotas.
    with path.open("rb") as f:
        end = zipfile._EndRecData(f)
    if not end:
        raise ArchiveError("损坏的 ZIP 文件")
    limit(end[zipfile._ECD_ENTRIES_TOTAL],12000,"归档","成员数")
    limit(end[zipfile._ECD_SIZE],16*CHUNK,"归档","目录字节")


def check_image(path,label=None):
    label = label or path.name
    limit(path.stat().st_size,MAX_PAGE,label,"单页字节")
    try:
        with Image.open(path,formats=[TYPES[path.suffix.lower()]]) as im:
            limit(im.width*im.height,MAX_PIXELS,label,"像素数")
            if getattr(im,"n_frames",1)!=1:
                raise ArchiveError(f"不支持多帧图片 {label}")
            im.verify()
        with Image.open(path) as im:
            im.load()
            return im.size
    except Image.DecompressionBombError as exc:
        raise ArchiveError(f"{label} 像素数超过 {MAX_PIXELS}",413) from exc
    except (OSError,SyntaxError) as exc:
        raise ArchiveError(f"图片损坏或内容与扩展名不符 {label}") from exc


def register(root,name,source,number,digest):
    if zipfile.is_zipfile(root/"images"/name):
        raise ArchiveError(f"不支持嵌套压缩包 {source}")
    w,h = check_image(root/"images"/name,source)
    book.write_json(root/"pages"/(name+".json"),dict(width=w,height=h,blocks=[],revision=0,
                    status="待识别",warnings=[],schema_version=2,source_digest=digest,render_key=None))
    return dict(name=name,original_name=source,original_page=number,width=w,height=h,sha256=digest)


def comic(root,path):
    rows = []
    with zipfile.ZipFile(path) as z:
        files,total = members(z)
        check_space(root,total)
        indices = {item:i for i,item in enumerate(files,1)}
        for number,item in enumerate(sorted(files,key=lambda f:natural(f.filename)),1):
            name = f"{number:06d}"+Path(item.filename).suffix.lower()
            with z.open(item) as src:
                digest = copy_member(src,root/"images"/name,item.file_size)
            row = register(root,name,item.filename,number,digest)
            row["archive_index"] = indices[item]
            rows.append(row)
    return rows


def rasterize(pdfium,path,folder,dpi):
    # PDFium reports the rotated page width and height in points.
    doc = pdfium.PdfDocument(str(path))
    try:
        if pdfium.raw.FPDF_GetSecurityHandlerRevision(doc)!=-1:
            raise ArchiveError("不支持加密 PDF")
        count = len(doc)
        if not count:
            raise ArchiveError("PDF 没有页面")
        limit(count,MAX_PAGES,"PDF","页数")
        scale = dpi/72
        total = 0
        for i in range(count):
            page = doc[i]
            try:
                label = f"PDF 第 {i+1} 页"
                w,h = [math.ceil(v*scale) for v in page.get_size()]
                if min(w,h)<=0:
                    raise ArchiveError(f"{label} 尺寸无效")
                limit(w*h,MAX_PIXELS,label,"像素数")
                check_space(folder,4*w*h)
                target = folder/f"{i+1:06d}.png"
                bitmap = page.render(scale=scale)
                try:
                    with bitmap.to_pil() as im:
                        im.save(target,"PNG")
                finally:
                    bitmap.close()
                size = target.stat().st_size
                total += size
                limit(size,MAX_PAGE,label,"单页字节")
                limit(total,MAX_TOTAL,label,"解压总字节")
            finally:
                page.close()
        return count
    finally:
        doc.close()


def fields(data,allowed):
    return {k:data[k] for k in allowed.split() if k in data}


def scrub(data):
    if isinstance(data,list):
        return [scrub(v) for v in data]
    if isinstance(data,dict):
        return {k:scrub(v) for k,v in data.items()
                if not re.search(r"key$|secret|password|token|path|_dir$|credential",k,re.I)
                or k in ("review_key","render_key")}
    if isinstance(data,str) and re.match(r"^(?:[A-Za-z]:[\\/]|[\\/])",data):
        return ""
    return data


def page_copy(data):
    page = fields(data,"width height blocks revision status warnings schema_version source_digest render_key backend "
                       "retouch_strokes retouch_digest overrides")
    for b in page["blocks"]:
        try:
            block_style.clean(b)
        except ValueError as exc:
            raise ArchiveError(str(exc)) from exc
    page["blocks"] = [fields(b,"bbox ocr_id ja zh direction fixed_size rendered_size bold weight fill keep review checked speaker "
                             "translation_review translation_checked manual vert size prob block_id zh_source "
                             "locked source_changed review_key fg bg font angle text_color stroke_color "
                             "plate_color stroke_width cover_mode stroke_ratio") for b in page["blocks"]]
    return page


def validate_page(page,name,size):
    rev = page["revision"]
    if (type(rev) is not int or not 0<=rev<10**7 or size!=(page["width"],page["height"])
            or page.get("schema_version",1)>2 or page.get("backend","median") not in ("median","lama")):
        raise ArchiveError(f"页面数据无效 {name}")
    for block in page["blocks"]:
        x,y,r,d = block["bbox"]
        if (not 0<=x<r<=size[0] or not 0<=y<d<=size[1] or
                not all(isinstance(block.get(k,""),str) for k in ("ja","zh","block_id"))):
            raise ArchiveError(f"文字框数据无效 {name}")
    return rev


def manifest_copy(data):
    result = fields(data,"schema_version manifest_revision format dpi")
    result["pages"] = [fields(row,"name original_name original_page archive_index width height sha256")
                       for row in data["pages"]]
    return result


def render_name(name,rev):
    return f"renders/{rev}/{Path(name).stem}.png"


def asset_name(name,key):
    return f"detections/assets/{name}.{key}.png"


def local_file(root,path):
    return path.is_file() and path.resolve().is_relative_to(root.resolve()) and not path.is_symlink()


def backup(root,names,stream):
    import translation_memory as memory
    hashes = {}
    def put(name,value):
        safe_path(name)
        if isinstance(value,Path):
            if not local_file(root,value):
                raise ArchiveError(f"缺少本地文件 {name}")
            hashes[name] = file_hash(value)
            z.write(value,name)
        else:
            raw = json.dumps(value,ensure_ascii=False).encode()
            hashes[name] = hashlib.sha256(raw).hexdigest()
            z.writestr(name,raw)
    def read(rel):
        if not local_file(root,root/rel):
            raise ArchiveError(f"工程文件缺失或越界 {rel}")
        return book.read_json(root/rel)
    with zipfile.ZipFile(stream,"w") as z:
        put("info.json",fields(read("info.json"),"title meta_revision"))
        put("config.json",CONFIG)
        if (root/"manifest.json").exists():
            put("manifest.json",manifest_copy(read("manifest.json")))
        terms = "data/translation_memory.json"
        if (root/terms).exists():
            put(terms,memory.validate(read(terms)))
        for name in names:
            put("images/"+name,root/"images"/name)
            state = "pages/"+name+".json"
            page = page_copy(read(state))
            retouch.load(root,name,page,verify_pixels=True)
            for item in page.get("overrides",{}).values():
                put(item["path"],root/item["path"])
            put(state,page)
            if page["revision"]:
                rel = render_name(name,page["revision"])
                put(rel,root/rel)
            det = "detections/"+name+".json"
            if (root/det).exists():
                raw = read(det)
                rec = scrub(fields(raw,"backend review_version vlm_version layout_version retry_crops detection_size "
                                       "source_stamp width height lines blocks"))
                rec["file"] = name
                for key in ("mask_raw_path","overlay_path"):
                    if not raw.get(key):
                        continue
                    asset = root/Path(raw[key])
                    if local_file(root,asset) and asset.suffix.lower()==".png":
                        check_image(asset)
                        rec[key] = asset_name(name,key)
                        put(rec[key],asset)
                put(det,rec)
        z.writestr("backup_manifest.json",json.dumps(dict(schema_version=1,files=hashes),ensure_ascii=False))


def restore(root,path,pid):
    import translation_memory as memory
    with zipfile.ZipFile(path) as z:
        items,total = members(z,True)
        check_space(root,total)
        all_names = {i.filename for i in items}
        meta = "backup_manifest.json"
        if meta not in all_names:
            raise ArchiveError("缺少工程包清单")
        limit(z.getinfo(meta).file_size,4*CHUNK,meta,"清单字节")
        manifest = json.loads(z.read(meta))
        hashes = manifest["files"]
        if (manifest["schema_version"]!=1 or not isinstance(hashes,dict) or
                set(hashes)!=all_names-{meta}):
            raise ArchiveError("工程包清单与实际文件不符")
        names = [n[7:] for n in hashes if n.startswith("images/")]
        limit(len(names),MAX_PAGES,"工程包","页数")
        if len({Path(n).stem.casefold() for n in names})!=len(names):
            raise ArchiveError("重名页面")
        for n in names:
            if "/" in n or Path(n).suffix.lower() not in TYPES:
                raise ArchiveError("工程包图片路径无效")
        allowed = {"info.json","config.json"}
        if not allowed<=set(hashes):
            raise ArchiveError("工程包缺少项目信息")
        for rel in ("manifest.json","data/translation_memory.json"):
            if rel in hashes:
                allowed.add(rel)
        for n in names:
            allowed.update(("images/"+n,"pages/"+n+".json"))
            det = "detections/"+n+".json"
            if det in hashes:
                allowed.add(det)

        def unpack(rel):
            entry = z.getinfo(rel)
            target = root/rel
            with z.open(entry) as f:
                if copy_member(f,target,entry.file_size)!=hashes[rel]:
                    raise ArchiveError(f"工程文件摘要不匹配 {rel}")
            return target

        for rel in sorted(allowed):
            unpack(rel)
        info = book.read_json(root/"info.json")
        title = info["title"].strip()
        if not 1<=len(title)<=80 or book.read_json(root/"config.json")!=CONFIG:
            raise ArchiveError("工程配置不符合工作台格式")
        book.write_json(root/"info.json",dict(id=pid,title=title,meta_revision=1))
        if (root/"manifest.json").exists():
            data = manifest_copy(book.manifest(root))
            if (type(data.get("manifest_revision")) is not int or data["manifest_revision"]<0 or
                    sorted(row["name"] for row in data["pages"])!=sorted(names)):
                raise ArchiveError("工程页序不完整")
            book.write_json(root/"manifest.json",data)
        terms = root/"data/translation_memory.json"
        if terms.exists():
            book.write_json(terms,memory.validate(book.read_json(terms)))
        for name in names:
            image = root/"images"/name
            size = check_image(image)
            state = root/"pages"/(name+".json")
            page = page_copy(book.read_json(state))
            rev = validate_page(page,name,size)
            for item in retouch.refs(name,page).values():
                rel = item["path"]
                if rel not in hashes or hashes[rel]!=item["sha256"]:
                    raise ArchiveError(f"修图掩膜缺失或摘要不符 {name}")
                allowed.add(rel)
                unpack(rel)
            retouch.load(root,name,page,verify_pixels=True)
            page["source_digest"] = hashes["images/"+name]
            book.write_json(state,page)
            if rev:
                rel = render_name(name,rev)
                allowed.add(rel)
                if rel not in hashes or check_image(unpack(rel))!=size:
                    raise ArchiveError(f"缺少当前译图或尺寸不符 {name}")
                book.write_json(root/"history"/name/f"{rev}.json",page)
            det = root/"detections"/(name+".json")
            if det.exists():
                raw = book.read_json(det)
                rec = scrub(fields(raw,"backend review_version vlm_version layout_version retry_crops detection_size "
                                       "source_stamp width height lines blocks"))
                rec["file"] = name
                for key in ("mask_raw_path","overlay_path"):
                    ref = raw.get(key)
                    if ref:
                        if ref!=asset_name(name,key) or ref not in hashes:
                            raise ArchiveError("工程检测路径越界或缺失")
                        allowed.add(ref)
                        check_image(unpack(ref))
                        rec[key] = ref
                book.write_json(det,rec)
        if allowed!=set(hashes):
            raise ArchiveError("工程包含有非工作台文件")


def pdf_worker(path,folder,dpi):
    try:
        import pypdfium2
    except (ImportError,OSError):
        return dict(status=503,error="PDF 导入需要 pypdfium2，请在工作台 Python 环境中安装 pypdfium2 后重试")
    try:
        return dict(count=rasterize(pypdfium2,path,folder,dpi))
    except ArchiveError as exc:
        return dict(status=exc.status,error=str(exc))
    except Exception:
        return dict(status=400,error="无法读取 PDF，请检查文件是否加密或损坏")


def pdf_pages(root,path,dpi):
    if not 72<=dpi<=300:
        raise ArchiveError("PDF 分辨率须为 72–300 DPI")
    try:
        proc = subprocess.run([sys.executable,"-B",str(Path(__file__).resolve()),str(path),
                               str(root/"images"),str(dpi)],capture_output=True,timeout=PDF_TIMEOUT,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),check=True)
        result = json.loads(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError("PDF 导入超时",504) from exc
    except (subprocess.CalledProcessError,ValueError) as exc:
        raise ArchiveError("PDF 解码进程异常，请检查文件") from exc
    if "error" in result:
        raise ArchiveError(result["error"],result["status"])
    count = result["count"]
    limit(count,MAX_PAGES,"PDF","页数")
    if count<1 or len(list((root/"images").iterdir()))!=count:
        raise ArchiveError("PDF 页数不一致")
    rows,total = [],0
    for i in range(1,count+1):
        name = f"{i:06d}.png"
        image = root/"images"/name
        total += image.stat().st_size
        limit(total,MAX_TOTAL,name,"解压总字节")
        rows.append(register(root,name,f"PDF 第 {i} 页",i,file_hash(image)))
    return rows


def import_book(base,stream,length,fmt,pid,title,dpi=150):
    import tempfile
    if fmt not in ("zip","cbz","pdf","backup") or length<=0:
        raise ArchiveError("请提供有效的漫画包、PDF 或工程包")
    limit(length,MAX_INPUT,"上传文件","压缩输入字节")
    base.mkdir(parents=True,exist_ok=True)
    check_space(base,length)
    with tempfile.TemporaryDirectory(prefix=".import-",dir=base) as temp:
        path = Path(temp)/"input"
        copy_member(stream,path,length)
        root = Path(temp)/"book"
        (root/"images").mkdir(parents=True)
        if fmt!="pdf":
            check_directory(path)
        if fmt=="backup":
            restore(root,path,pid)
        else:
            rows = pdf_pages(root,path,dpi) if fmt=="pdf" else comic(root,path)
            book.write_json(root/"info.json",dict(id=pid,title=title,meta_revision=1))
            book.write_json(root/"config.json",CONFIG)
            book.write_json(root/"manifest.json",dict(schema_version=1,manifest_revision=1,
                            format=fmt,pages=rows,**({"dpi":dpi} if fmt=="pdf" else {})))
        if (base/pid).exists():
            raise ArchiveError("项目编号已存在，请重试",409)
        root.rename(base/pid)
    return dict(id=pid)


def write_pdf(paths,stream,grayscale=False):
    # Write one JPEG at a time. Pillow save_all would retain all decoded pages.
    from PIL import PdfParser as pdf
    doc = pdf.PdfParser(f=stream,mode="w+b")
    try:
        doc.start_writing()
        doc.write_header()
        for _ in paths:
            doc.pages.append(doc.next_object_id(0))
        doc.write_catalog()
        mode = "L" if grayscale else "RGB"
        colorspace = pdf.PdfName("DeviceGray") if grayscale else pdf.PdfName("DeviceRGB")
        for ref,path in zip(doc.pages,paths):
            check_image(path)
            with Image.open(path) as image, image.convert(mode) as converted, io.BytesIO() as buffer:
                w,h = converted.size
                converted.save(buffer,"JPEG",quality=95)
                image_ref = doc.write_obj(None,stream=buffer.getvalue(),Type=pdf.PdfName("XObject"),
                    Subtype=pdf.PdfName("Image"),Width=w,Height=h,ColorSpace=colorspace,
                    BitsPerComponent=8,Filter=pdf.PdfName("DCTDecode"))
            content = doc.write_obj(None,stream=f"q {w} 0 0 {h} 0 0 cm /image Do Q".encode())
            doc.write_page(ref,MediaBox=[0,0,w,h],Contents=content,
                           Resources=pdf.PdfDict(XObject=pdf.PdfDict(image=image_ref)))
        doc.write_xref_and_trailer()
        stream.flush()
    finally:
        doc.close()


if __name__=="__main__":
    print(json.dumps(pdf_worker(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]))))
