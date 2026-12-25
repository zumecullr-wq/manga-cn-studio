"""Exercise the HTTP handlers, workers and real PNG history with offline model doubles."""
import io
import json
import os
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

if __package__:
    from . import test_revision_plan as fixtures
else:
    import test_revision_plan as fixtures

S, T, M = fixtures.S, fixtures.T, fixtures.M
GOOD = "六十多岁的男性"


class PlannedJobs(unittest.TestCase):
    block = fixtures.RevisionPlan.block

    def setUp(self):
        fixtures.RevisionPlan.setUp(self)
        self.enterContext(patch.object(S,"JOB",{"busy":False}))
        self.enterContext(patch.object(S,"RECENT_JOBS",{}))
        self.ov = self.enterContext(patch.object(T.OV,"LocalModel"))
        self.chat = self.ov.return_value.__enter__.return_value.chat
        self.chat.return_value = (json.dumps({"zh":GOOD}),1)
        self.keys = self.enterContext(patch.object(T,"_load_env_keys"))
        self.cloud = self.enterContext(patch.object(T,"call_openai_compat",return_value=(GOOD,1)))
        self.addCleanup(self.wait_idle)

    def wait_idle(self):
        self.assertTrue(S.LOCK.acquire(timeout=5),"worker did not release project lock")
        S.LOCK.release()

    def api(self,route,body=None,status=200):
        h = object.__new__(S.Handler)
        h.server = Mock(server_port=9999)
        h.request_version = "HTTP/1.1"
        h.command = "GET" if body is None else "POST"
        h.path = "/api/"+route
        h.requestline = f"{h.command} {h.path} HTTP/1.1"
        raw = json.dumps({"id":self.pid,**(body or {})}).encode()
        h.headers = {"Host":"127.0.0.1:9999","Origin":"http://127.0.0.1:9999","X-Studio":"local",
                     "Content-Length":str(len(raw))}
        h.rfile,h.wfile = io.BytesIO(raw),io.BytesIO()
        h.request_safe(body is not None)
        headers,out = h.wfile.getvalue().split(b"\r\n\r\n",1)
        result = json.loads(out)
        self.assertEqual(int(headers.split()[1]),status,str(result)[:350])
        return result

    def seed(self,count=1,name=None,blocks=None):
        blocks = blocks or [self.block(i) for i in range(count)]
        return S.commit(self.pid,name or self.name,blocks,0,translated=dict.fromkeys(range(len(blocks)),"local"))

    def preview(self,action="refine",request_id="run",**opts):
        if action=="refine":
            opts.setdefault("mode","openvino")
        p = self.api("plan",dict(action=action,**opts))
        return p,dict(action=action,plan_id=p["plan_id"],snapshot=p["snapshot"],request_id=request_id)

    def finish(self,q):
        j = self.api("run",q,202)["job_id"]
        self.wait_idle()
        job = self.api("job?job_id="+j)
        self.assertFalse(job["busy"])
        self.assertEqual(job["job_id"],j)
        return job

    def candidates(self,j,extra=""):
        return self.api(f"candidates?id={self.pid}&job_id={j}"+extra)["candidates"]

    def selection(self,j,*items):
        return dict(job_id=j,name=self.name,revision=1,candidate_ids=[c["candidate_id"] for c in items],
                    request_id="apply")

    def test_partial_apply_replay_one_render_and_restore(self):
        orig = self.seed(3)
        png = S.rendered(self.pid,self.name,1).read_bytes()
        before = fixtures.RevisionPlan.non_plan_files(self)
        _,q = self.preview()
        job = self.finish(q)
        j = job["job_id"]
        self.assertEqual((job["done"],job["calls"],job["failed"]),(3,3,0),job)
        replay = self.api("run",q,202)
        self.assertEqual((replay["job_id"],replay["status"]),(j,"done"))
        self.assertEqual(self.chat.call_count,3)
        self.keys.assert_not_called()
        after = fixtures.RevisionPlan.non_plan_files(self)
        self.assertEqual(before,{p:v for p,v in after.items() if p.parts[0] not in ("requests","candidates")})
        items = self.candidates(j,"&name=01.png")
        self.assertEqual(self.candidates(j,"&name=02.png"),[])
        self.assertEqual([c["status"] for c in items],["improved"]*3)
        req = self.selection(j,items[0],items[2])
        self.api("apply",dict(req,name="02.png"),409)
        self.api("apply",dict(req,revision=0),409)
        with patch.object(S.R,"render_page",wraps=S.R.render_page) as render:
            page = self.api("apply",req)
            self.assertEqual(self.api("apply",req),page)
            render.assert_called_once()
        self.assertEqual(page["revision"],2)
        a,b,c = page["blocks"]
        self.assertEqual([a["zh"],b["zh"],c["zh"]],[GOOD,"60岁男性",GOOD])
        self.assertEqual(b,orig["blocks"][1])
        self.assertEqual(a["zh_source"],"local")
        self.assertFalse(a["locked"] or a["translation_checked"])
        self.assertEqual([c["decision"] for c in self.candidates(j)],["accepted","rejected","accepted"])
        self.api("apply",dict(req,candidate_ids=[]),409)
        restored = S.restore(self.pid,self.name,2,1)
        self.assertEqual(orig["blocks"],restored["blocks"])
        self.assertEqual(S.rendered(self.pid,self.name,3).read_bytes(),png)

    def test_rejected_candidates_do_not_change_page_memory_or_context(self):
        bad = ["六十年代的男性","六十大岁","He is a man.","","真的"*60]
        orig = self.seed(len(bad))
        self.assertTrue(orig["blocks"][0]["translation_review"])
        memory = M.load(self.cfg,S.AI)
        def previous():
            return S.prior_lines(self.pid,S.book.pages(self.cfg),1,memory)
        old = previous()
        self.chat.side_effect = [(line,1) for line in bad]
        j = self.finish(self.preview()[1])["job_id"]
        items = self.candidates(j)
        self.assertEqual([c["status"] for c in items],["rejected"]*len(bad))
        self.api("apply",self.selection(j,items[0]),409)
        with patch.object(S.R,"render_page") as render:
            self.assertEqual(self.api("apply",self.selection(j)),orig)
            render.assert_not_called()
        self.assertEqual(S.read_page(self.pid,self.name),orig)
        self.assertEqual(previous(),old)
        self.assertEqual(M.load(self.cfg,S.AI),memory)
        self.assertTrue(all(c["decision"]=="rejected" for c in self.candidates(j)))

    def test_cloud_bound_confirmation_and_exact_preview(self):
        self.seed(blocks=[self.block(0,"昨日","昨天"),self.block(1),self.block(2)])
        self.seed(name="02.png",blocks=[self.block(0,"秘密","秘密")])
        p,q = self.preview(mode="deepseek",max_calls=1)
        confirm = dict(plan_id=q["plan_id"],snapshot=q["snapshot"],confirmed=True,
                       endpoint_host=p["provider"]["endpoint_host"],max_calls=1)
        self.api("run",q,400)
        self.api("run",dict(q,cloud_confirm=dict(confirm,confirmed=1)),400)
        for key,value in dict(plan_id="other",snapshot="other",endpoint_host="other",max_calls=2).items():
            self.api("run",dict(q,cloud_confirm={**confirm,key:value}),409)
        q["cloud_confirm"] = confirm
        self.api("run",dict(q,snapshot="other"),409)
        self.api("run",dict(q,max_calls=2),409)
        self.cloud.assert_not_called()
        self.keys.assert_not_called()
        with patch.dict(os.environ,DEEPSEEK_API_KEY="test-only"):
            job = self.finish(q)
            self.api("run",q,202)
        self.assertEqual(job["calls"],1,job)
        self.cloud.assert_called_once()
        payload = json.loads(self.cloud.call_args.args[4])
        self.assertEqual([payload],p["provider"]["send_preview"])
        self.assertEqual(payload["ja"],"60代の男性")
        self.assertEqual([line["ja"] for line in payload["context"]],["昨日"])
        self.assertNotIn("60岁男性",str(payload))
        self.assertNotIn("秘密",str(payload))
        j = job["job_id"]
        selected = self.candidates(j)
        page = self.api("apply",self.selection(j,*selected))
        self.assertEqual(page["blocks"][1]["zh_source"],"cloud")

    def test_stale_expired_malformed_and_changed_inputs(self):
        orig = self.seed()
        p,q = self.preview()
        self.api("plan",dict(action="refine",mode="hybrid"),400)
        self.api("run",dict(q,plan_id="../plans/"+q["plan_id"]),400)
        self.api("run",dict(q,request_id=""),400)
        path = self.root/"plans"/(p["plan_id"]+".json")
        S.book.write_json(path,dict(p,expires_at="2000-01-01T00:00:00+00:00"))
        self.api("run",q,409)
        _,q = self.preview()
        self.assertFalse(path.exists())
        state = S.state_path(self.pid,self.name)
        S.book.write_json(state,dict(orig,revision=2))
        self.api("run",q,409)
        self.chat.assert_not_called()
        S.book.write_json(state,orig)
        j = self.finish(q)["job_id"]
        req = self.selection(j,*self.candidates(j))
        for change in (dict(locked=True),dict(ja="別"),dict(zh="改动"),dict(block_id="b_"+"a"*24)):
            S.book.write_json(state,dict(orig,blocks=[dict(orig["blocks"][0],**change)]))
            self.api("apply",req,409)
        self.assertFalse(S.rendered(self.pid,self.name,2).exists())

    def test_cancel_during_call_and_replay_while_busy(self):
        self.seed(3)
        entered,release = threading.Event(),threading.Event()
        def chat(*args,**kwargs):
            entered.set()
            release.wait(4)
            return GOOD,1
        self.chat.side_effect = chat
        _,q = self.preview()
        j = self.api("run",q,202)["job_id"]
        try:
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.api("run",q,202)["job_id"],j)
            self.api("cancel",{"job_id":"wrong"},409)
            self.api("cancel",{"job_id":j})
        finally:
            release.set()
        self.wait_idle()
        job = self.api("job?job_id="+j)
        self.assertTrue(job["cancelled"])
        self.assertEqual(job["calls"],1)
        self.chat.assert_called_once()
        self.assertEqual(len(self.candidates(j)),1)

    def test_simultaneous_retries_and_export_exclusion(self):
        self.seed()
        self.seed(name="02.png",blocks=[self.block(0,"昨日","昨天")])
        _,q = self.preview()
        with ThreadPoolExecutor(max_workers=3) as pool:
            starts = list(pool.map(lambda _: self.api("run",q,202),range(3)))
        self.wait_idle()
        self.assertEqual(len({r["job_id"] for r in starts}),1)
        self.chat.assert_called_once()
        j = starts[0]["job_id"]
        req = self.selection(j,*self.candidates(j))
        other = S.create("独立书籍")
        self.api("apply",dict(req,id=other),409)
        self.api(f"candidates?id={other}&job_id={j}",status=409)
        stream = io.BytesIO()
        S.write_export(self.pid,stream)
        with zipfile.ZipFile(stream) as archive:
            self.assertEqual(set(archive.namelist()),{"02.png","manifest.json"})
            self.assertNotIn(GOOD,archive.read("manifest.json").decode())
        with ThreadPoolExecutor(max_workers=3) as pool:
            pages = list(pool.map(lambda _: self.api("apply",req),range(3)))
        self.assertEqual([p["revision"] for p in pages],[2,2,2])
        self.assertEqual(S.read_page(self.pid,self.name)["revision"],2)

    def test_no_retry_no_fallback_and_manager_reused_across_pages(self):
        self.seed()
        self.seed(name="02.png")
        with patch.object(T.OllamaManager,"from_config") as factory:
            manager = factory.return_value
            manager.chat.side_effect = [TimeoutError("unavailable"),(GOOD,1)]
            job = self.finish(self.preview(mode="qwen_offline")[1])
            factory.assert_called_once()
            manager.close.assert_called_once()
            self.assertEqual(manager.chat.call_count,2)
        self.assertEqual((job["calls"],job["failed"],job["done"]),(2,1,1))
        self.assertEqual([c["status"] for c in self.candidates(job["job_id"])],["error","improved"])
        self.finish(self.preview(request_id="again")[1])
        self.ov.assert_called_once()
        self.assertEqual(self.api("job?job_id="+job["job_id"]),job)
        self.cloud.assert_not_called()
        self.keys.assert_not_called()

    def test_rerender_changed_only_no_model_or_network_and_lama_unavailable(self):
        first = self.seed()
        second = self.seed(name="02.png")
        S.rendered(self.pid,self.name,1).unlink()
        with patch.object(S.P,"recognize") as ocr,patch.object(T,"translate_pages") as translate, \
                patch.object(T,"propose_lines") as propose,patch("socket.create_connection") as connect:
            plan,q = self.preview("rerender",backend="median")
            self.assertEqual([p["selected"] for p in plan["target_pages"]],[True,False])
            job = self.finish(q)
            self.assertEqual((job["done"],job["skipped"],job["calls"]),(1,1,0),job)
            self.api("run",q,202)
            with patch.object(S,"lama",return_value=None):
                failed = self.finish(self.preview("rerender",request_id="lama",backend="lama")[1])
            self.assertEqual((failed["stage"],failed["status"],failed["failed"]),("failed",503,1))
            for mock in [ocr,translate,propose,connect,self.keys,self.cloud,self.ov]:
                mock.assert_not_called()
        current = S.read_page(self.pid,self.name)
        self.assertEqual((current["revision"],current["backend"]),(2,"median"))
        self.assertEqual(current["blocks"],first["blocks"])
        self.assertEqual(S.read_page(self.pid,"02.png"),second)
        self.assertTrue(S.rendered(self.pid,self.name,2).is_file())

    def test_lama_deferred_load_failure_and_no_silent_fallback(self):
        orig = self.seed()
        _,q = self.preview("rerender",backend="lama")
        with patch.object(S,"lama") as factory:
            factory.return_value.inpaint.side_effect = FileNotFoundError("missing local model")
            job = self.finish(q)
            factory.return_value.inpaint.assert_called_once()
        self.assertEqual((job["stage"],job["status"],job["done"]),("failed",503,0))
        self.assertEqual(S.read_page(self.pid,self.name),orig)
        self.assertFalse(S.rendered(self.pid,self.name,2).exists())

    def test_rerender_cancel_retains_first_page(self):
        self.seed()
        self.seed(name="02.png")
        for name in [self.name,"02.png"]:
            S.rendered(self.pid,name,1).unlink()
        commit = S.commit
        def stop_after_first(*args,**kw):
            result = commit(*args,**kw)
            self.api("cancel",dict(job_id=S.JOB["job_id"]))
            return result
        with patch.object(S,"commit",side_effect=stop_after_first):
            job = self.finish(self.preview("rerender")[1])
        self.assertTrue(job["cancelled"])
        self.assertEqual(job["done"],1)
        self.assertEqual([S.read_page(self.pid,n)["revision"] for n in (self.name,"02.png")],[2,1])

    def test_legacy_runs_remain_200_without_plan(self):
        with patch.object(S,"process",return_value=[]) as process:
            for action in ("auto","ocr","translate"):
                self.assertEqual(self.api("run",dict(action=action,name=self.name)),{"ok":True})
                self.wait_idle()
                job = self.api("job")
                self.assertEqual(job["action"],action)
                self.assertTrue({"busy","number","current","total","errors","elapsed_ms"}<=job.keys())
            self.assertEqual(process.call_count,3)

    def test_unproven_rewrite_needs_review_and_budget_limits_real_calls(self):
        self.seed(blocks=[self.block(i,"ここに来ない","他会来这里") for i in range(3)])
        plan,_ = self.preview()
        targets = plan["target_pages"][0]["targets"]
        self.assertEqual(len(targets),3)
        model = Mock()
        model.chat.side_effect = [("他会来的",1),("他不会来",1)]
        result = T.propose_lines(dict(self.cfg,_ov=model),S.AI,targets,mode="openvino",
                                 style="自然口语",memory_entries={},base_terms={},max_calls=2)
        self.assertEqual([c["status"] for c in result],["needs_review","improved"])
        self.assertEqual(model.chat.call_count,2)
        model.close.assert_not_called()
        self.assertTrue({"candidate_id","block_id","index","ja","old_zh","candidate_zh","old_issues",
                         "new_issues","status","reason","source","elapsed_ms"}<=result[0].keys())
