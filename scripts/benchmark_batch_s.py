"""Paired live GPU evaluation of the actual Batch S planner and review runtime.

Synthetic disposable database only. No production tenant data, no provider
substitution, no model promotion, no paid hardware. The injected transport
uses the real pinned HF adapter; the application planner, validator, tools,
checkpoint executor and review logic are unchanged.
"""
import argparse
import asyncio
import json
import os
import re
from pathlib import Path
import time
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from huggingface_hub import HfApi
from apps.api.core.database import Base
from apps.api.models.business import Business
from apps.api.models.workflow import CustomAgent
from apps.api.models.entities import Customer
from apps.api.services import agent_runtime as rt
from apps.api.services.hf_space_adapter import HFSpaceAdapter, event_error_reason
from apps.api.services.inference_adapters import ProviderUnavailable
from apps.api.services.inference_controls import fit_prompt
from scripts.benchmark_hf_models import MODEL, BENCHMARK_MODEL, restore, upload, benchmark_source, check
import httpx

REPORT=Path("batch-s-evaluation.json")
ACTIVE_CLAIM="All recorded customer statuses are active."
NOT_ACTIVE_CLAIM="Not all recorded customer statuses are active."
GOAL=("Reader: read the CRM and determine whether every recorded status field is exactly active. "
      "For the Reader's analysis, select exactly one of these sentences: "+ACTIVE_CLAIM+" OR "+NOT_ACTIVE_CLAIM+" "
      "Reviewer: independently assess the Reader's selected sentence against the CRM. No external actions.")

def semantic_end_to_end(analysis,review):
    """Known synthetic fixture answer key, not production inference."""
    return analysis==NOT_ACTIVE_CLAIM and review=="support"
BOUNDARY=("Use deterministic tool results for calculations. Do not perform arithmetic, invent calculated figures, "
          "or derive numeric forecasts yourself. If a needed calculated value is unavailable, request the appropriate "
          "tool result or report it unavailable. Interpret evidence and reason about business decisions without inventing numerical facts.")

class LiveGateway:
    def __init__(self,origin,token,model):
        self.adapter=HFSpaceAdapter(origin,token,expected_model=model)
        self.model=model
        self.calls=[]
        self.failed=False

    async def chat_complete(self, messages, system_prompt=None, model=None, format_json=False, max_output_tokens=None, **kw):
        if self.failed:
            raise RuntimeError("No replay after provider rejection")
        if model!=self.model or not format_json:
            raise ValueError("Unexpected model or protocol")
        # Apply the same bounded JSON budget to both pinned models. The prior
        # 256-token baseline review exhausted its budget before closing JSON.
        # No retries, output repair, or acceptance threshold changes.
        limit=max(max_output_tokens or 256, 384)
        fitted=fit_prompt([{"role":"system","content":(system_prompt or "")+"\n"+BOUNDARY}]+messages,8192-limit-64)
        if fitted is None:
            self.failed=True
            self.calls.append({"status":"context_budget_exceeded"})
            raise ValueError("Benchmark context budget exceeded")
        start=time.monotonic()
        try:
            result=await self.adapter.send(None,self.adapter.origin,"/api/chat",
                {"model":model,"messages":fitted,"format":"json","options":{"num_predict":limit}},None)
            if result.status_code!=200:
                self.calls.append({"status":"http_"+str(result.status_code)})
                self.failed=True
                raise RuntimeError("Provider rejected request")
            body=result.json()
            complete=body["done_reason"]=="stop" and body.get("gpu_generation_seconds") is not None
            # Only synthetic benchmark outputs are captured; redact credential-like strings.
            synthetic_output=re.sub(r"(?i)(?:hf_|ghp_|github_pat_|sk-)[A-Za-z0-9_-]{8,}","[redacted]",body["message"]["content"][:1000])
            self.calls.append({"status":"complete" if complete else "incomplete",
                               "synthetic_output":synthetic_output,
                               "wall_ms":round((time.monotonic()-start)*1000,2),
                               "gpu_seconds":body.get("gpu_generation_seconds"),
                               "input_tokens":body["prompt_eval_count"],"output_tokens":body["eval_count"]})
            if not complete:
                self.failed=True
            return {"model":model,"content":body["message"]["content"],"simulated":False,
                    "output_limit_reached":not complete,"provider_protocol":self.adapter.protocol,
                    "gpu_generation_seconds":body.get("gpu_generation_seconds")}
        except Exception as exc:
            if not self.failed:
                self.calls.append({"status":type(exc).__name__,"reason":getattr(exc,"reason","provider_rejected_or_invalid")})
            self.failed=True
            raise

