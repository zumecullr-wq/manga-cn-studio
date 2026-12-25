import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import book
import common as C
import run_pipeline as P
import verify_output as V
import translate_batch as T


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.config("测试")
        self.names = ["001.jpg", "002.png", "第3页.webp"]
        self.recs = {}
        for name in self.names:
            Image.new("RGB", (280, 250), "white").save(C.src_path(self.cfg, name))
            self.recs[name] = {"file":name, "blocks":[{"ja":"おはよう", "bbox":[40,40,210,160],
                                "manual":True, "fill":"white", "direction":"horizontal"}]}
        book.save_ocr(self.cfg, self.recs)
        self.target = book.translation_path(self.cfg,"deepseek")

    def config(self, name):
        src = self.root / name
        src.mkdir()
        path = self.root / "cfg.json"
        book.write_json(path, {"src_dir":str(src), "font_body":str(ROOT / "fonts/NotoSansSC-Regular.otf")})
        return C.load_config(str(path))

    def translate(self, names, text="早上好", resume=False):
        with patch.dict("os.environ", DEEPSEEK_API_KEY="test"), patch.object(
                T,"translate_chunk_with_retries",return_value=({"0":text}, {}, 1)) as mock:
            data = T.translate_pages(self.cfg,T.load_ai_config(None),names,self.target,
                                     mode="deepseek",skip_existing=resume)
            return data, mock.call_count

    def test_partial_resume(self):
        self.translate(self.names)
        data, _ = self.translate(["002.png"], "再见")
        self.assertEqual(list(data), self.names)
        self.assertEqual(data["001.jpg"]["0"], "早上好")
        self.assertEqual(data["002.png"]["0"], "再见")
        self.assertEqual(self.translate(self.names, resume=True)[1],0)
        self.assertEqual(P.render_batch(self.cfg,self.names,self.target,"median"),[])
        self.assertEqual(V.verify(self.cfg,self.target),{})
        self.assertEqual(book.resolve(self.cfg,"002"),"002.png")
        self.assertEqual(P.render_batch(self.cfg,self.names,self.target,"median","webp"),[])
        self.assertEqual(V.verify(self.cfg,self.target,"webp"),{})
        Path(C.out_path(self.cfg,"002.png")).write_bytes(b"bad")
        self.assertEqual(list(V.verify(self.cfg,self.target)),["002.png"])

    def test_empty_and_errors(self):
        self.recs[self.names[0]]["blocks"] = []
        self.recs[self.names[1]]["blocks"][0]["ja"] = "…"
        self.recs[self.names[2]]["error"] = "failed"
        book.save_ocr(self.cfg,self.recs)
        data, count = self.translate(self.names)
        self.assertEqual(count,0)
        self.assertEqual(data,{"001.jpg":{}, "002.png":{}})
        self.assertTrue(Path(self.target).exists())
        self.assertEqual(P.render_batch(self.cfg,self.names,self.target,"median"),[self.names[2]])
        self.assertFalse(Path(C.out_path(self.cfg,self.names[2])).exists())

    def test_isolation_collision_and_staleness(self):
        self.assertNotEqual(self.config("另一本")["book_dir"],self.cfg["book_dir"])
        self.translate(self.names)
        Image.new("RGB",(256,200)).save(C.src_path(self.cfg,self.names[0]))
        self.assertEqual(self.translate(self.names,resume=True)[1],1)
        Image.new("RGB",(20,20)).save(C.src_path(self.cfg,"001.png"))
        with self.assertRaises(ValueError):
            book.pages(self.cfg)

    def test_atomic_failure(self):
        book.write_json(self.target,{"a":"b"})
        with self.assertRaises(RuntimeError):
            with book.atomic_path(self.target) as tmp:
                tmp.write_text("broken")
                raise RuntimeError()
        self.assertEqual(book.read_json(self.target),{"a":"b"})

    def test_overflow_and_missing(self):
        self.translate(self.names[:1], "超长文本"*100)
        self.assertEqual(P.render_batch(self.cfg,self.names,self.target,"median"),self.names)
        self.assertIn("超出",book.read_json(book.status_path(self.target))["001.jpg"]["render_error"])
        self.assertFalse(Path(C.out_path(self.cfg,"002.png")).exists())

    def test_cache_invalidated_by_manual_change(self):
        data,_ = self.translate(self.names)
        P.render_batch(self.cfg,self.names,self.target,"median")
        data[self.names[0]]["0"]="新台词"
        book.write_json(self.target,data)
        self.assertEqual(list(V.verify(self.cfg,self.target)),[self.names[0]])
        with patch.object(P.R,"render_page",wraps=P.R.render_page) as draw:
            self.assertFalse(P.render_batch(self.cfg,self.names,self.target,"median",resume=True))
            self.assertEqual(draw.call_count,1)
        self.assertEqual(V.verify(self.cfg,self.target),{})

    def test_unknown_page(self):
        with self.assertRaises(ValueError):
            book.resolve(self.cfg,"../001.jpg")


if __name__ == "__main__":
    unittest.main()
