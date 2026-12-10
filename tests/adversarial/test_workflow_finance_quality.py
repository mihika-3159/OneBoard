"""Ensure executable finance tools reject invalid records and tenant leaks."""
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from apps.api.core.database import Base
import apps.api.models.business
import apps.api.models.entities
import apps.api.models.goals_tasks
import apps.api.models.decision_evidence
import apps.api.models.agent_council
import apps.api.models.workflow
import apps.api.models.memory
import apps.api.models.integrations
from apps.api.models.business import Business
from apps.api.models.entities import Invoice
from apps.api.models.workflow import WorkflowDefinition
from apps.api.services.workflow_engine import ToolRegistry, workflow_engine


@pytest.fixture
def records():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        a, b = str(uuid4()), str(uuid4())
        db.add_all([
            Business(id=a, name="Synthetic A"),
            Business(id=b, name="Synthetic B")
        ])
        db.flush()
        db.add_all([
            Invoice(business_id=a, customer_name="A1", invoice_number="A1",
                    status="overdue", amount=12.75, due_date=datetime.utcnow()),
            Invoice(business_id=a, customer_name="Paid", invoice_number="A2",
                    status="paid", amount=500, due_date=datetime.utcnow()),
            Invoice(business_id=b, customer_name="Private", invoice_number="B1",
                    status="overdue", amount=999999, due_date=datetime.utcnow()),
        ])
        db.commit()
        yield db, a, b
    engine.dispose()


def test_invoice_tool_uses_only_tenant_overdue_records_and_labels_provenance(records):
    db, a, _ = records
    result = ToolRegistry.calculate_invoice_totals(db, a)
    assert result == {
        "total_overdue": 12.75, "invoice_count": 1,
        "verified": False,
        "source": "tenant_overdue_invoice_records_unreconciled",
    }


@pytest.mark.parametrize("invalid", [-1.0, float("inf"), float("-inf")])
def test_invoice_tool_rejects_negative_and_nonfinite_totals(records, invalid):
    db, a, _ = records
    invoice = db.query(Invoice).filter(
        Invoice.business_id == a, Invoice.status == "overdue"
    ).one()
    invoice.amount = invalid
    if invalid != -1.0:
        from sqlalchemy.exc import StatementError
        with pytest.raises(StatementError,match="Nonfinite"):
            db.commit()
        db.rollback()
        return
    db.commit()
    with pytest.raises(ValueError, match="invoice.amount"):
        ToolRegistry.calculate_invoice_totals(db, a)


def test_invoice_tool_rejects_null_record_without_guessing_zero():
    # The actual database has a NOT NULL constraint. Simulate malformed
    # data coming from a mocked adapter or an older schema without
    # weakening real database constraints merely for this regression.
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [
        SimpleNamespace(amount=None)
    ]
    with pytest.raises(ValueError, match="invoice.amount"):
        ToolRegistry.calculate_invoice_totals(db, "tenant-a")


def test_invalid_invoice_causes_workflow_failure_instead_of_action_success(records):
    db, a, _ = records
    db.execute(text(
        "UPDATE invoices SET amount = -5 WHERE business_id=:tenant AND status='overdue'"
    ), {"tenant": a})
    wf = WorkflowDefinition(
        business_id=a, name="Synthetic invoices",
        is_valid=True, nodes=[
            {"id": "sum", "type": "calculate", "data": {"connector": "demo_finance"}}
        ], edges=[]
    )
    db.add(wf)
    db.commit()
    result = workflow_engine.execute_workflow(db, a, wf.id)
    assert result.status == "failed"
    assert result.verified_success is False
    assert result.step_results["sum"]["status"] == "failed"


def test_expired_sent_invoice_never_becomes_overdue_without_status(records):
    """Independent recorded-status oracle across dashboard and durable workflow.

    A past due date does not establish that a merely sent invoice is unpaid.
    The workflow must not count it, draft a collection notice, or leak
    another tenant's overdue invoice, including after an idempotent retry.
    """
    from apps.api.services.financial_metrics import calculate_business_financials
    from apps.api.models.operations import SideEffectOutbox

    db, a, b = records
    sent = Invoice(
        business_id=a, customer_name="Sent but not confirmed overdue",
        invoice_number="A-SENT", status="sent", amount=800.50,
        due_date=datetime.utcnow() - timedelta(days=30),
    )
    db.add(sent)
    db.commit()

    snapshot = calculate_business_financials(db, a)
    assert snapshot["overdue_receivables_amount"] == 12.75
    assert snapshot["overdue_invoices_count"] == 1
    assert snapshot["financial_data_verified"] is False

    definition = WorkflowDefinition(
        business_id=a, name="Synthetic collections decision",
        is_valid=True,
        nodes=[
            {"id": "read", "type": "data_fetch", "data": {"connector": "demo_finance"}},
            {"id": "total", "type": "calculate", "data": {"connector": "demo_finance"}},
            {"id": "draft", "type": "action",
             "data": {"connector": "demo_email", "operation": "draft_invoice_reminders"}},
        ],
        edges=[
            {"source": "read", "target": "total"},
            {"source": "total", "target": "draft"},
        ],
    )
    db.add(definition)
    db.commit()

    run = workflow_engine.execute_workflow(
        db, a, definition.id, idempotency_key="sent_status_oracle_0001"
    )
    assert run.status == "completed"
    assert run.verified_success is False
    result = run.step_results
    assert [result[k]["status"] for k in ("read", "total", "draft")] == [
        "success", "success", "success"
    ]
    assert result["read"]["result"]["count"] == 1
    assert [item["number"] for item in result["read"]["result"]["invoices"]] == ["A1"]
    assert result["total"]["result"]["total_overdue"] == 12.75
    assert result["total"]["result"]["invoice_count"] == 1
    drafts = result["draft"]["result"]["drafts"]
    assert result["draft"]["result"]["drafts_created"] == 1
    assert [draft["invoice_id"] for draft in drafts] == [
        result["read"]["result"]["invoices"][0]["id"]
    ]
    assert sent.id not in repr(result)
    assert "999999" not in repr(result)
    assert b not in repr(result)

    retry = workflow_engine.execute_workflow(
        db, a, definition.id, idempotency_key="sent_status_oracle_0001"
    )
    assert retry.id == run.id
    assert db.query(SideEffectOutbox).filter_by(
        business_id=a, run_id=run.id, kind="invoice_reminder_draft"
    ).count() == 1


