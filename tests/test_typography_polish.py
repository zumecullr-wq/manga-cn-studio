"""Typography regression tests using real glyph metrics and synthetic Studio pages."""
from itertools import combinations
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

if __package__:
    from . import test_revision_plan as fixtures
else:
    import test_revision_plan as fixtures

S = fixtures.S
C = S.C


class Typography(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.font = C.load_config()["font_body"]

    def wrap(self,text,capacity,terms=None):
        return C._wrap_horizontal_kinsoku(text,capacity*20,self.font,20,protected_terms=terms)

    def test_balanced_rag_and_extreme_widths(self):
        text = "一二三四五六七八九"
        self.assertEqual(self.wrap(text,8),[text[:5],text[5:]])
        self.assertEqual(self.wrap(text,9),[text])
        self.assertEqual(self.wrap(text,.25),list(text))
        self.assertEqual(self.wrap("",8),[])
        self.assertEqual(list(map(len,self.wrap(text*2,8))),[6,6,6])

    def test_exact_minimum_against_exhaustive_mixed_glyph_partitions(self):
        # Independent oracle: enumerate every legal cut for short proportional text.
        for text in ("今Wi天去看海吧","今天iA晴朗明天W去吧","abc你好好好好"):
            sizes = [C.pick_font_for_char(ch,self.font,20).getlength(ch) for ch in text]
            for width in (48,70,89,104):
                def score(cuts):
                    ends = (0,*cuts,len(text))
                    widths = [sum(sizes[l:r]) for l,r in zip(ends,ends[1:])]
                    if max(widths)>width:
                        return (float("inf"),)
                    return len(widths),ends[-1]-ends[-2]==1,sum(w*w for w in widths)
                expected = min(score(c) for n in range(len(text)) for c in combinations(range(1,len(text)),n))
                lines = C._wrap_horizontal_kinsoku(text,width,self.font,20)
                self.assertEqual("".join(lines),text)
                self.assertEqual(score(tuple(len("".join(lines[:i])) for i in range(1,len(lines)))),expected)

    def test_punctuation_priority_and_legal_edges(self):
        for mark in "，。！？、；：…":
            self.assertEqual(self.wrap("先走"+mark+"明天再见吧",5),["先走"+mark,"明天再见吧"])
        self.assertEqual(self.wrap("夏天快结束了，去海边吧",9),["夏天快结束了，","去海边吧"])
        for text in ("一二三（四五）六","去找「新田」说话","今天……真好！","他说：明天去。"):
            lines = self.wrap(text,4)
            self.assertEqual("".join(lines),text)
            for line in lines:
                self.assertNotIn(line[0],C._NO_LINE_START)
                self.assertNotIn(line[-1],C._NO_LINE_END)
                self.assertLessEqual(len(line),4)
        self.assertEqual(self.wrap("一二三四五六七八九。",9),["一二三四五六七八九。"])

    def test_number_units_and_protected_fallback(self):
        for amount in ("120日元","10.5％","1,200元","18岁","12点"):
            text = "还要付"+amount+"才可以"
            self.assertTrue(any(amount in s for s in self.wrap(text,5)),amount)
        for term in ("新田","小春老师"):
            self.assertEqual(self.wrap(term,1,{term}),list(term))
            self.assertEqual(C._wrap_vertical_kinsoku(term,1,{term}),list(term))

    def test_longest_name_stays_whole_in_both_directions(self):
        for text,cap,term in [("我去找小春说话",4,"小春"),("我叫新田老师",4,"新田"),
                              ("我去找新田先生",5,"新田先生"),("请问小春，去吗",4,"小春")]:
            terms = {"新田","小春",term}
            for lines in [self.wrap(text,cap,terms),C._wrap_vertical_kinsoku(text,cap,terms)]:
                self.assertEqual("".join(lines),text)
                self.assertTrue(any(term in line for line in lines),lines)
                self.assertTrue(all(line[0] not in C._NO_LINE_START for line in lines))
        self.assertEqual(self.wrap("我去找小春说话",4),["我去找小","春说话"])

    def test_vertical_names_with_compacted_numbers(self):
        text,digits = C.compact_digits("再去第12站见面")
        _,cols = C.compute_vertical_layout(text,150,85,20,fixed_size=20,digits=digits,
                                           protected_terms={"第12站"})
        restored = ["".join(digits[c][0] if c in digits else c for c in col) for col in cols]
        self.assertTrue(any("第12站" in c for c in restored),restored)
        self.assertEqual("".join(restored),"再去第12站见面")

    def test_line_height_is_identical_in_fit_measure_and_draw(self):
        for size in (10,22,34):
            self.assertEqual(C._horizontal_line_factor(size),1.22)
        self.assertLess(C._horizontal_line_factor(48),1.12)
        self.assertEqual(C._horizontal_line_factor(52),1.08)
        self.assertEqual(C._horizontal_line_factor(100),1.08)
        for size in (30,48,52):
            pitch = size*C._horizontal_line_factor(size)
            height = int(2*pitch)+1
            text = "一二三四"
            width = 2*size
            self.assertEqual(C.text_fit(text,width,height,self.font,maxsize=size),(size,["一二","三四"]))
            self.assertLess(C.text_fit(text,width,height-2,self.font,maxsize=size)[0],size)
            box = (0,0,width,height)
            settings = dict(font_path=self.font,pad_ratio=0,maxsize=size,direction="horizontal")
            self.assertEqual(C.compute_auto_box_font_size(box,text,**settings),size)
            with patch.object(ImageDraw.ImageDraw,"text",autospec=True) as draw:
                C.draw_auto_box(Image.new("RGB",(width,height)),box,text,light=True,**settings)
            rows = [c.args[1][1] for c in draw.call_args_list]
            self.assertEqual(len(rows),4)
            self.assertAlmostEqual(rows[2]-rows[0],pitch)
            self.assertEqual(draw.call_args.kwargs["font"].size,size)

    def test_measure_and_draw_propagate_names(self):
        for direction,method in (("horizontal","text_fit"),("vertical","compute_vertical_layout")):
            options = dict(font_path=self.font,direction=direction,protected_terms={"小春"})
            with patch.object(C,method,wraps=getattr(C,method)) as layout:
                C.compute_auto_box_font_size((0,0,100,100),"我去找小春说话",**options)
                C.draw_auto_box(Image.new("RGB",(100,100)),(0,0,100,100),"我去找小春说话",light=True,**options)
            self.assertEqual(len(layout.call_args_list),2)
            for call in layout.call_args_list:
                self.assertEqual(call.kwargs["protected_terms"],{"小春"})

    def test_v21_key_and_only_visible_matches(self):
        def key(terms=None,**extra):
            b = dict(bbox=[10,20,90,130],direction="horizontal",**extra)
            return C.page_render_key({}, {}, [b], {"0":"我去找小春说话"}, "median","png","abc",
                                     protected_terms=terms)
        # Obtained from the unmodified v2.1-ultimate-cover-ui common.py.
        old = "b7b79b2efec34116c08ec27b8c39a327296c267e129e71fbf08640347df79848"
        for terms in (None,[],{"新田"}):
            self.assertEqual(key(terms),old)
        self.assertNotEqual(key({"小春"}),old)
        self.assertEqual(key({"小春","新田"}),key({"小春"}))
        for flags in (dict(keep=True),dict(cover_mode=True)):
            self.assertEqual(key(**flags),key({"小春"},**flags))


class ProjectTypography(unittest.TestCase):
    setUp = fixtures.RevisionPlan.setUp
    block = fixtures.RevisionPlan.block

    def test_glossary_filter_rerender_and_cli_equivalence(self):
        entries = {}
        def save_terms():
            memory = dict(style="自然口语",pages=1,entries=entries)
            S.book.write_json(S.M.path(self.cfg),memory)
            return memory
        def preview():
            return S._preview(self.pid,dict(action="rerender",name=self.name))["target_pages"][0]
        block = self.block(0,ja="小春に会いに行く",zh="我去找小春说话",fixed_size=20)
        block["bbox"] = [20,20,114,110]
        before = S.commit(self.pid,self.name,[block],0)
        for i,zh in enumerate(("小春","！。","一","一二三四五六七八九","新田")):
            entries[str(i)] = dict(kind="character" if i==0 else "term",zh=zh,auto=i==0)
        self.assertEqual(C.confirmed_layout_terms(save_terms()),{"新田"})
        self.assertFalse(preview()["selected"])
        entries["0"]["auto"] = False
        save_terms()
        self.assertEqual(preview()["reason"],"render_changed")
        with patch.object(C,"draw_auto_box",wraps=C.draw_auto_box) as draw:
            after = S.commit(self.pid,self.name,before["blocks"],1)
        self.assertEqual(draw.call_args.kwargs["protected_terms"],{"小春"})
        self.assertNotEqual(before["render_key"],after["render_key"])
        self.assertNotEqual(S.rendered(self.pid,self.name,1).read_bytes(),
                            S.rendered(self.pid,self.name,2).read_bytes())
        self.assertFalse(preview()["selected"])
        rec = S._render_record(self.pid,self.name,self.cfg,after["blocks"])
        values = {"0":block["zh"]}
        self.assertEqual(S._render_key(self.cfg,rec,values,"median",after["source_digest"]),after["render_key"])
        cfg = dict(self.cfg,_ocr_map={self.name:rec},out_subdir=str(self.root/"cli"))
        with patch.object(C,"draw_auto_box",wraps=C.draw_auto_box) as draw:
            S.R.render_page(cfg,self.name,values,None,"median","png",[])
        self.assertEqual(draw.call_args.kwargs["protected_terms"],{"小春"})
