"""Regression tests for issue #2: DAG execution and approval safety.

All tests use an isolated in-memory database; no external services are called.
"""
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session

from apps.api.core.database import Base
import apps.api.models.business  # noqa: F401 - register ORM tables
import apps.api.models.goals_tasks  # noqa: F401
import apps.api.models.entities  # noqa: F401
import apps.api.models.decision_evidence  # noqa: F401
import apps.api.models.agent_council  # noqa: F401
import apps.api.models.memory  # noqa: F401
import apps.api.models.integrations  # noqa: F401
from apps.api.models.workflow import WorkflowDefinition, WorkflowRun, ApprovalRequest
from apps.api.services.workflow_engine import workflow_engine


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def make_workflow(db, nodes, edges=None, business_id="tenant-a"):
    workflow = WorkflowDefinition(
        business_id=business_id,
        name="Test process",
        nodes=nodes,
        edges=edges or [],
        is_valid=True,
    )
    db.add(workflow)
    db.commit()
    db.refresh(workflow)
    return workflow


def node(node_id, node_type="action"):
    return {"id": node_id, "type": node_type, "data": {"label": node_id}}


def edges(*pairs):
    return [{"id": f"{a}-{b}", "source": a, "target": b} for a, b in pairs]


def test_dag_uses_edges_not_stored_node_order(db):
    wf = make_workflow(
        db, [node("last"), node("first", "trigger"), node("middle")],
        edges(("first", "middle"), ("middle", "last")),
    )
    with patch.object(workflow_engine, "_dispatch_node_tool", return_value={"ok": True}) as dispatch:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert [call.args[3]["label"] for call in dispatch.call_args_list] == [
        "first", "middle", "last"
    ]
    assert run.status == "completed"
    assert run.verified_success is False
    assert run.verification_details["node_order"] == ["first", "middle", "last"]


def test_approval_resumes_remaining_steps_exactly_once(db):
    wf = make_workflow(
        db, [node("after"), node("gate", "approval"), node("before", "trigger")],
        edges(("before", "gate"), ("gate", "after")),
    )
    with patch.object(workflow_engine, "_dispatch_node_tool", return_value={"ok": True}) as dispatch:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
        assert run.status == "awaiting_approval"
        assert dispatch.call_count == 1
        approval = db.query(ApprovalRequest).filter_by(workflow_run_id=run.id).one()
        assert "after" not in run.step_results
        resumed = workflow_engine.approve_and_resume_run(db, run.id, approval.id, "tenant-a")
        assert resumed.status == "completed"
        assert dispatch.call_count == 2
        assert [c.args[3]["label"] for c in dispatch.call_args_list] == ["before", "after"]
        assert resumed.step_results["gate"]["status"] == "approved"
        assert resumed.step_results["after"]["status"] == "success"
        assert resumed.verified_success is False
        with pytest.raises(ValueError):
            workflow_engine.approve_and_resume_run(db, run.id, approval.id, "tenant-a")
        assert dispatch.call_count == 2


def test_multiple_approval_gates_each_require_separate_approval(db):
    wf = make_workflow(
        db,
        [node("first", "trigger"), node("gate1", "approval"),
         node("middle"), node("gate2", "approval"), node("last")],
        edges(("first", "gate1"), ("gate1", "middle"),
              ("middle", "gate2"), ("gate2", "last")),
    )
    with patch.object(workflow_engine, "_dispatch_node_tool", return_value={"ok": True}) as dispatch:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
        gate1 = db.query(ApprovalRequest).filter_by(workflow_run_id=run.id).one()
        run = workflow_engine.approve_and_resume_run(db, run.id, gate1.id, "tenant-a")
        assert run.status == "awaiting_approval"
        assert run.current_step_id == "gate2"
        assert dispatch.call_count == 2
        gate2 = db.query(ApprovalRequest).filter_by(
            workflow_run_id=run.id, status="pending"
        ).one()
        run = workflow_engine.approve_and_resume_run(db, run.id, gate2.id, "tenant-a")
        assert run.status == "completed"
        assert dispatch.call_count == 3


