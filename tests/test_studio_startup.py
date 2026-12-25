"""Real loopback and workspace locking. No browser or external service required."""
from contextlib import chdir, contextmanager, redirect_stdout
import errno
from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import studio as S


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.shutdown()
        thread.join(2)


class FrontendAssets(unittest.TestCase):
    def test_modules_served_only_from_whitelist_and_packaged(self):
        import build_portable as build
        modules = {f.name for f in (ROOT/"web").glob("*.js")}
        self.assertEqual(modules,{"api.js","canvas.js","editor.js","modals.js","app.js"})
        self.assertEqual(set(S.WEB_MODULES),modules)
        assets = runpy.run_path(str(ROOT/"portable"/"launch.py"))["ASSETS"]
        for manifest in (assets,build.WEB_FILES):
            self.assertTrue({"web/"+name for name in modules}<=set(manifest))
        with S.LocalServer(("127.0.0.1",0),S.Handler) as server,serving(server):
            for path in ["/",*["/"+n for n in sorted(modules)],"/../studio.py","/%2e%2e/launch.py",
                         "/web/app.js","/unknown.js","/api.js/../editor.js","/ai/config.json"]:
                with self.subTest(path=path):
                    conn = HTTPConnection("127.0.0.1",server.server_port,timeout=3)
                    try:
                        conn.request("GET",path)
                        res = conn.getresponse()
                        body = res.read()
                        if path!="/" and path[1:] not in modules:
                            self.assertEqual(res.status,404)
                            continue
                        self.assertEqual(res.status,200)
                        self.assertIn("default-src 'self'",res.getheader("Content-Security-Policy"))
                        self.assertEqual(res.getheader("X-Content-Type-Options"),"nosniff")
                        if path=="/":
                            self.assertIn(b'<script type="module" src="/app.js"></script>',body)
                        else:
                            self.assertEqual(res.getheader("Content-Type"),"text/javascript; charset=utf-8")
                            self.assertEqual(body,(ROOT/"web"/path[1:]).read_bytes())
                    finally:
                        conn.close()


class PortSelection(unittest.TestCase):
    def test_explicit_8865_and_cli_precedence(self):
        # This port may belong to another application on the test machine.
        with patch.object(S,"LocalServer") as factory:
            self.assertIs(S.open_server(S.Handler,"8865",{"MANGA_CN_PORT":"bad"}),factory.return_value)
            factory.assert_called_once_with(("127.0.0.1",8865),S.Handler)
            factory.side_effect=OSError(errno.EADDRINUSE,"busy")
            for cli,env in [(8865,{}),(None,{"MANGA_CN_PORT":"8865"})]:
                factory.reset_mock()
                with self.assertRaisesRegex(RuntimeError,"8865.*占用"):
                    S.open_server(S.Handler,cli,env)
                factory.assert_called_once_with(("127.0.0.1",8865),S.Handler)

    def test_auto_binding_and_system_port_retry(self):
        self.assertFalse(S.LocalServer.allow_reuse_address)
        self.assertFalse(S.LocalServer.allow_reuse_port)
        bad,good=Mock(server_port=8865),Mock(server_port=49001)
        busy=[OSError(code,"busy") for code in (10048,10013,errno.EACCES,errno.EADDRINUSE)]*4
        with patch.object(S,"LocalServer",side_effect=[*busy,bad,good]) as factory:
            self.assertIs(S.open_server(S.Handler,env={}),good)
            self.assertEqual([c.args[0][1] for c in factory.call_args_list],[*range(8765,8781),0,0])
            bad.server_close.assert_called_once_with()
        with patch.object(S,"LocalServer",side_effect=OSError(errno.EMFILE,"too many")) as factory:
            with self.assertRaisesRegex(OSError,"too many"):
                S.open_server(S.Handler,env={})
            self.assertEqual(factory.call_count,1)

    def test_occupied_default_advances_one_port(self):
        with patch.object(S,"LocalServer",side_effect=[OSError(errno.EADDRINUSE,"busy"),
                                                      Mock(server_port=8766)]) as factory:
            self.assertEqual(S.open_server(S.Handler,env={}).server_port,8766)
            self.assertEqual([c.args[0][1] for c in factory.call_args_list],[8765,8766])

    def test_port_validation(self):
        for value in (0, -1, 65536, "", "abc", "1.5", True):
            for arg,env in [(value,{}),(None,{"MANGA_CN_PORT":str(value)})]:
                with self.subTest(value=value), self.assertRaisesRegex(ValueError,"1–65535"):
                    S.open_server(S.Handler,arg,env)
        for valid in (1,65535):
            self.assertEqual(S.requested_port(None,{"MANGA_CN_PORT":str(valid)}),valid)

    def test_real_exclusive_binding(self):
        with S.LocalServer(("127.0.0.1",0),S.Handler) as first:
            if os.name=="nt":
                self.assertTrue(first.socket.getsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE))
            with self.assertRaisesRegex(RuntimeError,"占用"):
                S.open_server(S.Handler,first.server_port,{})


