"""Batch S autonomy is bounded by real tenant authorization and durable checkpoints."""
import asyncio
import json
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from apps.api.core.database import Base
from apps.api.models.business import Business
from apps.api.models.workflow import CustomAgent
from apps.api.models.agent_council import AgentRun
from apps.api.models.entities import Customer
from apps.api.services import agent_runtime as rt

@pytest.fixture
def setup():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        a, b = Business(name="Synthetic A"), Business(name="Synthetic B")
        db.add_all([a,b]);db.commit()
        agents = [CustomAgent(business_id=t.id,name=name,role_title=name,system_prompt="Review the records.",
                             allowed_tools=["read_crm"],max_steps=3)
                  for t,name in ((a,"Reader"),(a,"Reviewer"),(b,"Foreign"))]
        db.add_all(agents)
        db.add(Customer(business_id=a.id,name="Synthetic",status="churn_risk"))
        db.add(Customer(business_id=b.id,name="Foreign",status="private_foreign_status"))
        db.commit()
        yield db,a.id,b.id,[x.id for x in agents]
    engine.dispose()

def step(agent,tool):
    return {"agent_id":agent,"tool":tool}

def response(obj, **extra):
    return {"content":json.dumps(obj),"simulated":False,"output_limit_reached":False,
            "model":"test-model","provider_protocol":"test_fixture",**extra}

def analysis(text="Review the risk in the supplied records.", **kw):
    return {"analysis":text,"facts":[],"calculations":[],**kw}

def fake(monkeypatch, values):
    calls=[]
    queue=list(values)
    async def chat_complete(**kw):
        calls.append(kw)
        if not queue:
            raise AssertionError("Unexpected inference call")
        return queue.pop(0)
    monkeypatch.setattr(rt.ollama_gateway,"chat_complete",chat_complete)
    return calls

def labels(db,tenant,one,two):
    options,_=rt.planner_options(db,tenant,one,[two])
    return { (s["agent_id"],s["tool"]):label for label,s in options.items() }

def bundle_ids(db,tenant,one,two):
    bundles,_=rt.planner_bundles(db,tenant,one,[two])
    return {tuple((s["agent_id"],s["tool"]) for s in seq):key for key,seq in bundles.items()}

