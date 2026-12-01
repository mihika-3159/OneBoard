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
from scripts.hf_quality_cases import CASES,score,FIELD_TYPES
from apps.api.services.hf_space_adapter import HFGenerationRejected,HFQuotaUnavailable
from apps.api.services.inference_adapters import ProviderUnavailable

SPACE="Mihika-Singh/oneboard-inference"
SOURCE=Path("deploy/hf-space/app.py")
REPORT=Path("hf-model-comparison.json")

def check(api):
    info=api.space_info(SPACE)
    rt=api.get_space_runtime(SPACE)
    zero=lambda v:str(getattr(v,"value",v) or "").lower().startswith("zero")
    if not info.private or not zero(rt.hardware) or (rt.requested_hardware and not zero(rt.requested_hardware)):
        raise RuntimeError("Private free ZeroGPU hardware not confirmed")
    if not isinstance(info.host,str) or not re.fullmatch(r"https://[a-z0-9-]+\.hf\.space",info.host):
        raise RuntimeError("Unexpected Space origin")
    return info

def wait_running(api):
    time.sleep(15)
    for _ in range(120):
        rt=api.get_space_runtime(SPACE)
        stage=str(getattr(rt.stage,"value",rt.stage)).upper()
        if stage=="RUNNING":
            return check(api).host
        if "ERROR" in stage:raise RuntimeError("Space build failed")
        time.sleep(10)
    raise RuntimeError("Space build readiness timeout")

def upload(api,text):
    info=check(api)
    api.create_commit(repo_id=SPACE,repo_type="space",
        operations=[CommitOperationAdd(path_in_repo="app.py",path_or_fileobj=text.encode())],
        commit_message="OneBoard bounded synthetic model comparison",
        parent_commit=info.sha)
    return wait_running(api)

def restore(api,token):
    info=check(api)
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
    """Temporarily install the same typed grammar on each pinned model."""
    app=SOURCE.read_text()
    if app.count(MODEL.removeprefix("hf:"))!=1 or app.count(REVISION)!=1:
        raise RuntimeError("Unexpected baseline model configuration")
    app=app.replace(MODEL.removeprefix("hf:"),model.removeprefix("hf:"))
    if model==BENCHMARK_MODEL:
        app=app.replace(REVISION,BENCHMARK_REVISION)
    anchor='            tokenizer,JsonSchemaParser({"type":"object"}))'
    if app.count(anchor)!=1:
        raise RuntimeError("Unexpected grammar source")
    # Only primitive field types are admitted. The schema contains no answers.
    helper='''def benchmark_schema(raw):
    fields=json.loads(raw).get("benchmark_fields")
    if fields is None:
        return {"type":"object"}
    types={"integer":{"type":"integer"},"boolean":{"type":"boolean"},
           "number_or_null":{"anyOf":[{"type":"number"},{"type":"null"}]},
           "string":{"type":"string","maxLength":100},
           "string_array":{"type":"array","items":{"type":"string"},"maxItems":8}}
    if not isinstance(fields,dict) or not 1<=len(fields)<=8 or any(
        not isinstance(k,str) or not re.fullmatch(r"[a-z_]{1,40}",k) or v not in types
        for k,v in fields.items()):
        raise gr.Error("Invalid benchmark field specification")
    return {"type":"object","properties":{k:types[v] for k,v in fields.items()},
            "required":list(fields),"additionalProperties":False}

'''
    app=app.replace("import json\n","import json\nimport re\n",1)
    app=app.replace("def validate(raw):",helper+"def validate(raw):",1)
    app=app.replace(anchor,"            tokenizer,JsonSchemaParser(benchmark_schema(raw)))")
    compile(app,"benchmark-app.py","exec")
    return app

async def measure(origin,token,model,rows):
    adapter=HFSpaceAdapter(origin,token,expected_model=model,benchmark_schema_enabled=True)
    for name,prompt,expected in CASES:
        start=time.monotonic()
        try:
            result=await adapter.send(None,origin,"/api/chat",{"model":model,
                "messages":[{"role":"system","content":DATA_BOUNDARY+" Return exactly one JSON object with the requested keys. Use only the supplied synthetic facts."},
                            {"role":"user","content":prompt}],
                "format":"json","benchmark_fields":FIELD_TYPES[name],"options":{"num_predict":128}},None)
            if result.status_code!=200:
                rows.append({"case":name,"status":"http_"+str(result.status_code),"possible":len(expected)})
                if result.status_code==429:
                    break
                continue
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
            rows.append({"case":name,"status":type(exc).__name__,"possible":len(expected)})
            # Do not replay the accepted event or hide failed cases. Continue
            # with independent cases only.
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
              "protocol":"typed_fields_v2","quota_note":"Measured generation time, not account quota"}
    try:
        origin=restore(api,token)
        for model in (MODEL,BENCHMARK_MODEL):
            origin=upload(api,benchmark_source(model))
            report={"cases":[]}
            evidence["models"][model]=report
            report["usage"]=asyncio.run(measure(origin,token,model,report["cases"]))
            report["score"]=sum(x.get("score",0) for x in report["cases"])
            report["possible"]=sum(len(expected) for _,_,expected in CASES)
            report["complete"]=len(report["cases"])==len(CASES) and all(x["status"]=="complete" for x in report["cases"])
            if report["usage"]["cooldown_seconds"]>0:
                raise RuntimeError("Quota or rate limit prevents complete comparison")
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
