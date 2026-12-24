"""Submitting, approving, rejecting, withdrawing and delegating approvals
through the HTTP endpoints, against a real database."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from commercial.workflows.approvals.router import router as approvals_router
from core.models.database import get_db
from core.models.models_per_tenant import (
    Client, Expense, ExpenseApproval, Invoice, InvoiceApproval, Reminder,
    ReminderNotification, ReminderStatus, User,
)
from core.routers.auth import get_current_user


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


@pytest.fixture
def world(db_session):
    def user(email, role="user"):
        u = User(email=email, hashed_password="x", role=role, is_active=True,
                 first_name=email.split("@")[0], last_name="Person")
        db_session.add(u)
        db_session.commit()
        return u

    w = SimpleNamespace(
        db=db_session,
        owner=user("owner@example.com"),
        approver=user("approver@example.com"),
        other=user("other@example.com"),
        admin=user("admin@example.com", role="admin"),
        viewer=user("viewer@example.com", role="viewer"),
    )

    app = FastAPI()
    app.include_router(approvals_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    def call(who, method, path, **kwargs):
        app.dependency_overrides[get_current_user] = lambda: who
        return client.request(method, f"/api/v1/approvals{path}", **kwargs)

    def expense(**overrides):
        now = datetime.now(timezone.utc)
        data = dict(amount=100.0, currency="USD", expense_date=now, category="Travel",
                    vendor="Vendor Co", status="recorded", user_id=w.owner.id,
                    created_by_user_id=w.owner.id, created_at=now, updated_at=now)
        data.update(overrides)
        row = Expense(**data)
        db_session.add(row)
        db_session.commit()
        return row

    def invoice():
        customer = Client(name="Acme", email="acme@example.com")
        db_session.add(customer)
        db_session.commit()
        row = Invoice(number="INV-1", amount=100.0, subtotal=100.0, currency="USD",
                      status="draft", due_date=datetime.now() + timedelta(days=30),
                      client_id=customer.id, created_by_user_id=w.owner.id)
        db_session.add(row)
        db_session.commit()
        return row

    w.call, w.expense, w.invoice = call, expense, invoice
    return w


def status_of(w, row):
    w.db.expire_all()
    return w.db.get(type(row), row.id).status


def notices(w, user, kind):
    return w.db.query(ReminderNotification).filter_by(user_id=user.id, notification_type=kind).all()


# ── expenses ─────────────────────────────────────────────────────────────────


def submit_expense(w, expense, who=None, approver=None):
    return w.call(who or w.owner, "POST", f"/expenses/{expense.id}/submit-approval",
                  json={"expense_id": expense.id, "approver_id": (approver or w.approver).id})


def pending_expense(w):
    expense = w.expense()
    response = submit_expense(w, expense)
    assert response.status_code == 200, response.text
    return expense, response.json()[0]["id"]


def approve(w, who, approval_id, kind=""):
    return w.call(who, "POST", f"{kind}/{approval_id}/approve", json={"status": "approved"})


def reject(w, who, approval_id, kind="", reason="Missing receipt"):
    body = {"status": "rejected", "rejection_reason": reason}
    return w.call(who, "POST", f"{kind}/{approval_id}/reject", json=body)


def test_submitting_an_expense_queues_it_for_the_approver(world):
    expense, approval_id = pending_expense(world)

    assert status_of(world, expense) == "pending_approval"
    queue = world.call(world.approver, "GET", "/pending").json()
    assert [item["id"] for item in queue["approvals"]] == [approval_id]
    assert world.call(world.other, "GET", "/pending").json()["total"] == 0
    assert len(notices(world, world.approver, "expense_approval")) == 1
    reminder = world.db.query(Reminder).filter_by(assigned_to_id=world.approver.id).one()
    assert reminder.status == ReminderStatus.PENDING


def test_approving_marks_the_expense_approved_and_tells_the_owner(world):
    expense, approval_id = pending_expense(world)

    response = approve(world, world.approver, approval_id)

    assert response.status_code == 200, response.text
    assert response.json()["approved_by_user_id"] == world.approver.id
    assert status_of(world, expense) == "approved"
    assert len(notices(world, world.owner, "expense_approved")) == 1
    reminder = world.db.query(Reminder).filter_by(assigned_to_id=world.approver.id).one()
    assert reminder.status == ReminderStatus.COMPLETED


def test_rejecting_records_the_reason(world):
    expense, approval_id = pending_expense(world)

    response = reject(world, world.approver, approval_id)

    assert response.status_code == 200, response.text
    assert response.json()["rejection_reason"] == "Missing receipt"
    assert status_of(world, expense) == "rejected"
    assert len(notices(world, world.owner, "expense_rejected")) == 1


@pytest.mark.parametrize("decide", [approve, reject])
@pytest.mark.parametrize("who", ["owner", "other", "viewer"])
def test_only_the_assigned_approver_decides_an_expense(world, decide, who):
    expense, approval_id = pending_expense(world)

    response = decide(world, getattr(world, who), approval_id)

    assert response.status_code == 403, response.text
    assert status_of(world, expense) == "pending_approval"


def test_an_expense_cannot_be_decided_twice(world):
    expense, approval_id = pending_expense(world)
    assert approve(world, world.approver, approval_id).status_code == 200

    assert reject(world, world.approver, approval_id).status_code == 400
    assert status_of(world, expense) == "approved"


def test_a_rejection_needs_a_reason(world):
    expense, approval_id = pending_expense(world)

    response = reject(world, world.approver, approval_id, reason="  ")

    assert response.status_code in (400, 422)
    assert status_of(world, expense) == "pending_approval"


def test_the_approve_address_does_not_accept_a_rejection(world):
    expense, approval_id = pending_expense(world)

    response = world.call(world.approver, "POST", f"/{approval_id}/approve",
                          json={"status": "rejected", "rejection_reason": "No"})

    assert response.status_code == 400
    assert status_of(world, expense) == "pending_approval"


@pytest.mark.parametrize("approver", ["owner", "viewer"])
def test_an_expense_cannot_go_to_someone_who_cannot_decide_it(world, approver):
    expense = world.expense()

    response = submit_expense(world, expense, approver=getattr(world, approver))

    assert response.status_code == 400, response.text
    assert status_of(world, expense) == "recorded"


def test_a_pending_expense_cannot_be_submitted_again(world):
    expense, _ = pending_expense(world)

    assert submit_expense(world, expense, approver=world.other).status_code == 400
    assert world.db.query(ExpenseApproval).count() == 1


def test_a_viewer_cannot_submit(world):
    expense = world.expense()

    assert submit_expense(world, expense, who=world.viewer).status_code >= 400
    assert status_of(world, expense) == "recorded"


@pytest.mark.parametrize("who,allowed", [("owner", True), ("admin", True), ("other", False)])
def test_who_can_withdraw_an_expense(world, who, allowed):
    expense, approval_id = pending_expense(world)

    response = world.call(getattr(world, who), "POST", f"/expenses/{expense.id}/unsubmit")

    assert response.status_code == (200 if allowed else 403), response.text
    assert status_of(world, expense) == ("recorded" if allowed else "pending_approval")
    if allowed:
        assert approve(world, world.approver, approval_id).status_code == 400


def test_history_shows_the_decision(world):
    expense, approval_id = pending_expense(world)
    reject(world, world.approver, approval_id)

    response = world.call(world.owner, "GET", f"/history/{expense.id}")

    assert response.status_code == 200, response.text
    [entry] = response.json()["approval_history"]
    assert (entry["status"], entry["rejection_reason"]) == ("rejected", "Missing receipt")
    assert entry["decided_by_user_id"] == world.approver.id


# ── delegation ───────────────────────────────────────────────────────────────


def delegate(w, approver, to, days_from=-1, days_to=1):
    now = datetime.now(timezone.utc)
    return w.call(approver, "POST", "/delegate", json={
        "approver_id": approver.id, "delegate_id": to.id,
        "start_date": (now + timedelta(days=days_from)).isoformat(),
        "end_date": (now + timedelta(days=days_to)).isoformat(),
    })


def test_an_active_delegate_can_approve(world):
    expense, approval_id = pending_expense(world)
    response = delegate(world, world.approver, world.other)
    assert response.status_code == 200, response.text

    assert approve(world, world.other, approval_id).status_code == 200
    assert status_of(world, expense) == "approved"


def test_a_removed_delegate_can_no_longer_approve(world):
    expense, approval_id = pending_expense(world)
    delegation_id = delegate(world, world.approver, world.other).json()["id"]

    removed = world.call(world.approver, "DELETE", f"/delegates/{delegation_id}")

    assert removed.status_code == 200, removed.text
    assert approve(world, world.other, approval_id).status_code == 403
    assert status_of(world, expense) == "pending_approval"


def test_an_expired_delegation_gives_no_rights(world):
    _, approval_id = pending_expense(world)
    delegate(world, world.approver, world.other, days_from=-10, days_to=-5)

    assert approve(world, world.other, approval_id).status_code == 403


def test_nobody_can_delegate_on_someone_elses_behalf(world):
    now = datetime.now(timezone.utc)

    response = world.call(world.other, "POST", "/delegate", json={
        "approver_id": world.approver.id, "delegate_id": world.other.id,
        "start_date": now.isoformat(), "end_date": (now + timedelta(days=1)).isoformat(),
    })

    assert response.status_code == 403


# ── invoices ─────────────────────────────────────────────────────────────────


def pending_invoice(w):
    invoice = w.invoice()
    response = w.call(w.owner, "POST", f"/invoices/{invoice.id}/submit-approval",
                      json={"approver_id": w.approver.id})
    assert response.status_code == 200, response.text
    approval_id = w.db.query(InvoiceApproval).filter_by(invoice_id=invoice.id).one().id
    return invoice, approval_id


def test_an_invoice_is_approved_and_the_submitter_told(world):
    invoice, approval_id = pending_invoice(world)
    assert status_of(world, invoice) == "pending_approval"

    response = approve(world, world.approver, approval_id, kind="/invoices")

    assert response.status_code == 200, response.text
    assert status_of(world, invoice) == "approved"
    assert len(notices(world, world.owner, "invoice_approved")) == 1


def test_an_invoice_is_rejected_with_a_reason(world):
    invoice, approval_id = pending_invoice(world)

    response = reject(world, world.approver, approval_id, kind="/invoices")

    assert response.status_code == 200, response.text
    assert status_of(world, invoice) == "rejected"


@pytest.mark.parametrize("who", ["owner", "other", "viewer"])
def test_only_the_assigned_approver_decides_an_invoice(world, who):
    invoice, approval_id = pending_invoice(world)

    response = approve(world, getattr(world, who), approval_id, kind="/invoices")

    assert response.status_code == 403, response.text
    assert status_of(world, invoice) == "pending_approval"


def test_a_withdrawn_invoice_returns_to_draft(world):
    invoice, approval_id = pending_invoice(world)

    response = world.call(world.owner, "POST", f"/invoices/{invoice.id}/unsubmit")

    assert response.status_code == 200, response.text
    assert status_of(world, invoice) == "draft"
    assert approve(world, world.approver, approval_id, kind="/invoices").status_code == 400


# ── refusals keep their reason ───────────────────────────────────────────────


@pytest.mark.parametrize("path", [
    "/approvers", "/pending/summary", "/invoices/pending", "/delegates",
    "/metrics", "/dashboard-stats", "/approved-expenses", "/processed-expenses",
    "/invoices/processed",
])
def test_a_viewer_is_told_they_are_not_allowed(world, path):
    assert world.call(world.viewer, "GET", path).status_code == 403


def test_a_custom_report_range_without_dates_says_what_is_missing(world, monkeypatch):
    from commercial.routers import approval_reports

    monkeypatch.setattr(approval_reports, "check_feature", lambda *args: None)
    app = FastAPI()
    app.include_router(approval_reports.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: world.db
    app.dependency_overrides[get_current_user] = lambda: world.admin

    response = TestClient(app).get("/api/v1/approval-reports/dashboard?date_range=custom")

    assert response.status_code == 400, response.text
    assert "custom_date_from" in response.json()["detail"]
