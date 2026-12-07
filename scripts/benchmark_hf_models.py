"""Compare pinned models on the existing private ZeroGPU Space, then restore.

Never changes hardware, visibility, billing, secrets or external customer data.
The independent cleanup job repeats restoration if a run stops unexpectedly.
"""
import argparse
import asyncio
import json
import os
import re
import time
from pathlib import Path
from huggingface_hub import HfApi,CommitOperationAdd,hf_hub_download
from apps.api.services.hf_space_adapter import HFSpaceAdapter,MODEL,REVISION,BENCHMARK_MODEL,BENCHMARK_REVISION
from apps.api.services.untrusted_content import DATA_BOUNDARY
from scripts.hf_quality_cases import CASES,score,PROTOCOL
from apps.api.services.hf_space_adapter import HFGenerationRejected,HFQuotaUnavailable
from apps.api.services.inference_adapters import ProviderUnavailable

SPACE="Mihika-Singh/oneboard-inference"
SOURCE=Path("deploy/hf-space/app.py")
REPORT=Path("hf-model-comparison.json")

def enum_value(value):
    return str(getattr(value,"value",value) or "")

def is_zero(value):
    # Explicit hardware identifier observed on the approved private Space.
    return enum_value(value).lower()=="zero-a10g"

def configuration(api):
    info=api.space_info(SPACE)
    rt=api.get_space_runtime(SPACE)
    if not info.private or (rt.requested_hardware and not is_zero(rt.requested_hardware)):
        raise RuntimeError("Private free ZeroGPU hardware not confirmed")
    if not isinstance(info.host,str) or not re.fullmatch(r"https://[a-z0-9-]+\\.hf\\.space",info.host):
        raise RuntimeError("Unexpected Space origin")
    return info,rt

def check(api):
    info,rt=configuration(api)
    if not is_zero(rt.hardware):
        raise RuntimeError("Private free ZeroGPU hardware not confirmed")
    return info

def wait_running(api):
    time.sleep(15)
    for _ in range(120):
        info,rt=configuration(api)
        stage=enum_value(rt.stage).upper()
        if stage=="RUNNING":
            if not is_zero(rt.hardware):
                raise RuntimeError("Running Space is not on approved ZeroGPU hardware")
            return info.host
        if rt.hardware is not None and not is_zero(rt.hardware):
            raise RuntimeError("Unexpected active hardware during startup")
        if not is_zero(rt.requested_hardware):
            raise RuntimeError("Approved requested hardware not confirmed during startup")
        if "ERROR" in stage or stage in ("PAUSED","SLEEPING","STOPPED"):
            raise RuntimeError("Space failed to enter running state")
        time.sleep(10)
    raise RuntimeError("Space build readiness timeout")

def ensure_awake(api):
    info,rt=configuration(api)
    stage=enum_value(rt.stage).upper()
    if stage=="RUNNING" and is_zero(rt.hardware):
        return info
    if stage=="SLEEPING" and rt.hardware is None and is_zero(rt.requested_hardware):
        # Wake the existing private free Space, not change hardware or billing.
        api.restart_space(repo_id=SPACE)
        wait_running(api)
        return check(api)
    if stage in ("BUILDING","RUNNING_BUILDING","STARTING","RESTARTING") and is_zero(rt.requested_hardware) and (rt.hardware is None or is_zero(rt.hardware)):
        wait_running(api)
        return check(api)
    raise RuntimeError("Private free ZeroGPU hardware not confirmed")


def upload(api,text):
    info=check(api)
    api.create_commit(repo_id=SPACE,repo_type="space",
        operations=[CommitOperationAdd(path_in_repo="app.py",path_or_fileobj=text.encode())],
        commit_message="OneBoard bounded synthetic model comparison",
        parent_commit=info.sha)
    return wait_running(api)

def restore(api,token):
    info=ensure_awake(api)
    path=hf_hub_download(repo_id=SPACE,repo_type="space",filename="app.py",revision=info.sha,token=token)
    baseline=SOURCE.read_text()
    if Path(path).read_text()!=baseline:
        origin=upload(api,baseline)
    else:
        origin=info.host
        rt=api.get_space_runtime(SPACE)
        if str(getattr(rt.stage,"value",rt.stage)).upper()!="RUNNING":
            origin=wait_running(api)
    restored=check(api)
    remote=hf_hub_download(repo_id=SPACE,repo_type="space",filename="app.py",revision=restored.sha,token=token)
    if Path(remote).read_text()!=baseline:
        raise RuntimeError("Baseline restoration source mismatch")
    return origin

