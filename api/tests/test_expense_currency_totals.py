"""Expense analytics and the digest never add amounts in different currencies."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.models.models_per_tenant import Expense
from core.services.expense_digest_service import ExpenseDigestService


def _exp(id, amount, currency, category="Travel", vendor="Air Co", status="recorded"):
    return SimpleNamespace(id=id, amount=amount, total_amount=amount, currency=currency, category=category,
                           vendor=vendor, status=status, expense_date=datetime(2026, 12, 1, tzinfo=timezone.utc))


def test_digest_totals_each_currency_separately():
    data = ExpenseDigestService._build_digest_data(
        [_exp(1, 100, "USD"), _exp(2, 50, "USD", category="Meals"), _exp(3, 9000, "JPY"),
         _exp(4, 20, "EUR", status="pending_approval")],
        {"include_sections": {}},
    )
    assert data["currency"] == "USD" and data["total_amount"] == 150
    assert data["totals_by_currency"] == [
        {"currency": "USD", "amount": 150}, {"currency": "EUR", "amount": 20}, {"currency": "JPY", "amount": 9000}]
    assert {"category": "Travel", "currency": "JPY", "amount": 9000} in data["totals_by_category"]
    assert data["totals_by_category"][0]["currency"] == "USD"  # main currency listed first
    assert data["pending_approvals"][0]["currency"] == "EUR"


def test_digest_email_shows_codes():
    svc = ExpenseDigestService.__new__(ExpenseDigestService)
    svc.email_service = None
    data = ExpenseDigestService._build_digest_data(
        [_exp(1, 60, "USD"), _exp(3, 40, "USD"), _exp(2, 9000, "JPY")], {"include_sections": {}})
    msg = svc._create_digest_message("a@example.com", "A", "Co", "weekly",
                                     datetime(2026, 12, 1), datetime(2026, 12, 8), data)
    assert "100.0 USD, 9000.0 JPY" in msg.html_body
    assert "100.0 USD, 9000.0 JPY" in msg.text_body


# ── database-backed (Postgres fixtures) ──────────────────────────────────────


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


@pytest.fixture
def _expenses(db_session, sample_user):
    now = datetime.now(timezone.utc) - timedelta(days=1)
    rows = []
    for amount, currency, category in [(10, "USD", "Travel"), (20, "USD", "Meals"), (5, "USD", "Meals"),
                                       (1000, "JPY", "Travel"), (3, "EUR", "Meals")]:
        e = Expense(amount=amount, total_amount=amount, currency=currency, expense_date=now, category=category,
                    vendor="Vendor Co", status="recorded", user_id=sample_user.id,
                    created_by_user_id=sample_user.id, created_at=now, updated_at=now)
        db_session.add(e)
        rows.append(e)
    db_session.commit()
    yield rows
    db_session.rollback()
    db_session.query(Expense).delete()
    db_session.commit()


def _who(user):
    return SimpleNamespace(id=user.id, email=user.email, role="admin", is_superuser=True, tenant_id=1)


def test_summary_defaults_to_most_used_currency(db_session, sample_user, _expenses):
    from core.routers.expenses import analytics

    out = asyncio.run(analytics.get_expense_summary(
        period="month", start_date=None, end_date=None, compare_with_previous=False, currency=None,
        request=None, db=db_session, current_user=_who(sample_user), scope_user_id=None))
    assert out["currency"] == "USD"
    assert out["currencies"][0] == "USD" and set(out["currencies"]) == {"USD", "JPY", "EUR"}
    assert out["current_period"]["total_amount"] == 35
    assert {c["category"]: c["amount"] for c in out["category_breakdown"]} == {"Meals": 25, "Travel": 10}

    jpy = asyncio.run(analytics.get_expense_summary(
        period="month", start_date=None, end_date=None, compare_with_previous=False, currency="jpy",
        request=None, db=db_session, current_user=_who(sample_user), scope_user_id=None))
    assert jpy["currency"] == "JPY" and jpy["current_period"]["total_amount"] == 1000


def test_trends_and_categories_use_one_currency(db_session, sample_user, _expenses):
    from core.routers.expenses import analytics

    trends = asyncio.run(analytics.get_expense_trends(
        days=30, group_by="month", currency="EUR", db=db_session, current_user=_who(sample_user), scope_user_id=None))
    assert trends["currency"] == "EUR" and trends["analysis"]["total_amount"] == 3

    cats = asyncio.run(analytics.get_expense_categories_analytics(
        start_date=None, end_date=None, category_filter=None, currency=None,
        db=db_session, current_user=_who(sample_user), scope_user_id=None))
    assert cats["currency"] == "USD" and cats["grand_total"] == 35
