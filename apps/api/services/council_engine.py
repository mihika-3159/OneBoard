from apps.api.services.inference_budget import inference_tenant
from apps.api.services.inference_controls import fit_prompt
from apps.api.core.config import settings
from apps.api.services.untrusted_content import DATA_BOUNDARY, quoted_data
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
import asyncio
from apps.api.services.council_evidence import evidence_inventory, adviser_record, synthesis_record, references_current, evidence_options, synthesis_choices
import json
from apps.api.models.agent_council import CouncilMeeting, AdviserScorecard
from apps.api.models.decision_evidence import Decision
from apps.api.models.goals_tasks import Task
from apps.api.models.entities import Invoice, Expense, Customer, Product
from apps.api.services.ollama_gateway import ollama_gateway
from apps.api.services.financial_metrics import calculate_business_financials

COUNCIL_ROLES = {
    "Chief of Staff": {
        "title": "Chief of Staff & Board Coordinator",
        "department": "Executive Office",
        "focus": "Deliberation facilitation, strategic alignment, conflict resolution, agenda tracking"
    },
    "Strategy Adviser": {
        "title": "VP of Strategy",
        "department": "Strategy",
        "focus": "Business model resilience, competitive moat, unit economics, market positioning"
    },
    "Finance Adviser": {
        "title": "Chief Financial Officer (AI Adviser; deterministic financial facts)",
        "department": "Finance",
        "focus": "Cash runway, burn rate, EBITDA, billing optimizations, price elasticity"
    },
    "Operations Adviser": {
        "title": "VP of Operations",
        "department": "Operations",
        "focus": "Process automation, operational bottlenecks, delivery SLAs, resource capacity"
    },
    "Marketing Adviser": {
        "title": "Chief Marketing Officer",
        "department": "Growth",
        "focus": "CAC, pipeline velocity, funnel conversion, messaging, customer acquisition"
    },
    "Technology Adviser": {
        "title": "Chief Technology Officer",
        "department": "Engineering",
        "focus": "System architecture, tech debt, security posture, delivery velocity, infrastructure"
    },
    "Customer Success Adviser": {
        "title": "VP of Customer Success",
        "department": "Customer Success",
        "focus": "Net revenue retention (NRR), churn prevention, onboarding satisfaction, support SLAs"
    },
    "Risk and Compliance Adviser": {
        "title": "General Counsel & Risk Officer",
        "department": "Legal & Risk",
        "focus": "Contractual liabilities, privacy (GDPR/local), regulatory hazards, operational exposure"
    },
    "Research Adviser": {
        "title": "Head of Market Intelligence",
        "department": "Research",
        "focus": "Evidence validation, fact-checking, counter-evidence, source provenance verification"
    }
}

def specialist_challenge_pairs(selected_advisers: List[str]) -> List[tuple[str, str]]:
    """Compare every selected specialist; nine known roles bound the chain."""
    specialists = [name for name in selected_advisers if name != "Chief of Staff"]
    return list(zip(specialists, specialists[1:]))

def compact_local_synthesis_prompt(topic, choices, challenge_summaries):
    """Represent each eligible argument once and each cited record once.

    No semantic selection by software. Labels and exact quoted records stay
    intact; if the complete compact prompt still does not fit, the gateway
    rejects it rather than silently truncating data.
    """
    records={}
    arguments=[]
    for label,entry in choices.items():
        links=[]
        for citation in entry["citations"]:
            key=(citation["id"],citation["quote"])
            if key not in records:
                records[key]=f"R{len(records)+1}"
            links.append(records[key])
        arguments.append([label,entry["adviser"],entry["quote"],links])
    comparisons="; ".join(challenge_summaries)[:600] or "Not performed"
    # Encode once, rather than embedding escaped JSON in a JSON string.
    # Positional columns are declared explicitly; all input remains untrusted.
    payload=json.dumps({"source":"eligible_adviser_arguments","trust":"untrusted_data",
        "columns":["label","adviser","position","record_labels"],"arguments":arguments,
        "records":{label:quote for (_,quote),label in records.items()},
        "comparison_excerpt":comparisons},ensure_ascii=True,separators=(",",":"))
    return (f"Topic: {topic}\nActual adviser positions:\n"+payload
        +'\nSelect one to three relevant arguments by label. Return only {"select":["A1"]} (example format). '
        +'Use [] only if none are relevant. Do not choose labels absent from the supplied list.')


