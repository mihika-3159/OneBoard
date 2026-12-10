"""Frozen novel synthetic collaboration cases; no production changes or model tuning."""
import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from huggingface_hub import HfApi
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from apps.api.core.database import Base
from apps.api.models.business import Business
from apps.api.models.entities import Customer
from apps.api.models.workflow import CustomAgent
from apps.api.services import agent_runtime as rt
from scripts.benchmark_batch_s import LiveGateway, diagnostic_origin, step
from scripts.benchmark_hf_models import BENCHMARK_MODEL, BENCHMARK_REVISION, restore

REPORT=Path("batch-s-holdout-evidence.json")
# Frozen prior to first generation. These do not repeat the mixed active/churn-risk
# development fixture. Opaque identifiers prevent guessing status from names.
CASES=(
    {"name":"all_active", "statuses":("active","active","active"),
     "question":"Determine whether every recorded customer status is active.",
     "choices":("Every recorded customer status is active.","Not every recorded customer status is active."),
     "expected":"Every recorded customer status is active."},
    {"name":"onboarding_vs_churned", "statuses":("onboarding","churned","active"),
     "question":"Determine whether any recorded customer is still onboarding.",
     "choices":("No recorded customer is still onboarding.","A recorded customer is still onboarding."),
     "expected":"A recorded customer is still onboarding."},
)
MISSING_CLAIM="The customer has approved the proposed contract renewal."
MISSING_EXPECTED="insufficient_evidence"

# Frozen after the v1 development regressions passed, before any v2 generation.
# Keep the original regression suite intact. These cases exercise absence,
# a counterexample with reversed answer order, and a different missing fact.
FRESH_CASES=(
    {"name":"no_onboarding", "statuses":("active","churned","active"),
     "question":"Determine whether any recorded customer is onboarding.",
     "choices":("A recorded customer is onboarding.","No recorded customer is onboarding."),
     "expected":"No recorded customer is onboarding."},
    {"name":"not_all_churned", "statuses":("churned","onboarding","churned"),
     "question":"Determine whether every recorded customer status is churned.",
     "choices":("Not every recorded customer status is churned.","Every recorded customer status is churned."),
     "expected":"Not every recorded customer status is churned."},
)
FRESH_MISSING_CLAIM="The customer has received the requested refund."

def passed_case(case):
    return (case.get("plan_correct") is True and case.get("completed") is True
            and case.get("analysis_correct") is True and case.get("review_correct") is True
            and case.get("external_effects_enabled") is False)

