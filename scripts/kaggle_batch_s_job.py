"""Build a private, synthetic-only notebook for a single explicit GPU run."""
import json
import re
import subprocess
import sys
from pathlib import Path

STAGES=("fresh_holdout","council","holdout","paired")

def build(revision,run_id,owner,target):
    if not re.fullmatch(r"[0-9a-f]{40}",revision):
        raise ValueError("Expected exact source commit")
    if not re.fullmatch(r"[0-9]+-[0-9]+",run_id):
        raise ValueError("Invalid run identity")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}",owner):
        raise ValueError("Invalid Kaggle username")
    slug="oneboard-s-"+run_id
    metadata={"id":owner+"/"+slug,"title":"OneBoard S "+run_id,
        "code_file":"validation.ipynb","language":"python","kernel_type":"notebook",
        "is_private":True,"enable_gpu":True,"enable_internet":True,
        "machine_shape":"NvidiaTeslaT4","dataset_sources":[],"competition_sources":[],
        "kernel_sources":[],"model_sources":[]}
    # Only exact revision and public synthetic validation code go to Kaggle.
    # No credentials or repository secrets are included.
    code = """import os, sys, subprocess, json, shutil, tempfile
from pathlib import Path
revision = %r
stages = %r
output = Path('/kaggle/working/oneboard-validation')
output.mkdir(exist_ok=True)
results = {}
def run(args, cwd=None, log='setup.log', check=True):
    with (output / log).open('a') as f:
        r = subprocess.run(args, cwd=cwd, stdout=f, stderr=subprocess.STDOUT)
    if check and r.returncode:
        raise RuntimeError('Failed setup step; see '+log)
    return r.returncode
try:
    with tempfile.TemporaryDirectory(prefix='oneboard-s-') as temp:
        repo = Path(temp) / 'source'
        run(['nvidia-smi'])
        run(['git','init',str(repo)])
        run(['git','remote','add','origin','https://github.com/mihika-3159/OneBoard.git'],repo)
        run(['git','fetch','--depth','1','origin',revision],repo)
        run(['git','checkout','--detach','FETCH_HEAD'],repo)
        assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip()==revision
        pip = [sys.executable,'-m','pip']
        run(pip+['install','--require-hashes','--only-binary=:all:','-r','apps/api/requirements.lock'],repo)
        run(pip+['uninstall','-y','torchvision','torchaudio'],repo)
        run(pip+['install','--index-url','https://download.pytorch.org/whl/cu126','torch==2.9.1'],repo)
        run(pip+['install','transformers==4.57.6','lm-format-enforcer==0.11.3','huggingface_hub==0.36.0','accelerate==1.12.0'],repo)
        run([sys.executable,'-c','import torch; from transformers import Qwen2ForCausalLM; assert torch.cuda.is_available() and torch.cuda.device_count()==2 and all("T4" in torch.cuda.get_device_name(i) for i in range(2))'],repo)
        os.environ.update({'AUTH_SECRET_KEY':'synthetic-notebook-regression-only-not-for-production','ONEBOARD_DEMO_MODE':'false','ONEBOARD_PRODUCTION_MODE':'false','HF_SPACE_PILOT':'false','DATABASE_URL':'sqlite:///'+str(Path(temp)/'regression.sqlite3')})
        run([sys.executable,'-m','pytest','-q','tests/test_auth_token_claims.py','tests/unit/test_auth_payload_limits.py','tests/unit/test_batch_s_collaboration.py','tests/unit/test_batch_h_agent_runtime.py','tests/unit/test_calculation_tools.py','tests/unit/test_council_grounding.py','tests/unit/test_council_selection_protocol.py','tests/unit/test_hf_space_adapter.py'],repo,log='regressions.log')
        for stage in stages:
            print('Validating '+stage,flush=True)
            report=repo/'external-batch-s-evidence'/ (stage+'.json')
            report.unlink(missing_ok=True)
            results[stage]=run([sys.executable,'-u','-m','scripts.verify_external_batch_s','--stage',stage],repo,log=stage+'.log',check=False)
            if report.is_file():
                shutil.copy2(report,output/report.name)
            if stage=='council' and (repo/'hf-application-evidence.json').is_file():
                shutil.copy2(repo/'hf-application-evidence.json',output/'council-application.json')
            print(stage,results[stage],flush=True)
except Exception as exc:
    print('Preflight/setup failed:',type(exc).__name__,flush=True)
    results['setup_failed']=1
finally:
    (output/'run.json').write_text(json.dumps({'source_revision':revision,'exit_codes':results},indent=2))
    shutil.make_archive('/kaggle/working/OneBoard_Batch_S_GPU_results','zip',output)
    shutil.rmtree(output)
""" % (revision,STAGES)
    compile(code,"validation.ipynb","exec")
    notebook={"cells":[{"cell_type":"code","execution_count":None,"metadata":{},"outputs":[],"source":code.splitlines(keepends=True)}],
        "metadata":{"kernelspec":{"display_name":"Python 3","language":"python","name":"python3"}},
        "nbformat":4,"nbformat_minor":4}
    target.mkdir(parents=True,exist_ok=True)
    (target/"kernel-metadata.json").write_text(json.dumps(metadata,indent=2))
    (target/"validation.ipynb").write_text(json.dumps(notebook,indent=2))
    return metadata["id"]

if __name__=="__main__":
    revision,run_id,owner,target=sys.argv[1:]
    build(revision,run_id,owner,Path(target))
