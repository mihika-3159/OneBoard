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

def main():
    revision,run_id=sys.argv[1:]
    owner=os.environ.get("KAGGLE_USERNAME","")
    if not os.environ.get("KAGGLE_API_TOKEN") or not owner:
        raise SystemExit("Missing Kaggle repository secrets")
    from scripts.kaggle_batch_s_job import build
    kernel_dir=Path("kaggle-submission")
    kernel=build(revision,run_id,owner,kernel_dir)
    # Never retry a submit after rejection/ambiguous response.
    # Read-only authenticated probe before using GPU quota; no account listing logged.
    cli("kernels","list","--mine","--page-size","1")
    print("Kaggle authenticated read probe completed.",flush=True)
    response=cli("kernels","push","-p",str(kernel_dir),"--accelerator","NvidiaTeslaT4","--timeout","3600")
    # CLI versions may print a push rejection while returning zero.
    if any(x in response.lower() for x in ("push error","quota","session count","permission denied")):
        raise SystemExit("Kaggle rejected submission; no retry")
    print("Private GPU notebook submitted once.",flush=True)
    deadline=time.monotonic()+5400
    while time.monotonic()<deadline:
        state=status_of(cli("kernels","status",kernel))
        print("Kaggle status:",state,flush=True)
        if state in ("complete","completed"):
            break
        if state not in ("running","queued","pending","submitted"):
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
    return 0 if all(outcomes.values()) else 1

if __name__=="__main__":
    raise SystemExit(main())
