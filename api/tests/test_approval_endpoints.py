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
    ApprovalRule, Client, Expense, ExpenseApproval, Invoice, InvoiceApproval, Reminder,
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


# ── submitting: what is refused, and trying again ────────────────────────────


@pytest.mark.parametrize("fields,reason", [
    ({"amount": None}, "greater than 0"),
    ({"amount": 0}, "greater than 0"),
    ({"amount": -5}, "greater than 0"),
    ({"vendor": None}, "Vendor is required"),
    ({"category": "  "}, "Category is required"),
    ({"currency": "ZZZZ"}, "Invalid currency code"),
    ({"amount": 250.0}, "Receipt attachment is required"),
    ({"expense_date": datetime.now(timezone.utc) + timedelta(days=3)}, "in the future"),
])
def test_an_incomplete_expense_is_refused_with_the_reason(world, fields, reason):
    expense = world.expense(**fields)

    response = submit_expense(world, expense)

    assert response.status_code == 422, response.text
    assert reason in response.json()["detail"]
    assert status_of(world, expense) == "recorded"


def test_the_expense_in_the_address_and_body_must_match(world):
    first, second = world.expense(), world.expense()

    response = world.call(world.owner, "POST", f"/expenses/{first.id}/submit-approval",
                          json={"expense_id": second.id, "approver_id": world.approver.id})

    assert response.status_code == 400
    assert world.db.query(ExpenseApproval).count() == 0


def test_a_rejected_expense_can_be_submitted_again(world):
    expense, first_id = pending_expense(world)
    reject(world, world.approver, first_id)

    response = submit_expense(world, expense)

    assert response.status_code == 200, response.text
    assert approve(world, world.approver, response.json()[0]["id"]).status_code == 200
    assert status_of(world, expense) == "approved"
    history = world.call(world.owner, "GET", f"/history/{expense.id}").json()["approval_history"]
    assert sorted(item["status"] for item in history) == ["approved", "rejected"]


def test_an_approved_expense_cannot_be_submitted_again(world):
    expense, approval_id = pending_expense(world)
    approve(world, world.approver, approval_id)

    assert submit_expense(world, expense).status_code in (400, 409, 422)
    assert status_of(world, expense) == "approved"


def test_a_failed_notification_does_not_block_the_submission(world, mailbox):
    mailbox.fail = True

    expense, _ = pending_expense(world)

    assert status_of(world, expense) == "pending_approval"


def test_unknown_records_are_not_found(world):
    missing = world.call(world.owner, "POST", "/expenses/999/submit-approval",
                         json={"expense_id": 999, "approver_id": world.approver.id})

    assert missing.status_code == 422, missing.text
    assert "not found" in missing.json()["detail"]
    assert world.call(world.owner, "GET", "/history/999").status_code == 404
    assert world.call(world.owner, "POST", "/expenses/999/unsubmit").status_code == 404
    assert approve(world, world.approver, 999).status_code in (400, 404)


