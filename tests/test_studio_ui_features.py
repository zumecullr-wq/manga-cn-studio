import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import studio as S


class TestStudioUiFeatures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prev_base = S.BASE
        S.BASE = Path(self.tmp.name)

    def tearDown(self):
        S.BASE = self.prev_base
        self.tmp.cleanup()

    def _seed_3_pages(self):
        pid = S.create("测试新功能")
        colors = [(220, 80, 80), (80, 180, 220), (120, 200, 90)]
        for i, col in enumerate(colors, 1):
            name = f"{i:03d}.png"
            im = Image.new("RGB", (400, 500), col)
            # Draw white speech bubble inside
            for y in range(80, 320):
                for x in range(120, 280):
                    im.putpixel((x, y), (255, 255, 255))
            im.save(S.project(pid) / "images" / name)
            blocks = [
                {
                    "ja": f"すごい{i}！",
                    "zh": f"太厉害了{i}！",
                    "bbox": [135, 100, 265, 300],
                    "fill": "white",
                    "direction": "vertical",
                    "fixed_size": 0,
                    "manual": True,
                }
            ]
            S.commit(pid, name, blocks, 0, "median")
        return pid

    def test_export_range_and_grayscale_zip_cbz_pdf(self):
        pid = self._seed_3_pages()
        # Add an unfinished 4th page; exporting range 2-3 must still succeed without partial=1
        im4 = Image.new("RGB", (400, 500), (200, 100, 200))
        im4.save(S.project(pid) / "images" / "004.png")

        # 1. ZIP range 2..3 + grayscale
        buf = io.BytesIO()
        fname, mime = S.export_snapshot(pid, buf, "zip", False, start="2", end="3", grayscale=True)
        self.assertEqual(fname, "manga-cn-p2-3-bw.zip")
        self.assertEqual(mime, "application/zip")
        buf.seek(0)
        with zipfile.ZipFile(buf) as z:
            names = sorted(z.namelist())
            self.assertEqual(names, ["002.png", "003.png", "manifest.json"])
            with Image.open(io.BytesIO(z.read("002.png"))) as im:
                self.assertEqual(im.mode, "L")

        # 2. CBZ range 1..2 + grayscale
        buf_cbz = io.BytesIO()
        fname_cbz, _ = S.export_snapshot(pid, buf_cbz, "cbz", False, start=1, end=2, grayscale=True)
        self.assertEqual(fname_cbz, "manga-cn-p1-2-bw.cbz")
        buf_cbz.seek(0)
        with zipfile.ZipFile(buf_cbz) as z:
            self.assertEqual(sorted(z.namelist()), ["000001.png", "000002.png"])
            with Image.open(io.BytesIO(z.read("000001.png"))) as im:
                self.assertEqual(im.mode, "L")

        # 3. PDF range 2..3 + grayscale (DeviceGray)
        buf_pdf = io.BytesIO()
        fname_pdf, mime_pdf = S.export_snapshot(pid, buf_pdf, "pdf", False, start=2, end=3, grayscale=True)
        self.assertEqual(fname_pdf, "manga-cn-p2-3-bw.pdf")
        self.assertEqual(mime_pdf, "application/pdf")
        raw_pdf = buf_pdf.getvalue()
        self.assertTrue(raw_pdf.startswith(b"%PDF"))
        self.assertIn(b"/DeviceGray", raw_pdf)
        self.assertNotIn(b"/DeviceRGB", raw_pdf)

        # 4. Invalid range rejected cleanly
        with self.assertRaises(S.ApiError):
            S.export_snapshot(pid, io.BytesIO(), "zip", False, start=3, end=1)
        with self.assertRaises(S.ApiError):
            S.export_snapshot(pid, io.BytesIO(), "zip", False, start=1, end=9)

    def test_rendered_size_recorded_and_three_state_font_weight(self):
        pid = self._seed_3_pages()
        p1 = S.read_page(pid, "001.png")
        b0 = p1["blocks"][0]
        # Auto rendered_size must be recorded cleanly (>0)
        self.assertIn("rendered_size", b0)
        self.assertGreaterEqual(b0["rendered_size"], 16)
        self.assertLessEqual(b0["rendered_size"], 100)
        auto_img = S.rendered(pid, "001.png", p1["revision"]).read_bytes()

        # Exclamation text auto-bolds under "auto"; forcing weight="regular" must change rendered pixels!
        b_reg = dict(b0, weight="regular", bold=False)
        p2 = S.commit(pid, "001.png", [b_reg], p1["revision"], "median")
        self.assertEqual(p2["blocks"][0].get("weight"), "regular")
        self.assertFalse(p2["blocks"][0].get("bold"))
        self.assertIn("rendered_size", p2["blocks"][0])
        reg_img = S.rendered(pid, "001.png", p2["revision"]).read_bytes()

        with Image.open(io.BytesIO(auto_img)) as a, Image.open(io.BytesIO(reg_img)) as b:
            self.assertIsNotNone(
                ImageChops.difference(a, b).getbbox(),
                "Forcing weight='regular' on an auto-bolded '！' bubble should produce visibly thinner strokes",
            )


if __name__ == "__main__":
    unittest.main()