def test_failed_draft_is_not_replayed_after_uncertain_result(records):
    """A failed local effect cannot be replayed by retrying the request key.

    A new explicitly identified request can run after operator review, but
    neither a failure nor an old idempotent retry claims external delivery.
    """
    from unittest.mock import patch
    from apps.api.models.operations import SideEffectOutbox

    db, tenant, _ = records
    definition = WorkflowDefinition(
        business_id=tenant, name="Synthetic draft failure recovery",
        is_valid=True,
        nodes=[
            {"id": "read", "type": "data_fetch",
             "data": {"connector": "demo_finance"}},
            {"id": "draft", "type": "action",
             "data": {"connector": "demo_email",
                      "operation": "draft_invoice_reminders"}},
        ],
        edges=[{"source": "read", "target": "draft"}],
    )
    db.add(definition)
    db.commit()

    with patch.object(
        ToolRegistry, "draft_invoice_reminder_emails",
        side_effect=RuntimeError("synthetic unavailable adapter")
    ) as failing:
        interrupted = workflow_engine.execute_workflow(
            db, tenant, definition.id, idempotency_key="draft_failure_retry_001"
        )
    failing.assert_called_once()
    assert interrupted.status == "failed"
    assert interrupted.verified_success is False
    assert interrupted.step_results["read"]["status"] == "success"
    assert interrupted.step_results["draft"]["status"] == "failed"
    assert db.query(SideEffectOutbox).filter_by(
        business_id=tenant, run_id=interrupted.id
    ).count() == 0

    with patch.object(ToolRegistry, "draft_invoice_reminder_emails") as forbidden:
        retry = workflow_engine.execute_workflow(
            db, tenant, definition.id, idempotency_key="draft_failure_retry_001"
        )
    forbidden.assert_not_called()
    assert retry.id == interrupted.id
    assert retry.status == "failed"

    # A distinct, explicit operator request remains synthetic and may draft
    # locally after the original failure is inspected; it never sends email.
    recovered = workflow_engine.execute_workflow(
        db, tenant, definition.id, idempotency_key="draft_reviewed_retry_002"
    )
    assert recovered.status == "completed"
    assert recovered.verified_success is False
    assert recovered.step_results["draft"]["result"]["drafts_created"] == 1
    assert db.query(SideEffectOutbox).filter_by(
        business_id=tenant, run_id=recovered.id,
        kind="invoice_reminder_draft"
    ).count() == 1
    assert db.query(SideEffectOutbox).filter_by(
        business_id=tenant, run_id=interrupted.id
    ).count() == 0


@pytest.mark.parametrize("invalid_balance", ["-0.01", "NaN", "Infinity", "-Infinity"])
def test_invalid_ledger_balance_cannot_succeed_as_workflow_read(
    records, monkeypatch, invalid_balance
):
    """Read-stage financial evidence must meet the same deterministic bounds
    as calculation and reminder-drafting stages before exposure or checkpoint.
    """
    from decimal import Decimal
    from apps.api.services import finance_ledger
    from apps.api.models.operations import SideEffectOutbox

    db, tenant, _ = records
    monkeypatch.setattr(
        finance_ledger, "invoice_balance",
        lambda *_: Decimal(invalid_balance),
    )

    with pytest.raises(ValueError, match="invoice.balance"):
        ToolRegistry.read_overdue_invoices(db, tenant)

    definition = WorkflowDefinition(
        business_id=tenant, name="Invalid ledger cannot enter workflow",
        is_valid=True,
        nodes=[
            {"id": "read", "type": "data_fetch",
             "data": {"connector": "demo_finance"}},
            {"id": "draft", "type": "action",
             "data": {"connector": "demo_email",
                      "operation": "draft_invoice_reminders"}},
        ],
        edges=[{"source": "read", "target": "draft"}],
    )
    db.add(definition)
    db.commit()

    run = workflow_engine.execute_workflow(
        db, tenant, definition.id,
        idempotency_key="invalid_read_" + invalid_balance.replace("-", "neg").replace(".", "_"),
    )
    assert run.status == "failed"
    assert run.verified_success is False
    assert run.step_results["read"]["status"] == "failed"
    assert "draft" not in run.step_results
    assert db.query(SideEffectOutbox).filter_by(
        business_id=tenant, run_id=run.id
    ).count() == 0