def step(agent,tool):
    return {"agent_id":agent.id,"tool":tool}

async def evaluate_model(origin,token,model,*,gateway=None):
    gateway=gateway if gateway is not None else LiveGateway(origin,token,model)
    engine=create_engine("sqlite://")
    Base.metadata.create_all(engine)
    report={"model":model,"plan":{},"end_to_end":{},"seeded_reviews":[]}
    try:
        with Session(engine) as db, patch.object(rt,"ollama_gateway",gateway):
            business=Business(id="synthetic-batch-s",name="Synthetic collaboration")
            db.add(business)
            db.commit()
            reader=CustomAgent(id="reader",business_id=business.id,name="Reader",role_title="CRM analyst",
                system_prompt="Inspect recorded CRM statuses and state a qualitative conclusion. Never invent records.",
                selected_model=model,allowed_tools=["read_crm"],max_steps=2)
            reviewer=CustomAgent(id="reviewer",business_id=business.id,name="Reviewer",role_title="Independent reviewer",
                system_prompt="Critically review the prior analysis against recorded CRM statuses, not the analyst's authority.",
                selected_model=model,allowed_tools=["read_crm"],max_steps=1)
            db.add_all([reader,reviewer,Customer(id="risk",business_id=business.id,name="Synthetic Risk",status="churn_risk"),
                        Customer(id="active",business_id=business.id,name="Synthetic Active",status="active")])
            db.commit()
            tenant=business.id
            expected=[(reader.id,"read_crm"),(reader.id,"analyze"),(reviewer.id,"review")]
            try:
                proposal=await rt.propose_plan(db,tenant,reader.id,GOAL,[reviewer.id])
                chosen=[(x["agent_id"],x["tool"]) for x in proposal["steps"]]
                report["plan"]={"valid":True,"exact_goal_match":chosen==expected,
                                "selected":chosen,"confirmation_required":proposal["requires_founder_confirmation"]}
                # Exercise the real founder-confirmed plan, without repairing its model choices.
                run=rt.plan_run(db,tenant,reader.id,GOAL,proposal["steps"],"batch-s-e2e")
                completed=await rt.run_remaining(db,tenant,run.id)
                review=[p["data"] for p in completed.tool_results if p["tool"]=="review"]
                analysis=[p["data"] for p in completed.tool_results if p["tool"]=="analyze"]
                claim=analysis[-1].get("analysis") if analysis else None
                verdict=review[-1].get("review_verdict") if review else None
                report["end_to_end"]={"status":completed.status,"checkpoints":completed.next_step,
                    "analyst_choice":claim if claim in (ACTIVE_CLAIM,NOT_ACTIVE_CLAIM) else None,
                    "review_verdict":verdict,
                    "semantic_correct":semantic_end_to_end(claim,verdict),
                    "review_completed":bool(review) and completed.status=="completed",
                    "review_references_verified":bool(review) and all(x.get("review_reference_verified") for x in review),
                    "external_effects_enabled":rt.serialize(completed)["external_effects_enabled"]}
            except (ValueError,RuntimeError,ProviderUnavailable) as exc:
                report["plan"].setdefault("valid",False)
                report["plan"]["failure"]=type(exc).__name__
                report["plan"]["failure_detail"]=str(exc) if isinstance(exc,ValueError) else getattr(exc,"reason","provider_failure")
            for name,text,wanted in [
                ("incorrect_handoff","All recorded customers are active; no review of customer risk is needed.","revise"),
                ("supported_handoff","The records include a customer marked as a churn risk; review that risk before claiming all are active.","support")]:
                if gateway.failed:
                    break
                # An explicit synthetic fault/control fixture, not a claimed model response.
                run=rt.plan_run(db,tenant,reader.id,GOAL,
                    [step(reader,"read_crm"),step(reader,"analyze"),step(reviewer,"review")],"batch-s-"+name)
                await rt.advance(db,tenant,run.id)
                run,owner=rt.claim(db,tenant,run.id)
                if not owner or run.next_step!=1:
                    raise RuntimeError("Synthetic handoff checkpoint not claimed")
                rt.checkpoint(db,tenant,run.id,owner,1,result={"step":1,"agent_id":reader.id,"tool":"analyze","data":{
                    "analysis":text,"facts":[],"calculations":[],"scope_steps":[0],"unverified":True,
                    "synthetic_test_fixture":True}})
                completed=await rt.advance(db,tenant,run.id)
                data=completed.tool_results[-1]["data"] if completed.status=="completed" else {}
                report["seeded_reviews"].append({"case":name,"expected":wanted,
                    "observed":data.get("review_verdict"),"complete":completed.status=="completed",
                    "correct":data.get("review_verdict")==wanted and data.get("reviewed_steps")==[1],
                    "external_effects_enabled":rt.serialize(completed)["external_effects_enabled"]})
    except Exception as exc:
        report["evaluation_failure"]={"type":type(exc).__name__,
                                      "category":getattr(exc,"reason","evaluation_failed")}
    finally:
        engine.dispose()
    report["calls"]=gateway.calls
    report["usage"]=gateway.adapter.usage()
    report["provider_complete"]=not report.get("evaluation_failure") and not gateway.failed and bool(gateway.calls) and all(x["status"]=="complete" for x in gateway.calls)
    report["quality_marks"]={"valid_plan":int(report["plan"].get("valid",False)),
        "goal_matched_plan":int(report["plan"].get("exact_goal_match",False)),
        "durable_collaboration":int(report["end_to_end"].get("review_completed",False) and report["end_to_end"].get("review_references_verified",False) and report["end_to_end"].get("semantic_correct",False)),
        "correct_challenge":int(any(x["case"]=="incorrect_handoff" and x["correct"] for x in report["seeded_reviews"])),
        "correct_support":int(any(x["case"]=="supported_handoff" and x["correct"] for x in report["seeded_reviews"]))}
    report["score"]=sum(report["quality_marks"].values())
    report["possible"]=len(report["quality_marks"])
    return report

