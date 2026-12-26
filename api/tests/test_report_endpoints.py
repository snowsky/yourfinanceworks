"""Generating, previewing, downloading and saving reports through the HTTP
endpoints, against a real database."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import core.services.report_cache_service as cache_module
from commercial.reporting.routers import router as reports_router
from core.models.database import get_db
from core.models.models_per_tenant import (
    BankStatement, BankStatementTransaction, Client, Expense, Invoice, ReportHistory, User,
)
from core.routers.auth import get_current_user
from core.utils.column_encryptor import TENANT_DIALECT_ATTR


@pytest.fixture(autouse=True)
def _environment(monkeypatch, tmp_path):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    monkeypatch.setenv("REPORT_STORAGE_ROOT", str(tmp_path / "reports"))
    monkeypatch.setattr("core.utils.file_validation.validate_file_path", lambda path, *a, **k: path)
    monkeypatch.setattr("core.utils.feature_gate.check_feature", lambda *a, **k: None)
    monkeypatch.setattr(
        "core.utils.feature_gate.get_db", lambda: iter([SimpleNamespace(close=lambda: None)])
    )
    # One test's cached report must not answer another test's request
    monkeypatch.setattr(cache_module, "_cache_service", None, raising=False)


@pytest.fixture
def world(db_session, monkeypatch):
    # Real connections carry their organization's id; report files are stored under it
    monkeypatch.setattr(db_session.get_bind().dialect, TENANT_DIALECT_ATTR, 1, raising=False)

    def user(email, role="user"):
        u = User(email=email, hashed_password="x", role=role, is_active=True,
                 first_name=email.split("@")[0], last_name="Person")
        db_session.add(u)
        db_session.commit()
        return u

    w = SimpleNamespace(
        db=db_session,
        member=user("member@example.com"),
        other=user("other@example.com"),
        admin=user("admin@example.com", role="admin"),
        viewer=user("viewer@example.com", role="viewer"),
    )

    app = FastAPI()
    app.include_router(reports_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db_session
    http = TestClient(app)

    def call(who, method, path, **kwargs):
        app.dependency_overrides[get_current_user] = lambda: who
        return http.request(method, f"/api/v1/reports{path}", **kwargs)

    def anonymous(method, path, **kwargs):
        app.dependency_overrides.pop(get_current_user, None)
        return http.request(method, f"/api/v1/reports{path}", **kwargs)

    def expense(vendor, amount=10.0, **overrides):
        now = datetime.now(timezone.utc)
        data = dict(amount=amount, total_amount=amount, currency="USD", expense_date=now,
                    category="Travel", vendor=vendor, status="recorded",
                    user_id=w.member.id, created_by_user_id=w.member.id)
        data.update(overrides)
        db_session.add(Expense(**data))
        db_session.commit()

    def invoice(number, amount, status="sent"):
        customer = Client(name=f"Client {number}", email=f"{number}@example.com")
        db_session.add(customer)
        db_session.flush()
        db_session.add(Invoice(number=number, amount=amount, subtotal=amount, currency="USD",
                               status=status, due_date=datetime.now() + timedelta(days=30),
                               client_id=customer.id, created_by_user_id=w.member.id))
        db_session.commit()

    def bank_credit(description, amount, day):
        statement = BankStatement(tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf",
                                  file_path="s.pdf", status="processed")
        db_session.add(statement)
        db_session.flush()
        db_session.add(BankStatementTransaction(
            statement_id=statement.id, date=day, description=description,
            amount=amount, transaction_type="credit",
        ))
        db_session.commit()

    def report_rows(path, body):
        result = call(w.member, "POST", path, json=body).json()
        return result["data"]["data"] if path == "/generate" else result["data"]

    w.call, w.expense, w.invoice = call, expense, invoice
    w.bank_credit, w.report_rows, w.anonymous = bank_credit, report_rows, anonymous
    return w


def generate(w, who=None, **body):
    return w.call(who or w.member, "POST", "/generate",
                  json={"report_type": "expense", "export_format": "json", **body})


def save_template(w, who=None, **body):
    return w.call(who or w.member, "POST", "/templates",
                  json={"name": "Travel", "report_type": "expense", "filters": {}, **body})


# ── who may use reports ──────────────────────────────────────────────────────


@pytest.mark.parametrize("path, body", [
    ("/generate", {"report_type": "expense", "export_format": "json"}),
    ("/preview", {"report_type": "expense"}),
    ("/templates", {"name": "T", "report_type": "expense", "filters": {}}),
])
def test_viewers_cannot_create_reports(world, path, body):
    assert world.call(world.viewer, "POST", path, json=body).status_code == 403


@pytest.mark.parametrize("method, path", [
    ("GET", "/storage/stats"), ("POST", "/cleanup/expired"), ("POST", "/cleanup/orphaned"),
])
def test_storage_housekeeping_is_for_admins(world, method, path):
    assert world.call(world.member, method, path).status_code == 403
    assert world.call(world.admin, method, path).status_code == 200


@pytest.mark.parametrize("method, path", [
    ("GET", "/types"), ("POST", "/generate"), ("POST", "/preview"),
    ("GET", "/templates"), ("GET", "/history"), ("GET", "/download/1"),
])
def test_signing_in_is_required(world, method, path):
    response = world.anonymous(method, path, json={"report_type": "expense", "export_format": "json"})

    assert response.status_code in (401, 403)


# ── generating ───────────────────────────────────────────────────────────────


def test_every_advertised_report_type_can_be_generated(world):
    types = world.call(world.member, "GET", "/types").json()["report_types"]

    assert {t["type"] for t in types} == {
        "client", "invoice", "payment", "expense", "statement", "inventory", "cash_flow"
    }
    for t in types:
        response = generate(world, report_type=t["type"])
        assert response.status_code == 200, (t["type"], response.text)
        assert response.json()["data"]["summary"]["total_records"] == 0


def test_report_on_screen_adds_up_the_matching_rows(world):
    world.expense("Rail Co", 40.0)
    world.expense("Hotel Co", 60.0)
    world.expense("Paper Co", 5.0, category="Office")

    data = generate(world, filters={"categories": ["Travel"]}).json()["data"]

    assert {row["vendor"] for row in data["data"]} == {"Rail Co", "Hotel Co"}
    assert data["summary"]["total_amount"] == 100.0


def test_invoice_report_filters_by_status(world):
    world.invoice("INV-1", 100.0, status="paid")
    world.invoice("INV-2", 250.0, status="sent")

    data = generate(world, report_type="invoice", filters={"status": ["paid"]}).json()["data"]

    assert [row["number"] for row in data["data"]] == ["INV-1"]


def test_a_new_expense_shows_up_straight_away(world):
    world.expense("Rail Co")
    vendors = lambda path: {
        row["vendor"] for row in world.report_rows(path, {"report_type": "expense", "export_format": "json"})
    }
    assert vendors("/generate") == vendors("/preview") == {"Rail Co"}

    world.expense("Hotel Co")

    assert vendors("/generate") == vendors("/preview") == {"Rail Co", "Hotel Co"}


def test_only_the_chosen_columns_are_returned(world):
    world.expense("Rail Co")

    rows = generate(world, columns=["vendor", "amount"]).json()["data"]["data"]

    assert rows == [{"vendor": "Rail Co", "amount": 10.0}]


def test_an_unknown_report_type_is_refused(world):
    assert generate(world, report_type="nonsense").status_code == 422


@pytest.mark.parametrize("path", ["/generate", "/preview"])
def test_a_backwards_date_range_is_explained(world, path):
    response = world.call(world.member, "POST", path, json={
        "report_type": "expense",
        "filters": {"date_from": "2026-06-30", "date_to": "2026-01-01"},
    })

    assert response.status_code == 400
    assert "date" in response.json()["detail"].lower()


def test_preview_returns_only_the_requested_number_of_rows(world):
    for n in range(12):
        world.expense(f"Vendor {n}")

    body = {"report_type": "expense"}
    default = world.call(world.member, "POST", "/preview", json=body).json()
    three = world.call(world.member, "POST", "/preview", json={**body, "limit": 3}).json()

    assert (len(default["data"]), len(three["data"])) == (10, 3)
    # The totals still describe the whole report
    assert three["summary"]["total_records"] == 12


# ── files ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("export_format, starts_with", [
    ("csv", None), ("pdf", b"%PDF"), ("excel", b"PK"),
])
def test_a_file_report_can_be_downloaded(world, export_format, starts_with):
    world.expense("Rail Co", 40.0)

    started = generate(world, export_format=export_format)
    assert started.status_code == 200, started.text
    report_id = started.json()["report_id"]

    listed = world.call(world.member, "GET", "/history").json()
    assert [(r["id"], r["status"]) for r in listed["reports"]] == [(report_id, "completed")]

    download = world.call(world.member, "GET", f"/download/{report_id}")
    assert download.status_code == 200, download.text
    if starts_with:
        assert download.content.startswith(starts_with)
    else:
        assert "Rail Co" in download.text


@pytest.mark.parametrize("export_format", ["csv", "pdf", "excel"])
def test_a_file_report_with_nothing_to_show_still_downloads(world, export_format):
    report_id = generate(world, export_format=export_format).json()["report_id"]

    download = world.call(world.member, "GET", f"/download/{report_id}")

    assert download.status_code == 200, download.text
    if export_format == "csv":
        assert "No data available" in download.text


def test_cash_flow_file_keeps_the_columns_of_every_kind_of_row(world):
    world.expense("Rail Co", 40.0, expense_date=datetime(2026, 1, 5, tzinfo=timezone.utc))
    world.bank_credit("Refund from Hotel", 25.0, date(2026, 2, 5))  # newest, so the first row

    report_id = generate(world, report_type="cash_flow", export_format="csv").json()["report_id"]
    rows = list(csv.DictReader(io.StringIO(
        world.call(world.member, "GET", f"/download/{report_id}").text
    )))

    assert [r["source"] for r in rows] == ["bank_transaction", "expense"]
    assert rows[0]["description"] == "Refund from Hotel"
    assert rows[1]["vendor"] == "Rail Co"


def test_someone_elses_report_stays_out_of_reach(world):
    world.expense("Rail Co")
    report_id = generate(world, export_format="csv").json()["report_id"]

    assert world.call(world.other, "GET", "/history").json()["total"] == 0
    assert world.call(world.other, "GET", f"/download/{report_id}").status_code == 404
    assert world.call(world.other, "POST", f"/regenerate/{report_id}").status_code == 404
    assert world.call(world.other, "DELETE", f"/history/{report_id}").status_code == 404
    assert world.call(world.member, "GET", f"/download/{report_id}").status_code == 200


@pytest.mark.parametrize("state, expected", [("generating", 409), ("failed", 400)])
def test_an_unfinished_report_cannot_be_downloaded(world, state, expected):
    row = ReportHistory(report_type="expense", parameters={}, status=state, generated_by=world.member.id)
    world.db.add(row)
    world.db.commit()

    assert world.call(world.member, "GET", f"/download/{row.id}").status_code == expected


def test_an_expired_report_cannot_be_downloaded(world):
    report_id = generate(world, export_format="csv").json()["report_id"]
    world.db.get(ReportHistory, report_id).expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    world.db.commit()

    assert world.call(world.member, "GET", f"/download/{report_id}").status_code == 404


def test_history_can_be_filtered(world):
    for report_type, state in (("expense", "completed"), ("expense", "failed"), ("invoice", "completed")):
        world.db.add(ReportHistory(report_type=report_type, parameters={}, status=state,
                                   generated_by=world.member.id))
    world.db.commit()

    def found(**params):
        body = world.call(world.member, "GET", "/history", params=params).json()
        assert body["total"] == len(body["reports"])
        return sorted((r["report_type"], r["status"]) for r in body["reports"])

    assert found(report_type="invoice") == [("invoice", "completed")]
    assert found(status="completed") == [("expense", "completed"), ("invoice", "completed")]
    assert found(report_type="expense", status="failed") == [("expense", "failed")]


def test_running_a_report_again_uses_current_data(world):
    world.expense("Rail Co")
    first = generate(world, export_format="csv", columns=["vendor"]).json()["report_id"]
    world.expense("Hotel Co")

    again = world.call(world.member, "POST", f"/regenerate/{first}")

    assert again.status_code == 200, again.text
    second = again.json()["report_id"]
    assert second != first
    text = world.call(world.member, "GET", f"/download/{second}").text
    assert "Rail Co" in text and "Hotel Co" in text


def test_a_deleted_report_is_gone(world):
    report_id = generate(world, export_format="csv").json()["report_id"]

    assert world.call(world.member, "DELETE", f"/history/{report_id}").status_code == 200
    assert world.call(world.member, "GET", f"/download/{report_id}").status_code == 404
    assert world.call(world.member, "DELETE", f"/history/{report_id}").status_code == 404


# ── templates ────────────────────────────────────────────────────────────────


def test_a_template_can_be_saved_changed_and_deleted(world):
    created = save_template(world, filters={"categories": ["Travel"]}, columns=["vendor"])
    assert created.status_code == 200, created.text
    template_id = created.json()["id"]

    renamed = world.call(world.member, "PUT", f"/templates/{template_id}", json={"name": "Trips"})
    assert renamed.json()["name"] == "Trips"
    assert renamed.json()["filters"] == {"categories": ["Travel"]}

    assert world.call(world.member, "DELETE", f"/templates/{template_id}").status_code == 200
    assert world.call(world.member, "GET", "/templates").json()["templates"] == []


def test_a_template_with_impossible_filters_is_refused(world):
    response = save_template(world, filters={"date_from": "2026-06-30", "date_to": "2026-01-01"})

    assert response.status_code == 400
    assert "Start date cannot be after end date" in response.json()["detail"]


def test_templates_are_private_until_shared(world):
    template_id = save_template(world).json()["id"]
    names = lambda who: [t["name"] for t in world.call(who, "GET", "/templates").json()["templates"]]

    assert names(world.other) == []
    assert world.call(world.other, "PUT", f"/templates/{template_id}", json={"name": "X"}).status_code == 404

    world.call(world.member, "PUT", f"/templates/{template_id}", json={"is_shared": True})

    assert names(world.other) == ["Travel"]
    # Sharing lets others use it, not change it
    assert world.call(world.other, "PUT", f"/templates/{template_id}", json={"name": "X"}).status_code == 400
    assert world.call(world.other, "DELETE", f"/templates/{template_id}").status_code == 400
    assert names(world.member) == ["Travel"]


def test_templates_can_be_listed_by_report_type(world):
    save_template(world)
    save_template(world, name="Unpaid", report_type="invoice")

    listed = world.call(world.member, "GET", "/templates", params={"report_type": "invoice"}).json()

    assert [t["name"] for t in listed["templates"]] == ["Unpaid"]
