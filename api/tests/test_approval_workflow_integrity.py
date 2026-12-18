"""Approval workflow integrity: invoice status writes and edit lock, direct
assignments are final, approver validation, invoice decision parity,
who may withdraw, active-organization scoping and the per-currency summary."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.services import invoice_approval_policy as policy


# ── pure helpers ─────────────────────────────────────────────────────────────


@pytest.fixture
def approval_required(monkeypatch):
    monkeypatch.setattr(policy, "invoice_requires_approval", lambda db, inv: True)


@pytest.fixture
def approval_optional(monkeypatch):
    monkeypatch.setattr(policy, "invoice_requires_approval", lambda db, inv: False)


@pytest.mark.parametrize("new", ["approved", "pending_approval", "rejected"])
def test_approval_statuses_never_client_writable(approval_optional, new):
    assert policy.client_status_change_error(None, None, "draft", new)


def test_unchanged_status_always_allowed(approval_required):
    assert policy.client_status_change_error(None, None, "approved", "approved") is None
    assert policy.client_status_change_error(None, None, "draft", None) is None


def test_pending_invoice_must_be_withdrawn_first(approval_optional):
    assert policy.client_status_change_error(None, None, "pending_approval", "draft")


@pytest.mark.parametrize("new", ["sent", "paid", "overdue", "pending", "partially_paid"])
def test_unapproved_invoice_cannot_skip_approval(approval_required, new):
    assert policy.client_status_change_error(None, None, "draft", new)
    assert policy.client_status_change_error(None, None, "rejected", new)


def test_unapproved_invoice_can_still_be_cancelled(approval_required):
    assert policy.client_status_change_error(None, None, "draft", "cancelled") is None


def test_no_policy_keeps_manual_statuses(approval_optional):
    assert policy.client_status_change_error(None, None, "draft", "sent") is None
    assert policy.client_initial_status_error(None, None, "paid") is None


def test_create_respects_policy(approval_required):
    assert policy.client_initial_status_error(None, None, "draft") is None
    assert policy.client_initial_status_error(None, None, "sent")


def test_content_change_detection_compares_values():
    from core.routers.invoices.crud import _invoice_content_changed

    inv = SimpleNamespace(id=1, amount=100.0, currency="USD", notes="n", client_id=3, payer="Client",
                          created_at=datetime(2026, 1, 5, tzinfo=timezone.utc), due_date=datetime(2026, 2, 1))
    same = {"amount": 100.0, "currency": "USD", "notes": "n", "status": "approved", "labels": ["x"],
            "date": datetime(2026, 1, 5, 15, tzinfo=timezone.utc), "due_date": datetime(2026, 2, 1)}
    assert _invoice_content_changed(None, inv, same, None) is False
    assert _invoice_content_changed(None, inv, {**same, "amount": 550.0}, None) is True
    assert _invoice_content_changed(None, inv, {**same, "client_id": 4}, None) is True


# ── database-backed ──────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


@pytest.fixture
def world(db_session, sample_user):
    from core.models.models_per_tenant import (
        ApprovalRule, Client, Expense, ExpenseApproval, Invoice, InvoiceApproval, User,
    )

    def user(email, role="user", active=True):
        u = User(email=email, hashed_password="x", role=role, is_active=active, first_name="A", last_name="B")
        db_session.add(u)
        db_session.commit()
        return u

    w = SimpleNamespace(
        db=db_session,
        owner=sample_user,
        approver=user("approver@example.com"),
        other=user("other@example.com"),
        viewer=user("viewer@example.com", role="viewer"),
        inactive=user("inactive@example.com", active=False),
    )
    client = Client(name="Acme", email="acme@example.com")
    db_session.add(client)
    db_session.commit()
    w.client = client

    def expense(**kw):
        now = datetime.now(timezone.utc)
        data = dict(amount=100.0, currency="USD", expense_date=now, category="Travel", vendor="Vendor Co",
                    status="recorded", user_id=sample_user.id, created_by_user_id=sample_user.id,
                    created_at=now, updated_at=now)
        data.update(kw)
        e = Expense(**data)
        db_session.add(e)
        db_session.commit()
        return e

    def invoice(status="draft", number="INV-1"):
        i = Invoice(number=number, amount=100.0, subtotal=100.0, currency="USD", status=status,
                    due_date=datetime.now() + timedelta(days=30), client_id=client.id,
                    created_by_user_id=sample_user.id)
        db_session.add(i)
        db_session.commit()
        return i

    w.expense, w.invoice = expense, invoice
    yield w
    db_session.rollback()
    for model in (ExpenseApproval, InvoiceApproval, ApprovalRule, Expense, Invoice, Client):
        db_session.query(model).delete()
    db_session.query(User).filter(User.id != sample_user.id).delete()
    db_session.commit()


def _service(db):
    from commercial.workflows.approvals.services.approval_service import ApprovalService

    svc = ApprovalService(db, MagicMock())
    svc._send_approval_notification = MagicMock()
    svc._send_approval_notification_with_retry = MagicMock()
    svc._send_invoice_approval_notification = MagicMock()
    svc.rule_engine.should_auto_approve = MagicMock(return_value=False)
    return svc


def test_direct_assignment_is_final_even_with_higher_level_rules(world):
    from core.models.models_per_tenant import ApprovalRule

    world.db.add(ApprovalRule(name="L2", currency="USD", approval_level=2, approver_id=world.other.id,
                              is_active=True, priority=1, min_amount=0))
    world.db.commit()
    svc = _service(world.db)
    e = world.expense()
    [approval] = svc.submit_for_approval(e.id, world.owner.id, world.approver.id)

    # A plain user with no approval rule can decide what was assigned to them.
    svc.approve_expense(approval.id, world.approver.id)
    world.db.refresh(e)
    assert e.status == "approved"


@pytest.mark.parametrize("who", ["viewer", "inactive"])
def test_submit_refuses_unusable_approvers(world, who):
    from core.exceptions.approval_exceptions import ValidationError

    e = world.expense()
    with pytest.raises(ValidationError):
        _service(world.db).submit_for_approval(e.id, world.other.id, getattr(world, who).id)


def test_submit_refuses_expense_owner_as_approver(world):
    from core.exceptions.approval_exceptions import ValidationError

    e = world.expense()  # owned by world.owner, submitted by someone else
    with pytest.raises(ValidationError):
        _service(world.db).submit_for_approval(e.id, world.other.id, world.owner.id)


def test_only_unsent_invoices_can_be_submitted(world):
    from core.exceptions.approval_exceptions import ValidationError

    sent = world.invoice(status="sent")
    with pytest.raises(ValidationError):
        _service(world.db).submit_invoice_for_approval(sent.id, world.owner.id, world.approver.id)


def test_invoice_creator_cannot_decide_and_delegation_checks_apply(world):
    from core.exceptions.approval_exceptions import InsufficientApprovalPermissions
    from core.models.models_per_tenant import InvoiceApproval

    svc = _service(world.db)
    inv = world.invoice()
    [approval] = svc.submit_invoice_for_approval(inv.id, world.other.id, world.approver.id)
    approval_id = approval.id
    # Even if the creator ends up as the assignee, they can't approve their own invoice.
    world.db.query(InvoiceApproval).filter(InvoiceApproval.id == approval_id).update({"approver_id": world.owner.id})
    world.db.commit()
    with pytest.raises(InsufficientApprovalPermissions):
        svc.approve_invoice(approval_id, world.owner.id)
    world.db.rollback()
    with pytest.raises(InsufficientApprovalPermissions):
        svc.approve_invoice(approval_id, world.other.id)


def test_only_owner_or_admin_can_withdraw(world):
    from core.exceptions.approval_exceptions import InsufficientApprovalPermissions

    svc = _service(world.db)
    e = world.expense()
    svc.submit_for_approval(e.id, world.owner.id, world.approver.id)
    with pytest.raises(InsufficientApprovalPermissions):
        svc.unsubmit_expense_approval(e.id, world.other.id)
    assert svc.unsubmit_expense_approval(e.id, world.other.id, is_admin=True) is True


def test_summary_keeps_currencies_apart(world):
    svc = _service(world.db)
    for amount, currency in ((100.0, "USD"), (50.0, "USD"), (70.0, "EUR")):
        e = world.expense(amount=amount, currency=currency)
        svc.submit_for_approval(e.id, world.owner.id, world.approver.id)

    summary = svc.get_pending_approvals_summary(world.approver.id)
    assert summary.total_pending == 3
    assert (summary.currency, summary.total_amount) == ("USD", 150.0)
    assert {t["currency"]: t["amount"] for t in summary.totals_by_currency} == {"USD": 150.0, "EUR": 70.0}


# ── invoice update endpoint ──────────────────────────────────────────────────


def _put(world, invoice_id, **fields):
    import asyncio

    from core.routers.invoices import crud
    from core.schemas.invoice import InvoiceUpdate

    admin = SimpleNamespace(id=world.owner.id, email=world.owner.email, role="admin",
                            is_superuser=True, tenant_id=1)
    return asyncio.run(crud.update_invoice(invoice_id, InvoiceUpdate(**fields), db=world.db, current_user=admin))


@pytest.fixture
def threshold_500(monkeypatch):
    monkeypatch.setattr(policy, "invoice_requires_approval", lambda db, inv: float(inv.amount) >= 500)


def test_put_cannot_set_approval_status(world, approval_optional):
    from fastapi import HTTPException

    inv = world.invoice()
    with pytest.raises(HTTPException) as exc:
        _put(world, inv.id, status="approved")
    assert exc.value.status_code == 400


def test_pending_invoice_cannot_be_edited(world, approval_optional):
    from fastapi import HTTPException

    inv = world.invoice(status="pending_approval")
    with pytest.raises(HTTPException) as exc:
        _put(world, inv.id, amount=999.0)
    assert exc.value.status_code == 409


def test_editing_approved_invoice_returns_it_to_draft(world, approval_optional):
    inv = world.invoice(status="approved")
    _put(world, inv.id, notes="changed terms")
    world.db.refresh(inv)
    assert inv.status == "draft"

    inv2 = world.invoice(status="approved", number="INV-2")
    _put(world, inv2.id, labels=["q4"], status="approved")  # nothing an approver saw
    world.db.refresh(inv2)
    assert inv2.status == "approved"


def test_raising_amount_over_threshold_while_marking_sent_is_refused(world, threshold_500):
    from fastapi import HTTPException

    inv = world.invoice()  # 100, below the threshold
    with pytest.raises(HTTPException) as exc:
        _put(world, inv.id, status="sent",
             items=[{"description": "Work", "quantity": 1, "price": 900}], discount_value=0)
    assert exc.value.status_code == 400
    world.db.refresh(inv)
    assert inv.status == "draft"


def test_lowering_amount_below_threshold_while_marking_sent_is_allowed(world, threshold_500):
    inv = world.invoice()
    _put(world, inv.id, items=[{"description": "Work", "quantity": 1, "price": 900}], discount_value=0)
    world.db.refresh(inv)
    assert float(inv.amount) >= 500 and inv.status == "draft"

    _put(world, inv.id, status="sent",
         items=[{"description": "Work", "quantity": 1, "price": 100}], discount_value=0)
    world.db.refresh(inv)
    assert inv.status == "sent"


def test_marking_an_over_threshold_invoice_sent_is_still_refused(world, threshold_500):
    from fastapi import HTTPException

    inv = world.invoice()
    _put(world, inv.id, items=[{"description": "Work", "quantity": 1, "price": 900}], discount_value=0)
    with pytest.raises(HTTPException) as exc:
        _put(world, inv.id, status="sent")
    assert exc.value.status_code == 400
    world.db.refresh(inv)
    assert inv.status == "draft"


def test_refused_send_deletes_no_attachment(world, threshold_500, tmp_path):
    from fastapi import HTTPException

    inv = world.invoice()
    _put(world, inv.id, items=[{"description": "Work", "quantity": 1, "price": 900}], discount_value=0)
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF")
    inv.attachment_path, inv.attachment_filename = str(f), "a.pdf"
    world.db.commit()
    with pytest.raises(HTTPException) as exc:
        _put(world, inv.id, status="sent", attachment_filename=None)
    assert exc.value.status_code == 400
    assert f.exists()