class WorkspaceStartup(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory()))/"一号 工作区"
        self.enterContext(patch.object(S,"BASE",self.base))
        self.seed=self.enterContext(patch.object(S,"seed"))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("MANGA_CN_PORT",None)

    def child(self,*args,env_port=None):
        env=dict(os.environ)
        if env_port is not None:
            env["MANGA_CN_PORT"]=env_port
        script=("import sys,studio as s; s.BASE=s.Path(sys.argv.pop(1)); "
                "s.seed=lambda:sys.exit('unexpected seed'); s.main()")
        return subprocess.run([sys.executable,"-B","-X","utf8","-c",script,str(self.base),
                               "--no-browser",*args],cwd=ROOT,env=env,timeout=12,
                              capture_output=True,encoding="utf8")

    def test_second_process_reuses_verified_instance(self):
        with S.workspace_server() as (server,port), serving(server):
            result=self.child()
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn("工作台已在运行",result.stdout)
            self.assertIn(f"http://127.0.0.1:{port}/",result.stdout)
            other=port%65535+1
            with self.assertRaisesRegex(RuntimeError,"重复打开"):
                S.serve(other,True)
            with patch.dict(os.environ,MANGA_CN_PORT=str(other)), self.assertRaisesRegex(RuntimeError,"重复打开"):
                S.serve(None,True)
            with redirect_stdout(io.StringIO()),patch.object(S.webbrowser,"open") as browser:
                S.serve(port,True)
                browser.assert_not_called()
            self.seed.assert_called_once_with()

    def test_portable_entry_uses_shared_server_after_isolation_check(self):
        launcher=ROOT/"portable"/"launch.py"
        entry=runpy.run_path(str(launcher if launcher.is_file() else ROOT/"launch.py"))
        runtime=self.base/"runtime"
        runtime.mkdir(parents=True)
        for name in entry["ASSETS"]:
            asset=self.base/name
            asset.parent.mkdir(parents=True,exist_ok=True)
            asset.touch()
        fake_sys=Mock(executable=str(runtime/"python.exe"),path=[str(self.base)])
        fake_sys.flags.isolated=False
        main=entry["main"]
        with patch.dict(main.__globals__,ROOT=self.base,RUNTIME=runtime,sys=fake_sys), \
                patch.object(S,"serve") as serve,patch.object(sys,"argv",["launch.py","--port","8865","--no-browser"]), \
                chdir(self.base.parent):
            with self.assertRaisesRegex(RuntimeError,"启动"):
                main()
            serve.assert_not_called()
            fake_sys.flags.isolated=True
            main()
            serve.assert_called_once_with("8865",True)

    def test_lock_published_only_after_seed(self):
        def during_seed():
            with self.assertRaisesRegex(RuntimeError,"无法验证"):
                S.serve(no_browser=True)
        self.seed.side_effect=during_seed
        with S.workspace_server() as (server,port):
            self.assertEqual(server.server_port,port)
        self.seed.assert_called_once_with()

    def test_cli_exit_codes_for_invalid_or_busy_ports(self):
        with S.LocalServer(("127.0.0.1",0),S.Handler) as occupied:
            for cli,value,reason in [(True,"0","端口无效"),(False,"bad","端口无效"),
                                     (True,str(occupied.server_port),"占用"),
                                     (False,str(occupied.server_port),"占用")]:
                with self.subTest(cli=cli,value=value):
                    result=self.child("--port",value) if cli else self.child(env_port=value)
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn(reason,result.stderr)

    def test_health_and_origin_checks_use_actual_port(self):
        with S.workspace_server() as (server,port),serving(server):
            def request(method,host,**extra):
                c=HTTPConnection("127.0.0.1",port,timeout=2)
                try:
                    c.request(method,"/api/health",headers={"Host":host,**extra})
                    response=c.getresponse()
                    return response.status,response.read()
                finally:
                    c.close()
            for host in (f"localhost:{port}",f"127.0.0.1:{port}"):
                status,body=request("GET",host)
                self.assertEqual(status,200)
                self.assertEqual(json.loads(body),{"ok":True,"workspace":server.workspace_id})
                self.assertEqual(request("POST",host,Origin="http://"+host)[0],403)
                self.assertEqual(request("POST",host,Origin="http://other",**{"X-Studio":"local"})[0],403)
            self.assertEqual(request("GET","localhost:0")[0],403)

    def test_locked_stale_or_swapped_record_never_opens_url(self):
        self.base.mkdir()
        with S.LocalServer(("127.0.0.1",0),S.Handler) as foreign,serving(foreign):
            wrong=json.dumps({"port":foreign.server_port,"workspace":"0"*32}).encode()
            for metadata in (wrong,b"8765",b"",b"{}"):
                with (self.base/".studio.lock").open("w+b",buffering=0) as lock:
                    lock.write(b"\x00"+metadata)
                    self.assertTrue(S._try_lock(lock))
                    with self.assertRaisesRegex(RuntimeError,"无法验证"):
                        S.serve(no_browser=True)
        self.seed.assert_not_called()
        # A closed handle no longer owns the lock. Restart must replace stale data.
        with S.workspace_server() as (server,port):
            self.assertIsNotNone(server)
        self.seed.assert_called_once_with()

    def test_parallel_workspaces_and_restart_after_seed_failure(self):
        self.seed.side_effect=RuntimeError("seed failed")
        with self.assertRaisesRegex(RuntimeError,"seed failed"),S.workspace_server():
            pass
        self.seed.side_effect=None
        with S.workspace_server() as (first,p1),serving(first):
            with patch.object(S,"BASE",self.base.parent/"第二本"),S.workspace_server() as (second,p2),serving(second):
                self.assertNotEqual(p1,p2)
                self.assertNotEqual(first.workspace_id,second.workspace_id)
                with S.workspace_server() as (another,port):
                    self.assertIsNone(another)
                    self.assertEqual(port,p2)
