"""Offline Phase 2a regression fixtures. No model weights, network or real projects."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as S
import revision_plan as RP

M,C,T = S.M,S.C,S.T


class StructuredReview(unittest.TestCase):
    def codes(self,ja,zh,terms=None):
        issues=M.review_details(ja,zh,terms or {})
        self.assertEqual(M.review(ja,zh,terms or {}),[item["message"] for item in issues])
        for item in issues:
            self.assertEqual(set(item),{"code","severity","message","evidence","rule_version"})
            self.assertIn(item["severity"],("error","warn"))
            self.assertIsInstance(item["rule_version"],int)
            self.assertIsInstance(item["evidence"],str)
        return {item["code"] for item in issues}

    def test_p4_difficult_pages(self):
        cases=[
            (17,"急げ！","hurry up! from now on it's battlefield!","unexpected_english"),
            (17,"階段","搭乘 escalator","unexpected_english"),
            (21,"60代の男性","60岁男性","age_exact"),
            (21,"60代の男性","六十年代的男性","age_exact"),
            (21,"60代の男性","六十大岁男性","age_exact"),
            (31,"たったの３人","一位","number_or_unit_change"),
            (38,"事故です。20代の男性。","事故です。20代の男性。","kana_leftover"),
            (38,"あと３人","还有三人，三秒","number_or_unit_change"),
            (40,"牛田です","伊エ――ィ牛田です","kana_leftover")]
        for page,ja,zh,code in cases:
            with self.subTest(page=page,zh=zh):
                self.assertIn(code,self.codes(ja,zh))
        for ja,zh in [("60代の男性","六十多岁的男性"),("60年代","六十年代"),
                      ("第60代目","第六十代"),("たったの３人","只有三个人"),
                      ("30秒","三十秒"),("申し訳ない","抱歉"),("いいじゃないか","挺好啊")]:
            self.assertFalse(self.codes(ja,zh),(ja,zh))

    def test_all_review_categories(self):
        for ja,zh,code in [("明日","","missing_zh"),("宮村さん","宫村医生","role_conflict"),
                           ("行かない","去吧","negation_mismatch"),("今朝からずっと歩いていたんだ","走","too_short"),
                           ("準備","……","punct_only"),("あと少し","还剩几分钟","number_or_unit_change"),
                           ("あと少し","还剩几小时","number_or_unit_change")]:
            self.assertIn(code,self.codes(ja,zh))
        self.assertIn("term_mismatch",self.codes("学校","学院",{"学校":"学校"}))

    def test_pure_render_key(self):
        inputs=dict(source_digest="img",blocks=[dict(bbox=[1,2,3,4],direction="auto"),dict(bbox=[1,1,5,5])],
                    values={"0":"甲","1":"乙"},backend="median",fmt="png",mask_digest="mask",
                    overlay_digest="overlay",font_digests=["body"],settings={"stroke_width":1})
        key=C.compute_render_key(**inputs)
        for k,v in dict(source_digest="new",blocks=inputs["blocks"][::-1],values={"0":"丙"},
                        backend="lama",fmt="webp",mask_digest=None,overlay_digest="new",
                        font_digests=["another"],settings={"stroke_width":2}).items():
            self.assertNotEqual(key,C.compute_render_key(**{**inputs,k:v}),k)
        for k,v in dict(keep=True,direction="vertical",bold=True,fill="white",fixed_size=30,
                        bbox=[0,2,3,4]).items():
            updated=deepcopy(inputs)
            updated["blocks"][0][k]=v
            self.assertNotEqual(key,C.compute_render_key(**updated),k)
        inputs["blocks"][0].update(checked=True,translation_checked=True,block_id="another",review=["!"])
        inputs["settings"].update(revision=77,out_subdir="different",mtime=123)
        self.assertEqual(key,C.compute_render_key(**inputs))
        with patch.object(C,"LAYOUT_VERSION","next"):
            self.assertNotEqual(key,C.compute_render_key(**inputs))


class RevisionPlan(unittest.TestCase):
    def setUp(self):
        base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(S,"BASE",base))
        self.enterContext(patch.object(S,"AI",T.load_ai_config(None)))
        self.enterContext(patch.object(T,"base_terms",return_value={}))
        self.pid=S.create("临时项目")
        self.root=S.project(self.pid)
        self.cfg=S.config(self.pid)
        self.name="01.png"
        f=io.BytesIO()
        Image.new("RGB",(520,600),"white").save(f,"PNG")
        self.raw=f.getvalue()
        for n in (self.name,"02.png"):
            S.add_file(self.pid,n,io.BytesIO(self.raw),len(self.raw))

    def block(self,i,ja="60代の男性",zh="60岁男性",**kw):
        x,y=10+(i%2)*250,10+(i//2)*110
        return dict(bbox=[x,y,x+220,y+95],ja=ja,zh=zh,fill="white",direction="horizontal",**kw)

    def request(self,route="/api/plan",status=200,length=None,**body):
        payload=json.dumps(dict(id=self.pid,**body)).encode()
        h=object.__new__(S.Handler)
        h.server=Mock(server_port=9999)
        h.request_version="HTTP/1.1"
        h.command="POST"
        h.path=route
        h.requestline="POST "+route+" HTTP/1.1"
        h.headers={"Host":"127.0.0.1:9999","Origin":"http://127.0.0.1:9999","X-Studio":"local",
                   "Content-Length":str(length or len(payload))}
        h.rfile,h.wfile=io.BytesIO(payload),io.BytesIO()
        h.request_safe(True)
        headers,response=h.wfile.getvalue().split(b"\r\n\r\n",1)
        result=json.loads(response)
        self.assertEqual(int(headers.split()[1]),status,result)
        if status!=200:
            self.assertIsInstance(result["error"],str)
            self.assertIsInstance(result["code"],str)
            self.assertIsInstance(result["retryable"],bool)
        return result

    def non_plan_files(self):
        return {p.relative_to(self.root):(p.read_bytes(),p.stat().st_mtime_ns)
                for p in self.root.rglob("*") if p.is_file() and "plans" not in p.relative_to(self.root).parts}

    def test_upload_manual_lock_edit_unlock_and_source_change(self):
        digest=hashlib.sha256(self.raw).hexdigest()
        self.assertEqual(S.read_page(self.pid,self.name)["source_digest"],digest)
        first=S.commit(self.pid,self.name,[self.block(0,"おはよう","早安")],0)
        self.assertEqual(first["schema_version"],2)
        self.assertEqual(first["source_digest"],digest)
        self.assertEqual(len(first["render_key"]),64)
        b=first["blocks"][0]
        self.assertTrue(b["locked"])
        self.assertEqual(b["zh_source"],"manual")
        b["locked"]=False
        second=S.commit(self.pid,self.name,[b],1)
        self.assertEqual(second["render_key"],first["render_key"])
        self.assertFalse(second["blocks"][0]["locked"])
        b=second["blocks"][0]
        b.update(zh="早上好",translation_checked=True)
        b=S.commit(self.pid,self.name,[b],2)["blocks"][0]
        self.assertTrue(b["locked"])
        self.assertFalse(b["translation_checked"])
        b.update(ja="こんばんは",translation_checked=True)
        updated=S.commit(self.pid,self.name,[b],3)
        self.assertEqual(updated["status"],"待复核")
        self.assertFalse(updated["blocks"][0]["translation_checked"])
        b=updated["blocks"][0]
        b.update(zh="晚上好",locked=False,unlock=True)
        saved=S.commit(self.pid,self.name,[b],4)["blocks"][0]
        self.assertFalse(saved["locked"])
        self.assertNotIn("unlock",saved)

    def test_duplicate_order_copy_and_legacy_ambiguity(self):
        first=S.commit(self.pid,self.name,[self.block(0),self.block(1)],0)
        a,b=first["blocks"]
        self.assertNotEqual(a["block_id"],b["block_id"])
        a["translation_checked"]=True
        second=S.commit(self.pid,self.name,[b,a],1)
        self.assertEqual([x["block_id"] for x in second["blocks"]],[b["block_id"],a["block_id"]])
        self.assertEqual([x["translation_checked"] for x in second["blocks"]],[False,True])
        b,a=second["blocks"]
        b["zh"]="六十多岁的男性"
        third=S.commit(self.pid,self.name,[dict(a,bbox=[10,120,230,215]),a,b],2)
        copy,original,edited=third["blocks"]
        self.assertNotEqual(copy["block_id"],a["block_id"])
        self.assertFalse(copy["translation_checked"])
        self.assertTrue(original["translation_checked"])
        self.assertEqual(original["block_id"],a["block_id"])
        self.assertFalse(edited["translation_checked"])
        legacy=[dict(original) for _ in range(2)]
        for line in legacy:
            line.pop("block_id")
        saved=S.commit(self.pid,self.name,legacy,3)
        self.assertFalse(any(x["translation_checked"] for x in saved["blocks"]))
        self.assertEqual(len({x["block_id"] for x in saved["blocks"]}),2)

    def test_constraint_change_invalidates_confirmation(self):
        with patch.object(T,"base_terms",return_value={"学校":"学校"}):
            a=S.commit(self.pid,self.name,[self.block(0,"学校","学院")],0)["blocks"][0]
            a["translation_checked"]=True
            confirmed=S.commit(self.pid,self.name,[a],1)
        self.assertTrue(confirmed["blocks"][0]["translation_checked"])
        self.assertTrue(S.evaluate_page(deepcopy(confirmed),{"学校":"学校","昨日":"昨天"})["blocks"][0]["translation_checked"])
        self.assertFalse(S.evaluate_page(confirmed,{"学校":"校舍"})["blocks"][0]["translation_checked"])

    def test_legacy_is_read_only_until_saved_and_future_is_protected(self):
        path=S.state_path(self.pid,self.name)
        old=dict(width=520,height=600,status="已完成",warnings=[],revision=1,blocks=[self.block(0),self.block(1)])
        S.book.write_json(path,old)
        before=self.non_plan_files()
        first=S.read_page(self.pid,self.name)
        self.assertEqual(first,S.read_page(self.pid,self.name))
        self.assertEqual(first["source_digest"],hashlib.sha256(self.raw).hexdigest())
        self.assertNotEqual(first["blocks"][0]["block_id"],first["blocks"][1]["block_id"])
        self.assertTrue(all(b["locked"] and b["zh_source"]=="unknown" for b in first["blocks"]))
        self.request(action="refine")
        self.assertEqual(self.non_plan_files(),before)
        saved=S.commit(self.pid,self.name,first["blocks"],1)
        self.assertEqual(saved["schema_version"],2)
        self.assertTrue(all(b["block_id"].startswith("b_") for b in saved["blocks"]))
        saved["schema_version"]=99
        S.book.write_json(path,saved)
        before=self.non_plan_files()
        self.assertEqual(S.read_page(self.pid,self.name)["schema_version"],99)
        error=self.request("/api/save",409,name=self.name,revision=2,blocks=[],backend="median")
        self.assertIn("只能读取",error["error"])
        with self.assertRaises(S.ApiError):
            S.restore(self.pid,self.name,2,1)
        with self.assertRaises(S.ApiError):
            S.prune_project(self.pid,{self.name:2,"02.png":0})
        self.assertEqual(self.non_plan_files(),before)

    def test_generated_provenance_from_translation_entry(self):
        S.commit(self.pid,self.name,[self.block(0,"おはよう","")],0)
        opts=dict(backend="median",action="translate")
        with patch.object(T.OV.LocalModel,"chat",return_value=('{"0":"早安"}',0)):
            self.assertFalse(S.process(self.pid,[self.name],dict(opts,mode="openvino")))
        b=S.read_page(self.pid,self.name)["blocks"][0]
        self.assertEqual((b["zh_source"],b["locked"]),("local",False))
        with patch.object(T,"call_openai_compat",return_value=('{"0":"早上好"}',0)), \
                patch.object(T,"_load_env_keys"),patch.dict(T.os.environ,DEEPSEEK_API_KEY="test-only"):
            self.assertFalse(S.process(self.pid,[self.name],dict(opts,mode="hybrid")))
        translated=S.read_page(self.pid,self.name)["blocks"][0]
        self.assertEqual((translated["block_id"],translated["zh_source"],translated["locked"]),
                         (b["block_id"],"cloud",False))

    def test_plan_scope_reasons_context_snapshot_and_zero_io(self):
        blocks=[self.block(0,keep=True),self.block(1),self.block(2,"昨日","昨天"),
                self.block(3,"宮村さん","宫村医生"),self.block(4),self.block(5,"おはよう","早安"),
                self.block(6,review=["低置信度"]),self.block(7,zh=""),self.block(8)]
        mem=M.load(self.cfg,S.AI)
        mem["entries"]={"宮村さん":dict(kind="character",zh="宫村医生",auto=True),
                        "男性":dict(kind="term",zh="男性")}
        S.book.write_json(M.path(self.cfg),mem)
        first=S.commit(self.pid,self.name,blocks,0,translated={i:"local" for i in range(8)})
        first["blocks"][1]["translation_checked"]=True
        first["blocks"][3]["translation_checked"]=True
        page=S.commit(self.pid,self.name,first["blocks"],1)
        S.commit(self.pid,"02.png",[self.block(0,"他の頁","其他页")],0)
        S.AI["deepseek"]["endpoint"]="https://user:password@example.invalid:443/private?token=secret"
        before=self.non_plan_files()
        calls=[]
        for owner,method in [(T,"call_openai_compat"),(T,"translate_pages"),(T,"_load_env_keys"),
                             (T.OV.LocalModel,"start"),(T.OllamaManager,"ensure_running"),
                             (S,"lama"),(S.R,"render_page"),(S.P,"recognize"),(S.socket,"create_connection")]:
            calls.append(self.enterContext(patch.object(owner,method,side_effect=AssertionError(method))))
        local=self.request(action="refine",mode="openvino")
        self.assertEqual(len(local["target_pages"]),2)
        self.assertFalse(local["provider"]["is_cloud"])
        self.assertEqual(local["provider"]["max_calls"],1)
        row=local["target_pages"][0]
        self.assertEqual({s["reason"] for s in row["skipped"]},
                         {"keep","checked","clean","locked","empty_zh","ocr_unreviewed"})
        self.assertEqual(len(row["targets"]),1)
        target=row["targets"][0]
        self.assertEqual(target["block_id"],page["blocks"][4]["block_id"])
        self.assertEqual(target["locked_terms"],{"男性":"男性"})
        self.assertEqual([i["code"] for i in target["issues"]],["age_exact"])
        self.assertEqual([c["zh"] for c in target["context"]],["昨天","早安"])
        self.assertTrue(all("block_id" not in c for c in target["context"]))
        self.assertRegex(local["plan_id"],r"^p_[0-9a-f]+$")
        self.assertEqual(S.book.read_json(self.root/"plans"/(local["plan_id"]+".json")),local)
        self.assertLess(local["created_at"],local["expires_at"])
        self.assertEqual(self.request(action="refine",mode="openvino")["snapshot"],local["snapshot"])
        cloud=self.request(action="refine",name=self.name,mode="deepseek",include_locked=True)
        self.assertEqual(len(cloud["target_pages"]),1)
        self.assertEqual(cloud["provider"]["endpoint_host"],"example.invalid")
        self.assertTrue(cloud["provider"]["is_cloud"])
        self.assertNotIn("password",str(cloud))
        self.assertEqual(cloud["provider"]["max_calls"],2)
        S.AI["deepseek"]["model"]="changed"
        model_changed=self.request(action="refine",name=self.name,mode="deepseek",include_locked=True)
        self.assertNotEqual(model_changed["snapshot"],cloud["snapshot"])
        self.assertNotIn("其他页",str(cloud["provider"]["send_preview"]))
        limited=self.request(action="refine",mode="deepseek",include_locked=True,max_calls=1,context_each_side=0)
        self.assertEqual(limited["provider"]["max_calls"],1)
        self.assertEqual(limited["target_pages"][0]["targets"][0]["context"],[])
        self.assertIn("max_calls",[s["reason"] for s in limited["target_pages"][0]["skipped"]])
        self.assertNotEqual(local["snapshot"],limited["snapshot"])
        for scope in ({},{"name":self.name}):
            plan=self.request(action="rerender",backend="lama",**scope)
            self.assertEqual(plan["provider"]["max_calls"],0)
            self.assertTrue(plan["target_pages"][0]["selected"])
        self.assertEqual(before,self.non_plan_files())
        for fn in calls:
            fn.assert_not_called()

    def test_plan_invalidation_and_bad_requests(self):
        page=S.commit(self.pid,self.name,[self.block(0,locked=False)],0)
        plan=self.request(action="refine")
        S.commit(self.pid,self.name,page["blocks"],1)
        newer=self.request(action="refine")
        self.assertNotEqual(plan["snapshot"],newer["snapshot"])
        mem=M.load(self.cfg,S.AI)
        mem["pages"]=0
        S.book.write_json(M.path(self.cfg),mem)
        self.assertNotEqual(newer["snapshot"],self.request(action="refine")["snapshot"])
        self.request(action="refine",snapshot=newer["snapshot"],status=409)
        self.request(action="refine",name=self.name,revision=1,status=409)
        self.request("/api/save",409,name=self.name,revision=1,blocks=[],backend="median")
        self.request("/api/memory",409,revision="stale",memory=mem)
        for args in [dict(action="auto"),dict(action="refine",name="../escape"),
                     dict(action="refine",context_each_side=4),dict(action="refine",include_locked="true"),
                     dict(action="refine",max_calls=-1),dict(action="rerender",backend="wrong")]:
            self.request(status=400,**args)
        self.request(status=413,length=2**21+1)
        with S.LOCK:
            self.assertTrue(self.request(action="refine",status=423)["retryable"])
        with patch.object(S,"lama",side_effect=RuntimeError("不可用")):
            error=self.request("/api/save",503,name=self.name,revision=2,blocks=page["blocks"],backend="lama")
            self.assertTrue(error["retryable"])
            self.assertEqual(S.read_page(self.pid,self.name)["revision"],2)
        self.assertFalse(S.LOCK.locked())

    def test_rerender_key_damaged_or_missing_files(self):
        mask=self.root/"mask.png"
        Image.new("L",(520,600),0).save(mask)
        S.book.write_json(self.root/"detections"/(self.name+".json"),
                          dict(backend="mit",blocks=[],mask_raw_path=str(mask)))
        first=S.commit(self.pid,self.name,[self.block(0)],0)
        path=S.rendered(self.pid,self.name,first["revision"])
        def row():
            return self.request(action="rerender",name=self.name)["target_pages"][0]
        self.assertEqual(row()["skipped"],[{"reason":"render_up_to_date"}])
        self.assertEqual(self.request(action="rerender")["target_pages"][1]["skipped"],[{"reason":"unprocessed"}])
        Image.new("L",(520,600),255).save(mask)
        self.assertEqual(row()["reason"],"render_changed")
        path.write_bytes(b"broken")
        self.assertEqual(row()["reason"],"render_corrupt")
        path.unlink()
        self.assertEqual(row()["reason"],"render_missing")
        self.assertFalse(path.exists())

    def test_pure_plan_respects_order_and_does_not_mutate_inputs(self):
        page=S.commit(self.pid,self.name,[self.block(0,locked=False)],0)
        memory=M.load(self.cfg,S.AI)
        pages={self.name:page,"02.png":S.read_page(self.pid,"02.png")}
        saved=deepcopy((pages,memory))
        a=RP.build_plan(self.cfg,pages,memory,{},action="refine")
        b=RP.build_plan(self.cfg,dict(reversed(pages.items())),memory,{},action="refine")
        self.assertNotEqual(a["snapshot"],b["snapshot"])
        self.assertEqual((pages,memory),saved)

    def test_font_overlay_and_source_bytes_invalidate_render_key(self):
        font=self.root/"example.otf"
        overlay=self.root/"overlay.png"
        font.write_bytes(b"first font")
        overlay.write_bytes(b"first overlay")
        def key():
            return C.page_render_key({"font_body":str(font)},{"overlay_path":str(overlay)},
                                     [],{},"median","png","img")
        initial=key()
        font.write_bytes(b"new font")
        changed=key()
        self.assertNotEqual(initial,changed)
        overlay.write_bytes(b"new overlay")
        self.assertNotEqual(changed,key())
        S.commit(self.pid,self.name,[self.block(0)],0)
        Image.new("RGB",(520,600),"gray").save(self.root/"images"/self.name)
        plan=self.request(action="rerender",name=self.name)
        self.assertEqual(plan["target_pages"][0]["reason"],"render_changed")
