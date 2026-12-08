"""Offline checks only: never submit a GPU job or access credentials."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from scripts.kaggle_batch_s_job import build, STAGES
from scripts.kaggle_batch_s_collect import verify_archive, status_of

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
