import sys
from pathlib import Path
import unittest
import cv2
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import manga_layout as M
import common as C


class Layout(unittest.TestCase):
    def test_panels_before_y_sort(self):
        img=np.full((800,600),255,np.uint8)
        for rect in [(10,10,296,386),(304,10,590,386),(10,411,590,790)]:
            x,y,r,d=rect
            img[y:d,x:r]=152
            cv2.rectangle(img,(x,y),(r,d),0,2)
        bs=[dict(bbox=a) for a in [(35,30,95,114),(457,40,502,110),(320,260,389,327),(40,430,100,530)]]
        self.assertEqual(M.reading_order(bs,img),[bs[1],bs[2],bs[0],bs[3]])

    def test_joined_lobes(self):
        img=np.full((600,600),70,np.uint8)
        for x in (221,372):cv2.circle(img,(x,240),98,255,-1)
        bs=[dict(bbox=[x-23,183,x+23,300],vert=True,size=24) for x in (221,372)]
        for x in (221,372):cv2.putText(img,'A',(x-11,230),0,.8,0,2)
        q=M.balloons(img,bs,222)
        self.assertEqual(q[0]['cid'],q[1]['cid'])
        self.assertLessEqual(q[0]['box'][2],q[1]['box'][0])
        bs[1]['keep']=True
        self.assertNotIn(1,M.balloons(img,bs,222))
        bs[0]['manual']=True
        self.assertFalse(M.balloons(img,bs,222))

    def test_empty_paper_not_a_balloon(self):
        img=np.full((600,600),255,np.uint8)
        self.assertFalse(M.balloons(img,[dict(bbox=[90,90,200,200])],222))

    def test_cropped_sign_border(self):
        img=np.full((400,600),70,np.uint8)
        img[100:166,102:368]=255
        img[120:125,102:130]=0
        bs=[dict(bbox=[100,111,358,151],size=40,vert=False)]
        q=M.balloons(img,bs,222)[0]
        l,t,u,v=q["roi"]
        self.assertFalse(q["cover"][122-t,101-l])
        self.assertTrue(q["cover"][122-t,111-l])

    def test_numeric_wrap(self):
        cols=C._wrap_vertical_kinsoku("共计1024日元",5)
        self.assertTrue(any('1024' in c for c in cols))
        self.assertEqual("".join(cols),"共计1024日元")

    def test_ellipsis_occupancy_and_no_leading_punct(self):
        # "不好意思……" has 4 CJK chars + 2-char ellipsis = 6 chars -> balanced 3 + 3 ("不好意", "思︙︙")
        vtext = "".join(C.CJK_H2V.get(ch, ch) for ch in "不好意思……")
        cols = C._wrap_vertical_kinsoku(vtext, 4)
        self.assertEqual(cols, ["不好意", "思︙︙"])
        # Paired ellipsis must never split across columns or appear at column start
        vtext2 = "".join(C.CJK_H2V.get(ch, ch) for ch in "等一下……")
        cols2 = C._wrap_vertical_kinsoku(vtext2, 3)
        self.assertTrue(all(col[0] not in C._NO_LINE_START for col in cols2))
        self.assertTrue(any("︙︙" in col for col in cols2))

    def test_compact_digits_2_vs_3plus_and_chinese(self):
        # 2-digit Arabic -> tcy (1 cell); >=3-digit Arabic -> rot90 (>=2 cells); Chinese numerals untouched
        t2, d2 = C.compact_digits("现在10点半和12点半")
        self.assertEqual([v[1] for v in d2.values()], ["tcy", "tcy"])
        t3, d3 = C.compact_digits("只有860日元")
        vals3 = list(d3.values())
        self.assertEqual(len(vals3), 1)
        self.assertEqual(vals3[0][0], "860")
        self.assertEqual(vals3[0][1], "rot90")
        self.assertGreaterEqual(vals3[0][2], 2)
        tc, dc = C.compact_digits("借我三万块")
        self.assertEqual(dc, {})
        self.assertEqual(tc, "借我三万块")

    def test_closed_bubble_cleans_stray_furigana_and_edge_kana(self):
        # White speech bubble on dark art with main OCR block + stray un-OCR'd ink inside bubble
        img = np.full((400, 400), 40, np.uint8)
        cv2.circle(img, (200, 200), 110, 255, -1)
        # Main text strokes inside OCR bbox (realistic ink density < 50%)
        img[165:235, 190:196] = 0
        img[185:191, 178:208] = 0
        # Stray furigana / missed kana outside OCR bbox but inside closed white bubble
        img[135:150, 225:238] = 0
        bs = [dict(bbox=[170, 155, 215, 245], vert=True, size=26,
                   lines=[dict(x=170, y=155, w=45, h=90)])]
        q = M.balloons(img, bs, 222)[0]
        l, t, u, v = q["roi"]
        self.assertTrue(q["cover"][142 - t, 230 - l])

    def test_cross_background_open_paper_defers_to_inpaint(self):
        # White page with a dark artwork patch right next to the text bbox
        img = np.full((600, 600), 255, np.uint8)
        img[100:260, 100:220] = 30  # dark artwork overlapping left side of text
        img[120:240, 230:260] = 0   # text ink on white side
        bs = [dict(bbox=[190, 115, 265, 245], vert=True, size=36,
                   lines=[dict(x=225, y=120, w=38, h=120)])]
        self.assertNotIn(0, M.balloons(img, bs, 222))

    def test_title_detection_and_complex_bg(self):
        import render_auto as R
        b_title = dict(bbox=[20, 20, 180, 120], size=46, vert=False)
        self.assertTrue(R._is_title_block(b_title, "第9话 北三郎", False, 24.0, 34.0))
        self.assertFalse(R._is_title_block(dict(bbox=[0, 0, 80, 80], size=22), "你好", True, 24.0, 34.0))
        # Flat black sky -> NOT complex
        flat = np.full((300, 300, 3), 12, np.uint8)
        self.assertFalse(R._is_complex_title_bg(flat, None, (20, 20, 180, 120)))
        # High-contrast foliage/checkerboard -> complex
        busy = np.zeros((300, 300, 3), np.uint8)
        busy[::4, ::4] = 240
        busy[1::4, 2::4] = 180
        self.assertTrue(R._is_complex_title_bg(busy, None, (20, 20, 180, 120)))

    def test_copyright_stamp_filtered(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ai"))
        import translate_batch as TB
        self.assertTrue(TB.is_likely_sfx("JASRAC 出1311991-302", "ja", in_white_bubble=True))
        self.assertFalse(TB.is_likely_sfx("宮村さん", "ja", in_white_bubble=True))

    def test_vertical_punctuation_true_ink_centered(self):
        from PIL import Image
        font_p = Path(__file__).resolve().parents[1] / "fonts" / "NotoSansSC-Regular.otf"
        if not font_p.is_file():
            self.skipTest("NotoSansSC-Regular.otf not installed")
        def ink_center_x(text):
            im = Image.new("L", (120, 120), 255)
            C.draw_vertical_text(im, text, (10, 10, 110, 110), 0, str(font_p), 36, min_size=36, fixed_size=36)
            xs = np.where(np.asarray(im) < 128)[1]
            self.assertGreater(xs.size, 0)
            return float(xs.min() + xs.max()) / 2.0
        ref = ink_center_x("中")
        for punct in ("？", "！", "，", "。", "、", "：", "…"):
            with self.subTest(punct=punct):
                self.assertAlmostEqual(ink_center_x(punct), ref, delta=2.0)

    def test_page_dialogue_unifies_size_and_calm_question_weight(self):
        import tempfile
        from unittest.mock import patch
        from PIL import Image
        import render_auto as R
        font_reg = Path(__file__).resolve().parents[1] / "fonts" / "NotoSansSC-Regular.otf"
        font_med = Path(__file__).resolve().parents[1] / "fonts" / "NotoSansSC-Medium.otf"
        if not (font_reg.is_file() and font_med.is_file()):
            self.skipTest("Bundled NotoSansSC fonts not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "images"
            src.mkdir()
            img = np.full((900, 700, 3), 50, np.uint8)
            # Three independent white speech bubbles (similar sizes, slight OCR jitter 32 vs 35)
            for bx0, by0, bx1, by1 in [(470, 80, 620, 310), (470, 500, 620, 780), (80, 500, 230, 760)]:
                cv2.rectangle(img, (bx0, by0), (bx1, by1), (255, 255, 255), -1)
            # Plus a fourth short-exclamation bubble ("住手！")
            cv2.rectangle(img, (80, 80), (230, 310), (255, 255, 255), -1)
            Image.fromarray(img).save(src / "001.png")
            blocks = [
                dict(bbox=[520, 110, 570, 280], vert=True, size=32.0, ja="雨のにおいがする。"),
                dict(bbox=[520, 520, 570, 760], vert=True, size=32.0, ja="まだ晴れてるよ。"),
                dict(bbox=[130, 530, 180, 710], vert=True, size=35.0, ja="傘はある？"),
                dict(bbox=[130, 110, 180, 280], vert=True, size=36.0, ja="やめろ！"),
            ]
            cfg = C.load_config()
            cfg.update(
                src_dir=str(src),
                out_subdir=str(root / "out"),
                font_body=str(font_reg),
                font_bold=str(font_med),
                _ocr_map={"001.png": dict(file="001.png", backend="mit", blocks=blocks)},
            )
            seen = []
            orig_draw = C.draw_auto_box
            def spy_draw(*args, **kwargs):
                seen.append((args[2], Path(kwargs["font_path"]).name, kwargs["target_font_size"], kwargs["maxsize"]))
                return orig_draw(*args, **kwargs)
            with patch.object(C, "draw_auto_box", side_effect=spy_draw):
                R.render_page(
                    cfg, "001.png",
                    {"0": "有雨的味道。", "1": "天还没放晴呢。", "2": "你有伞吗？", "3": "住手！"},
                    inpaint_backend="median",
                )
            by_text = {t: (f, tsz, msz) for t, f, tsz, msz in seen}
            # All 3 calm normal dialogue bubbles share exact same Regular weight and unified target size
            self.assertEqual(by_text["有雨的味道。"][0], "NotoSansSC-Regular.otf")
            self.assertEqual(by_text["天还没放晴呢。"][0], "NotoSansSC-Regular.otf")
            self.assertEqual(by_text["你有伞吗？"][0], "NotoSansSC-Regular.otf")
            self.assertEqual(by_text["有雨的味道。"][1], by_text["天还没放晴呢。"][1])
            self.assertEqual(by_text["你有伞吗？"][1], by_text["天还没放晴呢。"][1])
            # Short exclamation "住手！" stays Medium and exempt from normal dialogue cap
            self.assertEqual(by_text["住手！"][0], "NotoSansSC-Medium.otf")
            self.assertGreaterEqual(by_text["住手！"][1], by_text["天还没放晴呢。"][1])
