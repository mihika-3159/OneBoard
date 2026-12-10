"""One explicit submission; bounded status polls and exact-revision evidence."""
import json
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path

STAGES=("fresh_holdout","council","holdout","paired")
ARCHIVE="OneBoard_Batch_S_GPU_results.zip"

def verify_archive(path,revision):
    with zipfile.ZipFile(path) as z:
        meta=json.loads(z.read("run.json"))
        if meta.get("source_revision")!=revision:
            raise ValueError("Unexpected validation source revision")
        codes=meta.get("exit_codes",{})
        outcomes={}
        for stage in STAGES:
            name=stage+".json"
            report=json.loads(z.read(name)) if name in z.namelist() else {}
            outcomes[stage]=(codes.get(stage)==0 and report.get("passed") is True
                and report.get("source_revision")==revision and report.get("stage")==stage
                and report.get("execution_provider")=="external_notebook_cuda"
                and report.get("synthetic_only") is True and report.get("zerogpu_tested") is False)
        return outcomes

def cli(*args,timeout=120):
    # Never print raw CLI output/errors; they may contain account information.
    p=subprocess.run(["kaggle",*args],capture_output=True,text=True,timeout=timeout)
    if p.returncode:
        combined=(p.stdout+p.stderr).lower()
        category=("quota_or_rate_limit" if any(x in combined for x in ("quota","429","rate limit"))
                  else "authentication_or_permission" if any(x in combined for x in ("401","403","unauthorized","permission"))
                  else "missing_cli_dependency" if "modulenotfounderror" in combined or "importerror" in combined
                  else "unsupported_cli_arguments" if "unrecognized arguments" in combined or "invalid choice" in combined
                  else "network_unavailable" if any(x in combined for x in ("connectionerror","connection refused","timed out","network is unreachable"))
                  else "kaggle_cli_failed")
        raise RuntimeError(category)
    return p.stdout

def status_of(output):
    match=re.search(r'has status "([^"]+)"',output)
    if not match:
        raise ValueError("Unrecognized Kaggle status response")
    return match.group(1).split(".")[-1].lower()

def recovery_target(request,owner):
    """Recovery is read-only and must identify an exact previously submitted run."""
    if request.get("mode")!="recover":
        raise ValueError("Expected recovery mode")
    revision=request.get("source_revision")
    run_id=request.get("source_run")
    if not isinstance(revision,str) or not re.fullmatch(r"[0-9a-f]{40}",revision):
        raise ValueError("Invalid recovery revision")
    if not isinstance(run_id,str) or not re.fullmatch(r"[0-9]+-[0-9]+",run_id):
        raise ValueError("Invalid recovery run")
    if request.get("max_submissions")!=0:
        raise ValueError("Recovery forbids GPU submissions")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}",owner):
        raise ValueError("Invalid Kaggle username")
    return revision,owner+"/oneboard-s-"+run_id

def main():
    revision,run_id=sys.argv[1:]
    owner=os.environ.get("KAGGLE_USERNAME","")
    if not os.environ.get("KAGGLE_API_TOKEN") or not owner:
        raise SystemExit("Missing Kaggle repository secrets")
    request=json.loads(Path("scripts/kaggle_batch_s_request.json").read_text())
    if request.get("mode","submit")=="recover":
        revision,kernel=recovery_target(request,owner)
        cli("kernels","list","--mine","--page-size","1")
        print("Authenticated recovery of existing notebook only; no GPU submission.",flush=True)
    elif request.get("mode","submit")=="submit" and request.get("max_submissions")==1:
        from scripts.kaggle_batch_s_job import build
        kernel_dir=Path("kaggle-submission")
        kernel=build(revision,run_id,owner,kernel_dir)
        cli("kernels","list","--mine","--page-size","1")
        print("Kaggle authenticated read probe completed.",flush=True)
        response=cli("kernels","push","-p",str(kernel_dir),"--accelerator","NvidiaTeslaT4","--timeout","3600")
        if any(x in response.lower() for x in ("push error","quota","session count","permission denied")):
            raise SystemExit("Kaggle rejected submission; no retry")
        print("Private GPU notebook submitted once.",flush=True)
    else:
        raise SystemExit("Unknown request mode or submission limit")
    deadline=time.monotonic()+5400
    while time.monotonic()<deadline:
        state=status_of(cli("kernels","status",kernel))
        print("Kaggle status:",state,flush=True)
        if state in ("complete","completed"):
            break
        if state not in ("running","queued","pending","submitted"):
            # Retrieve any diagnostic output from a failed terminal run, without
            # accepting a terminal error as a successful validation.
            if state in ("error","failed","cancelled","canceled"):
                print("Existing notebook terminated:",state,flush=True)
                break
            raise SystemExit("Kaggle did not complete: "+state)
        time.sleep(45)
    else:
        raise SystemExit("Kaggle polling deadline reached; inspect existing notebook before another submission")
    out=Path("kaggle-results")
    out.mkdir(exist_ok=True)
    cli("kernels","output",kernel,"-p",str(out),"--file-pattern",r"(^|/)"+re.escape(ARCHIVE)+r"$",timeout=180)
    paths=list(out.rglob(ARCHIVE))
    if len(paths)!=1:
        raise SystemExit("Missing or ambiguous results archive")
    outcomes=verify_archive(paths[0],revision)
    print(json.dumps(outcomes,sort_keys=True),flush=True)
    return 0 if state in ("complete","completed") and all(outcomes.values()) else 1

if __name__=="__main__":
    raise SystemExit(main())
