from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
import ocr_review as R


def line(text,prob=.95):
    return SimpleNamespace(text=text,prob=prob)


class Review(unittest.TestCase):
    def test_weak_candidate_needs_support(self):
        self.assertIsNone(R.resolve(line("一人",.14),[line("二人")],"weak"))
        result=R.resolve(line("“先生”",.14),[line("先生")],"weak")
        self.assertTrue(result.review)

    def test_disputed_quantity_not_silently_replaced(self):
        result=R.resolve(line("300キロ",.12),[line("30キロ")],"weak")
        self.assertEqual(result.text,"300キロ")
        self.assertIn("30キロ","".join(result.review))
        self.assertTrue(R.resolve(line("15‰"),[],"unit").review)

    def test_complete_only_with_agreement(self):
        self.assertEqual(R.resolve(line("すご"),[line("すごい")],"short").text,"すご")
        self.assertEqual(R.resolve(line("すご"),[line("すごい"),line("すごい")],"short").text,"すごい")

    def test_mask_consensus(self):
        self.assertIsNone(R.resolve(None,[line("会社"),line("公社")],"mask"))
        self.assertIsNone(R.resolve(None,[line("ルルル"),line("ルルル")],"mask"))
        self.assertEqual(R.resolve(None,[line("え……？"),line("え……？")],"mask").text,"え……？")
        m=np.zeros((1800,1200),np.uint8)
        m[100:260,300:335]=255
        self.assertTrue(list(R.free_regions(m,[],m.shape)))
        self.assertFalse(list(R.free_regions(m,[(300,100,35,160)],m.shape)))

    def test_protect_only_clustered_weak_text(self):
        q=line("ABC",.4)
        q.aabb=SimpleNamespace(x=100,y=50,w=75,h=50)
        grid=[(110,80,73,52),(120,110,77,49)]
        self.assertTrue(R.is_background(q,grid))
        self.assertFalse(R.is_background(q,[]))
        q.text="あの"
        self.assertFalse(R.is_background(q,grid))
