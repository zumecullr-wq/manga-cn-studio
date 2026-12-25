"""P1a configuration and CLI regressions without any network or credentials."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import studio as S
import doctor

C, T, OV = S.C, S.T, S.T.OV


class OutsideCwd(unittest.TestCase):
    def setUp(self):
        parent=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root=parent/"仓库 根目录"
        self.cwd=parent/"外部 目录"
        self.root.mkdir()
        self.cwd.mkdir()
        self.enterContext(contextlib.chdir(self.cwd))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("MANGA_CN_CONFIG",None)
        self.enterContext(patch.object(C,"_REPO_ROOT",str(self.root)))
        self.enterContext(patch.object(OV,"ROOT",self.root))
        self.enterContext(patch.object(T,"ROOT",self.root))

    def config(self,base):
        base.mkdir(exist_ok=True)
        path=base/"config.json"
        path.write_text(json.dumps(dict(src_dir="原图",ocr_jsonl="记录/识别.jsonl",
                                        mask_dir="修复",isolate_books=False)),encoding="utf8")
        return path

    def assert_paths(self,base,path=None):
        cfg=C.load_config(path)
        for key,relative in (("src_dir","原图"),("ocr_jsonl","记录/识别.jsonl"),("mask_dir","修复")):
            self.assertEqual(Path(cfg[key]),base/relative)
        self.assertEqual(Path(cfg["book_dir"]),base/"记录")

    def test_precedence_and_missing_explicit_files(self):
        self.config(self.root)
        self.assert_paths(self.root)
        self.config(self.cwd)
        self.assert_paths(self.cwd)
        env=self.config(self.root/"环境")
        os.environ["MANGA_CN_CONFIG"]=str(env)
        self.assert_paths(env.parent)
        explicit=self.config(self.cwd/"指定")
        self.assert_paths(explicit.parent,Path("指定/config.json"))
        with self.assertRaises(FileNotFoundError):
            C.load_config("不存在.json")
        os.environ["MANGA_CN_CONFIG"]="missing.json"
        with self.assertRaises(FileNotFoundError):
            C.load_config()
        self.assert_paths(explicit.parent,explicit)

    def test_no_config_uses_root_and_keeps_cli_isolation(self):
        cfg=C.load_config()
        self.assertEqual(Path(cfg["src_dir"]),self.root/"images")
        book_dir=Path(cfg["book_dir"])
        self.assertEqual(book_dir.parent,self.root/"data"/"books")
        self.assertEqual(Path(cfg["ocr_jsonl"]),book_dir/"ocr.jsonl")
        self.assertEqual(Path(cfg["mask_dir"]),book_dir/"masks")
        self.assertEqual(list(self.cwd.iterdir()),[])
        with patch.object(S,"BASE",self.root/"workspace"):
            pid=S.create("测试")
            project=S.config(pid)
            self.assertEqual(Path(project["book_dir"]),S.project(pid)/"data")
            self.assertEqual(Path(project["src_dir"]),S.project(pid)/"images")

    def test_openvino_shared_root_and_preserved_interpreter(self):
        settings=dict(python="虚拟 环境/python.exe",model_dir="权重")
        for base in (self.root,self.cwd):
            for name in ("虚拟 环境/python.exe","权重/openvino_model.xml"):
                p=base/name
                p.parent.mkdir()
                p.touch()
        python=self.root/settings["python"]
        model=self.root/settings["model_dir"]
        self.assertEqual(OV.model_paths(settings),(python.absolute(),model.resolve()))
        with patch.object(doctor.subprocess,"run") as probe:
            probe.return_value.returncode=0
            self.assertIn("可导入",doctor.inspect_openvino(settings))
            self.assertEqual(Path(probe.call_args.args[0][0]),python)
        self.assertIsNone(OV.model_paths(dict(settings,model_dir=" ")))
        with patch.object(Path,"resolve",autospec=True,return_value=model) as resolve:
            self.assertEqual(OV.model_paths(settings)[0],python)
            resolve.assert_called_once_with(model)
        python.unlink()
        self.assertIsNone(OV.model_paths(settings))

    def test_env_root_first_legacy_fallback_no_implicit_cwd(self):
        (self.cwd/".env").touch()
        (self.cwd/"翻译 设置.env").touch()
        settings={"env_file":"翻译 设置.env"}
        root_file=self.root/settings["env_file"]
        root_file.touch()
        with patch.object(T,"load_dotenv") as loader:
            T._load_env_keys({},{})
            loader.assert_not_called()
            T._load_env_keys(settings,{})
            loader.assert_called_once_with(root_file,override=False)
            loader.reset_mock()
            root_file.unlink()
            T._load_env_keys(settings,{})
            loader.assert_called_once_with(Path(settings["env_file"]),override=False)
            loader.reset_mock()
            T._load_env_keys({"env_file":str(self.cwd/"翻译 设置.env")},{})
            loader.assert_called_once_with(self.cwd/"翻译 设置.env",override=False)


class OfflineCli(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config=self.root/"config.json"
        self.ai=self.root/"ai.json"
        self.config.write_text("{}",encoding="utf8")
        (self.root/"images").mkdir()
        S.Image.new("RGB",(20,24),"white").save(self.root/"images"/"01.png")
        self.cloud=self.enterContext(patch.object(T,"call_openai_compat",side_effect=AssertionError))
        self.keys=self.enterContext(patch.object(T,"_load_env_keys",side_effect=AssertionError))
        self.ocr=self.enterContext(patch.object(S.P,"recognize"))
        self.render=self.enterContext(patch.object(S.P,"render_batch",return_value=[]))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(T,"base_terms",return_value={}))
        self.enterContext(patch.object(T,"HERE",self.root))
        self.enterContext(patch.object(S.P,"ROOT",self.root))
        self.enterContext(patch.dict(os.environ,DEEPSEEK_API_KEY=""))

    def invoke(self,module,*args):
        argv=["cli","--config",str(self.config),"--ai-config",str(self.ai),*args]
        with patch.object(sys,"argv",argv):
            module.main()

    def test_no_machine_specific_model_dir(self):
        self.assertEqual(T.OllamaManager().models_dir,"")
        with patch.dict(os.environ,OLLAMA_MODELS="local-models"):
            self.assertEqual(T.OllamaManager.from_config({}).models_dir,"local-models")
            settings = dict(models_dir="project-models")
            self.assertEqual(T.OllamaManager.from_config(settings).models_dir,"project-models")

    def test_both_defaults_are_offline(self):
        for path in (None,ROOT/"ai"/"config.example.json"):
            self.assertEqual(T.load_ai_config(path)["mode"],"qwen_offline")
        # Exercise actual translate_pages through both entry points with fake local inference.
        cfg=C.load_config(self.config)
        S.book.save_ocr(cfg,{"01.png":{"file":"01.png","blocks":[
            {"ja":"こんにちは","bbox":[0,0,10,20]}]}})
        with patch.object(T.OllamaManager,"from_config") as factory:
            factory.return_value.chat.return_value=('{"0":"你好"}',0)
            for module in (T,S.P):
                self.invoke(module)
            self.assertEqual(factory.return_value.chat.call_count,2)
        self.keys.assert_not_called()
        self.cloud.assert_not_called()

    def test_legacy_cloud_modes_stop_before_ocr_or_requests(self):
        for mode in ("hybrid","deepseek"):
            self.ai.write_text(json.dumps({"mode":mode}),encoding="utf8")
            for module in (T,S.P):
                with self.subTest(module=module,mode=mode),self.assertRaises(SystemExit) as error:
                    self.invoke(module)
                self.assertNotEqual(error.exception.code,0)
                self.assertIn("--mode "+mode,str(error.exception))
                self.assertIn("确认上云",str(error.exception))
        self.cloud.assert_not_called()
        self.keys.assert_not_called()
        self.ocr.assert_not_called()
        self.render.assert_not_called()

    def test_explicit_mode_wins_and_render_only_needs_no_consent(self):
        self.ai.write_text(json.dumps({"mode":"hybrid"}),encoding="utf8")
        with patch.object(T,"translate_pages") as translate:
            self.invoke(S.P,"--skip-translate","--skip-ocr")
            translate.assert_not_called()
            self.assertTrue(self.render.call_args.args[2].endswith("translations_hybrid.json"))
            for module in (T,S.P):
                for mode in ("qwen_offline","openvino","deepseek","hybrid"):
                    self.invoke(module,"--mode",mode)
                    self.assertEqual(translate.call_args.kwargs["mode"],mode)
        self.cloud.assert_not_called()
        self.keys.assert_not_called()
