"""P3c: offline Studio API, pixel, versioning and CLI regression tests."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

if __package__:
    from . import test_archive_and_project as fixtures
else:
    import test_archive_and_project as fixtures

S = fixtures.S
FONT = "NotoSansSC-Bold.otf"
STYLE = dict(font=FONT, angle=30, text_color="#ff0000", stroke_color="#00ff00",
             stroke_width=3, plate_color="#0000ff", cover_mode=True, stroke_ratio=.07)


class CoverStyle(unittest.TestCase):
    setUp = fixtures.Archives.setUp
    api = fixtures.Archives.api
    block = fixtures.Archives.block

    def save(self, rev, status=200, strokes=None, **kw):
        b = self.block(0, zh="测试标题", **kw)
        b["bbox"] = [110,210,410,290]
        return self.api("save", dict(name=self.name, blocks=[b], revision=rev,
                                     retouch_strokes=strokes or [], backend="median"), status)

    def pixels(self, revision):
        with Image.open(S.rendered(self.pid,self.name,revision)) as im:
            return np.array(im.convert("RGB"))

    def test_font_catalogue_is_local_and_sorted(self):
        data = self.api("fonts",id="")
        self.assertEqual(set(data["defaults"]), {"body","bold","title"})
        self.assertEqual(data["defaults"]["title"], FONT)
        for item in data["fonts"]:
            self.assertEqual(item["path"],"fonts/"+item["id"])
            self.assertEqual(Path(item["id"]).name,item["id"])
            self.assertTrue((S.ROOT/item["path"]).is_file())
        folder = self.root/"faces"
        folder.mkdir()
        for name in ["z.OTF","b.ttc","a.ttf","test.woff","readme.md"]:
            (folder/name).touch()
        (folder/"nested.otf").mkdir()
        with patch.object(S.block_style,"FONTS",folder):
            self.assertEqual([x["id"] for x in self.api("fonts")["fonts"]], ["a.ttf","b.ttc","z.OTF"])
            with patch.object(S.block_style,"_plain",return_value=False):
                self.assertEqual(self.api("fonts")["fonts"],[])

    def test_invalid_style_rejected_atomically(self):
        bad = dict(font=["../"+FONT, "fonts/"+FONT, "C:\\foo.ttf", "missing.ttf", "a.ttc:bad", 1],
                   angle=[-181,180.1,float("nan"),float("inf"),"5",True],
                   stroke_ratio=[-.01,.31,None,False,float("nan")], cover_mode=[1,"true"],
                   stroke_width=[21,-1,1.5,True,"3"], stroke_color=["#123"],
                   plate_color=["#fffffff",None], text_color=["red","#12345g"])
        for k, vals in bad.items():
            for v in vals:
                with self.subTest(key=k,value=v):
                    self.save(0,400,**{k:v})
        self.assertEqual(S.read_page(self.pid,self.name)["revision"],0)

    def test_legacy_key_and_pixels_and_all_style_inputs(self):
        def key(**kw):
            b = self.block(0, **kw)
            return S.C.page_render_key({}, {}, [b], {"0":"标题"}, "median","png","abc")
        # Captured directly from v2.0-core-before-cover-ui with the fixture above.
        old = "663b0572fdecf0deef4c7f74f3f1e1d87dae25fd3f3998b9fd8317f2e3eb25a9"
        defaults = dict(angle=0,font="",text_color="",stroke_color="",plate_color="",
                        stroke_width=None,cover_mode=False,stroke_ratio=.14)
        self.assertEqual(key(),old)
        self.assertEqual(key(**defaults),old)
        self.assertEqual(key(stroke_width=""),old)
        keys = {key(**{k:v}) for k,v in STYLE.items()}
        self.assertNotIn(old,keys)
        self.assertEqual(len(keys),len(STYLE))
        self.assertNotEqual(key(stroke_width=0),old)
        first = self.save(0)
        self.assertEqual(self.save(1,**defaults)["render_key"],first["render_key"])
        np.testing.assert_array_equal(self.pixels(1),self.pixels(2))

    def test_missing_font_replans_rerender_and_falls_back(self):
        self.save(0,font=FONT,angle=-45)
        request = dict(action="rerender",name=self.name)
        self.assertFalse(S._preview(self.pid,request)["target_pages"][0]["selected"])
        with patch.object(S.block_style,"font_files",return_value={}):
            plan = S._preview(self.pid,request)
            self.assertEqual(plan["target_pages"][0]["reason"],"render_changed")
            job = dict(cancel=False,done=0,failed=0,errors=[])
            S._rerender_job(self.pid,plan,job)
            self.assertEqual(job["done"],1,job["errors"])
            page = S.read_page(self.pid,self.name)
            self.assertIn("回退到正文字体","".join(page["warnings"]))
            self.assertEqual(page["blocks"][0]["font"],FONT)
        self.save(2,font="NotoSansSC-Regular.otf",angle=-45)
        np.testing.assert_array_equal(self.pixels(2),self.pixels(3))

    def test_clockwise_rotation_expands_and_centers(self):
        for i, angle in enumerate([0,30,-45]):
            self.save(i,angle=angle,fixed_size=58,text_color="#ff0000",stroke_color="#00ff00",stroke_width=2)
            rgb = self.pixels(i+1)
            self.assertTrue(np.all(rgb==[0,255,0],axis=2).any())
            y,x = np.where(np.all(rgb==[255,0,0],axis=2))
            self.assertAlmostEqual(float(x.mean()),260,delta=12)
            self.assertAlmostEqual(float(y.mean()),250,delta=12)
            if angle:
                self.assertLess(y.min(),210)
                self.assertGreater(y.max(),290)
                self.assertGreater(np.cov(x,y)[0,1]*angle,0)
            else:
                self.assertGreaterEqual(y.min(),210)
                self.assertLess(y.max(),290)

    def test_cover_stretch_fixed_rotation_and_restore_order(self):
        style = dict(STYLE,angle=0)
        self.save(0,**style)
        stretched = self.pixels(1)
        self.assertTrue(np.all(stretched[210:290,110:410]==[0,255,0],axis=2).any())
        self.save(1,**style,fixed_size=32)
        fixed = self.pixels(2)
        def red(pixels):
            return np.all(pixels==[255,0,0],axis=2)
        self.assertGreater(red(stretched).sum(),red(fixed).sum())
        y,x = np.where(red(fixed))
        self.assertAlmostEqual(float(x.mean()),260,delta=10)
        self.assertAlmostEqual(float(y.mean()),250,delta=10)
        stroke = dict(mode="restore",size=100,points=[[160,250],[360,250]])
        self.save(2,strokes=[stroke],fixed_size=32,**style)
        restored = self.pixels(3)
        np.testing.assert_array_equal(red(fixed),red(restored))
        self.assertEqual(fixed[250,150].tolist(),[0,0,255])
        self.assertEqual(restored[250,150].tolist(),[255,255,255])
        self.save(3,**STYLE)
        self.assertTrue(red(self.pixels(4))[:210].any())
        self.save(4,**dict(style,stroke_width=None,stroke_ratio=0))
        self.assertFalse(np.all(self.pixels(5)==[0,255,0],axis=2).any())
        self.save(5,**dict(style,stroke_width=None,stroke_ratio=.2))
        self.assertTrue(np.all(self.pixels(6)==[0,255,0],axis=2).any())

    def test_overlapping_plates_stay_behind_all_titles(self):
        first = self.block(0, zh="标题", **dict(STYLE, angle=0))
        second = self.block(1, zh="副题", cover_mode=True, fixed_size=16, plate_color="#0000ff")
        second["bbox"] = [10,10,470,105]
        S.commit(self.pid,self.name,[first,second],0)
        self.assertTrue(np.all(self.pixels(1)[10:105,10:200]==[255,0,0],axis=2).any())

    def test_history_and_archive_round_trip_and_validation(self):
        self.save(0,**STYLE)
        self.save(1)
        page = self.api("restore",dict(name=self.name,revision=2,version=1))
        self.assertEqual({k:page["blocks"][0][k] for k in STYLE},STYLE)
        np.testing.assert_array_equal(self.pixels(1),self.pixels(3))
        data = self.api("project/backup",binary=True)[1]
        pid = self.api("project/restore",data)["id"]
        self.assertEqual(S.read_page(pid,self.name)["blocks"],page["blocks"])
        files = fixtures.files(data)
        state = "pages/"+self.name+".json"
        for k,v in [("font","../"+FONT),("plate_color","#00ff"),("angle",181),("stroke_ratio",1)]:
            with self.subTest(field=k):
                bad = json.loads(files[state])
                bad["blocks"][0][k] = v
                raw = json.dumps(bad).encode()
                manifest = json.loads(files["backup_manifest.json"])
                manifest["files"][state] = hashlib.sha256(raw).hexdigest()
                forged = {**files,state:raw,"backup_manifest.json":json.dumps(manifest)}
                self.api("project/restore",fixtures.packed(forged),400)
                S.book.write_json(self.root/"history"/self.name/"1.json",dict(bad,revision=1))
                self.api("restore",dict(name=self.name,revision=3,version=1),400)

    def test_cli_cover_and_overlay(self):
        cfg = self.root/"config.json"
        items = self.root/"items.json"
        out = Path(S.C.out_path(self.cfg,self.name))
        def run(script, image, data):
            S.book.write_json(items,data)
            subprocess.run([sys.executable,"-B",str(S.ROOT/"tools"/script),str(image),str(items),
                            "--config",str(cfg)],check=True,capture_output=True)
            with Image.open(out) as im:
                return np.array(im.convert("RGB"))
        cover = run("cover_title.py",self.name,dict(
            plates=[dict(rect=[0,0,360,120],color="#123456")],
            lines=[dict(text="标题",bbox=[10,10,150,80],color="#ff0000"),
                   dict(text="副题",bbox=[180,10,300,80],keep_size=24)]))
        self.assertEqual(cover[2,2].tolist(),[18,52,86])
        self.assertTrue(np.all(cover==[255,0,0],axis=2).any())
        self.assertTrue(np.all(cover[10:80,180:300]==255,axis=2).any())
        over = run("overlay.py",out,[dict(text="文字",bbox=[0,140,300,230],light=False)])
        np.testing.assert_array_equal(cover[:120],over[:120])
        self.assertEqual(over[140,0].tolist(),[12,12,18])
