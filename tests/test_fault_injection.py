"""Offline transaction boundaries, concurrent clients, cancellation and layout challenges."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from PIL import Image

if __package__:
    from . import test_archive_and_project as fixtures
else:
    import test_archive_and_project as fixtures

S = fixtures.S
STROKES = [dict(mode="repair",size=20,points=[[270,300]]),
           dict(mode="restore",size=12,points=[[300,310]])]


class BrokenStream(io.BytesIO):
    def read(self,n):
        if self.tell():
            raise OSError("injected stream interruption")
        return super().read(n//2)


class Faults(unittest.TestCase):
    api = fixtures.Archives.api
    block = fixtures.Archives.block

    def setUp(self):
        fixtures.Archives.setUp(self)
        self.enterContext(patch.object(S,"JOB",{"busy":False}))
        self.enterContext(patch.object(S,"RECENT_JOBS",{}))
        self.enterContext(patch.object(S,"LOCK",threading.Lock()))

    def snapshot(self):
        return {p.relative_to(S.BASE):S.C.file_digest(p) for p in S.BASE.rglob("*") if p.is_file()}

    def check_active(self,name,rev):
        page = S.read_page(self.pid,name)
        self.assertEqual(page["revision"],rev)
        self.assertEqual(S.book.read_json(self.root/"history"/name/f"{rev}.json"),page)
        self.assertEqual(S.C.file_digest(self.root/"images"/name),hashlib.sha256(self.raw).hexdigest())
        with Image.open(S.rendered(self.pid,name,rev)) as im:
            self.assertEqual((im.format,im.size),("PNG",(520,600)))
            im.verify()
        S.retouch.load(self.root,name,page,verify_pixels=True)
        self.assertFalse(list(self.root.rglob(".writing-*")))
        for p in self.root.rglob("*.json"):
            S.book.read_json(p)
        return page

    def test_upload_and_book_stream_interruption(self):
        original = self.snapshot()
        archive = fixtures.packed({"1.png":self.raw,"2.png":self.raw})
        for raw,upload in [(self.raw,lambda f,n:S.add_file(self.pid,"03.png",f,n)),
                           (archive,lambda f,n:S.A.import_book(S.BASE,f,n,"cbz","f"*16,"中断"))]:
            for stream in (io.BytesIO(raw[:-5]),BrokenStream(raw)):
                with self.subTest(size=len(raw),kind=type(stream).__name__):
                    with self.assertRaises((OSError,ValueError)):
                        upload(stream,len(raw))
                    self.assertEqual(self.snapshot(),original)
                    self.assertEqual(list(S.BASE.iterdir()),[self.root])
                    self.assertFalse(list(self.root.rglob(".writing-*")))
        # The first page has already been extracted when verification of page two fails.
        self.api("import",fixtures.packed({"1.png":self.raw,"2.png":b"bad"}),400,format="zip")
        self.assertEqual(self.snapshot(),original)
        self.assertEqual(list(S.BASE.iterdir()),[self.root])

    def test_upload_state_write_failure_rolls_back_source(self):
        original = self.snapshot()
        with patch.object(S.book,"write_json",side_effect=OSError("state failed")):
            with self.assertRaises(OSError):
                S.add_file(self.pid,"03.png",io.BytesIO(self.raw),len(self.raw))
        self.assertEqual(self.snapshot(),original)

    def test_crash_boundaries_reopen_and_retry(self):
        name = self.name
        S.commit(self.pid,name,[self.block(0,zh="旧版")],0,retouch_strokes=STROKES)
        original_replace = os.replace
        for i,phase in enumerate(("after_png","before_history","before_pointer","after_pointer")):
            with self.subTest(phase=phase):
                rev = i+1
                next_rev = rev+1
                source = S.rendered(self.pid,name,next_rev)
                history = self.root/"history"/name/f"{next_rev}.json"
                pointer = S.state_path(self.pid,name)
                target = {"after_png":source,"before_history":history}.get(phase,pointer)
                before = self.check_active(name,rev)
                old_png = S.C.file_digest(S.rendered(self.pid,name,rev))
                text = f"修改第{next_rev}版"
                def fail(src,dst):
                    if Path(dst)!=target:
                        return original_replace(src,dst)
                    if phase.startswith("after_"):
                        original_replace(src,dst)
                    raise OSError("injected "+phase)
                def save():
                    return S.commit(self.pid,name,[self.block(0,zh=text)],rev)
                with patch.object(os,"replace",side_effect=fail):
                    with self.assertRaisesRegex(OSError,phase):
                        save()
                self.assertTrue(source.is_file())
                self.assertEqual(history.exists(),phase in ("before_pointer","after_pointer"))
                if phase!="after_pointer":
                    self.assertEqual(self.check_active(name,rev),before)
                    self.assertEqual(S.C.file_digest(S.rendered(self.pid,name,rev)),old_png)
                    save()
                current = self.check_active(name,next_rev)
                self.assertEqual(current["blocks"][0]["zh"],text)
                self.assertNotEqual(S.C.file_digest(source),old_png)

    def test_memory_atomic_replace_failure_preserves_old_bytes(self):
        old = self.api("memory")
        old["memory"]["entries"] = {"海":dict(kind="term",zh="大海")}
        good = self.api("memory",old)
        path = S.M.path(self.cfg)
        before = path.read_bytes()
        changed = deepcopy(good)
        changed["memory"]["entries"]["海"]["zh"]="海洋"
        with patch.object(os,"replace",side_effect=OSError("injected memory failure")) as replace:
            failure = self.api("memory",changed,400)
            self.assertEqual(Path(replace.call_args.args[1]),path)
            self.assertIn("injected",failure["error"])
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(self.api("memory"),good)
        self.assertFalse(list(path.parent.glob(".writing-*")))

    def test_prune_interrupted_mid_project_protects_active_versions(self):
        revisions = {self.name:3,"02.png":2}
        protected = []
        for name,n in revisions.items():
            for rev in range(n):
                page = S.commit(self.pid,name,[self.block(0,zh=f"第{rev+1}版")],rev,retouch_strokes=STROKES)
            self.assertEqual(set(page["overrides"]),{"restore","repair"})
            protected.extend([S.rendered(self.pid,name,n),self.root/"history"/name/f"{n}.json",
                              *(self.root/v["path"] for v in page["overrides"].values())])
        before = {p:S.C.file_digest(p) for p in protected}
        unlink = Path.unlink
        def interrupt(path,*args,**kw):
            if path==self.root/"history"/"02.png"/"1.json":
                raise OSError("injected prune failure")
            return unlink(path,*args,**kw)
        with patch.object(Path,"unlink",interrupt):
            with self.assertRaisesRegex(OSError,"prune failure"):
                S.prune_project(self.pid,revisions)
        self.assertFalse(S.rendered(self.pid,self.name,1).exists())
        for retry in (False,True):
            if retry:
                S.prune_project(self.pid,revisions)
            self.assertEqual({p:S.C.file_digest(p) for p in protected},before)
            for name,n in revisions.items():
                self.check_active(name,n)

    def test_two_overlapping_save_requests_conflict(self):
        rendering,other_parsed = threading.Event(),threading.Event()
        original,decode = S.R.render_page,json.loads
        def wait_for_client(*args,**kw):
            rendering.set()
            if not other_parsed.wait(5):
                raise RuntimeError("second client did not arrive")
            return original(*args,**kw)
        def observe(raw,*args,**kw):
            data = decode(raw,*args,**kw)
            if isinstance(data,dict) and data.get("client")=="second":
                other_parsed.set()
            return data
        def send(client,zh,status):
            return self.api("save",dict(client=client,name=self.name,blocks=[self.block(0,zh=zh)],
                                        backend="median",revision=0),status)
        with patch.object(S.R,"render_page",wait_for_client),patch.object(json,"loads",observe):
            with ThreadPoolExecutor(2) as clients:
                first = clients.submit(send,"first","先到",200)
                self.assertTrue(rendering.wait(5))
                second = clients.submit(send,"second","后到",409)
                self.assertEqual(first.result()["revision"],1)
                self.assertEqual(second.result()["code"],"revision_conflict")
        self.assertEqual(self.check_active(self.name,1)["blocks"][0]["zh"],"先到")
        self.assertFalse(S.rendered(self.pid,self.name,2).exists())
        self.assertFalse(S.LOCK.locked())

    def test_batch_cancel_and_immediate_restart(self):
        entered,resume = threading.Event(),threading.Event()
        untouched = [self.root/"images"/"02.png",S.state_path(self.pid,"02.png")]
        digests = [S.C.file_digest(p) for p in untouched]
        def recognize(cfg,names,backend):
            if names==[self.name] and not entered.is_set():
                entered.set()
                if not resume.wait(5):
                    raise RuntimeError("cancel signal timed out")
        def detections(cfg):
            name = Path(cfg["ocr_jsonl"]).stem
            return {name:dict(file=name,backend="mit",blocks=[self.block(0,zh="")])}
        def wait_done():
            self.assertTrue(S.LOCK.acquire(timeout=10))
            S.LOCK.release()
            status = self.api("job")
            self.assertFalse(status["busy"])
            self.assertEqual(status["errors"],[])
            return status
        with patch.object(S.P,"recognize",recognize),patch.object(S.C,"load_ocr",detections):
            body = dict(action="ocr",ocr="mit",backend="median")
            self.api("run",body)
            try:
                self.assertTrue(entered.wait(5))
                job = self.api("job")
                self.assertTrue(job["busy"])
                self.api("cancel",dict(job_id=job["job_id"]))
            finally:
                resume.set()
                stopped = wait_done()
            self.assertTrue(stopped["cancelled"])
            self.check_active(self.name,1)
            self.assertEqual([S.C.file_digest(p) for p in untouched],digests)
            self.assertFalse(S.rendered(self.pid,"02.png",1).exists())
            self.assertFalse((self.root/"detections"/"02.png.json").exists())
            self.api("run",dict(body,name="02.png"))
            restarted = wait_done()
            self.assertNotEqual(stopped["job_id"],restarted["job_id"])
            self.assertEqual(restarted["stage"],"done")
            self.check_active("02.png",1)

    def test_five_forced_overflows_and_short_controls(self):
        samples = [
            ("横排超长","横排文字"*16,"horizontal",[50,50,120,88],{}),
            ("竖排超长","竖排文字"*16,"vertical",[50,50,88,120],{}),
            ("大字号","字","horizontal",[50,50,90,90],dict(fixed_size=100)),
            ("纵中横","第12月23日45分67秒89年"*4,"vertical",[50,50,86,110],{}),
            ("旋转越页","封面标题","horizontal",[2,2,282,62],dict(cover_mode=True,angle=90)),
        ]
        controls = [
            ("短横排","你好","horizontal",[50,50,220,130],{}),
            ("短竖排","第12页","vertical",[50,50,125,260],{}),
            ("居中旋转","封面标题","horizontal",[100,230,380,290],dict(cover_mode=True,angle=90)),
        ]
        for label,text,direction,box,style in samples+controls:
            with self.subTest(case=label):
                ja = "第12ページ" if label=="短竖排" else "こんにちは"
                b = dict(self.block(0,ja=ja,zh=text,**style),direction=direction,bbox=box)
                page = self.api("save",dict(name=self.name,revision=S.read_page(self.pid,self.name)["revision"],
                                            backend="median",blocks=[b]))
                warnings = page["warnings"]
                if label=="纵中横":
                    self.assertTrue(any(v[1]=="tcy" for v in S.C.compact_digits(text)[1].values()))
                if (label,text,direction,box,style) in samples:
                    self.assertTrue(any("文字块 1" in w and "超出边界" in w for w in warnings),warnings)
                    self.assertEqual(page["status"],"待复核")
                else:
                    self.assertEqual(warnings,[])
