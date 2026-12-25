"""Synthetic legacy workspace shapes. Never run migration over a user's books."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as S


class LegacyWorkspace(unittest.TestCase):
    def setUp(self):
        base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(S,"BASE",base))
        self.enterContext(patch.object(S,"AI",S.T.load_ai_config(None)))
        self.enterContext(patch.object(S.T,"base_terms",return_value={}))
        self.pid="1234567890abcdef"
        self.root=base/self.pid
        self.write("info.json",{"id":self.pid,"title":"合成旧书"})
        self.write("config.json",{"src_dir":"images","output_format":"png","isolate_books":False})
        self.cfg=S.config(self.pid)
        self.legacy=self.write("data/glossary_runtime.json",{"学校":"学校","宮村さん":"宫村医生"})
        self.originals={}
        # Write old records directly, bypassing current commit()/clean_block().
        for name in ("01.png","02.png"):
            self.image("images/"+name,"white")
            self.originals[name]=(self.root/"images"/name).read_bytes()
            for rev in (1,2):
                blocks=[]
                if name=="01.png":
                    line="早上好" if rev==1 else "早安"
                    blocks=[dict(ja="おはよう",zh=line,bbox=box,direction="horizontal",fill="auto",manual=manual)
                            for box,manual in [([25,20,165,120],False),([200,25,340,125],True)]]
                page=dict(width=360,height=160,revision=rev,blocks=blocks,warnings=[],
                          status="已完成" if blocks else "无文字")
                self.write(f"history/{name}/{rev}.json",page)
                self.image(f"renders/{rev}/{name}","white" if rev==2 or not blocks else "lightgray")
            self.write(f"pages/{name}.json",page)
        self.write("detections/01.png.json",dict(file="01.png",backend="mit",blocks=[
            dict(bbox=[25,20,165,120],ja="おはよう",lines=[dict(x=25,y=20,w=140,h=100)])]))

    def write(self,relative,data):
        path=self.root/relative
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(data,ensure_ascii=False),encoding="utf8")
        return path

    def image(self,relative,color):
        path=self.root/relative
        path.parent.mkdir(parents=True,exist_ok=True)
        Image.new("RGB",(360,160),color).save(path)

    def snapshot(self):
        return {p.relative_to(self.root):(p.stat().st_mtime_ns,p.read_bytes())
                for p in self.root.rglob("*") if p.is_file()}

    def test_reads_never_migrate_files_or_lock_guessed_profession(self):
        before=self.snapshot()
        inventory=S.inventory(self.pid)
        self.assertEqual([row["status"] for row in inventory],["已完成","无文字"])
        for row in inventory:
            page=S.read_page(self.pid,row["name"])
            self.assertNotIn("schema_version",page)
            self.assertTrue(all("ocr_id" not in b for b in page["blocks"]))
            S.evaluate_page(page,S.terms_for(self.cfg))
        memory=S.M.load(self.cfg,S.AI)
        locked=S.M.glossary(memory)
        self.assertEqual(locked,{"学校":"学校"})
        self.assertTrue(S.M.is_candidate("宮村さん",memory["entries"]["宮村さん"]))
        self.assertFalse(S.M.name_hints(memory["entries"],locked))
        self.assertNotIn("宮村さん",S.terms_for(self.cfg))
        self.assertTrue(self.legacy.exists())
        self.assertEqual(self.snapshot(),before)

    def test_older_memory_format_and_confirmed_entry_override_legacy(self):
        entries={"宮村さん":{"zh":"宫村医生","kind":"term","auto":True},
                 "学校":{"zh":"学校","kind":"term"}}
        for auto in (True,False):
            entries["宮村さん"]["auto"]=auto
            self.write("data/translation_memory.json",dict(style="自然口语",pages=2,entries=entries))
            before=self.snapshot()
            self.assertEqual("宮村さん" in S.terms_for(self.cfg),not auto)
            self.assertEqual(self.snapshot(),before)

    def assert_export(self):
        data=io.BytesIO()
        S.write_export(self.pid,data)
        with zipfile.ZipFile(data) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(),["01.png","02.png","manifest.json"])
            manifest=json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest,S.inventory(self.pid))
            for row in manifest:
                name=row["name"]
                self.assertEqual(archive.read(name),S.rendered(self.pid,name,row["revision"]).read_bytes())

    def test_edit_duplicate_restore_resave_export_and_prune(self):
        old_terms=self.legacy.read_bytes()
        name="01.png"
        old_image=S.rendered(self.pid,name,1).read_bytes()
        page=S.read_page(self.pid,name)
        page["blocks"][1]["zh"]="你好"
        edited=S.commit(self.pid,name,page["blocks"],2)
        auto,manual=edited["blocks"]
        self.assertEqual((auto["zh"],manual["zh"]),("早安","你好"))
        self.assertTrue(auto["ocr_id"])
        self.assertFalse(auto["manual"])
        self.assertTrue(manual["manual"])
        restored=S.restore(self.pid,name,3,1)
        self.assertEqual([b["zh"] for b in restored["blocks"]],["早上好","早上好"])
        self.assertEqual(S.rendered(self.pid,name,4).read_bytes(),old_image)
        restored["blocks"][0]["zh"]="早安"
        saved=S.commit(self.pid,name,restored["blocks"],4)
        self.assertEqual(saved["revision"],5)
        self.assertEqual([b["zh"] for b in saved["blocks"]],["早安","早上好"])
        self.assert_export()
        self.assertEqual(S.prune_history(self.pid,name,5),4)
        self.assertTrue(S.rendered(self.pid,"02.png",2).exists())
        self.assertEqual(S.prune_project(self.pid,{name:5,"02.png":2}),1)
        self.assertEqual(S.prune_project(self.pid,{name:5,"02.png":2}),0)
        self.assert_export()
        for n,raw in self.originals.items():
            self.assertEqual((self.root/"images"/n).read_bytes(),raw)
            rev=S.read_page(self.pid,n)["revision"]
            self.assertTrue((self.root/"history"/n/f"{rev}.json").is_file())
            self.assertFalse(S.versions(self.pid,n,rev))
        self.assertEqual(self.legacy.read_bytes(),old_terms)

    def test_blank_page_can_be_restored_saved_and_exported(self):
        page=S.restore(self.pid,"02.png",2,1)
        self.assertEqual(page["blocks"],[])
        saved=S.commit(self.pid,"02.png",[],3)
        self.assertEqual(saved["status"],"无文字")
        self.assert_export()
