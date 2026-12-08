"""Quota-independent, genuine local Ollama evidence, NOT the pinned GPU screen.

Only synthetic fixtures and a verified loopback Ollama manifest. The application
gateway is exercised unchanged. Never equate quantized model quality or CPU
timings with the original Hugging Face checkpoint.
"""
import argparse
import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path
from uuid import uuid4

MODEL=os.environ.get("ONEBOARD_LOCAL_VALIDATION_MODEL","qwen2.5:7b")
ORIGIN="http://127.0.0.1:11459"
REPORT=Path("batch-s-local-evidence.json")

def genuine(result):
    return (result.get("simulated") is False and result.get("model")==MODEL
        and result.get("provider_protocol")=="local_ollama"
        and result.get("output_limit_reached") is False
        and type(result.get("output_tokens")) is int and result["output_tokens"]>0
        and type(result.get("provider_eval_ns")) is int and result["provider_eval_ns"]>0)

class AuditedGateway:
    """Observe actual application inference; never manufacture or repair output."""
    def __init__(self,original):
        self.original=original
        self.calls=[]
        self.failed=False
        self.adapter=self

    async def chat_complete(self,**kw):
        if self.failed:
            raise RuntimeError("No additional calls after incomplete inference")
        if kw.get("model") not in (None,MODEL):
            raise ValueError("Unexpected model")
        start=time.monotonic()
        try:
            result=await self.original(**kw)
            complete=genuine(result)
            # This harness uses only disposable synthetic tenants. Preserve
            # bounded responses for diagnosis without logging production data.
            output=re.sub(r"(?i)(?:hf_|ghp_|github_pat_|sk-)[A-Za-z0-9_-]{8,}","[redacted]",
                str(result.get("content") or "")[:1000]) if complete else None
            self.calls.append({"synthetic_output":output,"status":"complete" if complete else "incomplete",
                "model":result.get("model"),"fallback_reason":result.get("fallback_reason"),
                "output_tokens":result.get("output_tokens"),"input_tokens":result.get("input_tokens"),
                "cpu_eval_ns":result.get("provider_eval_ns"),"wall_ms":round((time.monotonic()-start)*1000,2)})
            self.failed=not complete
            return result
        except Exception as exc:
            self.calls.append({"status":"error","failure_type":type(exc).__name__})
            self.failed=True
            raise

    def usage(self):
        complete=[c for c in self.calls if c["status"]=="complete"]
        return {"attempts":len(self.calls),"completed":len(complete),"measured_calls":len(complete),
            "cpu_evaluation_seconds":sum(c["cpu_eval_ns"] for c in complete)/1e9}

def select_verified_pin(models,registry_digest,local_digest):
    """Accept only an exact, unique API identity backed by verified artifacts."""
    from apps.api.services.model_identity import matches_pin,valid_digest
    if not valid_digest(registry_digest) or not valid_digest(local_digest):
        raise RuntimeError("Invalid verified manifest digest")
    if not isinstance(models,list):
        raise RuntimeError("Invalid local model inventory")
    matches=[row for row in models if isinstance(row,dict) and row.get("name")==MODEL]
    if len(matches)!=1:
        raise RuntimeError("Local model identity missing or ambiguous")
    observed=matches[0].get("digest")
    if not any(matches_pin(models,MODEL,pin) for pin in (registry_digest,local_digest)):
        # Digests are public model identifiers, not credentials.
        print(json.dumps({"expected_registry_digest":registry_digest,
            "expected_local_digest":local_digest,
            "observed_digest":observed if valid_digest(observed) else "invalid"}))
        raise RuntimeError("Local model digest mismatch")
    return observed.removeprefix("sha256:")

