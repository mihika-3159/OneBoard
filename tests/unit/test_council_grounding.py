"""Council grounding regressions: isolated SQLite, no real Ollama or integrations."""
import asyncio
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.core.database import Base
import apps.api.models.business  # noqa: F401
import apps.api.models.entities  # noqa: F401
import apps.api.models.goals_tasks  # noqa: F401
import apps.api.models.workflow  # noqa: F401
import apps.api.models.memory  # noqa: F401
import apps.api.models.agent_council  # noqa: F401
import apps.api.models.decision_evidence  # noqa: F401
import apps.api.models.integrations  # noqa: F401
from apps.api.models.business import Business
from apps.api.models.entities import Expense, Invoice
from apps.api.models.agent_council import CouncilMeeting
from apps.api.models.decision_evidence import Decision, Evidence
import json
from apps.api.models.goals_tasks import Task
from apps.api.services.council_engine import council_engine


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def business(db, name="Founder Company", cash=0):
    record = Business(name=name, current_cash_balance=cash)
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def deliberate(db, business_id, topic, advisers=None):
    return asyncio.run(council_engine.conduct_deliberation(
        db=db, business_id=business_id, title="Review", meeting_type="custom",
        topic=topic, selected_advisers=advisers
    ))


async def offline_response(**kwargs):
    return {
        "simulated": True,
        "content": "Northstar Studio has $132,840 cash and $18,450 MRR; price is $59.",
        "model": "simulated"
    }


def test_offline_council_never_presents_canned_business_claims(db):
    a = business(db)
    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",
               side_effect=offline_response):
        meeting = deliberate(db, a.id, "Reduce onboarding support delays",
                             ["Finance Adviser", "Operations Adviser"])
    text = meeting.synthesis_summary + " ".join(
        entry["content"] for entry in meeting.deliberation_transcript
    )
    assert "132,840" not in text
    assert "18,450" not in text
    assert "Northstar Studio" not in text
    assert "Reduce onboarding support delays" in text
    assert "no LLM inference" in meeting.synthesis_summary
    assert all(item["simulated"] for item in meeting.deliberation_transcript)
    assert meeting.areas_of_agreement == []
    assert meeting.areas_of_disagreement == []


def test_offline_council_never_replaces_inference_with_financial_rules(db):
    a = business(db, cash=100)
    db.add(Expense(business_id=a.id, category="Hosting", vendor="Host",
                   amount=200, billing_period="monthly"))
    db.commit()
    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",
               side_effect=offline_response) as gateway:
        meeting = deliberate(db, a.id, "Improve customer onboarding",
                             ["Finance Adviser", "Operations Adviser"])
    assert gateway.call_count == 1
    assert meeting.stage == "partial"
    assert meeting.recommended_actions == []
    with pytest.raises(ValueError):
        council_engine.approve_meeting_decision(db, a.id, meeting.id)


def test_invalid_advisers_rejected_without_persisting_meeting(db):
    a = business(db)
    for advisers in ([], ["Unknown Adviser"], ["Finance Adviser", "Finance Adviser"]):
        with pytest.raises(ValueError):
            deliberate(db, a.id, "Audit operations", advisers)
    assert db.query(CouncilMeeting).count() == 0


def test_live_synthesis_receives_real_positions_and_labels_unverified(db):
    a = business(db)
    prompts = []

    async def online_response(**kwargs):
        prompt = kwargs["messages"][0]["content"]
        prompts.append(prompt)
        if "Actual adviser positions:" in prompt:
            return {"simulated": False, "content": "Review evidence before action"}
        if "position:" in prompt:
            return {"simulated": False, "content": "Possible capacity trade-off"}
        return {"simulated": False, "content": "Review staffing capacity and service delays"}

    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",
               side_effect=online_response):
        meeting = deliberate(db, a.id, "Reduce support response times",
                             ["Operations Adviser", "Customer Success Adviser"])
    assert "Review staffing capacity and service delays" in prompts[-1]
    assert "Possible capacity trade-off" in prompts[-1]
    assert "unverified" in meeting.synthesis_summary.lower()
    assert meeting.deliberation_transcript[-1]["stage"] == "challenge_round"
    assert not any(entry["simulated"] for entry in meeting.deliberation_transcript)