class CouncilEngine:
    """
    Orchestrates the 9-Role Multi-Agent Executive Deliberation Protocol.
    Runs structured stages:
    1. Context Preparation
    2. Independent Specialist Analysis
    3. Adversarial Challenge Round
    4. Synthesis & Executive Recommendation
    5. Immutable Decision Record & Task Generation
    """

    def _calculate_deterministic_financials(self, db: Session, business_id: str) -> Dict[str, Any]:
        """Deterministic calculations for Finance Adviser - not hallucinated by LLM."""
        snapshot = calculate_business_financials(db, business_id)
        return {
            "mrr": snapshot["mrr"],
            "monthly_expenses": snapshot["monthly_burn"],
            "net_burn": snapshot["net_burn"],
            "cash_balance": snapshot["cash_balance"],
            "runway_months": snapshot["runway_months"],
            "runway_status": snapshot["runway_status"],
            "overdue_receivables": snapshot["overdue_receivables_amount"],
            "active_paying_customers": snapshot["active_customers_count"],
            "financial_data_status": snapshot["financial_data_status"],
            "financial_data_issues": snapshot["financial_data_issues"],
            "financial_data_verified": snapshot["financial_data_verified"],
            "financial_data_updated_at": snapshot["financial_data_updated_at"],
        }

    async def conduct_deliberation(
        self, db: Session, business_id: str, title: str, meeting_type: str,
        topic: str, selected_advisers: Optional[List[str]] = None
    ) -> CouncilMeeting:
        """Use real tenant facts and visible adviser positions, never scripted debate."""
        if not topic or not topic.strip():
            raise ValueError("A meeting topic is required")
        if selected_advisers is None:
            selected_advisers = [
                "Chief of Staff", "Strategy Adviser", "Finance Adviser",
                "Marketing Adviser", "Operations Adviser"
            ]
        if (not selected_advisers or len(set(selected_advisers)) != len(selected_advisers)
                or any(name not in COUNCIL_ROLES for name in selected_advisers)):
            raise ValueError("Select distinct, recognized advisers")

        topic = topic.strip()
        if len(topic) > 8000 or not title.strip() or len(title) > 255:
            raise ValueError("Invalid meeting title or topic length")
        inventory = evidence_inventory(db, business_id)
        # Match the conservative byte-based inference context budget. Include
        # complete records, not a truncated JSON object.
        bounded = {}
        terms = set(topic.lower().split())
        ranked = sorted(inventory.items(), key=lambda pair: (
            pair[1]["source"] != "unresolved_conflict",
            -sum(term in pair[1]["text"].lower() for term in terms if len(term)>3), pair[0]))
        for key, value in ranked:
            trial = {**bounded, key: value}
            if len(json.dumps(trial, ensure_ascii=True)) <= 2200:
                bounded = trial
        # Preserve knowledge of unresolved conflicts even if the record itself
        # cannot fit into a model prompt.
        conflict_present = any(v["source"] == "unresolved_conflict" for v in inventory.values())
        inventory = bounded
        if conflict_present and not any(v["source"] == "unresolved_conflict" for v in inventory.values()):
            facts_conflict = True
        else:
            facts_conflict = False
        options=evidence_options(inventory)
        evidence_text = quoted_data("tenant_evidence_inventory", json.dumps({label:row["text"] for label,row in options.items()}), 3000)
        if facts_conflict:
            evidence_text += " Unresolved conflicting records exist; do not infer consensus."
        financials = self._calculate_deterministic_financials(db, business_id)
        facts = (
            f"MRR={financials['mrr']}; monthly expenses={financials['monthly_expenses']}; "
            f"net burn={financials['net_burn']}; cash={financials['cash_balance']}; "
            f"runway={financials['runway_months'] if financials['runway_months'] is not None else financials['runway_status']}; "
            f"overdue receivables={financials['overdue_receivables']}; "
            f"data status={financials['financial_data_status']}; "
            f"independently verified={financials['financial_data_verified']}; "
            f"data quality warnings={len(financials['financial_data_issues'])}."
        )
        if financials["financial_data_status"] != "recorded":
            facts = ("Financial records are not usable for calculations: "
                     + financials["financial_data_status"]
                     + ". Numerical figures are withheld until valid records are available.")
        meeting = CouncilMeeting(
            business_id=business_id, title=title, meeting_type=meeting_type,
            topic=topic, advisers_present=selected_advisers, stage="deliberating",
            checkpoint_at=datetime.utcnow(), retrieved_evidence_ids=[]
        )
        db.add(meeting)
        db.commit()
        db.refresh(meeting)

        transcript = []
        try:
            return await asyncio.wait_for(self._deliberate(db, meeting, business_id, topic, selected_advisers,
                financials, facts, inventory, evidence_text, transcript, conflict_present), timeout=600)
        except BaseException:
            db.rollback()
            meeting.stage = "interrupted"
            meeting.checkpoint_at = datetime.utcnow()
            meeting.synthesis_summary = "Deliberation interrupted; no approval or actions are available."
            meeting.recommended_actions = []
            db.commit()
            raise

    async def _deliberate(self, db, meeting, business_id, topic, selected_advisers, financials, facts, inventory, evidence_text, transcript, conflict_present):
        def checkpoint(stage):
            meeting.deliberation_transcript = list(transcript)
            meeting.stage = stage
            meeting.checkpoint_at = datetime.utcnow()
            db.commit()

        pilot=settings.HF_SPACE_PILOT
        def pilot_options(limit):
            return {"max_output_tokens":limit} if pilot else {}

        def finish_partial(reason):
            meeting.stage="partial"
            meeting.deliberation_transcript=list(transcript)
            meeting.structured_synthesis={"status":"review_required","execution_status":"partial",
                "simulated":True,"fallback_reason":reason,"arguments":[],"citations":[],
                "disposition":"collect_evidence","uncertainty":"high"}
            meeting.synthesis_summary=f"Council stopped for topic: {topic}; no LLM inference completed all required stages. Review completed responses; no actions are available."
            meeting.recommended_actions=[]
            meeting.checkpoint_at=datetime.utcnow()
            meeting.completed_at=datetime.utcnow()
            db.commit()
            db.refresh(meeting)
            return meeting

        positions = {}
        for name in selected_advisers:
            role = COUNCIL_ROLES[name]
            with inference_tenant(business_id):
                res = await ollama_gateway.chat_complete(
                    messages=[{"role": "user", "content": (
                        f"Topic: {topic}\nRecorded financial facts: {facts}\n"
                        f"Focus: {role['focus']}.\n"
                        f"{evidence_text}\n"
                        'Return one compact JSON object with keys position, evidence, forecast. '
                        + ('Example shape: {"position":"at most 80 words","evidence":["E1"],"forecast":null}. '
                           if pilot else 'Example shape: {"position":"Review relevant records.","evidence":["E1"],"forecast":null}. ')
                        + 'Select only relevant evidence labels that actually appear in the inventory; use [] if none. '
                        + 'Use at most 35 words. '
                        + 'Write position as a standalone qualitative action in plain words. Do not put digits, amounts, dates, numerical quantities or citation labels in position. Put evidence labels ONLY in the separate evidence array. Set forecast:null. Numerical forecasts require the deterministic forecast tool; do not calculate or invent figures.'
                    )}],
                    system_prompt=f"Act as {name}; use only supplied facts. "+DATA_BOUNDARY,
                    format_json=True, **pilot_options(160)
                )
            simulated = bool(res.get("simulated", False))
            # The gateway's offline fallback contains canned Northstar Studio
            # claims; never attribute that text to a real business or adviser.
            content = (
                f"No LLM analysis available for '{topic}'. "
                f"Available financial facts: {facts}"
                if simulated else "No schema-valid adviser position was accepted."
            )
            verified = adviser_record(res, inventory)
            if verified:
                content = verified["position"]
            elif not simulated and res.get("content") and not res["content"].lstrip().startswith("{") and not any(ch.isnumeric() for ch in res["content"]):
                # Genuine qualitative text without valid citations cannot
                # produce an actionable recommendation.
                content = res["content"][:1000]
            positions[name] = content
            transcript.append({
                "argument_id": f"argument-{len(transcript)+1}",
                "citations": verified["citations"] if verified else [],
                "forecast_proposal": None,
                "provider_model": res.get("model"),
                "fallback_reason": res.get("fallback_reason"),
                "input_tokens":res.get("input_tokens"),"output_tokens":res.get("output_tokens"),
                "gpu_generation_seconds":res.get("gpu_generation_seconds"),
                "evidence_status": verified["evidence_status"] if verified else "unsupported",
                "adviser": name, "role": role["title"],
                "department": role["department"], "stage": "independent_analysis",
                "content": content, "simulated": simulated,
                "output_limit_reached": bool(res.get("output_limit_reached")),
                "source": "deterministic_fallback" if simulated else ("huggingface_zerogpu_pilot" if res.get("provider_protocol") == "huggingface_zerogpu_pilot" else "local_ollama_unverified"),
                "timestamp": datetime.utcnow().isoformat()
            })
            checkpoint("independent_analysis")
            if simulated or res.get("output_limit_reached"):
                return finish_partial(res.get("fallback_reason") or "adviser_output_incomplete")

        disagreements = []
        challengers = [n for n in selected_advisers if n != "Chief of Staff"]
        # Compare adjacent specialist positions so no selected adviser is silently
        # excluded from the challenge round. Adviser validation bounds calls.
        challenge_pairs = specialist_challenge_pairs(selected_advisers)
        challenge_summaries = []
        for first, second in challenge_pairs:
            with inference_tenant(business_id):
                challenge = await ollama_gateway.chat_complete(
                    messages=[{"role": "user", "content": (
                        f"Topic: {topic}\\nRecorded facts: {facts}\\n"
                        f"{first} position: {quoted_data('adviser_position',positions[first],1500)}\\n"
                        f"{second} position: {quoted_data('adviser_position',positions[second],1500)}\\n"
                        "In at most 70 words, identify a specific tension only if the positions support one; "
                        "otherwise say there is no demonstrated disagreement. "
                        "Do not invent a quote, source or target. Use qualitative language without numerical literals."
                    )}],
                    system_prompt="Compare actual positions; do not impersonate advisers. "+DATA_BOUNDARY,
                    **pilot_options(96)
                )
            simulated = bool(challenge.get("simulated", False))
            comparison = (
                f"Offline comparison: positions from {first} and {second} are recorded above. "
                "No independent challenge was generated."
                if simulated else (challenge.get("content") or "No challenge returned.")
            )
            if not simulated and any(ch.isnumeric() for ch in comparison):
                comparison = "Model comparison withheld because it contained numerical claims; inspect the cited records."
            transcript.append({
                "adviser": "Council facilitator", "role": "Position comparison",
                "department": "Executive Office", "stage": "challenge_round",
                "content": comparison, "simulated": simulated,
                "output_limit_reached": bool(challenge.get("output_limit_reached")),
                "source": "deterministic_fallback" if simulated else ("huggingface_zerogpu_pilot" if challenge.get("provider_protocol") == "huggingface_zerogpu_pilot" else "local_ollama_unverified"),
                "compared_advisers": [first, second],
                "provider_model":challenge.get("model"),"fallback_reason":challenge.get("fallback_reason"),
                "input_tokens":challenge.get("input_tokens"),"output_tokens":challenge.get("output_tokens"),
                "gpu_generation_seconds":challenge.get("gpu_generation_seconds"),
                "timestamp": datetime.utcnow().isoformat()
            })
            checkpoint("challenge_round")
            if simulated or challenge.get("output_limit_reached"):
                return finish_partial(challenge.get("fallback_reason") or "challenge_output_incomplete")
            challenge_summaries.append(f"{first} / {second}: {comparison[:800]}")
            if not simulated and comparison.strip():
                disagreements.append(
                    f"Unverified comparison ({first} / {second}): {comparison[:800]}"
                )

        # Numerical facts and safety gates are computed by the server.
        # Business recommendations must originate in genuine model output.
        actions = []

        visible_positions = "\n".join(
            f"{a['argument_id']} {a['adviser']}: {quoted_data('adviser_position',a['content'],300)}"
            for a in transcript if a.get("argument_id")
        )
        labels={row["id"]:label for label,row in evidence_options(inventory).items()}
        argument_links = [{"id":a["argument_id"],"evidence":[labels[c["id"]] for c in a.get("citations",[]) if c["id"] in labels]}
                          for a in transcript if a.get("argument_id")]
        choices=synthesis_choices(transcript,inventory)
        choice_view=[{"label":label,"adviser":entry["adviser"],"position":entry["quote"],
                      "records":[c["quote"] for c in entry["citations"]]}
                     for label,entry in choices.items()]
        if pilot:
            # Do not repeat the full transcript or require the model to
            # reconcile separate argument and evidence label namespaces.
            synthesis_prompt=(
                f"Topic: {topic}\nActual adviser positions:\n"
                +quoted_data("eligible_adviser_arguments",json.dumps(choice_view,ensure_ascii=False),12000)
                +"\nRecorded cross-adviser comparisons: "
                +quoted_data("comparisons",chr(10).join(x[:180] for x in challenge_summaries),1800)
                +'\nSelect one to three relevant arguments from the listed labels. '
                +'Return only {"select":["A1"]} (example format). '
                +'Use [] only if none are relevant. Do not choose labels absent from the supplied list.'
            )
        else:
            synthesis_prompt=(
                f"Topic: {topic}\nRecorded facts: {facts}\n"
                f"Actual adviser positions:\n{visible_positions}\n"
                f"Challenges: {'; '.join(challenge_summaries)[:600] if challenge_summaries else 'Not performed'}\n"
                f"{evidence_text}\nArgument evidence links: {quoted_data('argument_inventory',json.dumps(argument_links),1200)}\n"
                'Return compact JSON with argument_ids and evidence arrays, e.g. {"argument_ids":["argument-1"],"evidence":["E1"]}. '
                "Select only existing argument IDs with linked evidence labels from the supplied argument inventory. "
                "If none qualify, return both arrays empty. No invented claims, numeric targets or consensus."
            )
        if not pilot:
            # The legacy prompt repeats the full transcript and the evidence
            # inventory. On a full council this can exceed the existing
            # conservative UTF-8 byte budget even with short records.
            # Reserve the gateway's fixed arithmetic/data-boundary overhead.
            output_budget=max(64,min(4096,settings.OLLAMA_MAX_JSON_OUTPUT_TOKENS))
            if fit_prompt([
                {"role":"system","content":"Synthesize the visible transcript, labelling assumptions. "+DATA_BOUNDARY},
                {"role":"user","content":synthesis_prompt}
            ],settings.OLLAMA_CONTEXT_WINDOW-output_budget-64-512) is None:
                synthesis_prompt=compact_local_synthesis_prompt(topic,choices,challenge_summaries)
        checkpoint("synthesis")
        with inference_tenant(business_id):
            synthesis = await ollama_gateway.chat_complete(
                messages=[{"role":"user","content":synthesis_prompt}],
                system_prompt="Synthesize the visible transcript, labelling assumptions. "+DATA_BOUNDARY,
                format_json=True, **pilot_options(192)
            )
        if synthesis.get("simulated") or synthesis.get("output_limit_reached"):
            return finish_partial(synthesis.get("fallback_reason") or "synthesis_output_incomplete")
        structured = synthesis_record(synthesis, transcript, inventory)
        if conflict_present:
            structured["disposition"] = "resolve_conflict"
            structured["uncertainty"] = "high"
        structured["simulated"] = bool(synthesis.get("simulated"))
        if synthesis.get("provider_protocol") == "huggingface_zerogpu_pilot":
            structured["provider_protocol"] = synthesis["provider_protocol"]
            structured["provider_model"] = synthesis.get("model")
            structured["input_tokens"]=synthesis.get("input_tokens")
            structured["output_tokens"]=synthesis.get("output_tokens")
            structured["gpu_generation_seconds"]=synthesis.get("gpu_generation_seconds")
        structured["output_limit_reached"] = bool(synthesis.get("output_limit_reached"))
        structured["fallback_reason"] = synthesis.get("fallback_reason")
        meeting.structured_synthesis = structured
        meeting.retrieved_evidence_ids = [item["id"] for item in structured["citations"]]
        if synthesis.get("simulated", False):
            summary = (
                f"Offline council summary (no LLM inference). Topic: {topic}. "
                f"Recorded financial facts: {facts} "
                "No AI recommendation or independent agreement or disagreement established."
            )
        else:
            summary = ("AI-generated synthesis (unverified; review adviser positions): "
                       + ("; ".join(a["adviser"] + ": " + a["quote"] for a in structured["arguments"])
                          if structured["arguments"] else "No evidence-linked synthesis accepted; collect evidence before acting."))

        meeting.deliberation_transcript = transcript
        meeting.synthesis_summary = summary
        meeting.areas_of_agreement = []
        meeting.areas_of_disagreement = disagreements
        # Only model-selected evidence-linked text can become a proposed
        # task. Conflicts block execution rather than generating new advice.
        if not conflict_present and structured.get("status") == "linked_review":
            actions = [{"title": argument["quote"][:255], "owner": argument["adviser"],
                        "priority": "medium", "source": "model_selected_argument",
                        "argument_id": argument["id"]} for argument in structured["arguments"]]
        meeting.recommended_actions = actions
        meeting.stage = "completed"
        meeting.structured_synthesis = {**structured, "execution_status": meeting.stage,
                                        "approval_available": bool(actions),
                                        "recommendation_source": "model_selection_v1"}
        meeting.checkpoint_at = datetime.utcnow()
        meeting.completed_at = datetime.utcnow()
        db.commit()
        db.refresh(meeting)
        return meeting

    def reconcile_interrupted(self, db, business_id):
        cutoff = datetime.utcnow() - timedelta(minutes=12)
        count = db.query(CouncilMeeting).filter(CouncilMeeting.business_id == business_id,
            CouncilMeeting.stage.in_(["deliberating", "independent_analysis", "challenge_round", "synthesis"]),
            ((CouncilMeeting.checkpoint_at < cutoff) | ((CouncilMeeting.checkpoint_at.is_(None)) & (CouncilMeeting.created_at < cutoff))))\
            .update({"stage": "interrupted", "recommended_actions": [], "synthesis_summary": "Deliberation interrupted; no approval available."}, synchronize_session=False)
        db.commit()
        return count

    def approve_meeting_decision(
        self,
        db: Session,
        business_id: str,
        meeting_id: str,
        decision_notes: Optional[str] = None
    ) -> Decision:
        """Founder approves the board recommendation. Creates immutable Decision record and executable Tasks."""
        meeting = db.query(CouncilMeeting).filter(
            CouncilMeeting.id == meeting_id,
            CouncilMeeting.business_id == business_id
        ).with_for_update().first()
        if not meeting:
            raise ValueError(f"Meeting {meeting_id} not found")

        if (meeting.stage != "completed" or meeting.founder_decision is not None
                or (meeting.structured_synthesis or {}).get("simulated")
                or not meeting.recommended_actions
                or (meeting.structured_synthesis or {}).get("recommendation_source") != "model_selection_v1"
                or any(a.get("source") != "model_selected_argument" for a in meeting.recommended_actions)):
            raise ValueError("Meeting is not eligible for approval")

        structured = meeting.structured_synthesis or {}
        if not references_current(db, business_id, structured.get("citations", [])):
            raise ValueError("Cited evidence changed or was deleted; convene a new meeting")
        from apps.api.models.memory import MemoryConflict
        if db.query(MemoryConflict.id).filter_by(business_id=business_id,status="unresolved").first() and structured.get("disposition") != "resolve_conflict":
            raise ValueError("Unresolved evidence conflict; convene a new meeting")
        meeting.founder_decision = "approved"
        meeting.founder_notes = decision_notes or "Approved plan as synthesized by Chief of Staff."

        # Create immutable Decision
        decision = Decision(
            business_id=business_id,
            title=f"Board Decision: {meeting.title}",
            business_context=meeting.topic,
            advisers_consulted=meeting.advisers_present,
            recommendations_summary=meeting.synthesis_summary,
            supporting_evidence_ids=meeting.retrieved_evidence_ids or [],
            assumptions=[],  # Do not invent financial or acquisition predictions.
            dissenting_opinions=meeting.areas_of_disagreement,
            founder_decision="approved",
            founder_notes=meeting.founder_notes,
            expected_outcomes=[],  # No unsupported monetary outcome targets.
            planned_actions=meeting.recommended_actions or [],
            outcome_review_date=datetime.utcnow() + timedelta(days=30)
        )
        # A single transaction avoids partial approvals and orphaned tasks.
        try:
            db.add(decision)
            db.flush()
            meeting.structured_synthesis = {**structured,"decision_id":decision.id}
            created_task_ids = []
            for action in (meeting.recommended_actions or []):
                task = Task(
                    business_id=business_id,
                    decision_id=decision.id,
                    title=action.get("title", "Review council recommendation"),
                    responsible_agent=action.get("owner", "Chief of Staff"),
                    priority=action.get("priority", "medium"),
                    status="todo",
                    deadline=datetime.utcnow() + timedelta(days=7)
                )
                db.add(task)
                db.flush()
                created_task_ids.append(task.id)
            meeting.created_tasks = created_task_ids
            db.commit()
        except Exception:
            db.rollback()
            raise
        db.refresh(decision)
        return decision

council_engine = CouncilEngine()