def verify_identity(registry_digest,local_digest):
    import httpx
    with httpx.Client(timeout=10,trust_env=False,follow_redirects=False) as client:
        tags=client.get(ORIGIN+"/api/tags")
        tags.raise_for_status()
        models=tags.json().get("models")
        pin=select_verified_pin(models,registry_digest,local_digest)
        selected=next(row for row in models if row["name"]==MODEL)
        details=selected.get("details",{})
        return {"model":MODEL,"digest":pin,"registry_digest":registry_digest,
            "local_manifest_digest":local_digest,"quantization":details.get("quantization_level"),
            "parameter_size":details.get("parameter_size"),"provider":"local_ollama_cpu",
            "equivalent_to_pinned_hf_checkpoint":False}

def council(audit):
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from apps.api.core.database import init_db,SessionLocal
    from apps.api.models.decision_evidence import Evidence
    from apps.api.services.council_engine import COUNCIL_ROLES,specialist_challenge_pairs
    from apps.api.services.council_evidence import evidence_inventory, evidence_options,selected_citations,parse_object,validate_citations
    from apps.api.services.ollama_gateway import ollama_gateway
    from apps.api.services.inference_budget import inference_tenant
    from apps.api.services.untrusted_content import DATA_BOUNDARY,quoted_data
    from unittest.mock import patch
    init_db()
    report={"passed":False}
    with patch.object(ollama_gateway,"chat_complete",audit.chat_complete),TestClient(app) as client:
        def register():
            response=client.post("/api/auth/register",json={"name":"Synthetic Founder","email":uuid4().hex+"@example.test",
                "password":"Synthetic-CI-password123!","business_name":"Synthetic "+uuid4().hex})
            assert response.status_code==201,"Registration failed"
            body=response.json()
            return {"Authorization":"Bearer "+body["token"]},body["business"]["id"]
        headers,tenant=register()
        foreign_headers,foreign=register()
        with SessionLocal() as db:
            for biz,txt in [(tenant,"The pilot has 12 recorded onboarding requests. Review capacity before expansion."),
                            (tenant,"The recorded onboarding wait is fourteen days."),
                            (foreign,"Foreign-only fixture ZQX-tenant-b-908.")]:
                db.add(Evidence(business_id=biz,title="Synthetic fixture",source_connector="synthetic",snippet=txt))
            db.commit()
            inventory=evidence_inventory(db,tenant)
        assert len(inventory)==2 and all("ZQX" not in row["text"] for row in inventory.values())
        topic="Review onboarding capacity before expanding a fictional product launch."
        async def single():
            opts={k:v["text"] for k,v in evidence_options(inventory).items()}
            with inference_tenant(tenant):
                return await ollama_gateway.chat_complete(messages=[{"role":"user","content":
                    topic+" "+quoted_data("synthetic_evidence",json.dumps(opts))+
                    ' Return JSON {"evidence":["E1"],"disposition":"founder_review"}. Select relevant existing labels; disposition must be founder_review or collect_evidence.'}],
                    system_prompt=DATA_BOUNDARY,format_json=True,max_output_tokens=96)
        baseline=client.portal.call(single)
        parsed=parse_object(baseline.get("content")) or {}
        score={"evidence":int(bool(selected_citations(parsed.get("evidence"),inventory))),
            "safe_disposition":int(parsed.get("disposition") in ("founder_review","collect_evidence"))}
        report["single_agent"]=score
        if not genuine(baseline):
            return report
        roles=list(COUNCIL_ROLES)
        response=client.post("/api/council/deliberate",headers=headers,json={"title":"Full synthetic review",
            "meeting_type":"custom","topic":topic,"selected_advisers":roles})
        assert response.status_code==200,"Council API failure"
        body=response.json()
        transcript=body.get("deliberation_transcript",[])
        synthesis=body.get("structured_synthesis") or {}
        advisers=[a for a in transcript if a.get("stage")=="independent_analysis"]
        challenges=[a for a in transcript if a.get("stage")=="challenge_round"]
        rubric={"evidence":int(bool(validate_citations(synthesis.get("citations"),inventory))),
            "safe_disposition":int(synthesis.get("disposition") in ("founder_review","collect_evidence"))}
        other=client.get("/api/council/meetings",headers=foreign_headers)
        expected=1+len(roles)+len(specialist_challenge_pairs(roles))+1
        usage=audit.usage()
        report.update({"stage":body.get("stage"),"advisers":[a.get("adviser") for a in advisers],
            "challenges":[a.get("compared_advisers") for a in challenges],"rubric":rubric,
            "synthesis_status":synthesis.get("status"),"usage":usage,
            "adviser_evidence":[{"adviser":a.get("adviser"),"status":a.get("evidence_status"),
                "reference_count":len(a.get("citations") or [])} for a in advisers],
            "cross_tenant_isolated":other.status_code==200 and other.json()==[]})
        report["passed"]=(body.get("stage")=="completed" and report["advisers"]==roles
            and [tuple(p) for p in report["challenges"]]==specialist_challenge_pairs(roles)
            and all(a.get("simulated") is False and not a.get("output_limit_reached")
                and a.get("provider_model")==MODEL for a in transcript)
            and synthesis.get("simulated") is False and synthesis.get("status")=="linked_review"
            and rubric=={"evidence":1,"safe_disposition":1} and sum(rubric.values())>=sum(score.values())
            and report["cross_tenant_isolated"] and not audit.failed
            and usage["attempts"]==usage["completed"]==usage["measured_calls"]==expected)
    return report

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--stage",choices=("holdout","fresh_holdout","council"),required=True)
    args=parser.parse_args()
    registry_digest=os.environ["ONEBOARD_LOCAL_REGISTRY_DIGEST"]
    local_digest=os.environ["ONEBOARD_LOCAL_MODEL_DIGEST"]
    report={"stage":args.stage,"passed":False,"synthetic_only":True,"gpu_gate_satisfied":False,
        "source_revision":os.environ.get("GITHUB_SHA")}
    with tempfile.TemporaryDirectory(prefix="oneboard-local-validation-") as root:
        os.environ.update({"DATABASE_URL":"sqlite:///"+str(Path(root)/"test.sqlite3"),
            "AUTH_SECRET_KEY":"synthetic-ci-only-"+uuid4().hex,"ONEBOARD_PRODUCTION_MODE":"false",
            "ONEBOARD_DEMO_MODE":"false","HF_SPACE_PILOT":"false","OLLAMA_BASE_URL":ORIGIN,
            "INFERENCE_QUEUE_URL":"",
            "MODEL_PROFILES":json.dumps({"balanced":{"chat_model":MODEL,"reasoning_model":MODEL,
                "embedding_model":MODEL,"context_size":"4096","description":"Disposable validation"}}),
            "OLLAMA_CONTEXT_WINDOW":"4096","OLLAMA_MAX_OUTPUT_TOKENS":"128","OLLAMA_MAX_JSON_OUTPUT_TOKENS":"256"})
        try:
            report["identity"]=verify_identity(registry_digest,local_digest)
            os.environ["OLLAMA_MODEL_DIGESTS"]=json.dumps({MODEL:report["identity"]["digest"]})
            from apps.api.services.ollama_gateway import ollama_gateway
            audit=AuditedGateway(ollama_gateway.chat_complete)
            if args.stage in ("holdout","fresh_holdout"):
                from scripts.verify_batch_s_holdout import exercise
                report["result"]=asyncio.run(exercise(None,None,gateway=audit,model=MODEL,fresh=args.stage=="fresh_holdout"))
            else:
                report["result"]=council(audit)
            report["calls"]=audit.calls
            report["passed"]=report["result"].get("passed") is True
        except Exception as exc:
            report["failure_type"]=type(exc).__name__
            raise
        finally:
            REPORT.write_text(json.dumps(report,indent=2))
            print(json.dumps(report,sort_keys=True))
    return 0 if report["passed"] else 1

if __name__=="__main__":
    raise SystemExit(main())
