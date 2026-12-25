"""Synthetic artwork and real PNG/history I/O. No network or LaMa weights."""
import hashlib
import io
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from PIL import Image, ImageDraw

if __package__:
    from . import test_archive_and_project as archives, test_refine_and_rerender as jobs
else:
    import test_archive_and_project as archives, test_refine_and_rerender as jobs

from inpaint_mit import LamaInpaintEngine
import retouch as B

S = jobs.S


def stroke(mode="repair",size=20,*points):
    return dict(mode=mode,size=size,points=list(points) or [[55,175]])


def png(im):
    with io.BytesIO() as f:
        im.save(f,"PNG")
        return f.getvalue()


class Brushes(unittest.TestCase):
    api = archives.Archives.api
    wait_idle = jobs.PlannedJobs.wait_idle
    preview = jobs.PlannedJobs.preview

    def finish(self,q):
        jid = self.api("run",q,202)["job_id"]
        self.wait_idle()
        return self.api("job",job_id=jid)

    def setUp(self):
        jobs.PlannedJobs.setUp(self)
        self.name = "03.png"
        source = Image.new("RGB",(320,220),"white")
        pen = ImageDraw.Draw(source)
        pen.rectangle((235,0,319,219),fill=(28,35,42))
        pen.rectangle((25,72,35,88),fill=(180,12,38))
        pen.rectangle((52,172,58,178),fill="black")
        pen.rectangle((267,172,273,178),fill="white")
        self.original = np.array(source)
        data = png(source)
        self.digest = hashlib.sha256(data).hexdigest()
        S.add_file(self.pid,self.name,io.BytesIO(data),len(data))
        self.source_path = self.root/"images"/self.name
        self.dialogue = dict(bbox=[10,30,210,130],direction="horizontal",manual=True,
                             ja="明日",zh="明天",fill="white",fixed_size=30)
        self.strokes = [stroke(),stroke("repair",24,[270,175]),stroke("restore",92,[30,80],[170,80])]
        self.addCleanup(self.assert_original)

    def assert_original(self):
        self.assertEqual(S.C.file_digest(self.source_path),self.digest)

    def save(self,rev,strokes,blocks=None,status=200,backend="median"):
        return self.api("save",dict(name=self.name,blocks=blocks or [],revision=rev,
                                    backend=backend,retouch_strokes=strokes),status)

    def pixels(self,rev,pid=None):
        with Image.open(S.rendered(pid or self.pid,self.name,rev)) as im:
            return np.array(im)

    def test_erase_restore_then_ink_and_read_only_original(self):
        self.save(0,[],[self.dialogue])
        baseline = self.pixels(1)
        self.assertTrue((baseline[80,30]==255).all())
        page = self.save(1,self.strokes,[self.dialogue])
        result = self.pixels(2)
        self.assertEqual(page["schema_version"],2)
        self.assertTrue((result[175,55]==255).all())
        np.testing.assert_array_equal(result[175,270],[28,35,42])
        np.testing.assert_array_equal(result[72:89,25:36],self.original[72:89,25:36])
        # The full glyph area was painted with restore. It must still match the Chinese-only pass.
        self.assertTrue((baseline[45:115,60:165]<100).any())
        np.testing.assert_array_equal(result[45:115,60:165],baseline[45:115,60:165])
        self.assertTrue((self.original[45:115,60:165]==255).all())
        self.assertEqual(page,S.book.read_json(self.root/"history"/self.name/"2.json"))

    def test_last_stroke_wins_and_empty_or_kept_page(self):
        undo = stroke("restore",10,[55,175])
        a = self.save(0,[stroke(),undo])
        masks,_ = B.load(self.root,self.name,a,verify_pixels=True)
        self.assertFalse(np.any(masks["repair"] & masks["restore"]))
        self.assertEqual(masks["restore"][175,55],255)
        np.testing.assert_array_equal(self.pixels(1)[175,55],[0,0,0])
        b = self.save(1,[undo,stroke()])
        self.assertNotEqual(a["render_key"],b["render_key"])
        np.testing.assert_array_equal(self.pixels(2)[175,55],[255,255,255])
        keep = dict(self.dialogue,keep=True,bbox=[240,150,300,205])
        self.save(2,self.strokes,[keep])
        result = self.pixels(3)
        self.assertTrue((result[175,55]==255).all())
        np.testing.assert_array_equal(result[150:205,240:300],self.original[150:205,240:300])
        mask = B.rasterize([stroke("repair",5,[0,0],[320,220])],320,220)["repair"]
        self.assertEqual((mask[0,0],mask[110,160],mask[-1,-1]),(255,255,255))

    def test_pixel_digest_shared_with_canvas_and_legacy_key(self):
        strokes = [stroke("repair",17,[0,0],[111,231],[400,500]),stroke("restore",24,[0,144],[254,144])]
        masks = B.rasterize(strokes,400,500)
        labels = ((masks["repair"]>0)*1+(masks["restore"]>0)*2).astype("uint8")
        self.assertEqual(hashlib.sha256(labels.tobytes()).hexdigest(),
                         "06322cc13e4dbfc0cdb490b2bbcc713c465124e7785253dc324dcb11d578fb29")
        def key(record):
            return S.C.page_render_key(self.cfg,record,[],{},"median","png",self.digest)
        self.assertEqual(key({}),key(dict(retouch_strokes=[],overrides={})))
        self.assertNotEqual(key({}),key(dict(retouch_strokes=strokes)))

    def test_legacy_save_preserves_strokes_and_page_archival_moves_masks(self):
        self.save(0,self.strokes)
        result = self.api("save",dict(name=self.name,blocks=[],revision=1,backend="median"))
        self.assertEqual(result["retouch_strokes"],self.strokes)
        np.testing.assert_array_equal(self.pixels(1),self.pixels(2))
        removed = self.api("page/delete",dict(name=self.name,revision=2,manifest_revision=0))
        archive = self.root/".trash"/removed["archive"]
        self.source_path = archive/"images"/self.name
        for rev in (1,2):
            for mode in B.MODES:
                path = B.relative(self.name,rev,mode)
                self.assertFalse((self.root/path).exists())
                self.assertTrue((archive/path).is_file())

    def test_lama_single_call_union_even_without_text(self):
        engine = object.__new__(LamaInpaintEngine)
        engine.cfg = Mock()
        engine.device = "cpu"
        engine._clean_balloon_residue = Mock()
        engine._TextBlock = Mock()
        def paint(_,src,mask,*args):
            result = src.copy()
            result[mask>0] = (10,20,30)
            return result
        engine._dispatch_inpainting = AsyncMock(side_effect=paint)
        with patch.object(S,"lama",return_value=engine):
            for i,blocks in enumerate(([],[self.dialogue],[dict(self.dialogue,fill="auto")])):
                self.save(i,self.strokes,blocks,backend="lama")
                mask = engine._dispatch_inpainting.call_args.args[2]
                self.assertEqual(mask.shape,(220,320))
                self.assertEqual((mask[175,55],mask[175,270],mask[0,0]),(255,255,0))
                self.assertEqual(mask[80,30],255 if i==2 else 0)
                np.testing.assert_array_equal(self.pixels(i+1)[175,55],[10,20,30])
                np.testing.assert_array_equal(self.pixels(i+1)[80,30],self.original[80,30])
        self.assertEqual(engine._dispatch_inpainting.await_count,3)
        with patch.object(S,"lama",return_value=None):
            self.save(3,[stroke()],backend="lama",status=503)
        self.assertFalse((self.root/"overrides"/"4").exists())

    def test_lama_refined_automatic_mask_united_with_extra(self):
        engine = object.__new__(LamaInpaintEngine)
        engine.cfg,engine.device = Mock(),"cpu"
        engine._to_textblocks = Mock(return_value=[Mock()])
        auto = np.zeros((220,320),np.uint8)
        auto[81,24] = 255
        engine._load_mask_raw = Mock(return_value=auto)
        engine._dispatch_mask_refinement = AsyncMock(return_value=auto)
        engine._dispatch_inpainting = AsyncMock(return_value=self.original)
        engine._clean_balloon_residue = Mock()
        extra = B.rasterize([stroke()],320,220)["repair"]
        engine.inpaint(Image.fromarray(self.original),[dict(self.dialogue,manual=False)],extra_repair_mask=extra)
        np.testing.assert_array_equal(engine._dispatch_inpainting.call_args.args[2],np.maximum(auto,extra))

    def test_idempotent_rerender_reuses_masks_then_clear(self):
        initial = self.save(0,[])
        self.assertFalse((self.root/"overrides").exists())
        edited = self.save(1,self.strokes)
        self.assertNotEqual(initial["render_key"],edited["render_key"])
        p,_ = self.preview("rerender",name=self.name)
        self.assertFalse(p["target_pages"][0]["selected"])
        S.rendered(self.pid,self.name,2).unlink()
        _,q = self.preview("rerender",name=self.name)
        with patch.object(B,"rasterize",side_effect=AssertionError("cache not reused")):
            job = self.finish(q)
        self.assertEqual((job["done"],job["failed"]),(1,0),job)
        page = S.read_page(self.pid,self.name)
        self.assertEqual(page["render_key"],edited["render_key"])
        self.assertEqual(page["retouch_strokes"],self.strokes)
        self.assertEqual(page["revision"],3)
        repeated = self.save(3,self.strokes)
        np.testing.assert_array_equal(self.pixels(3),self.pixels(4))
        self.assertEqual(repeated["render_key"],edited["render_key"])
        p,_ = self.preview("rerender",name=self.name)
        self.assertFalse(p["target_pages"][0]["selected"])
        (self.root/repeated["overrides"]["repair"]["path"]).unlink()
        p,_ = self.preview("rerender",name=self.name)
        self.assertTrue(p["target_pages"][0]["selected"])
        altered = self.save(4,[stroke("repair",8,[40,55])])
        self.assertNotEqual(altered["render_key"],edited["render_key"])
        cleared = self.save(5,[])
        self.assertEqual(initial["render_key"],cleared["render_key"])
        self.assertNotIn("overrides",cleared)
        self.assertFalse((self.root/"overrides"/"6").exists())
        np.testing.assert_array_equal(self.pixels(6),self.original)

    def test_history_and_project_prune_do_not_cross_page_boundaries(self):
        self.save(0,[])
        v2 = self.save(1,self.strokes)
        v3 = self.api("restore",dict(name=self.name,revision=2,version=1))
        self.assertFalse(v3.get("retouch_strokes"))
        np.testing.assert_array_equal(self.pixels(3),self.pixels(1))
        v4 = self.api("restore",dict(name=self.name,revision=3,version=2))
        np.testing.assert_array_equal(self.pixels(4),self.pixels(2))
        self.assertEqual(v4["retouch_strokes"],v2["retouch_strokes"])
        for mode in B.MODES:
            item = v4["overrides"][mode]
            self.assertEqual(item["path"],f"overrides/4/03.{mode}.png")
            self.assertEqual(item["sha256"],v2["overrides"][mode]["sha256"])
            self.assertEqual(S.C.file_digest(self.root/item["path"]),item["sha256"])
        S.commit(self.pid,"01.png",[],0)
        other = S.commit(self.pid,"01.png",[],1,retouch_strokes=[stroke()])
        self.api("prune-project",dict(revisions={"01.png":2,"02.png":0,self.name:4}))
        self.assertFalse((self.root/v2["overrides"]["repair"]["path"]).exists())
        B.load(self.root,self.name,v4,verify_pixels=True)
        B.load(self.root,"01.png",other,verify_pixels=True)
        self.assertEqual(S.versions(self.pid,self.name,4),[])

    def test_backup_restore_rejects_forged_references_hash_size_and_pixels(self):
        self.save(0,[stroke()])
        page = self.save(1,self.strokes)
        content = archives.files(self.api("project/backup",binary=True)[1])
        self.assertNotIn("overrides/1/03.repair.png",content)
        pid = self.api("project/restore",archives.packed(content))["id"]
        self.assertEqual(S.read_page(pid,self.name),page)
        B.load(S.project(pid),self.name,page,verify_pixels=True)
        np.testing.assert_array_equal(self.pixels(2,pid),self.pixels(2))
        path = page["overrides"]["repair"]["path"]
        state = "pages/03.png.json"
        def reject(data):
            meta = json.loads(content["backup_manifest.json"])
            for key,raw in data.items():
                meta["files"][key] = hashlib.sha256(raw).hexdigest()
            payload = {**content,**data,"backup_manifest.json":json.dumps(meta)}
            self.api("project/restore",archives.packed(payload),400)
        for invalid in ("../mask.png","C:/other.png","overrides/1/03.repair.png","images/03.png"):
            forged = json.loads(content[state])
            forged["overrides"]["repair"]["path"] = invalid
            reject({state:json.dumps(forged).encode()})
        reject({path:b"tampered"})
        for size in ((10,10),(320,220)):
            data = png(Image.new("L",size))
            forged = json.loads(content[state])
            forged["overrides"]["repair"]["sha256"] = hashlib.sha256(data).hexdigest()
            reject({state:json.dumps(forged).encode(),path:data})
        self.assertEqual(len(S.projects()),2)

    def test_invalid_brush_inputs_do_not_publish_any_revision(self):
        for invalid in (None,{},[stroke("paint")],[stroke(size=3)],[stroke(size=121)],
                        [dict(stroke(),points=[])],[stroke() for _ in range(B.MAX_STROKES+1)],
                        [dict(stroke(),points=[[1,2]]*(B.MAX_POINTS+1))],
                        *[[stroke("restore",8,p)] for p in ([0,-1],[0,221],[321,0],[True,1],[1.5,0],[1])]):
            self.save(0,invalid,status=400)
        self.assertEqual(S.read_page(self.pid,self.name)["revision"],0)
        self.assertFalse((self.root/"overrides").exists())
        self.assertFalse(S.rendered(self.pid,self.name,1).exists())
