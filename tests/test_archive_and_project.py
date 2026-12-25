"""Offline archive, project and term exchange tests through Studio's HTTP handlers."""
import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import unittest
from unittest.mock import MagicMock,Mock,patch
from urllib.parse import urlencode
import zipfile

from PIL import Image, PdfParser

if __package__:
    from . import test_revision_plan as fixtures
else:
    import test_revision_plan as fixtures

S,M = fixtures.S,fixtures.M
A = S.A


def packed(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data,"w",zipfile.ZIP_DEFLATED) as z:
        for name,value in files.items():
            z.writestr(name,value)
    return data.getvalue()


def files(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {k:z.read(k) for k in z.namelist()}


def image(color):
    f = io.BytesIO()
    Image.new("RGB",(520,600),color).save(f,"PNG")
    return f.getvalue()


class Archives(unittest.TestCase):
    setUp = fixtures.RevisionPlan.setUp
    block = fixtures.RevisionPlan.block

    def api(self,route,body=None,status=200,binary=False,**query):
        h = object.__new__(S.Handler)
        h.server = Mock(server_port=9999)
        h.request_version = "HTTP/1.1"
        h.command = "GET" if body is None else "POST"
        if body is None:
            query.setdefault("id",self.pid)
        h.path = "/api/"+route+"?"+urlencode(query)
        h.requestline = f"{h.command} {h.path} HTTP/1.1"
        raw = body if isinstance(body,bytes) else json.dumps({"id":self.pid,**(body or {})}).encode()
        h.headers = {"Host":"localhost:9999","Origin":"http://localhost:9999","X-Studio":"local",
                     "Content-Length":str(len(raw))}
        h.rfile,h.wfile = io.BytesIO(raw),io.BytesIO()
        h.request_safe(body is not None)
        headers,out = h.wfile.getvalue().split(b"\r\n\r\n",1)
        self.assertEqual(int(headers.split()[1]),status,out[:300])
        return (headers,out) if binary else json.loads(out)

    def test_import_unicode_order_mapping_and_stream_over_json_limit(self):
        names = ["卷10/页2.png","卷2/页10.png","卷2/页2.png","卷2/页01.png"]
        data = packed(dict.fromkeys(names,self.raw))
        for fmt in ("cbz","zip"):
            with patch.object(zipfile.ZipFile,"extractall",side_effect=AssertionError):
                pid = self.api("import",data,title="漫画",format=fmt)["id"]
            root = S.project(pid)
            rows = S.book.manifest(root)["pages"]
            self.assertEqual([r["original_name"] for r in rows],names[::-1])
            self.assertEqual([r["name"] for r in rows],S.book.pages(S.config(pid)))
            self.assertEqual(rows[0],dict(name="000001.png",original_name=names[-1],original_page=1,
                              archive_index=4,width=520,height=600,sha256=hashlib.sha256(self.raw).hexdigest()))
            self.assertEqual(S.project_stats(pid)["title"],"漫画")
        f = io.BytesIO()
        Image.effect_noise((1800,1600),100).save(f,"PNG",compress_level=0)
        big = packed({"1.png":f.getvalue()})
        self.assertGreater(len(big),2**21)
        self.api("import",big,format="cbz")

    def test_hostile_members_and_atomic_cleanup(self):
        link = zipfile.ZipInfo("link.png")
        link.external_attr = (stat.S_IFLNK|0o777)<<16
        encrypted = bytearray(packed({"page.png":self.raw}))
        encrypted[encrypted.index(b"PK\x01\x02")+8] |= 1
        anim = io.BytesIO()
        Image.new("RGB",(25,25)).save(anim,"PNG",save_all=True,append_images=[Image.new("RGB",(25,25),"red")])
        samples = [packed({name:self.raw}) for name in
                   ("/x.png","../x.png","a/../x.png","C:/x.png","CON.png","test.zip",
                    "config.json","start.cmd","a/NUL.png","a./x.png",link)]
        # ZipInfo normalizes backslashes on Windows when writing, so set the raw member name.
        samples += [packed({"a/b.png":self.raw}).replace(b"a/b.png",b"a\\b.png"),
                    bytes(encrypted),packed({"图.png":self.raw,"图.PNG":self.raw}),
                    packed({"é.png":self.raw,"e\u0301.png":self.raw}),
                    packed({"a.png":self.raw,"b.png":b"broken"}),packed({"m.png":anim.getvalue()})]
        for data in samples:
            self.api("import",data,400,format="cbz")
            self.assertEqual(list(S.BASE.iterdir()),[self.root])

    def test_limits_and_free_space(self):
        data = packed({"a.png":self.raw,"b.png":self.raw})
        for key,value in [("MAX_INPUT",1),("MAX_TOTAL",len(self.raw)),("MAX_PAGE",5),
                          ("MAX_PAGES",1),("MAX_PIXELS",8)]:
            with self.subTest(key=key),patch.object(A,key,value):
                result = self.api("import",data,413,format="zip")
                self.assertIn("上限",result["error"])
        with patch.object(A.shutil,"disk_usage",return_value=Mock(free=0)):
            self.api("import",data,413,format="zip")
        self.assertEqual(list(S.BASE.iterdir()),[self.root])

    def test_partial_then_full_export_with_blank_and_rgb_jpegs(self):
        S.commit(self.pid,self.name,[self.block(0,"昨日","昨天")],0)
        for fmt in ("cbz","pdf"):
            self.assertEqual(self.api("export",status=409,format=fmt)["missing"],["02.png"])
            headers,raw = self.api("export",format=fmt,partial=1,binary=True)
            self.assertIn(("-partial."+fmt).encode(),headers)
            self.assertEqual(len(files(raw)) if fmt=="cbz" else len(PdfParser.PdfParser(buf=raw).pages),1)
        S.commit(self.pid,"02.png",[],0)
        _,raw = self.api("export",format="cbz",binary=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.namelist(),["000001.png","000002.png"])
            for f in z.infolist():
                self.assertEqual(f.compress_type,zipfile.ZIP_STORED)
                with Image.open(io.BytesIO(z.read(f))) as im:
                    im.load()
                    self.assertEqual(im.size,(520,600))
        _,raw = self.api("export",format="pdf",binary=True)
        pdf = PdfParser.PdfParser(buf=raw)
        self.assertEqual(len(pdf.pages),2)
        for ref in pdf.pages:
            page = pdf.read_indirect(ref)
            obj = pdf.read_indirect(page.Resources.XObject.image)
            self.assertEqual(obj.dictionary.Filter,PdfParser.PdfName("DCTDecode"))
            with Image.open(io.BytesIO(obj.buf)) as im:
                im.load()
                self.assertEqual((im.mode,im.size),("RGB",(520,600)))
        self.assertIn("manifest.json",files(self.api("export",binary=True)[1]))

    def test_pdf_missing_dependency_timeout_and_dpi(self):
        with patch.dict(sys.modules,{"pypdfium2":None}):
            missing = A.pdf_worker(None,None,150)
        with patch.object(A.subprocess,"run",return_value=Mock(stdout=json.dumps(missing))) as run:
            msg = self.api("import",b"%PDF",503,format="pdf")
            self.assertIn("pypdfium2",msg["error"])
            self.api("import",b"%PDF",400,format="pdf",dpi=301)
            run.assert_called_once()
        with patch.object(A.subprocess,"run",side_effect=subprocess.TimeoutExpired("worker",600)):
            self.api("import",b"%PDF",504,format="pdf")
        self.assertEqual(list(S.BASE.iterdir()),[self.root])
        self.api("import",packed({"1.png":self.raw}),format="zip")

    def test_pdf_serial_child_encryption_pixels_and_close(self):
        sdk = Mock()
        doc = MagicMock()
        sdk.PdfDocument.return_value = doc
        sdk.raw.FPDF_GetSecurityHandlerRevision.return_value = -1
        doc.__len__.return_value = 2
        pages = [Mock(),Mock()]
        events = []
        for i,page in enumerate(pages):
            page.get_size.return_value = (100,90)
            page.render.return_value.to_pil.side_effect = lambda:Image.new("RGB",(200,180))
            page.close.side_effect = lambda i=i:events.append(i)
        doc.__getitem__.side_effect = lambda i:pages[i]
        def worker(args,**opts):
            self.assertEqual(args[0],sys.executable)
            self.assertEqual(opts["timeout"],A.PDF_TIMEOUT)
            with patch.dict(sys.modules,{"pypdfium2":sdk}):
                result = A.pdf_worker(Path(args[-3]),Path(args[-2]),int(args[-1]))
            return Mock(stdout=json.dumps(result))
        with patch.object(A.subprocess,"run",side_effect=worker):
            pid = self.api("import",b"%PDF",format="pdf",dpi=144)["id"]
            self.assertEqual(events,[0,1])
            pages[0].render.assert_called_once_with(scale=2)
            pages[1].render.return_value.close.assert_called_once()
            self.assertEqual([r["original_page"] for r in S.book.manifest(S.project(pid))["pages"]],[1,2])
            sdk.raw.FPDF_GetSecurityHandlerRevision.return_value = 2
            self.api("import",b"%PDF",400,format="pdf")
            sdk.raw.FPDF_GetSecurityHandlerRevision.return_value = -1
            pages[1].get_size.return_value = (50000,50000)
            self.api("import",b"%PDF",413,format="pdf")
            pages[1].render.assert_called_once()
            self.assertEqual(doc.close.call_count,3)
            self.assertEqual(len(list(S.BASE.iterdir())),2)

    def test_order_context_export_stats_and_recoverable_deletion(self):
        for n,ja,zh in [(self.name,"昨日","昨天"),("02.png","今日","今天")]:
            S.commit(self.pid,n,[self.block(0,ja,zh)],0)
        S.commit(self.pid,self.name,[],1)
        S.thumbnail(self.pid,self.root/"images"/self.name)
        stats = self.api("project/stats")
        self.assertEqual(stats["cleanable_versions"],1)
        self.assertGreater(stats["thumbnail_bytes"],0)
        self.assertEqual(stats["original_bytes"],2*len(self.raw))
        self.assertGreater(stats["total_bytes"],stats["original_bytes"]+stats["render_bytes"])
        meta = dict(meta_revision=stats["meta_revision"],title="新名字")
        info = self.api("project/rename",meta)
        self.assertEqual((info["title"],info["id"]),("新名字",self.pid))
        self.api("project/rename",meta,409)
        q = dict(order=["02.png",self.name],manifest_revision=stats["manifest_revision"])
        self.api("pages/reorder",dict(q,order=[self.name]*2),409)
        updated = self.api("pages/reorder",q)
        self.api("pages/reorder",q,409)
        names = [p["name"] for p in self.api("pages")]
        self.assertEqual(names,q["order"])
        memory = dict(M.load(self.cfg,S.AI),pages=2)
        self.assertEqual(S.prior_lines(self.pid,names,1,memory)[0]["zh"],"今天")
        self.assertEqual(list(files(self.api("export",binary=True)[1]))[:2],names)
        self.assertEqual(files(self.api("export",binary=True,format="cbz")[1])["000001.png"],
                         S.rendered(self.pid,"02.png",1).read_bytes())
        S.book.write_json(self.root/"detections"/"01.png.json",dict(file=self.name))
        delete = dict(name=self.name,revision=2,manifest_revision=updated["manifest_revision"])
        self.api("page/delete",dict(delete,revision=1),409)
        trash = self.root/".trash"/self.api("page/delete",delete)["archive"]
        for f in ["images/01.png","pages/01.png.json","history/01.png/1.json","detections/01.png.json",
                  "renders/1/01.png","renders/2/01.png"]:
            self.assertTrue((trash/f).is_file(),f)
        self.assertEqual(S.book.pages(self.cfg),["02.png"])
        self.api("project/delete",dict(meta_revision=info["meta_revision"]),400)
        removed = self.api("project/delete",dict(meta_revision=info["meta_revision"],confirmed=True))
        self.assertEqual(self.api("projects"),[])
        self.assertTrue((S.BASE/".trash"/removed["archive"]/"images"/"02.png").is_file())

    def test_backup_restore_allowlist_and_hashes(self):
        page = S.commit(self.pid,self.name,[self.block(0,"昨日","昨天")],0)
        page = S.commit(self.pid,self.name,page["blocks"],1)
        memory = dict(M.load(self.cfg,S.AI),entries={"昨日":dict(zh="昨天",kind="term",auto=False,note="")})
        S.book.write_json(M.path(self.cfg),memory)
        (self.root/".env").write_text("do not include")
        asset = self.root/"data"/"masks"/"01.png"
        asset.parent.mkdir(parents=True,exist_ok=True)
        asset.write_bytes(self.raw)
        det = "detections/01.png.json"
        S.book.write_json(self.root/det,dict(mask_raw_path=str(asset),blocks=[],api_key="do not include"))
        self.api("pages/reorder",dict(order=["02.png",self.name],manifest_revision=0))
        headers,data = self.api("project/backup",binary=True)
        self.assertIn(b".mcn.zip",headers)
        content = files(data)
        self.assertNotIn(b"do not include",data)
        self.assertNotIn("renders/1/01.png",content)
        self.assertFalse(Path(json.loads(content[det])["mask_raw_path"]).is_absolute())
        pid = self.api("project/restore",data)["id"]
        self.assertNotEqual(pid,self.pid)
        self.assertEqual(S.book.pages(S.config(pid)),["02.png",self.name])
        self.assertEqual(S.read_page(pid,self.name),page)
        self.assertEqual(M.load(S.config(pid),S.AI),memory)
        self.assertEqual((S.project(pid)/"images"/self.name).read_bytes(),self.raw)
        self.assertEqual(Path(S._render_record(pid,self.name,S.config(pid),[])["mask_raw_path"]).read_bytes(),self.raw)
        for extra in ("../x.png","payload.py",".env"):
            self.api("project/restore",packed({**content,extra:b"x"}),400)
        self.api("project/restore",packed({**content,"images/01.png":image("black")}),400)
        for unsafe in ("C:/private/file.png","../../evil.png"):
            bad = json.dumps(dict(mask_raw_path=unsafe)).encode()
            manifest = json.loads(content["backup_manifest.json"])
            manifest["files"][det] = hashlib.sha256(bad).hexdigest()
            self.api("project/restore",packed({**content,det:bad,"backup_manifest.json":json.dumps(manifest)}),400)
        self.assertEqual(len(S.projects()),2)


    def test_confirmed_terms_conflicts_and_revision(self):
        row = dict(zh="小林",auto=False,note="",kind="character")
        entries = {"小林":row,"山田":dict(row,auto=True),"水":dict(row,auto=True,kind="term")}
        memory = M.validate(dict(M.load(self.cfg,S.AI),entries=entries))
        S.book.write_json(M.path(self.cfg),memory)
        self.assertEqual(self.api("terms/export"),{"entries":{"小林":row}})
        incoming = {"小林":dict(row,note="主角"),"田中":dict(row,zh="田中")}
        result = self.api("terms/preview",dict(entries=incoming))
        self.assertEqual(set(result["conflicts"]),{"小林"})
        self.assertEqual(result["conflicts"]["小林"]["incoming"]["note"],"主角")
        self.assertEqual(set(result["additions"]),{"田中"})
        self.assertEqual(self.api("terms/preview",dict(entries={"小林":row}))["unchanged"],["小林"])
        self.assertEqual(M.load(self.cfg,S.AI),memory)
        for invalid in (entries,{"小林":dict(row,zh="长"*61)},{str(i):row for i in range(2001)}):
            self.api("terms/preview",dict(entries=invalid),400)
        q = dict(memory=dict(memory,entries={**entries,**incoming}),revision=result["revision"])
        self.api("memory",q)
        self.api("memory",q,409)

    def test_replacement_limited_by_source_keep_and_protection(self):
        for name in (self.name,"02.png"):
            blocks = [self.block(i,"小林さん","小林同学",keep=i==4) for i in range(5)]
            blocks[2]["ja"]="田中さん"
            S.commit(self.pid,name,blocks,0,translated={i:"local" for i in (0,1,2,4)})
        q = dict(action="replace",src_term="小林",old_zh="小林",new_zh="林君")
        plan = self.api("plan",q)
        ids = []
        for row in plan["target_pages"]:
            self.assertEqual([t["index"] for t in row["targets"]],[0,1])
            self.assertEqual([s["reason"] for s in row["skipped"]],["source_miss","locked","keep"])
            ids.extend(t["target_id"] for t in row["targets"])
        self.assertEqual(len(self.api("plan",dict(q,include_locked=True))["target_pages"][0]["targets"]),3)
        payload = dict(action="replace",plan_id=plan["plan_id"],snapshot=plan["snapshot"],
                       request_id="replacement",target_ids=ids)
        self.api("apply",dict(payload,target_ids=["unknown"]),400)
        self.api("apply",dict(payload,snapshot="tampered"),409)
        empty = self.api("apply",dict(payload,request_id="empty",target_ids=[]))
        self.assertEqual(empty["revisions"],{})
        with patch.object(S.R,"render_page",wraps=S.R.render_page) as render:
            result = self.api("apply",payload)
            self.assertEqual(result["revisions"],{"01.png":2,"02.png":2})
            self.assertEqual(self.api("apply",payload),result)
            self.assertEqual(render.call_count,2)
        self.api("apply",dict(payload,request_id="stale"),409)
        for name in (self.name,"02.png"):
            blocks = S.read_page(self.pid,name)["blocks"]
            self.assertEqual([b["zh"] for b in blocks],["林君同学"]*2+["小林同学"]*3)
            self.assertTrue(blocks[0]["locked"])
