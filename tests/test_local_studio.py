import asyncio
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock, AsyncMock
from urllib.error import HTTPError
import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as S
from inpaint_mit import LamaInpaintEngine
import manga_layout as layout

T,C = S.T,S.C


class LocalStudio(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(S,"BASE",Path(temp.name)))
        self.enterContext(patch.object(S,"JOB",{}))
        self.pid = S.create("漫画")
        self.root = S.project(self.pid)
        self.name = "01.png"
        for n in (self.name, "02.png"):
            Image.new("RGB",(320,300),"white").save(self.root/"images"/n)
        self.b = dict(bbox=[80,40,230,250],ja="ドン",zh="砰！",fill="auto",
                      direction="horizontal",manual=False,prob=.35)
        self.opts = dict(action="translate",mode="openvino",backend="median",ocr="mit")

    def test_median_and_punctuation(self):
        for revision,manual in enumerate((True,False)):
            page=S.commit(self.pid,self.name,[dict(self.b,manual=manual)],revision)
            self.assertTrue(S.rendered(self.pid,self.name,page["revision"]).is_file())
        text="急诊入口：请进 杰克·斯派洛 例:甲"
        self.assertEqual(C.normalise_punctuation(text),text)

    def test_original_boxes_survive_mixed_edit(self):
        b = dict(self.b,bbox=[80.4,40.3,230.7,250.3],fg=[23,22,44],bg=[100,200,150],
                 lines=[dict(x=80,y=40,w=150,h=210)])
        S.book.write_json(self.root/"detections"/(self.name+".json"),
                          dict(backend="mit",blocks=[b],mask_raw_path="test-mask"))
        with patch.object(S.R,"render_page") as render:
            page=S.commit(self.pid,self.name,[b],0)
            key=page["blocks"][0]["ocr_id"]
            self.assertTrue(key)
            added=dict(self.b,bbox=[10,10,51,95],manual=True)
            page=S.commit(self.pid,self.name,[added,*page["blocks"]],1)
            rec=render.call_args.args[0]["_ocr_map"][self.name]
            self.assertEqual(rec["mask_raw_path"],"test-mask")
            self.assertEqual(rec["blocks"][1]["lines"],b["lines"])
            self.assertEqual(page["blocks"][1]["fg"],b["fg"])
            moved=dict(page["blocks"][1],bbox=[100,40,250,250],manual=True)
            data=S.commit(self.pid,self.name,[moved],2)["blocks"][0]
            self.assertEqual((data["ocr_id"],data["bg"]),(key,b["bg"]))

    def test_mixed_mask(self):
        engine=object.__new__(LamaInpaintEngine)
        engine._TextBlock=Mock()
        raw=np.zeros((300,320),np.uint8)
        raw[60:64,90:105]=255
        engine._load_mask_raw=Mock(return_value=raw)
        engine._dispatch_mask_refinement=AsyncMock(return_value=raw)
        engine._dispatch_inpainting=AsyncMock(return_value=np.zeros((300,320,3),np.uint8))
        engine.cfg=Mock()
        engine.device="cpu"
        asyncio.run(engine.inpaint_async(Image.new("RGB",(320,300)),[
            self.b,dict(manual=True,bbox=[10,10,40,70]),dict(manual=True,bbox=[309,290,320,300])]))
        mask=engine._dispatch_inpainting.call_args.args[2]
        self.assertEqual((mask[62,92],mask[35,34],mask[120,120]),(255,255,0))
        self.assertEqual(mask.shape,(300,320))
        self.assertEqual((mask[35,7],mask[35,6],mask[-1,-1],mask[0,0]),(255,0,255,0))
        self.assertEqual(engine._TextBlock.call_count,1)

    def test_single_manual_overrides_sfx_and_low_confidence(self):
        S.commit(self.pid,self.name,[dict(self.b,manual=True,zh="")],0,recognized=True)
        with patch.object(T,"is_likely_sfx",return_value=True) as sfx, patch.object(
                T.OV.LocalModel,"chat",return_value=('{"0":"轰隆！"}',0)),patch.object(T,"_load_env_keys") as keys:
            self.assertFalse(S.process(self.pid,[self.name],self.opts))
            sfx.assert_not_called()
            keys.assert_not_called()
        page=S.read_page(self.pid,self.name)
        self.assertEqual(page["status"],"已完成")
        self.assertEqual(page["blocks"][0]["zh"],"轰隆！")

    def test_batch_bad_json_continues_and_renders_once(self):
        def recognize(cfg,names,backend):
            S.book.save_ocr(cfg,{names[0]:dict(file=names[0],blocks=[dict(self.b,ja="こんにちは",zh="",prob=.95)])})
        with patch.object(S.P,"recognize",side_effect=recognize),patch.object(
                T.OV.LocalModel,"chat",side_effect=[("{}",0)]*7+[('{"0":"早上好"}',0)]),patch.object(
                S.R,"render_page",wraps=S.R.render_page) as render:
            errors=S.process(self.pid,[self.name,"02.png"],dict(self.opts,action="auto",batch=True))
            self.assertEqual(len(errors),1)
            self.assertEqual(render.call_count,2)
        self.assertEqual(S.read_page(self.pid,self.name)["blocks"][0]["ja"],"こんにちは")
        self.assertEqual(S.read_page(self.pid,"02.png")["blocks"][0]["zh"],"早上好")
        self.assertEqual(S.read_page(self.pid,"02.png")["revision"],1)

    def test_ollama_shared_across_pages(self):
        names=[self.name,"02.png"]
        for revision,mode in enumerate(("qwen_offline","hybrid")):
            with self.subTest(mode=mode),patch.object(T,"_load_env_keys"),patch.dict(
                    os.environ,DEEPSEEK_API_KEY=""), patch.object(T.OllamaManager,"from_config") as create:
                for name in names:
                    S.commit(self.pid,name,[dict(self.b,ja="こんにちは",zh="",prob=1)],revision*2)
                manager=create.return_value
                def chat(*args,**kwargs):
                    manager.close.assert_not_called()
                    return '{"0":"你好"}',0
                manager.chat.side_effect=chat
                self.assertFalse(S.process(self.pid,names,dict(self.opts,batch=True,mode=mode)))
                create.assert_called_once_with(S.AI["qwen_local"])
                self.assertEqual(manager.chat.call_count,2)
                manager.close.assert_called_once_with()

    def test_ollama_ownership_on_provider_failure(self):
        cfg=S.config(self.pid)
        S.book.save_ocr(cfg,{self.name:dict(file=self.name,blocks=[dict(self.b,ja="こんにちは",zh="")])})
        for borrowed in (True,False):
            manager=Mock()
            manager.ensure_running.return_value=False
            with patch.object(T.OllamaManager,"from_config",return_value=manager) as create:
                with self.assertRaises(T.ProviderError):
                    T.translate_pages(dict(cfg,_ollama=manager if borrowed else None),S.AI,[self.name],
                                      S.book.translation_path(cfg,"qwen_offline"),mode="qwen_offline")
                self.assertEqual(create.call_count,int(not borrowed))
                self.assertEqual(manager.close.call_count,int(not borrowed))

    def test_ocr_confidence_per_block_before_translation(self):
        warning="识别置信度较低"
        def recognize(cfg,names,backend):
            blocks=[dict(self.b,ja="こんにちは",zh="",prob=.54,review=["原有提示"]),
                    dict(self.b,bbox=[240,40,300,250],ja="こんばんは",zh="",prob=.55)]
            S.book.save_ocr(cfg,{names[0]:dict(file=names[0],blocks=blocks)})
        with patch.object(S.P,"recognize",side_effect=recognize),patch.object(
                T.OV.LocalModel,"chat",return_value=('{"0":"你好","1":"晚上好"}',0)):
            for name,action in ((self.name,"ocr"),("02.png","auto")):
                opts=dict(self.opts,action=action,batch=action=="auto")
                self.assertFalse(S.process(self.pid,[name],opts))
                page=S.read_page(self.pid,name)
                first,second=page["blocks"]
                self.assertEqual(first["review"],[warning,"原有提示"])
                self.assertNotIn(warning,second["review"])
                if action=="auto":
                    self.assertEqual(first["zh"],"你好")
                    self.assertEqual(page["status"],"待复核")
                    first["checked"]=True
                    self.assertEqual(S.commit(self.pid,name,page["blocks"],1)["status"],"已完成")

    def test_local_recovery(self):
        S.commit(self.pid,self.name,[dict(self.b,ja="プルルル",zh="")],0)
        with patch.object(T.OV.LocalModel,"chat",side_effect=[('{"0":"プルルル"}',0),("叮铃铃",0)]):
            self.assertFalse(S.process(self.pid,[self.name],self.opts))
        self.assertEqual(S.read_page(self.pid,self.name)["blocks"][0]["zh"],"叮铃铃")

    def test_http_retry_policy(self):
        def provider_call(fn):
            return T.translate_chunk_with_retries([dict(i=0,text="おはよう")],"日","中",{},[],fn)
        def error(code):
            return HTTPError("https://example.invalid",code,"err",{},None)
        for code in (401,402,403):
            fn=Mock(side_effect=error(code))
            with self.assertRaises(T.ProviderError):
                provider_call(fn)
            self.assertEqual(fn.call_count,1)
        with patch.object(T.time,"sleep") as wait:
            provider_call(Mock(side_effect=[error(429),error(503),('{"0":"你好"}',1)]))
            self.assertEqual([c.args[0] for c in wait.call_args_list],[1,2])

    def test_thumb_and_prune(self):
        path=self.root/"images"/self.name
        first=S.thumbnail(self.pid,path)
        with patch.object(Image,"open",side_effect=AssertionError):
            self.assertEqual(first,S.thumbnail(self.pid,path))
        S.commit(self.pid,self.name,[self.b],0)
        S.commit(self.pid,self.name,[self.b],1)
        with self.assertRaises(ValueError):
            S.prune_history(self.pid,self.name,1)
        self.assertEqual(S.prune_history(self.pid,self.name,2),1)
        self.assertTrue(S.rendered(self.pid,self.name,2).exists())
        self.assertTrue(path.exists())
        self.assertFalse(S.versions(self.pid,self.name,2))

    def request(self,path,data=None,status=200):
        body=json.dumps(data).encode() if data is not None else b""
        handler=object.__new__(S.Handler)
        handler.path=path
        handler.request_version="HTTP/1.1"
        handler.command="POST" if body else "GET"
        handler.requestline=f"{handler.command} {path} {handler.request_version}"
        handler.server=Mock(server_port=8765)
        handler.headers={"Host":"localhost:8765","Origin":"http://localhost:8765",
                         "Content-Length":str(len(body)),"X-Studio":"local"}
        handler.rfile,handler.wfile=io.BytesIO(body),io.BytesIO()
        handler.request_safe(bool(body))
        headers,response=handler.wfile.getvalue().split(b"\r\n\r\n",1)
        self.assertEqual(int(headers.split()[1]),status,response[:200])
        return headers,response

    def test_image_cache_and_exact_revision(self):
        image=f"/api/image?id={self.pid}&name={self.name}"
        S.commit(self.pid,self.name,[self.b],0)
        old=S.rendered(self.pid,self.name,1).read_bytes()
        S.commit(self.pid,self.name,[dict(self.b,zh="早上好")],1)
        self.assertNotEqual(old,S.rendered(self.pid,self.name,2).read_bytes())
        for suffix in ("","&thumb=1","&out=1&v=1","&out=1&v=2"):
            headers,body=self.request(image+suffix)
            self.assertIn(b"Cache-Control: private, max-age=3600",headers)
            if suffix=="&out=1&v=1":
                self.assertEqual(body,old)
        for path in ("/","/app.js","/style.css","/api/job",image+"&out=1",image+"&out=1&v=0"):
            self.assertIn(b"Cache-Control: no-store",self.request(path)[0])
        self.request(image+"&out=1&v=3",status=400)
        S.prune_history(self.pid,self.name,2)
        self.request(image+"&out=1&v=1",status=400)

    def test_memory_requires_real_model_and_python_paths(self):
        xml=self.root/"openvino_model.xml"
        settings=dict(model_dir=str(self.root),python=sys.executable)
        def local():
            return json.loads(self.request("/api/memory?id="+self.pid)[1])["local"]
        with patch.dict(S.AI,openvino=settings):
            self.assertFalse(local())
            xml.touch()
            self.assertTrue(local())
            settings["python"]=""
            self.assertFalse(local())
            settings["python"]=str(self.root/"missing.exe")
            self.assertFalse(local())

    def test_prune_project_snapshot_orphans_and_shared_directories(self):
        latest={self.name:3,"02.png":2,"03.png":1}
        Image.new("RGB",(320,300),"white").save(self.root/"images"/"03.png")
        for name,revision in latest.items():
            for i in range(revision):
                S.commit(self.pid,name,[self.b],i)
        (self.root/"history"/self.name/"1.json").unlink()
        S.rendered(self.pid,self.name,2).unlink()
        data=dict(id=self.pid,revisions=dict(latest,**{"03.png":0}))
        self.request("/api/prune-project",data,status=400)
        self.assertTrue(S.rendered(self.pid,self.name,1).is_file())
        data["revisions"]=latest
        self.assertEqual(json.loads(self.request("/api/prune-project",data)[1]),3)
        self.assertEqual(S.prune_project(self.pid,latest),0)
        self.assertFalse((self.root/"history"/self.name/"2.json").exists())
        self.assertFalse(S.rendered(self.pid,self.name,1).exists())
        for name,rev in latest.items():
            self.assertTrue(S.rendered(self.pid,name,rev).is_file())
            self.assertTrue((self.root/"images"/name).is_file())
            self.assertTrue((self.root/"history"/name/f"{rev}.json").is_file())
            self.assertFalse(S.versions(self.pid,name,rev))
        S.commit(self.pid,"03.png",[self.b],1)
        self.assertEqual(S.prune_history(self.pid,"03.png",2),1)
        self.assertFalse((self.root/"renders"/"1").exists())

    def test_fixed_size_and_compact_digits(self):
        with patch.object(C,"text_fit",wraps=C.text_fit) as fit:
            for size in (10,11,99):
                b=dict(self.b,manual=True,fixed_size=size,zh="今天你好吗")
                page=S.commit(self.pid,self.name,[b],{10:0,11:1,99:2}[size])
                self.assertEqual(fit.call_args.kwargs["minsize"],size)
            self.assertTrue(any("超出边界" in w for w in page["warnings"]))
        with patch.object(C,"compute_vertical_layout",wraps=C.compute_vertical_layout) as solve:
            C.compute_auto_box_font_size([0,0,100,200],"有120人","",direction="vertical")
            self.assertEqual(len(solve.call_args.args[0]),3)
        self.assertEqual(C.CJK_H2V["～"],"︴")

    def test_dark_and_edge(self):
        image=np.zeros((600,600),np.uint8)
        image[10:590,10:294]=image[10:590,306:590]=144
        bs=[dict(bbox=a) for a in [(34,50,80,130),(450,210,520,340)]]
        self.assertEqual(layout.reading_order(bs,image),list(reversed(bs)))
        image[:]=255
        image[120:142,110:122]=0
        b=dict(bbox=[85,85,165,180],lines=[dict(x=85,y=85,w=80,h=95)])
        image[100:104,174:177]=image[73:77,110:114]=0
        for vert in (True,False):
            with self.subTest(vert=vert):
                paper=layout.balloons(image,[dict(b,vert=vert,size=28)],222)[0]
                self.assertIsNone(paper["cid"])
                l,t,u,v=paper["roi"]
                cover=np.zeros_like(image,dtype=bool)
                cover[t:v,l:u]=paper["cover"]
                expected=np.zeros_like(cover)
                # At 28 px, allow 17 px for ruby, 5 px on the remaining edges.
                expected[85-(5 if vert else 17):185,80:165+(17 if vert else 5)]=True
                np.testing.assert_array_equal(cover,expected)

    def test_extra_review(self):
        self.assertTrue(S.M.review("60代の男性","60岁男性",{}))
        self.assertFalse(S.M.review("60代の男性","60多岁男性",{}))
        self.assertTrue(S.M.review("急いで","hurry up！",{}))