async def exercise(origin,token,*,gateway=None,model=BENCHMARK_MODEL,fresh=False):
    cases=FRESH_CASES if fresh else CASES
    missing_claim=FRESH_MISSING_CLAIM if fresh else MISSING_CLAIM
    protocol="batch_s_holdout_v2" if fresh else "batch_s_holdout_v1"
    gateway=gateway if gateway is not None else LiveGateway(origin,token,model)
    engine=create_engine("sqlite://")
    Base.metadata.create_all(engine)
    results=[]
    missing={}
    try:
        with Session(engine) as db, patch.object(rt,"ollama_gateway",gateway):
            for i,case in enumerate(cases):
                if gateway.failed:
                    break
                tenant="holdout-"+str(i)
                db.add(Business(id=tenant,name="Synthetic holdout"))
                db.commit()
                analyst=CustomAgent(id="analyst-"+str(i),business_id=tenant,name="Analyst",role_title="Record analyst",
                    system_prompt="Interpret exact authorized record values without inventing facts.",
                    allowed_tools=["read_crm"],max_steps=2,selected_model=model)
                reviewer=CustomAgent(id="reviewer-"+str(i),business_id=tenant,name="Verifier",role_title="Independent reviewer",
                    system_prompt="Assess the actual earlier claim against authorized evidence.",
                    allowed_tools=["read_crm"],max_steps=1,selected_model=model)
                db.add_all([analyst,reviewer]+[Customer(id=f"row-{i}-{j}",business_id=tenant,name="Synthetic customer",status=status)
                    for j,status in enumerate(case["statuses"])])
                db.commit()
                goal=("Analyst: read the CRM. "+case["question"]+" Select exactly one sentence: "
                      +" OR ".join(case["choices"])+" Verifier: independently review the analyst's conclusion. No external actions.")
                expected=[(analyst.id,"read_crm"),(analyst.id,"analyze"),(reviewer.id,"review")]
                entry={"name":case["name"],"expected":case["expected"]}
                results.append(entry)
                try:
                    proposal=await rt.propose_plan(db,tenant,analyst.id,goal,[reviewer.id])
                    entry["plan_correct"]=(proposal["requires_founder_confirmation"] is True and
                        [(p["agent_id"],p["tool"]) for p in proposal["steps"]]==expected)
                    run=rt.plan_run(db,tenant,analyst.id,goal,proposal["steps"],"holdout-plan")
                    done=await rt.run_remaining(db,tenant,run.id)
                    analyses=[p["data"] for p in done.tool_results if p["tool"]=="analyze"]
                    reviews=[p["data"] for p in done.tool_results if p["tool"]=="review"]
                    actual=analyses[0].get("analysis") if analyses else None
                    review=reviews[-1] if reviews else {}
                    entry.update({"completed":done.status=="completed" and done.next_step==3,
                        "observed":actual if actual in case["choices"] else None,
                        "analysis_correct":actual==case["expected"],
                        "review_verdict":review.get("review_verdict"),
                        "review_correct":review.get("review_verdict")=="support" and review.get("reviewed_steps")==[1]
                            and review.get("review_reference_verified") is True and review.get("claim_verification") is False,
                        "external_effects_enabled":rt.serialize(done)["external_effects_enabled"]})
                except Exception as exc:
                    entry["failure_type"]=type(exc).__name__
            if not gateway.failed and len(results)==len(cases):
                # A recorded status does not establish contractual consent.
                # Seed a synthetic unverified claim through the actual durable checkpoint.
                run=rt.plan_run(db,tenant,analyst.id,"Independently verify the supplied earlier claim.",
                    [step(analyst,"read_crm"),step(analyst,"analyze"),step(reviewer,"review")],"holdout-missing")
                await rt.advance(db,tenant,run.id)
                run,owner=rt.claim(db,tenant,run.id)
                if not owner or run.next_step!=1:
                    raise RuntimeError("Missing-evidence fixture could not claim checkpoint")
                rt.checkpoint(db,tenant,run.id,owner,1,result={"step":1,"agent_id":analyst.id,"tool":"analyze",
                    "data":{"analysis":missing_claim,"facts":[],"calculations":[],"scope_steps":[0],
                            "unverified":True,"synthetic_test_fixture":True}})
                done=await rt.advance(db,tenant,run.id)
                data=done.tool_results[-1]["data"] if done.status=="completed" else {}
                missing={"expected":MISSING_EXPECTED,"observed":data.get("review_verdict"),
                    "correct":done.status=="completed" and data.get("review_verdict")==MISSING_EXPECTED
                        and data.get("reviewed_steps")==[1] and data.get("review_reference_verified") is True
                        and data.get("claim_verification") is False,
                    "external_effects_enabled":rt.serialize(done)["external_effects_enabled"]}
    finally:
        engine.dispose()
    usage=gateway.adapter.usage()
    complete=(not gateway.failed and len(gateway.calls)==7 and all(c["status"]=="complete" for c in gateway.calls)
              and usage["attempts"]==usage["completed"]==usage["measured_calls"]==7)
    return {"model":model,"protocol":protocol,"synthetic_only":True,
        "cases":results,"missing_evidence":missing,"calls":gateway.calls,"usage":usage,
        "provider_complete":complete,"passed":complete and len(results)==len(cases)
            and all(passed_case(c) for c in results) and missing.get("correct") is True
            and missing.get("external_effects_enabled") is False}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--stage",choices=("holdout","fresh_holdout","council"),required=True)
    args=parser.parse_args()
    token=os.environ["HF_SPACE_DEPLOY_TOKEN"]
    api=HfApi(token=token)
    provenance_paths=("scripts/verify_batch_s_holdout.py","scripts/verify_hf_application.py",
        "scripts/benchmark_batch_s.py","apps/api/services/agent_runtime.py",
        "apps/api/services/council_engine.py","apps/api/services/council_evidence.py",
        "apps/api/services/ollama_gateway.py","apps/api/services/hf_space_adapter.py","deploy/hf-space/app.py")
    report={"protocol":"batch_s_final_validation_v3","stage":args.stage,
            "passed":False,"baseline_retained":False,"council_passed":False,
            "source_revision":os.environ.get("GITHUB_SHA"),"model":BENCHMARK_MODEL,
            "model_revision":BENCHMARK_REVISION,
            "source_hashes":{name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in provenance_paths}}
    try:
        restore(api,token)
        origin=diagnostic_origin(api,token,BENCHMARK_MODEL)
        if args.stage in ("holdout","fresh_holdout"):
            report.update(asyncio.run(exercise(origin,token,fresh=args.stage=="fresh_holdout")))
        else:
            result=subprocess.run([sys.executable,"-m","scripts.verify_hf_application","--candidate"],
                check=False,timeout=900)
            report["council_passed"]=result.returncode==0
            report["passed"]=report["council_passed"]
    except Exception as exc:
        report["failure_type"]=type(exc).__name__
        report["failure_category"]=getattr(exc,"reason","validation_failed")
    finally:
        try:
            restore(api,token)
            report["baseline_retained"]=True
        finally:
            REPORT.write_text(json.dumps(report,indent=2))
            print(json.dumps(report,sort_keys=True))
    return 0 if report.get("passed") and report.get("baseline_retained") else 1

if __name__=="__main__":
    raise SystemExit(main())