def test_dry_run_never_dispatches_or_creates_approvals(db):
    wf = make_workflow(
        db, [node("first", "trigger"), node("gate", "approval"), node("last")],
        edges(("first", "gate"), ("gate", "last")),
    )
    with patch.object(workflow_engine, "_dispatch_node_tool") as dispatch:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id, dry_run=True)
    dispatch.assert_not_called()
    assert run.status == "completed"
    assert run.verified_success is False
    assert run.verification_details["dry_run"] is True
    assert all(step["status"] == "simulated" for step in run.step_results.values())
    assert db.query(ApprovalRequest).count() == 0


@pytest.mark.parametrize("nodes,graph", [
    ([node("same"), node("same")], []),
    ([node("a"), node("b")], edges(("a", "b"), ("b", "a"))),
    ([node("a")], edges(("a", "missing"))),
])
def test_invalid_dag_rejected_before_creating_run(db, nodes, graph):
    wf = make_workflow(db, nodes, graph)
    with pytest.raises(ValueError):
        workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert db.query(WorkflowRun).count() == 0


def test_unsupported_tool_is_failure_not_fake_success(db):
    wf = make_workflow(db, [
        {"id": "unknown", "type": "action", "data": {
            "label": "Unrecognized task", "connector": "not_configured"
        }}
    ])
    run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert run.status == "failed"
    assert run.verified_success is False
    assert run.step_results["unknown"]["status"] == "failed"


def test_wrong_approval_cannot_resume_other_run(db):
    wf = make_workflow(db, [node("gate", "approval"), node("after")],
                       edges(("gate", "after")))
    with patch.object(workflow_engine, "_dispatch_node_tool", return_value={"ok": True}) as dispatch:
        run1 = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
        run2 = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
        request1 = db.query(ApprovalRequest).filter_by(workflow_run_id=run1.id).one()
        with pytest.raises(ValueError):
            workflow_engine.approve_and_resume_run(db, run2.id, request1.id, "tenant-a")
        assert run1.status == "awaiting_approval"
        assert run2.status == "awaiting_approval"
        assert request1.status == "pending"
        dispatch.assert_not_called()


def test_failed_step_after_approval_does_not_complete(db):
    wf = make_workflow(db, [node("gate", "approval"), node("broken")],
                       edges(("gate", "broken")))
    with patch.object(workflow_engine, "_dispatch_node_tool",
                      side_effect=RuntimeError("simulated tool failure")):
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
        approval = db.query(ApprovalRequest).filter_by(workflow_run_id=run.id).one()
        run = workflow_engine.approve_and_resume_run(db, run.id, approval.id, "tenant-a")
    assert run.status == "failed"
    assert run.verified_success is False
    assert run.step_results["broken"]["status"] == "failed"


def test_reject_approval_terminates_run_and_replay_is_blocked(db):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from apps.api.core.database import get_db
    from apps.api.core.auth import get_current_user

    wf = make_workflow(
        db, [node("gate", "approval"), node("after")],
        edges(("gate", "after")),
    )
    with patch.object(workflow_engine, "_dispatch_node_tool") as dispatch:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
        approval = db.query(ApprovalRequest).filter_by(workflow_run_id=run.id).one()
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
            id="founder-a", business_id="tenant-a", role="founder"
        )
        try:
            client = TestClient(app, raise_server_exceptions=False)
            endpoint = f"/api/workflows/approvals/{approval.id}/action"
            invalid = client.post(endpoint, json={"action": "arbitrary"})
            assert invalid.status_code == 422
            rejected = client.post(endpoint, json={"action": "reject", "notes": "Not authorized"})
            assert rejected.status_code == 200, rejected.text
            db.expire_all()
            assert db.get(WorkflowRun, run.id).status == "failed"
            assert db.get(WorkflowRun, run.id).step_results["gate"]["status"] == "rejected"
            assert db.get(ApprovalRequest, approval.id).status == "rejected"
            assert client.post(endpoint, json={"action": "reject"}).status_code == 409
            assert client.post(endpoint, json={"action": "approve"}).status_code == 409
        finally:
            app.dependency_overrides.pop(get_db, None)
            app.dependency_overrides.pop(get_current_user, None)
        dispatch.assert_not_called()


