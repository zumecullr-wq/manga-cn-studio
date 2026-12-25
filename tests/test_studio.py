import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as S


class Studio(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = patch.object(S,"BASE",Path(temp.name))
        base.start()
        self.addCleanup(base.stop)
        self.pid = S.create("书")
        self.name = "中文 02.png"
        self.file = S.project(self.pid)/"images"/self.name
        S.sample.draw(self.file,0,S.ROOT/"fonts")
        self.blocks = [dict(bbox=box,ja=ja,zh=zh,fill="white",direction="vertical")
                       for box,(ja,zh) in zip(S.sample.BOXES,S.sample.SCRIPT[0])]

    def test_history_and_export(self):
        before = self.file.read_bytes()
        saved = S.commit(self.pid,self.name,self.blocks,0)
        self.assertEqual(saved["status"],"已完成")
        self.assertEqual(self.file.read_bytes(),before)
        with self.assertRaises(ValueError):
            S.commit(self.pid,self.name,[],0)
        self.blocks[1]["zh"]=""
        self.assertEqual(S.commit(self.pid,self.name,self.blocks,1)["status"],"待复核")
        self.assertTrue(S.rendered(self.pid,self.name,1).exists())
        with self.assertRaises(ValueError):
            S.write_export(self.pid,io.BytesIO())
        self.blocks[1]["keep"]=True
        S.commit(self.pid,self.name,self.blocks,2)
        data=io.BytesIO()
        S.write_export(self.pid,data)
        with zipfile.ZipFile(data) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(),[self.name,"manifest.json"])
            with Image.open(io.BytesIO(archive.read(self.name))) as im:
                im.load()
                self.assertEqual(im.size,(850,1200))

    def test_restore_exact_png(self):
        S.commit(self.pid,self.name,self.blocks,0)
        S.commit(self.pid,self.name,[],1)
        p=S.restore(self.pid,self.name,2,1)
        self.assertEqual(p["revision"],3)
        self.assertEqual(S.rendered(self.pid,self.name,1).read_bytes(),S.rendered(self.pid,self.name,3).read_bytes())
        self.assertEqual(S.read_page(self.pid,self.name)["blocks"][0]["zh"],self.blocks[0]["zh"])

    def test_multiple_formats_and_invalid_upload(self):
        raw=io.BytesIO()
        Image.new("RGB",(40,50)).save(raw,"WEBP")
        data=raw.getvalue()
        S.add_file(self.pid,"第三页.webp",io.BytesIO(data),len(data))
        self.assertEqual(len(S.inventory(self.pid)),2)
        for name in ["../file.jpg","第三页.png","incorrect.svg"]:
            with self.assertRaises(ValueError):
                S.add_file(self.pid,name,io.BytesIO(data),len(data))
        with self.assertRaises(OSError):
            S.add_file(self.pid,"broken.jpg",io.BytesIO(b"not jpeg"),8)
        self.assertEqual(len(S.inventory(self.pid)),2)

    def test_batch_and_retry(self):
        S.commit(self.pid,self.name,self.blocks,0)
        opts=dict(action="auto",mode="deepseek",ocr="mit",backend="median",batch=True)
        with patch.object(S.T,"call_openai_compat") as mock:
            self.assertFalse(S.process(self.pid,[self.name],opts))
            mock.assert_not_called()
        self.blocks[1]["zh"]=""
        S.commit(self.pid,self.name,self.blocks,1)
        with patch.dict(os.environ,DEEPSEEK_API_KEY="placeholder"), patch.object(
                S.T,"call_openai_compat",side_effect=[("{}",0),('{"0":"我们下车吧。"}',1)]) as mock:
            self.assertFalse(S.process(self.pid,[self.name],opts))
            self.assertEqual(mock.call_count,2)
        saved=S.read_page(self.pid,self.name)
        self.assertEqual(saved["blocks"][1]["zh"],"我们下车吧。")
        self.assertEqual(saved["blocks"][0]["zh"],self.blocks[0]["zh"])

    def test_offline_fallback(self):
        for b in self.blocks:
            b["zh"]=""
        S.commit(self.pid,self.name,self.blocks,0)
        opts=dict(action="translate",mode="hybrid",backend="median")
        with patch.dict(os.environ,DEEPSEEK_API_KEY="placeholder"), patch.object(
                S.T,"call_openai_compat",side_effect=RuntimeError("mock error")), patch.object(
                S.T.OllamaManager,"ensure_running",return_value=True),patch.object(
                S.T.OllamaManager,"chat",return_value=('{"0":"夏日将尽。","1":"下车吧。","2":"看见海了！"}',2)):
            self.assertFalse(S.process(self.pid,[self.name],opts))
        self.assertEqual(S.read_page(self.pid,self.name)["status"],"已完成")

    def test_offline_address(self):
        ai=S.T.load_ai_config(None)
        ai["qwen_local"]["endpoint"]="https://example.invalid"
        with self.assertRaises(ValueError):
            S.T.translate_pages(S.config(self.pid),ai,[self.name],"unused",mode="qwen_offline")

    def test_protected_background_and_review(self):
        self.blocks[0].update(review=["疑似背景"],keep=True)
        result=S.commit(self.pid,self.name,self.blocks,0,recognized=True)
        self.assertEqual(result["status"],"待复核")
        with Image.open(self.file) as source, Image.open(S.rendered(self.pid,self.name,1)) as out:
            rect=tuple(self.blocks[0]["bbox"])
            self.assertEqual(source.convert("RGB").crop(rect).tobytes(),out.convert("RGB").crop(rect).tobytes())
        result["blocks"][0]["checked"]=True
        saved=S.commit(self.pid,self.name,result["blocks"],1)
        self.assertEqual(saved["status"],"已完成")
        self.assertTrue(saved["blocks"][0]["keep"])


if __name__=="__main__":
    unittest.main()
