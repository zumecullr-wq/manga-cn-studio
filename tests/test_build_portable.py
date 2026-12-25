"""Portable build regression tests. All inputs, including the 'runtime', are tiny fakes."""
from contextlib import chdir, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import build_portable as B
import prepare_assets


class PortableBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.tmp/"模拟 构建"
        self.enterContext(patch.object(B,"ROOT",self.root))
        self.enterContext(patch.object(B,"RELEASE",self.root/"dist"/B.RELEASE.name))
        self.enterContext(patch.object(prepare_assets,"ROOT",self.root))
        self.enterContext(redirect_stdout(io.StringIO()))
        for folder in (*B.APP_DIRS,"portable"):
            (self.root/folder).mkdir(parents=True)
        for name in B.APP_FILES:
            (self.root/name).write_bytes(b"public")
        for name in B.WEB_FILES:
            (self.root/name).write_bytes(b"web fixture")
        for name in B.LAUNCH_FILES:
            (self.root/"portable"/name).write_bytes(b"test")
        engine=self.root/"portable"/"engine-source.zip"
        with zipfile.ZipFile(engine,"w") as z:
            z.writestr("manga_translator/__init__.py",b"# fake")
        (self.root/"portable"/"assets.json").write_text(json.dumps({
            "assets":{},"engine":hashlib.sha256(engine.read_bytes()).hexdigest()}),encoding="utf8")
        self.base=self.tmp/"python"
        self.crt=self.tmp/"crt"
        self.venv=self.tmp/"venv"
        self.packages=self.venv/"Lib"/"site-packages"
        self.enterContext(patch.object(B,"sys",SimpleNamespace(
            platform="win32",version_info=(3,12),base_prefix=str(self.base),prefix=str(self.venv))))
        self.enterContext(patch.object(B.platform,"machine",return_value="AMD64"))
        for directory,files in [(self.base,B.RUNTIME_FILES),(self.crt,B.CRT_FILES),
                                (self.base,["DLLs/a.dll","Lib/testlib.py"]),
                                (self.packages,["torch/__init__.py","cv2/data/haarcascade.xml",
                                                "example/data/config.json","cv2/.env.secret"])]:
            for name in files:
                path=directory/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b"stub")

    def test_cli_filters_app_but_keeps_package_resources(self):
        for name in ["ai/config.json","ai/GLOSSARY.json","ai/.env","web/.ENV.dev","tools/out.BAK",
                     "tools/__pycache__/any.pyc","tests/a.log","workspace/book1/a.png","data/ocr.jsonl",
                     "thumbs/a.jpg","comparison/1.png","verification/result.txt","tmp/token.txt",
                     "dist/old.zip",".env",".env.local","ai/workspace/demo/secret","docs/data/key"]:
            path=self.root/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b"PRIVATE_MARKER")
        for name in ["ai/local_openvino.py","web/app.js","tools/translation_memory.py","tests/test_studio_web.cjs"]:
            (self.root/name).touch()
        args=["build_portable.py","--runtime",str(self.crt),"--release","--variant","pdfium",
              "--out","nested/out/轻量.zip"]
        with chdir(self.tmp),patch.object(sys,"argv",args):
            B.main()
        target=self.root/"nested/out/轻量.zip"
        self.assertTrue(B.cache_path("pdfium").is_file())
        self.assertFalse(B.cache_path().exists())
        with zipfile.ZipFile(target) as z:
            self.assertEqual(z.read("Manga-CN/runtime/pkgs/cv2/data/haarcascade.xml"),b"stub")
            self.assertEqual(z.read("Manga-CN/runtime/pkgs/example/data/config.json"),b"stub")
            self.assertIn("Manga-CN/.env.example",z.namelist())
            self.assertNotIn("Manga-CN/runtime/pkgs/cv2/.env.secret",z.namelist())
            for name in ["ai/local_openvino.py",*B.WEB_FILES,"tools/translation_memory.py","tests/test_studio_web.cjs"]:
                self.assertIn("Manga-CN/"+name,z.namelist())
            self.assertFalse(any(b"PRIVATE_MARKER" in z.read(info) for info in z.infolist()))
            report=B.audit_zip(target)
            self.assertEqual(report["files"],len(z.filelist))
            self.assertEqual(report["uncompressed_bytes"],sum(i.file_size for i in z.infolist()))
            self.assertEqual(report["zip_bytes"],target.stat().st_size)
            self.assertEqual(report["sha256"],hashlib.sha256(target.read_bytes()).hexdigest())

    def test_incomplete_module_set_prevents_release(self):
        B.build_runtime(self.crt)
        (self.root/"web/canvas.js").unlink()
        with self.assertRaisesRegex(RuntimeError,"canvas.js"):
            B.release()
        self.assertFalse(B.RELEASE.exists())

    def test_default_output_and_reusable_cache(self):
        B.build_runtime(self.crt)
        self.assertEqual(B.release(), (self.root/"dist/Manga-CN-Studio-Win64.zip").resolve())
        self.assertTrue(B.release("dist/another.zip").is_file())

    def test_forbidden_output_before_runtime_or_preparation(self):
        paths=[B.cache_path(),B.cache_path("pdfium"),"dist/portable-runtime.zip","../escape.zip",
               *(d+"/result.zip" for d in (*B.APP_DIRS,"portable"))]
        for path in paths:
            with self.subTest(path=path),self.assertRaises(ValueError):
                B.release(path)
        for invalid in ("../bad","",r"a\b","a/b","c:other"):
            with self.assertRaises(ValueError):
                B.cache_path(invalid)
        with patch.object(B,"build_runtime") as build,patch.object(
                sys,"argv",["build","--release","--runtime",str(self.crt),"--out","tools/x.zip"]):
            with self.assertRaises(ValueError):
                B.main()
            build.assert_not_called()

    def test_variant_mismatch_missing_signature_and_lock_change(self):
        cache=B.build_runtime(self.crt)
        with zipfile.ZipFile(cache) as z:
            self.assertEqual(json.loads(z.comment),B.runtime_signature("standard"))
        B.cache_path("pdfium").write_bytes(cache.read_bytes())
        with self.assertRaisesRegex(RuntimeError,"签名"):
            B.release(variant="pdfium")
        (self.root/"requirements-tested.txt").write_bytes(b"new lock")
        with self.assertRaisesRegex(RuntimeError,"签名"):
            B.release()
        with zipfile.ZipFile(cache,"a") as z:
            z.comment=b""
        with self.assertRaisesRegex(RuntimeError,"签名"):
            B.release()
        self.assertFalse(B.RELEASE.exists())

    def test_reparse_points_and_symlinks_rejected(self):
        for mode,attrs in [(stat.S_IFLNK,0),(stat.S_IFDIR,stat.FILE_ATTRIBUTE_REPARSE_POINT)]:
            info=SimpleNamespace(st_mode=mode,st_file_attributes=attrs)
            with patch.object(Path,"lstat",return_value=info),self.assertRaisesRegex(ValueError,"链接"):
                B._check_link(self.root/"tools")
        for attrs in (stat.S_IFLNK << 16,stat.FILE_ATTRIBUTE_REPARSE_POINT):
            archive=self.tmp/"link.zip"
            with zipfile.ZipFile(archive,"w") as z:
                info=zipfile.ZipInfo("Manga-CN/tools/link")
                info.external_attr=attrs
                z.writestr(info,b"outside")
            with self.assertRaisesRegex(RuntimeError,"链接"):
                B.audit_zip(archive)

    def test_bad_entries_rejected_even_with_optimized_python(self):
        samples=[[".env"],["tools/.Env.local"],["AI/CONFIG.JSON"],["ai/glossary.json"],
                 ["workspace/a"],["data/a"],["thumbs/a"],["runtime/pkgs/.env"],
                 ["tools/../private"],[r"tools\..\private"],["/a"],["private/secret.txt"],
                 ["web/App.js","WEB/app.JS"]]
        archives=[]
        for i,names in enumerate(samples):
            path=self.tmp/f"{i}.zip"
            archives.append(str(path))
            with zipfile.ZipFile(path,"w") as z:
                for name in names:
                    z.writestr("Manga-CN/"+name,b"PRIVATE_MARKER")
            with self.subTest(names=names),self.assertRaises(RuntimeError) as exc:
                B.audit_zip(path)
            self.assertNotIn("PRIVATE_MARKER",str(exc.exception))
        script="""import sys, build_portable as b
if __debug__: raise SystemExit(2)
for archive in sys.argv[1:]:
    try: b.audit_zip(archive)
    except RuntimeError: continue
    raise SystemExit(3)
"""
        result=subprocess.run([sys.executable,"-B","-O","-c",script,*archives],cwd=REPO,
                              timeout=10,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_corrupt_crc_is_not_accepted(self):
        path=self.tmp/"broken.zip"
        with zipfile.ZipFile(path,"w",zipfile.ZIP_STORED) as z:
            z.writestr("Manga-CN/README.md",b"PAYLOAD")
        path.write_bytes(path.read_bytes().replace(b"PAYLOAD",b"BROKEN!"))
        with self.assertRaisesRegex(RuntimeError,"CRC"):
            B.audit_zip(path)

    def test_failed_final_audit_preserves_previous_release(self):
        B.build_runtime(self.crt)
        B.RELEASE.write_bytes(b"previous")
        with patch.object(B,"_write_app",side_effect=lambda z:z.writestr("Manga-CN/ai/config.json",b"secret")):
            with self.assertRaisesRegex(RuntimeError,"隐私"):
                B.release()
        self.assertEqual(B.RELEASE.read_bytes(),b"previous")
        self.assertEqual(list(B.RELEASE.parent.glob("*.part")),[])
