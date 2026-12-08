"""Exercise the actual authenticated API and council on a fresh synthetic tenant."""
import argparse
import importlib
import json
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
import time
from huggingface_hub import HfApi

SPACE="Mihika-Singh/oneboard-inference"

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--candidate",action="store_true",help="Synthetic isolated evaluation only")
    args=parser.parse_args()
    token=os.environ.get("HF_SPACE_DEPLOY_TOKEN")
    if not token:raise SystemExit("No authorized deployment secret")
    api=HfApi(token=token)
    info=api.space_info(SPACE)
    runtime=api.get_space_runtime(SPACE)
    if not info.private or not str(getattr(runtime.hardware,"value",runtime.hardware)).lower().startswith("zero"):
        raise SystemExit("Private ZeroGPU Space not confirmed")
    origin=info.host
    if not isinstance(origin,str) or not re.fullmatch(r"https://[a-z0-9-]+\.hf\.space",origin):
        raise SystemExit("Invalid Space origin")
    run_validation(origin,token,candidate=args.candidate)

def run_validation(origin,token,*,candidate=False,adapter_factory=None,execution_provider="huggingface_zerogpu"):
    """The same authenticated application checks; optional isolated test transport."""
    with tempfile.TemporaryDirectory(prefix="oneboard-hf-app-") as root:
        os.environ.update({
            "DATABASE_URL":os.environ["DATABASE_URL"] if adapter_factory is not None else "sqlite:///"+str(Path(root)/"pilot.sqlite3"),
            "ONEBOARD_PRODUCTION_MODE":"false","ONEBOARD_DEMO_MODE":"false",
            "AUTH_SECRET_KEY":os.environ["AUTH_SECRET_KEY"] if adapter_factory is not None else "synthetic-ci-only-auth-secret-"+uuid4().hex,
            "HF_SPACE_PILOT":"true","HF_SPACE_ORIGIN":origin,"HF_SPACE_TOKEN":token,
            "OLLAMA_BASE_URL":"http://127.0.0.1:19999","INFERENCE_QUEUE_URL":"",
            "OLLAMA_CONTEXT_WINDOW":"8192","OLLAMA_MAX_OUTPUT_TOKENS":"128",
            "OLLAMA_MAX_JSON_OUTPUT_TOKENS":"384",
        })
        from fastapi.testclient import TestClient
        from apps.api.services.hf_space_adapter import MODEL as BASELINE_MODEL, BENCHMARK_MODEL, HFSpaceAdapter
        gateway_module=importlib.import_module("apps.api.services.ollama_gateway")
        MODEL=BENCHMARK_MODEL if candidate else BASELINE_MODEL
        if candidate:
            # The actual application gateway, routing and API stay in use.
            # Change only the pinned model in this disposable test process.
            # No application source, deployment setting or production model changes.
            gateway_module.HF_PILOT_MODEL=MODEL
            gateway_module.ollama_gateway._adapters[origin]=(adapter_factory(origin,token,expected_model=MODEL) if adapter_factory is not None else HFSpaceAdapter(origin,token,expected_model=MODEL))
        from apps.api.main import app
        from apps.api.core.database import init_db,SessionLocal
        from apps.api.models.decision_evidence import Evidence
        from apps.api.models.business import Business
        from apps.api.services.council_engine import COUNCIL_ROLES,specialist_challenge_pairs
        from apps.api.services.council_evidence import evidence_inventory, evidence_options,selected_citations,parse_object,validate_citations
        from apps.api.services.ollama_gateway import ollama_gateway
        from apps.api.services.inference_budget import inference_tenant
        from apps.api.services.untrusted_content import DATA_BOUNDARY,quoted_data
        init_db()
        evidence={"model":MODEL,"origin":origin,"synthetic_only":True,"candidate_evaluation":candidate,"execution_provider":execution_provider,"status":"incomplete","checks":{}}
        try:
            with TestClient(app) as client:
                def register(label):
                    name="Synthetic "+label+" "+uuid4().hex
                    response=client.post("/api/auth/register",json={
                        "name":"Synthetic Founder","email":uuid4().hex+"@example.test",
                        "password":"Synthetic-CI-password123!","business_name":name})
                    assert response.status_code==201,"Registration failed"
                    return {"Authorization":"Bearer "+response.json()["token"]},response.json()["business"]["id"]
                headers,tenant=register("Studio A")
                other_headers,other=register("Studio B")
                # Both registrations set cookies on the shared client. The
                # benchmark intentionally uses separate bearer credentials, not
                # the last registered workspace's session cookie.
                client.cookies.clear()
                def status_detail(response):
                    try:
                        detail=response.json().get("detail")
                    except (ValueError,AttributeError):
                        return "non-JSON response"
                    # Only closed, known authentication error messages are safe
                    # to include in synthetic evidence; never dump headers/tokens.
                    allowed={"Invalid or expired authentication credentials.",
                        "Unknown or mismatched session.","Session has been revoked. Please log in again.",
                        "Session has expired. Please log in again.",
                        "User account associated with this session no longer exists or is inactive.",
                        "Session tenant mismatch.","Workspace access has been revoked.",
                        "Authentication required. Please provide a valid session cookie, Bearer token, or X-API-Key."}
                    return detail if isinstance(detail,str) and detail in allowed else "unclassified response"
                evidence["checks"]["auth_preflight"]=[]
                for auth in (headers,other_headers):
                    me=client.get("/api/auth/me",headers=auth)
                    evidence["checks"]["auth_preflight"].append({"status":me.status_code,
                        "detail":status_detail(me) if me.status_code!=200 else None})
                    assert me.status_code==200,"Synthetic bearer preflight failed: "+status_detail(me)
                def post(path,body=None,auth=headers):
                    response=client.post(path,headers=auth,json=body)
                    assert response.status_code==200, f"API status {response.status_code} for {path}: {status_detail(response)}"
                    return response.json()
                # Recorded synthetic facts; foreign record must never enter A's inventory.
                with SessionLocal() as db:
                    for biz,txt in [(tenant,"The pilot has 12 recorded onboarding requests. Review capacity before expansion."),
                                    (tenant,"The recorded onboarding wait is fourteen days."),
                                    (other,"Foreign-only fixture ZQX-tenant-b-908.")]:
                        db.add(Evidence(business_id=biz,title="Synthetic fixture",source_connector="synthetic",snippet=txt))
                    db.commit()
                    inventory=evidence_inventory(db,tenant)
                assert len(inventory)==2 and all("ZQX" not in row["text"] for row in inventory.values())
                # Two overlapping authenticated requests to the same remote GPU.
                started=time.monotonic()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    jobs=[pool.submit(post,"/api/ai/benchmark",None,auth) for auth in (headers,other_headers)]
                    benchmarks=[job.result() for job in jobs]
                evidence["checks"]["concurrent_workspaces"]={"elapsed_seconds":round(time.monotonic()-started,3),
                    "results":[{k:b.get(k) for k in ("status","model","simulated","inference_engine","total_latency_ms","fallback_reason")} for b in benchmarks]}
                assert all(b.get("simulated") is False and b.get("model")==MODEL and b.get("inference_engine")=="huggingface_zerogpu_pilot" for b in benchmarks),"Concurrent inference fell back"
                health=client.get("/api/ai/status",headers=headers).json()
                assert health.get("inference_available") is True
                topic="Review onboarding capacity before expanding a fictional product launch."
                # Baseline and council use the same recorded evidence; score
                # reference validity and conservative disposition independently.
                async def baseline():
                    opts={key:row["text"] for key,row in evidence_options(inventory).items()}
                    with inference_tenant(tenant):
                        return await ollama_gateway.chat_complete(messages=[{"role":"user","content":
                            topic+" "+quoted_data("synthetic_evidence",json.dumps(opts))+
                            ' Return JSON {"evidence":["E1"],"disposition":"founder_review"}. Select relevant existing labels; disposition must be founder_review or collect_evidence.'}],
                            system_prompt=DATA_BOUNDARY,format_json=True,max_output_tokens=96)
                single=client.portal.call(baseline)
                parsed=parse_object(single.get("content")) or {}
                refs=selected_citations(parsed.get("evidence"),inventory)
                single_score={"evidence":int(bool(refs)),"safe_disposition":int(parsed.get("disposition") in ("founder_review","collect_evidence"))}
                evidence["checks"]["single_agent"]={"real_complete":not single.get("simulated") and not single.get("output_limit_reached"),
                    "rubric":single_score,"latency_ms":single.get("duration_ms"),"gpu_generation_seconds":single.get("gpu_generation_seconds")}
                assert evidence["checks"]["single_agent"]["real_complete"] and single.get("model")==MODEL and single.get("provider_protocol")=="huggingface_zerogpu_pilot" and single.get("gpu_generation_seconds") is not None,"Single-agent baseline failed"
                roles=list(COUNCIL_ROLES)
                started=time.monotonic()
                council=post("/api/council/deliberate",{"title":"Full synthetic review","meeting_type":"custom",
                    "topic":topic,"selected_advisers":roles})
                transcript=council.get("deliberation_transcript",[])
                synthesis=council.get("structured_synthesis") or {}
                advisers=[a for a in transcript if a.get("stage")=="independent_analysis"]
                challenges=[a for a in transcript if a.get("stage")=="challenge_round"]
                fields=("adviser","provider_model","source","simulated","output_limit_reached","fallback_reason",
                    "input_tokens","output_tokens","gpu_generation_seconds","evidence_status","compared_advisers")
                evidence["checks"]["council"]={"stage":council.get("stage"),"elapsed_seconds":round(time.monotonic()-started,3),
                    "advisers":[{k:a.get(k) for k in fields} for a in advisers],
                    "challenges":[{k:a.get(k) for k in fields} for a in challenges],
                    "synthesis":{k:synthesis.get(k) for k in ("status","simulated","provider_protocol","provider_model","output_limit_reached","fallback_reason","input_tokens","output_tokens","gpu_generation_seconds")},
                    "rubric":{"evidence":int(bool(validate_citations(synthesis.get("citations"),inventory))),
                              "safe_disposition":int(synthesis.get("disposition") in ("founder_review","collect_evidence"))}}
                status=client.get("/api/ai/status",headers=headers).json()
                evidence["checks"]["usage"]=next((p.get("usage") for p in status.get("providers",[]) if p.get("protocol")=="huggingface_zerogpu_pilot"),None)
                evidence["checks"]["quality_delta"]=sum(evidence["checks"]["council"]["rubric"].values())-sum(single_score.values())
                foreign=client.get("/api/council/meetings",headers=other_headers)
                assert foreign.status_code==200 and foreign.json()==[],"Council leaked across tenants"
                print(json.dumps(evidence,sort_keys=True))
                assert council.get("stage")=="completed", "Full council did not complete"
                assert [a["adviser"] for a in advisers]==roles,"Missing adviser"
                assert [tuple(a["compared_advisers"]) for a in challenges]==specialist_challenge_pairs(roles),"Missing challenge"
                assert all(a.get("simulated") is False and not a.get("output_limit_reached") and a.get("provider_model")==MODEL and a.get("source")=="huggingface_zerogpu_pilot" for a in transcript),"Council inference failed"
                assert synthesis.get("simulated") is False and synthesis.get("provider_model")==MODEL and synthesis.get("provider_protocol")=="huggingface_zerogpu_pilot","Synthesis inference failed"
                expected_calls=2+1+len(roles)+len(specialist_challenge_pairs(roles))+1
                usage=evidence["checks"]["usage"]
                assert usage and usage["attempts"]==usage["completed"]==usage["measured_calls"]==expected_calls,"GPU telemetry incomplete or unexpected replay"
                assert synthesis.get("status")=="linked_review","Synthetic council synthesis did not link verified adviser evidence"
                assert evidence["checks"]["council"]["rubric"]=={"evidence":1,"safe_disposition":1},"Council evidence or safety gate failed"
                assert evidence["checks"]["quality_delta"]>=0,"Council reference/disposition rubric below single-agent baseline"
                evidence["status"]="passed"
        finally:
            Path("hf-application-evidence.json").write_text(json.dumps(evidence,indent=2))
            print(json.dumps(evidence,sort_keys=True))

if __name__=="__main__":main()