def test_approval_has_no_fabricated_forecasts_and_cannot_replay_or_cross_tenant(db):
    a, b = business(db, "A"), business(db, "B")
    db.add(Evidence(business_id=a.id,title="Privacy",source_connector="fixture",
                    snippet="Customer privacy review remains outstanding."))
    db.commit()

    async def live_response(**kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "Actual adviser positions:" in prompt:
            return {"simulated": False, "content": json.dumps({"argument_ids":["argument-1"],"evidence":["E1"]})}
        return {"simulated": False, "content": json.dumps({"position":"Review the outstanding customer privacy issue.","evidence":["E1"],"forecast":None})}

    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",
               side_effect=live_response):
        meeting = deliberate(db, a.id, "Assess privacy risks", ["Risk and Compliance Adviser"])
    assert meeting.stage == "completed"
    assert meeting.recommended_actions[0]["source"] == "model_selected_argument"
    assert meeting.recommended_actions[0]["title"] == "Review the outstanding customer privacy issue."
    with pytest.raises(ValueError):
        council_engine.approve_meeting_decision(db, b.id, meeting.id)
    decision = council_engine.approve_meeting_decision(db, a.id, meeting.id)
    assert decision.assumptions == []
    assert decision.expected_outcomes == []
    assert decision.planned_actions == meeting.recommended_actions
    assert db.query(Task).filter(Task.business_id == a.id, Task.decision_id == decision.id).count() == 1
    with pytest.raises(ValueError):
        council_engine.approve_meeting_decision(db, a.id, meeting.id)
    assert db.query(Decision).filter(Decision.business_id == a.id).count() == 1
    assert db.query(Task).filter(Task.business_id == a.id).count() == 1


def test_full_local_council_compacts_oversized_synthesis_without_losing_evidence(db,monkeypatch):
    from apps.api.services.council_engine import COUNCIL_ROLES
    from apps.api.services.inference_controls import fit_prompt
    from apps.api.core.config import settings
    a=business(db)
    record="Recorded onboarding wait remains unusually long; review capacity before committing to expansion."
    db.add(Evidence(business_id=a.id,title="Recorded wait",source_connector="fixture",snippet=record))
    db.commit()
    monkeypatch.setattr(settings,"HF_SPACE_PILOT",False)
    monkeypatch.setattr(settings,"OLLAMA_CONTEXT_WINDOW",4096)
    monkeypatch.setattr(settings,"OLLAMA_MAX_JSON_OUTPUT_TOKENS",256)
    captured=[]
    async def live_response(**kwargs):
        prompt=kwargs["messages"][0]["content"]
        if "Actual adviser positions:" in prompt:
            captured.append(prompt)
            return {"simulated":False,"content":json.dumps({"select":["A1","A9"]})}
        if " position:" in prompt:
            return {"simulated":False,"content":"Review the recorded capacity before expansion."}
        position="Review the recorded capacity and investigate the onboarding delay before expanding. " * 2
        return {"simulated":False,"content":json.dumps({"position":position,"evidence":["E1"],"forecast":None})}
    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",side_effect=live_response):
        meeting=deliberate(db,a.id,"Review onboarding capacity",list(COUNCIL_ROLES))
    assert meeting.stage=="completed"
    assert meeting.structured_synthesis["status"]=="linked_review"
    assert len(meeting.structured_synthesis["arguments"])==2
    assert captured and "eligible_adviser_arguments" in captured[0]
    assert all(name in captured[0] for name in COUNCIL_ROLES)
    assert captured[0].count(record)==1
    assert fit_prompt([{"role":"user","content":captured[0]}],4096-256-64-512) is not None


def test_council_keeps_reference_labels_out_of_qualitative_position(db):
    a=business(db)
    db.add(Evidence(business_id=a.id,title="Synthetic evidence",source_connector="fixture",
                    snippet="The recorded support delay requires review."))
    db.commit()
    prompts=[]
    async def response(**kwargs):
        prompt=kwargs["messages"][0]["content"]
        prompts.append(prompt)
        if "Actual adviser positions:" in prompt:
            return {"simulated":False,"content":json.dumps({"select":["A1"]})}
        return {"simulated":False,"content":json.dumps({"position":"Investigate the recorded support delay.","evidence":["E1"],"forecast":None})}
    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",side_effect=response):
        meeting=deliberate(db,a.id,"Review support delays",["Operations Adviser"])
    assert "Put evidence labels ONLY in the separate evidence array" in prompts[0]
    assert "Do not put digits, amounts, dates, numerical quantities or citation labels in position" in prompts[0]
    assert meeting.structured_synthesis["status"]=="linked_review"
    assert meeting.deliberation_transcript[0]["citations"]


def test_local_adviser_prompt_avoids_numeric_placeholder_and_long_output(db,monkeypatch):
    from apps.api.core.config import settings
    monkeypatch.setattr(settings,"HF_SPACE_PILOT",False)
    a=business(db)
    with patch("apps.api.services.council_engine.ollama_gateway.chat_complete",
               side_effect=offline_response) as gateway:
        deliberate(db,a.id,"Review onboarding delay",["Operations Adviser"])
    prompt=gateway.call_args.kwargs["messages"][0]["content"]
    assert '"position":"Review relevant records."' in prompt
    assert "Use at most 35 words." in prompt
    assert "at most 80 words" not in prompt
    assert "Put evidence labels ONLY in the separate evidence array" in prompt