def benchmark_source(model):
    """Use the already verified generic JSON grammar, not experimental schemas."""
    app=SOURCE.read_text()
    if app.count(MODEL.removeprefix("hf:"))!=1 or app.count(REVISION)!=1:
        raise RuntimeError("Unexpected baseline model configuration")
    if model==BENCHMARK_MODEL:
        app=app.replace(MODEL.removeprefix("hf:"),BENCHMARK_MODEL.removeprefix("hf:")).replace(REVISION,BENCHMARK_REVISION)
    elif model!=MODEL:
        raise RuntimeError("Unexpected comparison model")
    compile(app,"benchmark-app.py","exec")
    return app

async def measure(origin,token,model,rows,cases=CASES):
    adapter=HFSpaceAdapter(origin,token,expected_model=model)
    for name,prompt,expected in cases:
        start=time.monotonic()
        try:
            result=await adapter.send(None,origin,"/api/chat",{"model":model,
                "messages":[{"role":"system","content":DATA_BOUNDARY+" Interpret the supplied deterministic tool results. Do not perform arithmetic. Return exactly one JSON object with the requested keys. Use only the supplied synthetic facts."},
                            {"role":"user","content":prompt}],
                "format":"json","options":{"num_predict":128}},None)
            if result.status_code!=200:
                rows.append({"case":name,"status":"http_"+str(result.status_code),"possible":len(expected)})
                # Stop on provider refusal; do not burn the remaining allocation.
                break
            body=result.json()
            parsed=json.loads(body["message"]["content"])
            marks=score(expected,parsed)
            rows.append({"case":name,"status":"complete" if body["done_reason"]=="stop" and body.get("gpu_generation_seconds") is not None else "incomplete",
                "score":sum(marks.values()),"possible":len(marks),"rubric":marks,
                "observed":{key:parsed.get(key) for key in expected if key in parsed},
                "latency_ms":round((time.monotonic()-start)*1000,2),
                "gpu_generation_seconds":body.get("gpu_generation_seconds"),
                "input_tokens":body["prompt_eval_count"],"output_tokens":body["eval_count"]})
        except HFQuotaUnavailable:
            rows.append({"case":name,"status":"quota_unavailable","possible":len(expected)})
            break
        except (HFGenerationRejected,ProviderUnavailable,ValueError) as exc:
            rows.append({"case":name,"status":type(exc).__name__,"possible":len(expected),
                         "reason":getattr(exc,"reason","provider_rejected_or_invalid"),
                         "latency_ms":round((time.monotonic()-start)*1000,2)})
            # An opaque provider refusal is not evidence of a grammar error
            # or quota exhaustion. Do not replay or repeatedly allocate GPU.
            break
    return adapter.usage()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--restore",action="store_true")
    args=parser.parse_args()
    token=os.environ.get("HF_SPACE_DEPLOY_TOKEN")
    if not token:raise SystemExit("Authorized repository secret missing")
    api=HfApi(token=token)
    if args.restore:
        origin=restore(api,token)
        print("Baseline source and running private ZeroGPU runtime restored:",origin)
        return
    evidence={"synthetic_only":True,"baseline_retained":False,"models":{},
              "protocol":PROTOCOL,"quota_note":"Measured generation time, not account quota"}
    try:
        origin=restore(api,token)
        for model in (MODEL,BENCHMARK_MODEL):
            if model==BENCHMARK_MODEL:
                origin=upload(api,benchmark_source(model))
            report={"cases":[]}
            evidence["models"][model]=report
            report["usage"]=asyncio.run(measure(origin,token,model,report["cases"]))
            report["score"]=sum(x.get("score",0) for x in report["cases"])
            report["possible"]=sum(len(expected) for _,_,expected in CASES)
            report["complete"]=len(report["cases"])==len(CASES) and all(x["status"]=="complete" for x in report["cases"])
            if not report["complete"]:
                raise RuntimeError("Provider or generation refusal; incomplete benchmark, no promotion")
        baseline=evidence["models"][MODEL]
        candidate=evidence["models"][BENCHMARK_MODEL]
        if not baseline["complete"] or not candidate["complete"]:
            raise RuntimeError("Incomplete paired comparison; no model promotion")
        evidence["quality_delta"]=candidate["score"]-baseline["score"]
        evidence["candidate_eligible_for_next_stage"]=candidate["score"]>baseline["score"] and candidate["usage"]["gpu_generation_seconds"]<=2*baseline["usage"]["gpu_generation_seconds"]
        evidence["status"]="screen_completed"
    finally:
        try:
            restore(api,token)
            evidence["baseline_retained"]=True
        finally:
            REPORT.write_text(json.dumps(evidence,indent=2))
            print(json.dumps(evidence,sort_keys=True))

if __name__=="__main__":main()
