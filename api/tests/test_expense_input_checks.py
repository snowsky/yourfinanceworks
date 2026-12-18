"""Expense input checks: amounts are finite and not negative; clearing labels sticks."""
from __future__ import annotations

import pydantic
import pytest

from core.schemas.expense import Expense as ExpenseOut, ExpenseCreate, ExpenseUpdate


@pytest.mark.parametrize("field,value", [
    ("amount", -0.01), ("amount", float("nan")), ("amount", float("inf")),
    ("tax_amount", -1), ("total_amount", 2e12), ("tax_rate", -5), ("tax_rate", 101),
])
def test_bad_numbers_refused_on_create_and_update(field, value):
    with pytest.raises(pydantic.ValidationError):
        ExpenseCreate(category="Meals", **{field: value})
    with pytest.raises(pydantic.ValidationError):
        ExpenseUpdate(**{field: value})


def test_zero_and_missing_amounts_allowed():
    assert ExpenseCreate(category="Meals", amount=0).amount == 0
    assert ExpenseCreate(category="Meals").amount is None  # OCR fills it from the receipt
    assert ExpenseUpdate(tax_rate=0).tax_rate == 0


def test_existing_negative_rows_still_readable():
    # The response schema shares the base model; old data must not break reads.
    out = ExpenseOut.model_validate({
        "id": 1, "user_id": 1, "amount": -5.0, "currency": "USD", "category": "Meals", "expense_date": "2026-12-01",
        "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
    })
    assert out.amount == -5.0


# ── database-backed (Postgres fixtures) ──────────────────────────────────────


@pytest.fixture
def _plain(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


def test_removing_the_last_label_sticks(_plain, db_session, sample_user):
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from core.models.models_per_tenant import Expense
    from core.routers.expenses import crud

    now = datetime.now(timezone.utc)
    e = Expense(amount=10, currency="USD", expense_date=now, category="Meals", vendor="Vendor Co",
                status="recorded", user_id=sample_user.id, created_by_user_id=sample_user.id,
                label="trip", labels=["trip"], created_at=now, updated_at=now)
    db_session.add(e)
    db_session.commit()
    try:
        who = SimpleNamespace(id=sample_user.id, email=sample_user.email, role="admin", is_superuser=True, tenant_id=1)
        asyncio.run(crud.update_expense(e.id, ExpenseUpdate(labels=[]), request=None, db=db_session,
                                        current_user=who, scope_user_id=None))
        db_session.expire_all()
        fresh = db_session.get(Expense, e.id)
        assert not fresh.labels and fresh.label is None
    finally:
        db_session.rollback()
        db_session.query(Expense).delete()
        db_session.commit()
