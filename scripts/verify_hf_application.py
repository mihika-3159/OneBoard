"""Exercise the actual authenticated API and council on a fresh synthetic tenant."""
import json
import os
import re
import tempfile
from pathlib import Path
from uuid import uuid4
from huggingface_hub import HfApi

SPACE="Mihika-Singh/oneboard-inference"

def main():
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
    with tempfile.TemporaryDirectory(prefix="oneboard-hf-app-") as root:
        os.environ.update({
            "DATABASE_URL":"sqlite:///"+str(Path(root)/"pilot.sqlite3"),
            "ONEBOARD_PRODUCTION_MODE":"false","ONEBOARD_DEMO_MODE":"false",
            "AUTH_SECRET_KEY":"synthetic-ci-only-auth-secret-"+uuid4().hex,
            "HF_SPACE_PILOT":"true","HF_SPACE_ORIGIN":origin,"HF_SPACE_TOKEN":token,
            "OLLAMA_BASE_URL":"http://127.0.0.1:19999","INFERENCE_QUEUE_URL":"",
            "OLLAMA_CONTEXT_WINDOW":"4096","OLLAMA_MAX_OUTPUT_TOKENS":"128",
            "OLLAMA_MAX_JSON_OUTPUT_TOKENS":"384",
        })
        from fastapi.testclient import TestClient
        from apps.api.main import app
        from apps.api.core.database import init_db
        from apps.api.services.hf_space_adapter import MODEL
        init_db()
        evidence={"model":MODEL,"origin":origin,"synthetic_only":True,"checks":{}}
        try:
            with TestClient(app) as client:
                registration=client.post("/api/auth/register",json={
                    "name":"Synthetic Founder","email":uuid4().hex+"@example.test",
                    "password":"Synthetic-CI-password123!","business_name":"Synthetic Studio"})
                assert registration.status_code==201,"Registration failed"
                headers={"Authorization":"Bearer "+registration.json()["token"]}
                def post(path,body=None):
                    response=client.post(path,headers=headers,json=body)
                    assert response.status_code==200, f"API status {response.status_code} for {path}"
                    return response.json()
                benchmark=post("/api/ai/benchmark")
                evidence["checks"]["benchmark"]={k:benchmark.get(k) for k in ("status","model","simulated","inference_engine","total_latency_ms","fallback_reason")}
                assert benchmark.get("simulated") is False and benchmark.get("model")==MODEL and benchmark.get("inference_engine")=="huggingface_zerogpu_pilot","Benchmark fell back"
                health=client.get("/api/ai/status",headers=headers).json()
                evidence["checks"]["health"]={"inference_available":health.get("inference_available"),"requested_model":health.get("requested_model")}
                assert health.get("inference_available") is True
                # Two GPU calls: one adviser plus synthesis. Deliberately not a
                # full council load test against the limited free daily quota.
                council=post("/api/council/deliberate",{"title":"Synthetic review","meeting_type":"custom",
                    "topic":"Identify what evidence is needed before deciding on a fictional product launch.",
                    "selected_advisers":["Chief of Staff"]})
                transcript=council.get("deliberation_transcript",[])
                synthesis=council.get("structured_synthesis") or {}
                evidence["checks"]["council"]={"stage":council.get("stage"),
                    "advisers":[{k:a.get(k) for k in ("adviser","provider_model","source","simulated","output_limit_reached","fallback_reason")} for a in transcript],
                    "synthesis":{k:synthesis.get(k) for k in ("simulated","provider_protocol","provider_model","output_limit_reached","fallback_reason")}}
                print(json.dumps(evidence,sort_keys=True))
                assert council.get("stage")=="completed", "Council did not complete"
                assert transcript and all(a.get("simulated") is False and a.get("provider_model")==MODEL and a.get("source")=="huggingface_zerogpu_pilot" for a in transcript),"Adviser inference failed"
                assert synthesis.get("simulated") is False and synthesis.get("provider_model")==MODEL and synthesis.get("provider_protocol")=="huggingface_zerogpu_pilot","Synthesis inference failed"
                evidence["status"]="passed"
        finally:
            Path("hf-application-evidence.json").write_text(json.dumps(evidence,indent=2))

if __name__=="__main__":main()