def test_action_label_cannot_route_to_invoice_read_or_fake_email_send(db):
    """A model-generated label is not an authorization to invoke a tool."""
    wf = make_workflow(db, [{
        "id": "send", "type": "action",
        "data": {"label": "Send overdue invoice email", "connector": "demo_email"}
    }])
    with patch("apps.api.services.workflow_engine.ToolRegistry.read_overdue_invoices") as read, \
         patch("apps.api.services.workflow_engine.ToolRegistry.draft_invoice_reminder_emails") as draft, \
         patch("apps.api.services.workflow_engine.ToolRegistry.send_email_action") as send:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert run.status == "failed"
    assert run.step_results["send"]["status"] == "failed"
    read.assert_not_called()
    draft.assert_not_called()
    send.assert_not_called()


def test_explicit_demo_email_draft_only_calls_draft_tool(db):
    wf = make_workflow(db, [{
        "id": "draft", "type": "action",
        "data": {"label": "Draft invoice reminder", "connector": "demo_email",
                 "operation": "draft_invoice_reminders"}
    }])
    with patch("apps.api.services.workflow_engine.ToolRegistry.draft_invoice_reminder_emails",
               return_value={"drafts_created": 0, "drafts": []}) as draft, \
         patch("apps.api.services.workflow_engine.ToolRegistry.send_email_action") as send:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert run.status == "completed"
    assert run.verified_success is False
    assert run.step_results["draft"]["result"]["drafts_created"] == 0
    draft.assert_called_once()
    send.assert_not_called()


def test_untrusted_label_cannot_override_explicit_connector(db):
    wf = make_workflow(db, [{
        "id": "fetch", "type": "data_fetch",
        "data": {"label": "Calculate and email invoice", "connector": "unknown_provider"}
    }])
    with patch("apps.api.services.workflow_engine.ToolRegistry.read_overdue_invoices") as read:
        run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert run.status == "failed"
    read.assert_not_called()


def test_failed_workflow_never_logs_untrusted_exception_text(db, caplog):
    """An adapter error may contain tenant records or provider credentials."""
    import logging
    node_id = "PRIVATE_SYNTHETIC_NODE_IDENTIFIER"
    secret = "SECRET_SYNTHETIC_TENANT_PAYLOAD_991"
    wf = make_workflow(db, [
        {"id": node_id, "type": "trigger", "data": {}},
    ])
    with caplog.at_level(logging.WARNING, logger="apps.api.services.workflow_engine"):
        with patch.object(workflow_engine, "_dispatch_node_tool",
                          side_effect=RuntimeError(secret)):
            run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    messages = "\n".join(
        record.getMessage() for record in caplog.records
        if record.name == "apps.api.services.workflow_engine"
    )
    assert run.status == "failed"
    assert run.verified_success is False
    assert run.step_results[node_id]["error_type"] == "RuntimeError"
    assert "RuntimeError" in messages
    assert node_id not in messages
    assert secret not in messages


def test_failed_approved_workflow_never_logs_exception_payload(db, caplog):
    """Founder authorization does not authorize leaking provider error text."""
    import logging
    node_id = "PRIVATE_SYNTHETIC_APPROVED_STEP"
    secret = "SECRET_SYNTHETIC_APPROVED_PAYLOAD_992"
    wf = make_workflow(db, [
        {"id": node_id, "type": "calculate",
         "data": {"connector": "demo_finance", "risk": "high"}},
    ])
    run = workflow_engine.execute_workflow(db, "tenant-a", wf.id)
    assert run.status == "awaiting_approval"
    request = db.query(ApprovalRequest).filter_by(workflow_run_id=run.id).one()
    with caplog.at_level(logging.WARNING, logger="apps.api.services.workflow_engine"):
        with patch.object(workflow_engine, "_dispatch_node_tool",
                          side_effect=RuntimeError(secret)):
            result = workflow_engine.approve_and_resume_run(
                db, run.id, request.id, "tenant-a"
            )
    messages = "\n".join(
        record.getMessage() for record in caplog.records
        if record.name == "apps.api.services.workflow_engine"
    )
    assert result.status == "failed"
    assert result.verified_success is False
    assert result.step_results[node_id]["error_type"] == "RuntimeError"
    assert "RuntimeError" in messages
    assert node_id not in messages
    assert secret not in messages