def test_sign_in_is_required(world):
    app = FastAPI()
    app.include_router(approvals_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: world.db
    client = TestClient(app)

    assert client.get("/api/v1/approvals/pending").status_code == 401
    assert client.post("/api/v1/approvals/1/approve", json={"status": "approved"}).status_code == 401


# ── more than one level ──────────────────────────────────────────────────────


def two_level_expense(w):
    expense = w.expense(status="pending_approval")
    rows = [
        ExpenseApproval(expense_id=expense.id, approver_id=who.id, status="pending",
                        submitted_at=datetime.now(timezone.utc), approval_level=level,
                        is_current_level=level == 1)
        for level, who in ((1, w.approver), (2, w.other))
    ]
    w.db.add_all(rows)
    w.db.commit()
    return expense, rows[0].id, rows[1].id


def test_every_level_must_approve_in_order(world):
    expense, first, second = two_level_expense(world)

    early = approve(world, world.other, second)
    assert 400 <= early.status_code < 500, early.text

    assert approve(world, world.approver, first).status_code == 200
    assert status_of(world, expense) == "pending_approval"
    assert approve(world, world.other, second).status_code == 200
    assert status_of(world, expense) == "approved"


def test_a_rejection_at_the_first_level_cancels_the_rest(world):
    expense, first, second = two_level_expense(world)

    assert reject(world, world.approver, first).status_code == 200

    assert status_of(world, expense) == "rejected"
    assert approve(world, world.other, second).status_code == 400


def test_history_of_a_withdrawn_expense_can_be_read(world):
    expense, _ = pending_expense(world)
    world.call(world.owner, "POST", f"/expenses/{expense.id}/unsubmit")

    response = world.call(world.owner, "GET", f"/history/{expense.id}")

    assert response.status_code == 200, response.text
    assert [item["status"] for item in response.json()["approval_history"]] == ["cancelled"]


def test_history_of_a_withdrawn_invoice_can_be_read(world):
    invoice, _ = pending_invoice(world)
    world.call(world.owner, "POST", f"/invoices/{invoice.id}/unsubmit")

    response = world.call(world.owner, "GET", f"/invoices/history/{invoice.id}")

    assert response.status_code == 200, response.text
    assert [item["status"] for item in response.json()["approval_history"]] == ["cancelled"]


def test_a_rejected_invoice_can_be_submitted_again(world):
    invoice, approval_id = pending_invoice(world)
    reject(world, world.approver, approval_id, kind="/invoices")

    response = world.call(world.owner, "POST", f"/invoices/{invoice.id}/submit-approval",
                          json={"approver_id": world.approver.id})

    assert response.status_code == 200, response.text
    assert status_of(world, invoice) == "pending_approval"


def test_a_small_expense_is_approved_by_rule(world):
    world.db.add(ApprovalRule(name="Small", min_amount=0, max_amount=1000, currency="USD",
                              approval_level=1, approver_id=world.approver.id, is_active=True,
                              priority=1, auto_approve_below=50))
    world.db.commit()
    expense = world.expense(amount=20.0)

    response = submit_expense(world, expense)

    assert response.status_code == 200, response.text
    assert status_of(world, expense) == "approved"
    # Nothing is left to decide, so nobody should be asked to.
    assert notices(world, world.approver, "expense_approval") == []
    assert world.db.query(Reminder).count() == 0


# ── delegation limits ────────────────────────────────────────────────────────


def test_a_delegation_cannot_point_to_yourself(world):
    assert delegate(world, world.approver, world.approver).status_code in (400, 422)


def test_a_delegation_must_end_after_it_starts(world):
    assert delegate(world, world.approver, world.other, days_from=1, days_to=-1).status_code in (400, 422)


def test_overlapping_delegations_are_refused(world):
    assert delegate(world, world.approver, world.other).status_code == 200
    assert delegate(world, world.approver, world.admin).status_code == 400


def test_delegation_does_not_let_the_owner_approve_their_own_expense(world):
    expense, approval_id = pending_expense(world)
    assert delegate(world, world.approver, world.owner).status_code == 200

    assert approve(world, world.owner, approval_id).status_code == 403
    assert status_of(world, expense) == "pending_approval"


def test_only_the_approver_can_change_their_delegation(world):
    delegation_id = delegate(world, world.approver, world.other).json()["id"]

    assert world.call(world.admin, "PUT", f"/delegates/{delegation_id}",
                      json={"is_active": False}).status_code == 404
    assert world.call(world.admin, "DELETE", f"/delegates/{delegation_id}").status_code == 404
    changed = world.call(world.approver, "PUT", f"/delegates/{delegation_id}", json={"is_active": False})
    assert changed.status_code == 200, changed.text
    assert world.call(world.approver, "GET", "/delegates").json() == []
    assert len(world.call(world.approver, "GET", "/delegates?include_inactive=true").json()) == 1


# ── lists and figures ────────────────────────────────────────────────────────


def test_the_queue_is_paged_and_checks_its_limits(world):
    ids = [pending_expense(world)[1] for _ in range(3)]

    page = world.call(world.approver, "GET", "/pending?limit=2&offset=2").json()

    assert page["total"] == 3
    assert len(page["approvals"]) == 1
    assert page["approvals"][0]["id"] in ids
    assert world.call(world.approver, "GET", "/pending?limit=0").status_code == 422
    assert world.call(world.approver, "GET", "/pending?offset=-1").status_code == 422


def test_figures_and_lists_after_decisions(world):
    (kept, first), (dropped, second), _ = (pending_expense(world) for _ in range(3))
    invoice, invoice_approval = pending_invoice(world)
    response = approve(world, world.approver, first)
    assert response.json()["approved_by_username"]
    assert reject(world, world.approver, second).json()["rejected_by_username"]
    approve(world, world.approver, invoice_approval, kind="/invoices")

    def get(path):
        result = world.call(world.approver, "GET", path)
        assert result.status_code == 200, f"{path}: {result.text}"
        return result.json()

    metrics = get("/metrics")
    assert (metrics["approved_count"], metrics["rejected_count"], metrics["pending_count"]) == (1, 1, 1)
    assert metrics["approval_rate"] == 50
    stats = get("/dashboard-stats")
    assert (stats["pending_count"], stats["approved_today"], stats["rejected_today"]) == (1, 2, 1)
    assert get("/pending/summary")["total_pending"] == 1
    assert [e["id"] for e in get("/approved-expenses")["expenses"]] == [kept.id]
    assert {e["id"] for e in get("/processed-expenses")["expenses"]} == {kept.id, dropped.id}
    processed = get("/invoices/processed")
    assert [i["id"] for i in processed["invoices"]] == [invoice.id]



def processed_expense(w, **details):
    expense = w.expense(**details)
    approve(w, w.approver, submit_expense(w, expense).json()[0]["id"])
    return expense


def test_processed_expenses_can_be_searched_filtered_and_sorted(world):
    taxi = processed_expense(world, vendor="City Taxi", category="Travel", amount=30.0)
    hotel = processed_expense(world, vendor="Grand Hotel", category="Travel", amount=80.0)
    lunch = processed_expense(world, vendor="Noodle Bar", category="Meals", amount=15.0)

    def listed(query=""):
        response = world.call(world.approver, "GET", f"/processed-expenses{query}")
        assert response.status_code == 200, response.text
        body = response.json()
        return [e["id"] for e in body["expenses"]], body["total"]

    assert listed() == ([lunch.id, hotel.id, taxi.id], 3)
    assert listed("?sort_order=asc") == ([taxi.id, hotel.id, lunch.id], 3)
    assert listed("?search=hotel") == ([hotel.id], 1)
    assert listed("?search=nothing-like-this") == ([], 0)
    assert listed("?category=Travel&sort_by=amount&sort_order=asc") == ([taxi.id, hotel.id], 2)
    assert listed("?category=Travel&sort_by=amount&limit=1") == ([hotel.id], 2)
    assert listed("?category=Travel&sort_by=amount&skip=1&limit=1") == ([taxi.id], 2)
    assert world.call(world.approver, "GET", "/processed-expenses?sort_by=nonsense").status_code == 422


def test_only_the_requested_page_of_processed_expenses_is_loaded(world, monkeypatch):
    from commercial.workflows.approvals.routers import analytics

    for vendor in ("City Taxi", "Grand Hotel", "Hotel Annex"):
        processed_expense(world, vendor=vendor)
    built = []
    build = analytics._expense_to_dict
    monkeypatch.setattr(analytics, "_expense_to_dict", lambda e: built.append(e.id) or build(e))

    for query, total in (("search=hotel", 2), ("sort_by=vendor", 3)):
        built.clear()
        body = world.call(world.approver, "GET", f"/processed-expenses?limit=1&{query}").json()
        assert (len(body["expenses"]), body["total"], len(built)) == (1, total, 1), query

    # Nothing encrypted is involved here, so the database does the paging.
    monkeypatch.setattr(analytics, "filter_pending_expenses", None)
    for query in ("", "category=travel", "sort_by=amount", "sort_by=category&sort_order=asc"):
        built.clear()
        response = world.call(world.approver, "GET", f"/processed-expenses?limit=1&{query}")
        assert response.status_code == 200, query
        assert (len(built), response.json()["total"]) == (1, 3), query


def test_an_expense_decided_twice_is_listed_once(world):
    expense, first = pending_expense(world)
    reject(world, world.approver, first)
    again = submit_expense(world, expense)
    assert again.status_code == 200, again.text
    approve(world, world.approver, again.json()[0]["id"])

    body = world.call(world.approver, "GET", "/processed-expenses").json()

    assert ([e["id"] for e in body["expenses"]], body["total"]) == ([expense.id], 1)

# ── reports ──────────────────────────────────────────────────────────────────


@pytest.fixture
def report(world, monkeypatch):
    from commercial.routers import approval_reports

    monkeypatch.setattr(approval_reports, "check_feature", lambda *args: None)
    app = FastAPI()
    app.include_router(approval_reports.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: world.db
    client = TestClient(app)
    _, first = pending_expense(world)
    _, second = pending_expense(world)
    pending_expense(world)
    approve(world, world.approver, first)
    reject(world, world.approver, second)

    def call(who, method, path, **kwargs):
        app.dependency_overrides[get_current_user] = lambda: who
        return client.request(method, f"/api/v1/approval-reports{path}", **kwargs)

    return call


@pytest.mark.parametrize("path", ["/dashboard", "/summary", "/metrics", "/patterns", "/compliance"])
def test_reports_open_with_real_decisions(world, report, path):
    response = report(world.admin, "GET", path)

    assert response.status_code == 200, response.text


def test_the_metrics_report_counts_decisions(world, report):
    body = report(world.admin, "GET", "/metrics").json()

    assert (body["total_approvals"], body["approved_count"], body["rejected_count"],
            body["pending_approvals"]) == (3, 1, 1, 1)


@pytest.mark.parametrize("kind", ["metrics", "patterns", "compliance"])
def test_reports_can_be_generated(world, report, kind):
    response = report(world.admin, "POST", "/generate", json={"report_type": kind})

    assert response.status_code == 200, response.text
    assert response.json()["success"] is True, response.text
    assert response.json()["data"]


def test_an_unsupported_report_is_refused(world, report):
    response = report(world.admin, "POST", "/generate", json={"report_type": "performance"})

    assert response.status_code == 400


def test_compliance_is_for_admins_and_viewers_see_no_reports(world, report):
    assert report(world.owner, "GET", "/compliance").status_code == 403
    assert report(world.owner, "POST", "/generate", json={"report_type": "compliance"}).status_code == 403
    for path in ("/dashboard", "/summary", "/metrics", "/patterns", "/compliance"):
        assert report(world.viewer, "GET", path).status_code == 403


# ── what a stand-in sees ─────────────────────────────────────────────────────


def queue_of(w, who, kind=""):
    response = w.call(who, "GET", f"{kind}/pending")
    assert response.status_code == 200, response.text
    return response.json()["approvals"]


def test_a_stand_in_sees_what_they_can_decide(world):
    _, expense_approval = pending_expense(world)
    _, invoice_approval = pending_invoice(world)
    delegate(world, world.approver, world.other)

    [expense] = queue_of(world, world.other)
    [invoice] = queue_of(world, world.other, "/invoices")

    assert (expense["id"], expense["on_behalf_of"]) == (expense_approval, "approver Person")
    assert (invoice["id"], invoice["on_behalf_of"]) == (invoice_approval, "approver Person")
    assert world.call(world.other, "GET", "/pending/summary").json()["total_pending"] == 1
    assert world.call(world.other, "GET", "/dashboard-stats").json()["pending_count"] == 2
    # The approver keeps seeing them too, as their own.
    assert queue_of(world, world.approver)[0]["on_behalf_of"] is None
    assert queue_of(world, world.approver, "/invoices")[0]["on_behalf_of"] is None


@pytest.mark.parametrize("decide, count, listed", [
    (approve, "approved_today", True), (reject, "rejected_today", False),
])
def test_a_stand_ins_decisions_show_for_them_and_the_approver(world, decide, count, listed):
    expense, expense_approval = pending_expense(world)
    invoice, invoice_approval = pending_invoice(world)
    delegate(world, world.approver, world.other)
    assert decide(world, world.other, expense_approval).status_code == 200
    assert decide(world, world.other, invoice_approval, kind="/invoices").status_code == 200

    for who in (world.other, world.approver):
        get = lambda path: world.call(who, "GET", path).json()
        assert get("/dashboard-stats")[count] == 2
        assert [e["id"] for e in get("/processed-expenses")["expenses"]] == [expense.id]
        assert [e["id"] for e in get("/approved-expenses")["expenses"]] == ([expense.id] if listed else [])
        assert [i["id"] for i in get("/invoices/processed")["invoices"]] == [invoice.id]
    # An uninvolved approver sees none of it.
    assert world.call(world.admin, "GET", "/processed-expenses").json()["total"] == 0


@pytest.mark.parametrize("days", [(-10, -5), (5, 10)])
def test_a_stand_in_sees_nothing_outside_the_delegation_dates(world, days):
    pending_expense(world)
    pending_invoice(world)
    assert delegate(world, world.approver, world.other, *days).status_code == 200

    assert queue_of(world, world.other) == []
    assert queue_of(world, world.other, "/invoices") == []
    assert world.call(world.other, "GET", "/dashboard-stats").json()["pending_count"] == 0


def test_a_stand_in_is_not_shown_their_own_items(world):
    pending_expense(world)
    pending_invoice(world)
    assert delegate(world, world.approver, world.owner).status_code == 200

    assert queue_of(world, world.owner) == []
    assert queue_of(world, world.owner, "/invoices") == []
    assert world.call(world.owner, "GET", "/dashboard-stats").json()["pending_count"] == 0


@pytest.mark.parametrize("decide", [approve, reject])
def test_a_stand_ins_decision_clears_the_approvers_reminder(world, decide):
    _, expense_approval = pending_expense(world)
    delegate(world, world.approver, world.other)

    assert decide(world, world.other, expense_approval).status_code == 200

    world.db.expire_all()
    assert world.db.query(Reminder).filter_by(
        assigned_to_id=world.approver.id, status=ReminderStatus.PENDING).count() == 0
    assert all(n.is_read for n in notices(world, world.approver, "expense_approval"))


def test_a_viewer_cannot_stand_in(world):
    assert delegate(world, world.approver, world.viewer).status_code == 400


def test_delegations_name_both_people(world):
    delegate(world, world.approver, world.other)

    [row] = world.call(world.approver, "GET", "/delegates").json()

    assert row["delegate"] == {"id": world.other.id, "name": "other Person", "email": "other@example.com"}
    assert row["approver"]["name"] == "approver Person"


def test_a_changed_delegation_may_not_overlap_another(world):
    first = delegate(world, world.approver, world.other, 1, 3).json()["id"]
    assert delegate(world, world.approver, world.admin, 5, 7).status_code == 200
    later = (datetime.now(timezone.utc) + timedelta(days=6)).isoformat()

    assert world.call(world.approver, "PUT", f"/delegates/{first}", json={"end_date": later}).status_code == 400

    sooner = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
    assert world.call(world.approver, "PUT", f"/delegates/{first}", json={"end_date": sooner}).status_code == 200


# ── emails ───────────────────────────────────────────────────────────────────


@pytest.fixture
def mailbox(world, monkeypatch):
    """Email is switched on for the organization; sent messages land in `mailbox.sent`."""
    from contextlib import nullcontext

    from core.models.models_per_tenant import Settings
    from core.services import operation_notifications as delivery

    box = SimpleNamespace(sent=[], fail=False)

    class FakeEmailService:
        def __init__(self, config):
            self.config = config

        def send_email(self, message):
            if box.fail:
                raise RuntimeError("mail server down")
            box.sent.append(message)
            return True

    box.settings = Settings(key="email_config", value={
        "enabled": True, "provider": "aws_ses", "from_email": "office@example.com", "from_name": "Office"})
    world.db.add(box.settings)
    world.db.commit()
    monkeypatch.setattr(delivery, "EmailService", FakeEmailService)
    monkeypatch.setattr(delivery, "_tenant_company_name", lambda tenant_id: "Acme Inc")
    monkeypatch.setattr(delivery, "_tenant_session", lambda tenant_id: nullcontext(world.db))
    box.to = lambda: [m.to_email for m in box.sent]
    return box


def test_the_approver_is_emailed_about_a_new_expense(world, mailbox):
    pending_expense(world)

    assert mailbox.to() == [world.approver.email]
    assert mailbox.sent[0].subject.startswith("Acme Inc - ")
    assert mailbox.sent[0].from_email == "office@example.com"


@pytest.mark.parametrize("decide", [approve, reject])
def test_the_owner_is_emailed_about_the_decision_on_their_expense(world, mailbox, decide):
    _, approval_id = pending_expense(world)
    mailbox.sent.clear()

    assert decide(world, world.approver, approval_id).status_code == 200

    assert mailbox.to() == [world.owner.email]


@pytest.mark.parametrize("decide", [approve, reject])
def test_invoice_emails_go_to_the_approver_and_then_the_creator(world, mailbox, decide):
    _, approval_id = pending_invoice(world)
    assert mailbox.to() == [world.approver.email]
    mailbox.sent.clear()

    assert decide(world, world.approver, approval_id, kind="/invoices").status_code == 200

    assert mailbox.to() == [world.owner.email]


def test_the_next_approver_is_emailed_when_their_turn_comes(world, mailbox):
    _, first, _ = two_level_expense(world)

    approve(world, world.approver, first)

    assert sorted(mailbox.to()) == sorted([world.other.email, world.owner.email])


def test_no_email_when_the_organization_has_it_switched_off(world, mailbox):
    mailbox.settings.value = {**mailbox.settings.value, "enabled": False}
    world.db.commit()

    pending_expense(world)

    assert mailbox.sent == []


def test_no_email_to_someone_who_turned_that_notification_off(world, mailbox):
    from core.models import EmailNotificationSettings

    world.db.add(EmailNotificationSettings(user_id=world.approver.id, expense_submitted_for_approval=False))
    world.db.commit()

    pending_expense(world)

    assert mailbox.sent == []


def test_a_refused_decision_sends_no_email(world, mailbox):
    _, approval_id = pending_expense(world)
    mailbox.sent.clear()

    assert approve(world, world.other, approval_id).status_code == 403

    assert mailbox.sent == []


def test_a_mail_failure_does_not_undo_the_approval(world, mailbox):
    expense, approval_id = pending_expense(world)
    mailbox.fail = True

    assert approve(world, world.approver, approval_id).status_code == 200

    assert status_of(world, expense) == "approved"
    assert notices(world, world.owner, "expense_approved")


def test_someone_without_a_name_is_greeted_by_email_address(world, mailbox):
    world.approver.first_name = world.approver.last_name = None
    world.db.commit()

    pending_expense(world)

    assert mailbox.sent[0].to_name == world.approver.email
    assert "None" not in mailbox.sent[0].text_body