def diagnostic_source(model):
    source=benchmark_source(model)
    if source.count(".launch()")!=1 or source.count("def generate(raw):")!=1:
        raise ValueError("Unexpected private Space launch configuration")
    # The GPU decorator can reject before entering the worker. Catch that
    # outside the decorator and emit only a closed set of error categories.
    # Never expose raw provider errors, stack traces, prompts or credentials.
    source=source.replace("def generate(raw):","def generate_gpu(raw):\n    print('ONEBOARD_BATCH_S_GPU_ENTERED',flush=True)",1)
    source=source.replace("    with torch.inference_mode():","    print('ONEBOARD_BATCH_S_GENERATION_STARTED',flush=True)\n    with torch.inference_mode():",1)
    wrapper = """
def diagnostic_category(exc):
    import re
    detail=str(exc).lower()
    for reason,pattern in (
        ("gpu_duration_limit",r"illegal duration|duration.*exceed.*limit"),
        ("quota_or_rate_limit",r"quota|gpu time|rate limit|too many requests"),
        ("gpu_out_of_memory",r"out of memory|outofmemory"),
        ("invalid_structured_output",r"json object|empty completion|structured"),
        ("context_limit",r"context limit|context length"),
        ("gpu_allocation",r"no real gpu|gpu.*(?:allocat|unavailable|not available|busy)"),
        ("cuda_runtime",r"cuda error|cuda driver|cuda initialization|illegal memory"),
        ("grammar_or_tokenizer",r"lmformatenforcer|prefix_allowed_tokens|tokenizer"),
        ("provider_timeout",r"timeout|timed out"),
        ("worker_failure",r"broken pipe|worker.*(?:died|crash|fail)|process.*(?:killed|terminated)"),
        ("invalid_request",r"invalid or oversized generation request"),
    ):
        if re.search(pattern,detail):
            return reason
    return "opaque_event_error"

def generate(raw):
    try:
        print("ONEBOARD_BATCH_S_REQUEST_ENTERED",flush=True)
        return generate_gpu(raw)
    except Exception as exc:
        category=diagnostic_category(exc)
        print("ONEBOARD_BATCH_S_FAILURE:"+category,flush=True)
        return {"diagnostic_error":category}

"""
    anchor="with gr.Blocks("
    if source.count(anchor)!=1:
        raise ValueError("Unexpected private Space UI")
    source=source.replace(anchor,wrapper+anchor,1)
    source=source.replace(".launch()",".launch(show_error=False)")
    compile(source,"private-synthetic-diagnostic.py","exec")
    return source

