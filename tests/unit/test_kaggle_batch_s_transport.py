"""Offline checks only: never submit a GPU job or access credentials."""
import json
from unittest.mock import patch
import tempfile
import unittest
import zipfile
from pathlib import Path
from scripts.kaggle_batch_s_job import build, STAGES
from scripts.kaggle_batch_s_collect import verify_archive, status_of, recovery_target, main

class TestKaggleTransport(unittest.TestCase):
    def test_private_notebook(self):
        with tempfile.TemporaryDirectory() as root:
            dest=Path(root)
            self.assertEqual(build("a"*40,"123-1","synthetic-user",dest),
                             "synthetic-user/oneboard-s-123-1")
            meta=json.loads((dest/"kernel-metadata.json").read_text())
            self.assertIs(meta["is_private"],True)
            self.assertIs(meta["enable_gpu"],True)
            self.assertEqual(meta["machine_shape"],"NvidiaTeslaT4")
            source="".join(json.loads((dest/"validation.ipynb").read_text())["cells"][0]["source"])
            compile(source,"notebook","exec")
            self.assertNotIn("KAGGLE_API_TOKEN",source)
            self.assertIn("a"*40,source)
    def test_status(self):
        self.assertEqual(status_of('owner/notebook has status "KernelWorkerStatus.COMPLETE"'),"complete")
        self.assertEqual(status_of('owner/notebook has status "running"'),"running")
        with self.assertRaises(ValueError):
            status_of("unknown")
    def test_evidence_checks(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"evidence.zip"
            revision="a"*40
            with zipfile.ZipFile(path,"w") as z:
                z.writestr("run.json",json.dumps({"source_revision":revision,"exit_codes":dict.fromkeys(STAGES,0)}))
                for stage in STAGES:
                    z.writestr(stage+".json",json.dumps({"stage":stage,"source_revision":revision,
                        "execution_provider":"external_notebook_cuda","synthetic_only":True,
                        "zerogpu_tested":False,"passed":stage!="council"}))
            self.assertEqual(verify_archive(path,revision),{s:s!="council" for s in STAGES})
            with self.assertRaises(ValueError):
                verify_archive(path,"b"*40)

    def test_recovery_target_exact_and_no_submission(self):
        request={"mode":"recover","source_revision":"a"*40,"source_run":"123-1","max_submissions":0}
        self.assertEqual(recovery_target(request,"synthetic-user"),("a"*40,"synthetic-user/oneboard-s-123-1"))
        for change in ({"source_revision":"main"},{"source_run":"../other"},{"max_submissions":1}):
            with self.assertRaises(ValueError):
                recovery_target({**request,**change},"synthetic-user")
        with tempfile.TemporaryDirectory() as root:
            request_path=Path(root)/"request.json"
            request_path.write_text(json.dumps(request))
            def fake_cli(*args,**kw):
                self.assertNotIn("push",args)
                if args[:2]==("kernels","status"):
                    self.assertEqual(args[2],"synthetic-user/oneboard-s-123-1")
                    return 'has status "complete"'
                if args[:2]==("kernels","output"):
                    return ""
                return ""
            with patch("scripts.kaggle_batch_s_collect.Path.read_text",return_value=request_path.read_text()), patch("scripts.kaggle_batch_s_collect.Path.mkdir"), patch("scripts.kaggle_batch_s_collect.Path.rglob",return_value=[Path("evidence.zip")]), patch("scripts.kaggle_batch_s_collect.verify_archive",return_value=dict.fromkeys(STAGES,True)) as verify, patch("scripts.kaggle_batch_s_collect.cli",side_effect=fake_cli) as cli_mock, patch("sys.argv",["collect","b"*40,"456-1"]), patch.dict("os.environ",{"KAGGLE_USERNAME":"synthetic-user","KAGGLE_API_TOKEN":"synthetic"}):
                self.assertEqual(main(),0)
                verify.assert_called_once_with(Path("evidence.zip"),"a"*40)
                self.assertEqual(cli_mock.call_count,3)