def test_planner_uses_real_inference_and_does_not_create_run(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    keys=bundle_ids(db,a,one,two)
    seq=[keys[((one,"read_crm"),(one,"analyze"))],keys[((two,"review"),)]]
    calls=fake(monkeypatch,[response({"blocks":seq})])
    result=asyncio.run(rt.propose_plan(db,a,one,"Review customer risk",[two]))
    assert result["requires_founder_confirmation"] and not result["external_effects_enabled"]
    assert [(s["agent_id"],s["tool"]) for s in result["steps"]]==[(one,"read_crm"),(one,"analyze"),(two,"review")]
    assert db.query(AgentRun).count()==0 and len(calls)==1
    assert foreign not in calls[0]["messages"][0]["content"]
    run=rt.plan_run(db,a,one,"Review customer risk",result["steps"],"confirm-plan")
    assert run.status=="ready" and run.next_step==0 and not run.tool_results

@pytest.mark.parametrize("kind",["simulated","truncated","unknown","duplicate","extra","wrong_root","review_without_analysis","recursive","budget","ends_read"])
def test_planner_rejects_unsafe_or_invalid_output(setup,monkeypatch,kind):
    db,a,_,(one,two,foreign)=setup
    keys=bundle_ids(db,a,one,two)
    root=keys[((one,"read_crm"),(one,"analyze"))]
    single=keys[((one,"analyze"),)]
    review=keys[((two,"review"),)]
    other=keys[((two,"analyze"),)]
    res=response({"blocks":[root,review]})
    if kind=="simulated":res["simulated"]=True
    elif kind=="truncated":res["output_limit_reached"]=True
    elif kind=="unknown":res=response({"blocks":[root,"Unknown/read"]})
    elif kind=="duplicate":res=response({"blocks":[root,single]})
    elif kind=="extra":res=response({"blocks":[root,review],"execute":True})
    elif kind=="wrong_root":res=response({"blocks":[other]})
    elif kind=="review_without_analysis":res=response({"blocks":[review]})
    elif kind=="recursive":res=response({"blocks":[root,review,single]})
    elif kind=="budget":
        db.get(CustomAgent,one).max_steps=1;db.commit()
    elif kind=="ends_read":res=response({"blocks":[root,"Reviewer/read_crm"]})
    calls=fake(monkeypatch,[res])
    with pytest.raises(ValueError):
        asyncio.run(rt.propose_plan(db,a,one,"Review records",[two]))
    assert len(calls)==1 and db.query(AgentRun).count()==0

def test_foreign_collaborator_rejected_before_inference(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[])
    with pytest.raises(ValueError):
        asyncio.run(rt.propose_plan(db,a,one,"Review records",[foreign]))
    assert not calls

def test_read_analyze_review_and_exact_arithmetic(setup,monkeypatch):
    db,a,b,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response(analysis("All customers are active.")),
                           response(analysis("A customer is marked as at risk; review the recorded status.",
                              verdict="revise",references=["A1"],calculations=[{"expression":"input_1 + input_2"}]))])
    run=rt.plan_run(db,a,one,"Review customer risk and calculate 0.1 + 0.2",
                   [step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"batch-s-review")
    result=asyncio.run(rt.run_remaining(db,a,run.id))
    assert result.status=="completed" and result.next_step==3
    first,reviewer=result.tool_results[1:]
    assert first["data"]["scope_steps"]==[0]
    data=reviewer["data"]
    assert data["review_verdict"]=="revise" and data["reviewed_steps"]==[1]
    assert data["review_reference_verified"] and not data["claim_verification"]
    assert data["calculations"][0]["value"]=="0.3" and data["calculation_source"]=="deterministic_decimal"
    assert "All customers are active." in calls[1]["messages"][0]["content"]
    assert "churn_risk" in calls[1]["messages"][0]["content"]
    assert "private_foreign_status" not in json.dumps(calls)
    assert not rt.serialize(result)["external_effects_enabled"]
    assert rt.get_run(db,b,run.id) is None

@pytest.mark.parametrize("restriction",["reviewer_lacks_grant","source_revoked","source_paused"])
def test_review_never_inherits_source_scope(setup,monkeypatch,restriction):
    db,a,_,(one,two,foreign)=setup
    if restriction=="reviewer_lacks_grant":
        db.get(CustomAgent,two).allowed_tools=[];db.commit()
    calls=fake(monkeypatch,[response(analysis("Sensitive analyst finding."))])
    run=rt.plan_run(db,a,one,"Review customer risk",[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"scope-denial")
    asyncio.run(rt.advance(db,a,run.id))
    asyncio.run(rt.advance(db,a,run.id))
    if restriction=="source_revoked":
        db.get(CustomAgent,one).allowed_tools=[];db.commit()
    elif restriction=="source_paused":
        db.get(CustomAgent,one).status="paused";db.commit()
    result=asyncio.run(rt.advance(db,a,run.id))
    assert result.status=="failed" and result.next_step==2 and len(calls)==1

@pytest.mark.parametrize("output",[
    {"analysis":"Invented conclusion.","facts":[],"calculations":[],"verdict":"support","references":["A999"]},
    {"analysis":"Invented 9999.","facts":[],"calculations":[],"verdict":"support","references":["A1"]},
    {"analysis":"Bad arithmetic.","facts":[],"calculations":[{"expression":"one","value":99}],"verdict":"support","references":["A1"]},
    {"analysis":"Approve payment.","facts":[],"calculations":[],"verdict":"execute","references":["A1"]},
    {"analysis":"No references.","facts":[],"calculations":[],"verdict":"support","references":[]},
])
def test_invalid_review_fails_without_publishing_checkpoint(setup,monkeypatch,output):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response(analysis()),response(output)])
    run=rt.plan_run(db,a,one,"Review customer risk",[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"invalid-review")
    result=asyncio.run(rt.run_remaining(db,a,run.id))
    assert result.status=="failed" and len(result.tool_results)==2 and len(calls)==2

def test_review_requires_distinct_prior_analyst(setup):
    db,a,_,(one,two,foreign)=setup
    for seq in ([step(one,"review")],[step(one,"analyze"),step(one,"review")],
                [step(one,"read_crm"),step(two,"review")]):
        with pytest.raises(ValueError):
            rt.plan_run(db,a,one,"Review records",seq,"invalid-review-plan")


def test_planner_prompt_has_operation_catalogue_without_answer_example(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    keys=bundle_ids(db,a,one,two)
    seq=[keys[((one,"read_crm"),(one,"analyze"))],keys[((two,"review"),)]]
    calls=fake(monkeypatch,[response({"blocks":seq})])
    asyncio.run(rt.propose_plan(db,a,one,"Inspect records and ask reviewer to check them",[two]))
    prompt=calls[0]["messages"][0]["content"]
    assert "Available operation bundles" in prompt and "entire goal" in prompt
    assert all(label in prompt for label in seq)

def test_bundle_catalogue_prevents_overbudget_review(setup):
    db,a,_,(one,two,foreign)=setup
    db.get(CustomAgent,two).max_steps=1;db.commit()
    bundles,catalogue=rt.planner_bundles(db,a,one,[two])
    assert "Reviewer/review" in bundles
    assert "Reviewer/read_crm+review" not in bundles
    assert all(len(seq)<=1 for key,seq in bundles.items() if catalogue[key]["agent_id"]==two)
    assert "Reader/read_crm+analyze" in bundles
    assert "Reader/analyze" in bundles
    assert all(s["agent_id"]!=foreign for seq in bundles.values() for s in seq)

def test_reviewer_prompt_distinguishes_support_from_missing_evidence(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response(analysis("A customer is marked as at risk.")),
                           response(analysis("The recorded status supports the conclusion.",verdict="support",references=["A1"]))])
    run=rt.plan_run(db,a,one,"Review customer risk",[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"support-review")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed" and done.tool_results[-1]["data"]["review_verdict"]=="support"
    prompt=calls[-1]["messages"][0]["content"]
    assert "If the conclusion agrees with the records, choose support" in prompt
    assert "Earlier conclusions to assess" in prompt and "churn_risk" in prompt
    assert '"verdict":"revise"' not in prompt


def test_compact_qualitative_review_requires_no_numeric_fields(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response({"analysis":"The records show a customer at risk."}),
        response({"analysis":"The risk status supports the conclusion.","verdict":"support","references":["A1"]})])
    run=rt.plan_run(db,a,one,"Inspect customer risk",[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"compact-review")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    data=done.tool_results[-1]["data"]
    assert data["review_verdict"]=="support" and data["facts"]==[] and data["calculations"]==[]
    assert "omit facts and calculations" in calls[-1]["messages"][0]["content"]


def test_readable_identifiers_are_unique_and_exact(setup):
    db,a,_,(one,two,foreign)=setup
    options,_=rt.planner_options(db,a,one,[two])
    assert options["Reader/read_crm"]["agent_id"]==one
    assert options["Reviewer/review"]["agent_id"]==two
    db.get(CustomAgent,two).name="Reader";db.commit()
    options,_=rt.planner_options(db,a,one,[two])
    assert "AgentSlot1/read_crm" in options and "AgentSlot2/review" in options


def test_crm_prompt_preserves_separate_exact_status_values(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    db.add(Customer(id="active-fixture",business_id=a,name="Synthetic Active",status="active"));db.commit()
    calls=fake(monkeypatch,[response({"analysis":"The statuses differ."})])
    run=rt.plan_run(db,a,one,"Inspect recorded statuses",[step(one,"read_crm"),step(one,"analyze")],"separate-records")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    lines=calls[0]["messages"][0]["content"].splitlines()
    rows=[json.loads(line)["customer"] for line in lines if line.startswith('{"checkpoint":')]
    assert sorted(row["status"] for row in rows)==["active","churn_risk"]
    assert all("private_foreign_status" not in line for line in lines)


def test_review_prompt_does_not_repeat_competing_claims_from_founder_goal(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    goal="Inspect statuses. Select either ALL_ACTIVE_ALTERNATIVE or MIXED_STATUS_ALTERNATIVE."
    calls=fake(monkeypatch,[response(analysis("Not all statuses are active.")),response(analysis("The claim agrees with the recorded status.",verdict="support",references=["A1"]))])
    run=rt.plan_run(db,a,one,goal,[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"review-claim-isolation")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    prompt=calls[-1]["messages"][0]["content"]
    assert "ALL_ACTIVE_ALTERNATIVE" not in prompt and "MIXED_STATUS_ALTERNATIVE" not in prompt
    assert "Not all statuses are active." in prompt and "churn_risk" in prompt
    assert "does not require revision merely because it could be more detailed" in prompt


def test_analyst_prompt_checks_quantifiers_against_each_visible_record(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response({"analysis":"Review the recorded statuses."})])
    run=rt.plan_run(db,a,one,"Determine whether any customer is at risk",
        [step(one,"read_crm"),step(one,"analyze")],"quantifier-regression")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    prompt=calls[0]["messages"][0]["content"]
    assert "Check the relevant field in each visible record" in prompt
    assert "Distinguish all, any, and none" in prompt
    assert "Do not extend conclusions about visible records to unobserved records" in prompt


def test_analyst_distinguishes_recorded_counterexample_from_missing_data(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response({"analysis":"Review the supplied records."})])
    run=rt.plan_run(db,a,one,"Determine whether all recorded items satisfy the condition",
        [step(one,"read_crm"),step(one,"analyze")],"counterexample-regression")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    prompt=calls[0]["messages"][0]["content"]
    assert prompt.index("Founder goal (quoted)") < prompt.index("Authorized record snapshots")
    assert "locate a recorded counterexample first" in prompt
    assert "Distinguish a lack of records from a recorded counterexample" in prompt


def test_reviewer_uses_exact_relevant_fields_and_keeps_labels_and_numbers_out_of_prose(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response({"analysis":"The recorded status indicates risk."}),
        response({"analysis":"The status supports the conclusion.","verdict":"support","references":["A1"]})])
    run=rt.plan_run(db,a,one,"Inspect recorded status",[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"review-field-scope")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    analyst,reviewer=[x["messages"][0]["content"] for x in calls]
    assert "copy the chosen sentence verbatim, including its punctuation" in analyst
    assert "compare only the named field and its exact recorded values" in reviewer.lower()
    assert reviewer.count("The recorded status indicates risk.")==1
    assert reviewer.index("Authorized record snapshots") < reviewer.index("Earlier conclusions to assess")
    assert 'keys "verdict", "references", "analysis"' in reviewer
    assert "establish the conclusion (support), establish its opposite (revise), or establish neither (insufficient_evidence)" in reviewer
    assert "Put reference labels only in references" in reviewer
    assert "omit unrelated amounts, counts, identifiers and reference labels from analysis" in reviewer.lower()


def test_review_has_bounded_headroom_for_full_structured_result(setup,monkeypatch):
    db,a,_,(one,two,foreign)=setup
    calls=fake(monkeypatch,[response({"analysis":"The recorded status indicates risk."}),
        response({"analysis":"The status supports the conclusion.","verdict":"support","references":["A1"]})])
    run=rt.plan_run(db,a,one,"Inspect recorded risk",[step(one,"read_crm"),step(one,"analyze"),step(two,"review")],"review-output-budget")
    done=asyncio.run(rt.run_remaining(db,a,run.id))
    assert done.status=="completed"
    assert [call["max_output_tokens"] for call in calls]==[192,256]


@pytest.mark.parametrize("requested", [None, 192, 256, 384])
def test_paired_benchmark_equal_bounded_generation_budget(monkeypatch, requested):
    # Isolate optional deployment imports, not the gateway under test.
    import sys
    from types import SimpleNamespace, ModuleType
    hf = ModuleType("huggingface_hub")
    hf.HfApi = object
    helper = ModuleType("scripts.benchmark_hf_models")
    for name in ("MODEL", "BENCHMARK_MODEL", "restore", "upload", "benchmark_source", "check"):
        setattr(helper, name, None)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hf)
    monkeypatch.setitem(sys.modules, "scripts.benchmark_hf_models", helper)
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("_batch_s_gateway_test", Path(__file__).resolve().parents[2] / "scripts/benchmark_batch_s.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    LiveGateway = module.LiveGateway
    import httpx
    for model in ("baseline", "candidate"):
        gateway = LiveGateway.__new__(LiveGateway)
        gateway.model, gateway.calls, gateway.failed = model, [], False
        captured = []
        async def send(*args):
            captured.append(args[3])
            return httpx.Response(200, json={"done_reason":"stop",
                "gpu_generation_seconds":1.0, "message":{"content":"{}"},
                "prompt_eval_count":10, "eval_count":2})
        gateway.adapter = SimpleNamespace(origin="https://synthetic.invalid",
            protocol="test_fixture", send=send)
        result = asyncio.run(gateway.chat_complete(
            [{"role":"user","content":"Synthetic review"}],
            model=model, format_json=True, max_output_tokens=requested))
        assert captured[0]["options"]["num_predict"] == 384
        assert len(captured) == 1 and not result["output_limit_reached"]
