"""Offline P2 integration tests. Providers return synthetic translations."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio as S

M = S.M
T = S.T


class MemoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(S, "BASE", Path(tmp.name)))
        self.enterContext(patch.object(S, "JOB", {"busy":False}))
        self.enterContext(patch.object(S, "AI", T.load_ai_config(None)))
        self.enterContext(patch.object(T, "base_terms", return_value={}))
        self.enterContext(patch.object(T, "_load_env_keys"))
        self.enterContext(patch.dict(os.environ, DEEPSEEK_API_KEY="mock"))
        self.pid = S.create("测试")
        self.cfg = S.config(self.pid)
        self.opts = dict(mode="deepseek", action="translate",backend="median")

    def page(self, name, lines):
        S.sample.draw(S.project(self.pid)/"images"/name, 0, S.ROOT/"fonts")
        return S.commit(self.pid,name,[
            dict(ja=ja, zh=zh, bbox=box, direction="vertical",fill="white")
            for box,(ja,zh) in zip(S.sample.BOXES,lines)],0)

    def save_memory(self, **kwargs):
        mem = M.load(self.cfg,S.AI)
        mem.update(kwargs)
        S.book.write_json(M.path(self.cfg),M.validate(mem))

    def test_compound_numbers(self):
        for value,word in [(15000,"一万五千"), (15000,"一万五"), (350,"三百五"),
                           (305,"三百零五"), (23450,"二万三千四百五十"),(103000000,"一亿三百万")]:
            with self.subTest(word=word):
                self.assertEqual(M._numbers(word)[1],{value:1})
                self.assertFalse(M.number_change(str(value),word))
                self.assertFalse(M.number_change(word,str(value)))
                self.assertTrue(M.number_change(str(value+1),word))
        self.assertFalse(M.number_change("1.5万円","一万五千日元"))
        self.assertTrue(M.number_change("350、350","三百五"))

    def test_age_ranges_and_decades(self):
        for ja in ("20代前半","30代後半","40代の医師","50代くらい"):
            self.assertIn("年龄段可能被译成确切年龄",M.review(ja,ja[:2]+"岁",{}))
            for approx in ("多岁","岁左右","岁出头"):
                self.assertFalse(M.review(ja,ja[:2]+approx,{}))
        for ja in ("60年代","第60代目"):
            self.assertFalse(any("年龄段" in msg for msg in M.review(ja,"60岁",{})))

    def test_negative_idioms(self):
        for phrase in ("申し訳ない","すまない","もったいない","たまらない","間違いない",
                       "かもしれない","じゃない","じゃないか","じゃないの","じゃないよ","じゃないね"):
            self.assertFalse(any("否定" in msg for msg in M.review(phrase+"！","真是如此！",{})),phrase)
        self.assertTrue(any("否定" in msg for msg in M.review("行かない。","要去。",{})))

    def test_previous_speaker_notes_follow_context_depth(self):
        blocks=self.page("1.png",[("昨日","昨天")])["blocks"]
        blocks[0]["speaker"]="田中"
        S.commit(self.pid,"1.png",blocks,1)
        self.page("2.png",[("おはよう","")])
        entries={"田中":dict(kind="character",zh="田中",note="语速慢"),
                 "鈴木":dict(kind="character",zh="铃木",note="语速快")}
        for depth in (1,0):
            self.save_memory(pages=depth,entries=entries)
            with patch.object(T,"call_openai_compat",return_value=('{"0":"早上好"}',0)) as call:
                self.assertFalse(S.process(self.pid,["2.png"],self.opts))
            prompt="".join(call.call_args.args[3:5])
            self.assertEqual("语速慢" in prompt,bool(depth))
            self.assertNotIn("语速快",prompt)

    def test_reopen_uses_current_previous_pages_only(self):
        self.page("1.png",[("前の話","很早的故事")])
        b = self.page("2.png",[("学生です","学生"),("昨日","昨天")])["blocks"]
        b[0]["zh"]="学生本人"
        b[1]["keep"]=True
        S.commit(self.pid,"2.png",b,1)
        self.page("3.png",[("おはよう","")])
        self.page("10.png",[("秘密","后续剧情")])
        self.save_memory(pages=1,style="忠实原文")
        with patch.object(T,"call_openai_compat",return_value=('{"0":"早上好"}',1)) as call:
            self.assertFalse(S.process(self.pid,["3.png"],self.opts))
        sp,up=call.call_args.args[3:5]
        self.assertIn("忠实原文",sp)
        for word in ("学生です","学生本人"):
            self.assertIn(word,up)
        for word in ("很早的故事","昨天","后续剧情","10.png"):
            self.assertNotIn(word,up)
        S.restore(self.pid,"2.png",2,1)
        lines=S.prior_lines(self.pid,S.book.pages(self.cfg),2,M.load(self.cfg,S.AI))
        self.assertEqual([r["zh"] for r in lines],["学生","昨天"])
        self.save_memory(pages=0)
        self.assertFalse(S.prior_lines(self.pid,S.book.pages(self.cfg),2,M.load(self.cfg,S.AI)))

    def test_extract_filter_speaker_and_local_model(self):
        self.page("1.png",[("田中さんは青空病院にいる","")])
        result = dict(translations={"0":"田中先生在蓝天医院"},
                      characters={"田中":"田中","不在原文":"田中"},
                      new_terms={"青空病院":"蓝天医院","病院":"不存在"})
        with patch.object(T.OllamaManager,"ensure_running",return_value=True), patch.object(
                T.OllamaManager,"chat",return_value=(json.dumps(result),1)) as call:
            self.assertFalse(S.process(self.pid,["1.png"],dict(self.opts,mode="qwen_offline")))
            self.assertIn("characters",call.call_args.args[1])
        mem=M.load(self.cfg,S.AI)
        self.assertEqual(set(mem["entries"]),{"田中","青空病院"})
        self.assertEqual(mem["entries"]["田中"]["kind"],"character")
        self.assertEqual(mem["entries"]["青空病院"]["kind"],"term")
        self.assertFalse(M.load(S.config(S.create("另一本")),S.AI)["entries"])
        mem["entries"]["田中"]["note"]="寡言，敬称"
        self.save_memory(entries=mem["entries"],style="漫画汉化")
        b=self.page("2.png",[("すみません","")])["blocks"]
        b[0]["speaker"]="田中"
        S.commit(self.pid,"2.png",b,1)
        with patch.object(T,"call_openai_compat",return_value=('{"0":"抱歉"}',1)) as call:
            self.assertFalse(S.process(self.pid,["2.png"],self.opts))
        sp,up=call.call_args.args[3:5]
        for word in ("寡言，敬称","漫画汉化"):
            self.assertIn(word,sp)
        self.assertIn('"speaker": "田中"',up)
        self.assertIn("蓝天医院",up)

    def test_chunk_consistency_and_failure_rollback(self):
        S.AI["deepseek"]["chunk_size"]=1
        self.page("1.png",[("ハルさん",""),("ハルです","")])
        answer='{"translations":{"0":"小春"},"characters":{"ハル":"小春"}}'
        with patch.object(T,"call_openai_compat",side_effect=[(answer,1),("{}",1),("{}",1),("{}",1)]) as call:
            self.assertTrue(S.process(self.pid,["1.png"],self.opts))
            self.assertIn("小春",call.call_args_list[1].args[3])
            self.assertIn("ハルさん",call.call_args_list[1].args[4])
        self.assertFalse(M.path(self.cfg).exists())
        self.assertEqual(S.read_page(self.pid,"1.png")["revision"],1)

    def test_batch_memory_and_failed_render(self):
        self.page("1.png",[("ハルさん","")])
        self.page("2.png",[("続き","")])
        answer='{"translations":{"0":"小春"},"characters":{"ハル":"小春"}}'
        with patch.object(T,"call_openai_compat",return_value=(answer,1)), patch.object(
                S.R,"render_page",side_effect=RuntimeError("mock renderer")):
            self.assertTrue(S.process(self.pid,["1.png"],self.opts))
        self.assertFalse(M.path(self.cfg).exists())
        with patch.object(T,"call_openai_compat",side_effect=[(answer,1),('{"0":"下集"}',1)]) as call:
            self.assertFalse(S.process(self.pid,["1.png","2.png"],dict(self.opts,action="auto",batch=True)))
            self.assertIn("小春",call.call_args_list[1].args[4])

    def test_review_recheck_export_and_correction(self):
        self.page("1.png",[("ハルさん","晴子")])
        self.save_memory(entries={"ハル":dict(kind="character",zh="小春")})
        self.assertEqual(S.inventory(self.pid)[0]["status"],"待复核")
        with self.assertRaises(ValueError):
            S.write_export(self.pid,io.BytesIO())
        with patch.object(T,"call_openai_compat",return_value=('{"0":"晴子"}',1)) as call:
            self.assertFalse(S.process(self.pid,["1.png"],self.opts))
            self.assertEqual(call.call_count,3)
        page=S.read_page(self.pid,"1.png")
        self.assertIn("小春",page["blocks"][0]["translation_review"][0])
        page["blocks"][0]["translation_checked"]=True
        self.assertEqual(S.commit(self.pid,"1.png",page["blocks"],2)["status"],"已完成")
        page["blocks"][0]["zh"]="晴天"
        self.assertEqual(S.commit(self.pid,"1.png",page["blocks"],3)["status"],"待复核")
        page["blocks"][0]["zh"]="小春"
        self.assertEqual(S.commit(self.pid,"1.png",page["blocks"],4)["status"],"已完成")

    def test_old_glossary_and_deleted_entries(self):
        legacy=M.path(self.cfg).with_name("glossary_runtime.json")
        S.book.write_json(legacy,{"学校":"学校"})
        self.assertIn("学校",M.load(self.cfg,S.AI)["entries"])
        self.save_memory(entries={})
        self.assertFalse(M.load(self.cfg,S.AI)["entries"])
        self.assertTrue(legacy.exists())

    def test_qa_signals(self):
        for src, dst, sign in [("12人","两个人","数字"),("行きません","会去","否定"),
                               ("早く来て","早く来て","假名"),("来て","","缺少"),
                               ("今日は朝から仕事をしている","好","偏短"),("準備","…","符号")]:
            self.assertIn(sign,"".join(M.review(src,dst,{})))
        for src,dst in [("３人","三名"),("30分","半小时"),("10万円","十万日元"),
                        ("1,000円","一千日元"),("少ない","很少"),("しかいない","只有他")]:
            self.assertFalse(M.review(src,dst,{}))
        self.assertTrue(M.number_change("20万円","20元"))

    def test_inherited_suspect_name_is_quarantined(self):
        self.save_memory(entries={"宮村さん":dict(kind="term",zh="宫村医生",auto=True)})
        mem=M.load(self.cfg,S.AI)
        self.assertEqual(mem["entries"]["宮村さん"]["kind"],"character")
        self.assertFalse(M.glossary(mem))
        self.assertFalse(M.name_hints(mem["entries"],{}))
        self.page("1.png",[("宮村さん","宫村医生")])
        self.page("2.png",[("宮村さんですか","")])
        with patch.object(T.OV.LocalModel,"chat",return_value=('{"0":"你是宫村先生吗？"}',0)) as provider:
            self.assertFalse(S.process(self.pid,["2.png"],dict(self.opts,mode="openvino")))
        self.assertNotIn("宫村医生",str(provider.call_args))
        self.assertEqual(S.inventory(self.pid)[0]["status"],"待复核")

    def test_manual_override_restores_authority(self):
        self.save_memory(entries={"宮村さん":dict(kind="character",zh="宫村医生",auto=False)})
        mem=M.load(self.cfg,S.AI)
        self.assertEqual(M.glossary(mem),{"宮村さん":"宫村医生"})
        self.assertFalse(M.review("宮村さん","宫村医生",M.glossary(mem)))
        self.assertTrue(M.review("宮村さん","宫村先生",M.glossary(mem)))
        self.assertFalse(M.review("宮村さんは医者ですか？","宫村先生是医生吗？",{}))
        self.assertFalse(M.review("宮村先生","宫村医生",{}))

    def test_name_only_hint_and_conflicting_spelling(self):
        entries={"斉藤くん":dict(kind="character",zh="齐藤君",auto=True)}
        self.assertEqual(M.name_hints(entries,{}),{"斉藤":"齐藤"})
        self.assertFalse(M.name_hints(entries,{"斉藤":"斋藤"}))
        entries["斉藤さん"]=dict(kind="character",zh="斋藤先生",auto=True)
        self.assertFalse(M.name_hints(entries,{}))

    def test_same_page_candidate_not_leaked(self):
        S.AI["deepseek"]["chunk_size"]=1
        self.page("1.png",[("宮村さん",""),("宮村さんは？","")])
        payload='{"translations":{"0":"宫村医生"},"characters":{"宮村さん":"宫村医生"}}'
        with patch.object(T,"call_openai_compat",side_effect=[(payload,1),('{"1":"宫村先生呢？"}',1)]) as provider:
            self.assertFalse(S.process(self.pid,["1.png"],self.opts))
        self.assertNotIn("宫村医生",str(provider.call_args_list[1]))
        self.assertFalse(M.glossary(M.load(self.cfg,S.AI)))
        self.assertTrue(S.read_page(self.pid,"1.png")["blocks"][0]["translation_review"])

    def test_local_bad_identity_one_targeted_retry(self):
        self.page("1.png",[("宮村さん","")])
        payload='{"translations":{"0":"宫村医生"},"characters":{"宮村さん":"宫村医生"}}'
        with patch.object(T.OV.LocalModel,"chat",side_effect=[(payload,0),("宫村先生",0)]) as provider:
            self.assertFalse(S.process(self.pid,["1.png"],dict(self.opts,mode="openvino")))
            self.assertEqual(provider.call_count,2)
        self.assertEqual(S.read_page(self.pid,"1.png")["blocks"][0]["zh"],"宫村先生")
        self.assertNotIn("宫村医生",str(M.load(self.cfg,S.AI)["entries"]))

    def test_retry_temperature_reaches_sampler(self):
        self.page("1.png",[("こんにちは","")])
        with patch.object(T.OV.LocalModel,"chat",side_effect=[("{}",0),("{}",0),('{"0":"你好"}',0)]) as provider:
            self.assertFalse(S.process(self.pid,["1.png"],dict(self.opts,mode="openvino")))
        temps=[c.args[2] for c in provider.call_args_list]
        self.assertEqual(temps[0],0)
        self.assertTrue(0 < temps[1] < temps[2] <= .65)
        self.assertFalse(T.OV.generation_options(temps[0])["do_sample"])
        retry=T.OV.generation_options(temps[1])
        self.assertTrue(retry["do_sample"])
        self.assertEqual(retry["temperature"],temps[1])
        for value in (-1,float("nan"),2):
            with self.assertRaises(ValueError):
                T.OV.generation_options(value)

    def test_simplified_json_kept_without_retranslating_good_lines(self):
        self.page("1.png",[("こんにちは",""),("さようなら","")])
        answers=[("{}",0)]*3+[('{"0":"你好","1":"再见"}',0)]
        with patch.object(T.OV.LocalModel,"chat",side_effect=answers) as provider:
            self.assertFalse(S.process(self.pid,["1.png"],dict(self.opts,mode="openvino")))
            self.assertEqual(provider.call_count,4)
        self.assertEqual([b["zh"] for b in S.read_page(self.pid,"1.png")["blocks"]],["你好","再见"])

    def test_no_cross_block_learning(self):
        result=M.proposals({"characters":{"石田":"小石"}},[{"i":0,"text":"石田"},{"i":1,"text":"学生"}],
                           {"0":"学生","1":"小石"})
        self.assertFalse(result)
        for opts in (dict(pages=7),dict(style="其他")):
            with self.assertRaises(ValueError):
                self.save_memory(**opts)


if __name__ == "__main__":
    unittest.main()