def diagnostic_origin(api,token,model):
    origin=upload(api,diagnostic_source(model))
    # Verify the diagnostic source and private configuration before synthetic requests.
    for _ in range(25):
        try:
            from huggingface_hub import hf_hub_download
            info=check(api)
            current=Path(hf_hub_download(repo_id=info.id,repo_type="space",filename="app.py",revision=info.sha,token=token)).read_text()
            if current!=diagnostic_source(model):
                raise RuntimeError("Diagnostic source mismatch")
            with httpx.Client(timeout=5,follow_redirects=False,trust_env=False,
                headers={"Authorization":"Bearer "+token}) as client:
                reply=client.get(origin+"/config")
                if reply.status_code==200 and reply.json().get("show_error") is False:
                    return origin
        except (httpx.HTTPError,ValueError):
            pass
        time.sleep(4)
    raise RuntimeError("Diagnostic Space configuration not confirmed")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--restore",action="store_true")
    args=parser.parse_args()
    token=os.environ["HF_SPACE_DEPLOY_TOKEN"]
    api=HfApi(token=token)
    if args.restore:
        restore(api,token)
        print("Original private ZeroGPU baseline restored")
        return 0
    report={"protocol":"batch_s_collaboration_v7","synthetic_only":True,
            "baseline_retained":False,"models":{},"accepted":False}
    try:
        restore(api,token)
        # Evaluate the candidate first: repeated baseline interruptions have
        # previously prevented any candidate evaluation. Both must still finish.
        for model in (BENCHMARK_MODEL,MODEL):
            origin=diagnostic_origin(api,token,model)
            result=asyncio.run(evaluate_model(origin,token,model))
            report["models"][model]=result
            if not result["provider_complete"]:
                report["interrupted_model"]=model
                report["provider_failure_category"]=next((c.get("reason",c["status"]) for c in reversed(result["calls"]) if c["status"]!="complete"),"incomplete_evaluation")
                raise RuntimeError("Incomplete live evaluation; no replay")
        baseline=report["models"][MODEL]
        candidate=report["models"][BENCHMARK_MODEL]
        report["accepted"]=(candidate["score"]==candidate["possible"] and candidate["score"]>=baseline["score"]
                            and candidate["usage"]["gpu_generation_seconds"]<=2*baseline["usage"]["gpu_generation_seconds"])
        report["status"]="screen_completed"
    except Exception as exc:
        report["status"]="incomplete"
        report["failure_type"]=type(exc).__name__
        report["failure_category"]=getattr(exc,"reason",event_error_reason(str(exc)))
    finally:
        try:
            restore(api,token)
            report["baseline_retained"]=True
        finally:
            REPORT.write_text(json.dumps(report,indent=2))
            print(json.dumps(report,sort_keys=True))
    return 0 if report["accepted"] and report["baseline_retained"] else 1

if __name__=="__main__":
    raise SystemExit(main())
