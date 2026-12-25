"""Exercise the pipe protocol with tiny Python workers, without model weights."""
import contextlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import studio as S
import doctor

OV = S.T.OV
READY = """import sys
print('OVJSON:{"ready":true,"seconds":0.1}')
"""


class OpenVinoWorkerTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.xml = Path(directory)/"openvino_model.xml"
        self.xml.touch()
        self.settings = dict(python=sys.executable,model_dir=directory,device="CPU",timeout=8)
        self.model = OV.LocalModel(self.settings)
        self.addCleanup(self.model.close)

    def worker(self, script):
        popen = subprocess.Popen
        def launch(command, **options):
            self.child = popen([*command[:-3], "-c", script], **options)
            return self.child
        self.enterContext(patch.object(OV.subprocess,"Popen",side_effect=launch))

    def assert_closed(self):
        self.assertIsNone(self.model.process)
        self.assertIsNotNone(self.child.poll())
        self.assertFalse(self.model.reader.is_alive())
        self.assertFalse(self.model.error_reader.is_alive())
        for pipe in (self.child.stdin,self.child.stdout,self.child.stderr):
            self.assertTrue(pipe.closed)

    def test_noise_cannot_impersonate_worker_or_break_reader(self):
        noise = """print('{not json')
print('{"error":"driver warning"}')
print('OVJSON:{bad frame')
print('OVJSON:[]')
"""
        self.worker(noise + READY + "sys.stdin.readline()\n" + noise +
                    """print('OVJSON:{"text":"hello","seconds":0.2,"sampling":0}')""")
        self.assertEqual(self.model.chat("system","user"),("hello",0))
        self.assertEqual(self.model.load_seconds,0.1)
        self.assertEqual(self.model.calls,[0.2])
        self.model.close()
        self.assert_closed()

    def test_worker_exit_drains_and_bounds_stderr(self):
        self.worker("""import sys
print("first line",file=sys.stderr)
for i in range(3000):
    print("x"*500,file=sys.stderr)
print("GPU out of memory",file=sys.stderr)
sys.exit(3)
""")
        with self.assertRaisesRegex(OV.LocalModelError,"GPU out of memory") as caught:
            self.model.start()
        self.assertNotIn("first line",str(caught.exception))
        self.assertLess(len(str(caught.exception)),2100)
        self.assert_closed()

    def test_chat_write_failure_reaps_child(self):
        self.worker(READY+"sys.stdin.read()")
        self.model.start()
        with patch.object(self.child.stdin,"write",side_effect=BrokenPipeError):
            with self.assertRaises(OV.LocalModelError):
                self.model.chat("system","user")
        self.assert_closed()

    def test_template_compatibility(self):
        for error in (TypeError, ValueError, RuntimeError):
            tok = Mock()
            tok.apply_chat_template.side_effect = [error("extra_context"),"prompt"]
            self.assertEqual(OV.format_prompt(tok,dict(system="a",user="b")),"prompt")
            first,second = tok.apply_chat_template.call_args_list
            self.assertEqual(first.kwargs["extra_context"],{"enable_thinking":False})
            self.assertEqual(second.kwargs,{"add_generation_prompt":True})
            self.assertEqual(first.args,second.args)

    def test_preflight_rejects_blank_even_with_xml_in_cwd(self):
        with contextlib.chdir(self.xml.parent), patch.object(subprocess,"run") as run:
            self.assertIn("未配置",doctor.inspect_openvino(dict(self.settings,model_dir=" ")))
            self.assertIn("未配置",doctor.inspect_openvino(dict(self.settings,python="")))
            self.assertIn("缺失",doctor.inspect_openvino(dict(self.settings,python="missing.exe")))
            self.xml.unlink()
            self.assertIn("缺失",doctor.inspect_openvino(self.settings))
            run.assert_not_called()

    def test_preflight_only_imports_runtime(self):
        with patch.object(subprocess,"run") as run:
            run.return_value.returncode=0
            self.assertIn("可导入",doctor.inspect_openvino(self.settings))
            command=run.call_args.args[0]
            self.assertEqual(Path(command[0]),Path(sys.executable).absolute())
            self.assertEqual(command[-2:],["-c","import openvino_genai"])
            self.assertGreater(run.call_args.kwargs["timeout"],0)
            run.return_value.returncode=1
            self.assertIn("无法导入",doctor.inspect_openvino(self.settings))
            run.side_effect=subprocess.TimeoutExpired("python",12)
            self.assertIn("超时",doctor.inspect_openvino(self.settings))
