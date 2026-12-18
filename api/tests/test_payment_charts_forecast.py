"""Payment chart data per currency, and forecast amounts net of payments."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from core.models.models_per_tenant import Invoice, Payment
from core.routers.payments import _prepare_payment_chart_data
from core.services.payment_predictor import PaymentDatePredictor

D1 = datetime(2026, 12, 1, tzinfo=timezone.utc)
D2 = datetime(2026, 12, 2, tzinfo=timezone.utc)


def test_chart_data_never_mixes_currencies():
    data = _prepare_payment_chart_data([
        (D1, "EUR", "bank_transfer", 1000),
        (D2, "GBP", "card", 500),
        (D2, "eur", "bank_transfer", 200),
    ])
    s = data["summary"]
    assert s["total_payments"] == 3
    assert s["totals_by_currency"] == [
        {"currency": "EUR", "amount": 1200.0, "count": 2, "average": 600.0},
        {"currency": "GBP", "amount": 500.0, "count": 1, "average": 500.0},
    ]
    assert s["total_amount"] is None and s["currency"] is None
    assert {"method": "bank_transfer", "currency": "EUR", "amount": 1200.0} in data["by_method"]
    assert {"date": "2026-12-02", "currency": "GBP", "amount": 500.0} in data["timeline"]
    assert s["date_range"] == {"earliest": "2026-12-01", "latest": "2026-12-02"}


def test_chart_data_single_currency_keeps_scalar_totals():
    s = _prepare_payment_chart_data([(D1, "USD", "cash", 30), (D2, "USD", "cash", 10)])["summary"]
    assert (s["currency"], s["total_amount"], s["average_amount"]) == ("USD", 40.0, 20.0)


def test_chart_data_empty():
    s = _prepare_payment_chart_data([])["summary"]
    assert s["total_payments"] == 0 and s["totals_by_currency"] == []
    assert s["date_range"] == {"earliest": None, "latest": None}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Invoice.__table__, Payment.__table__):
        table.create(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_forecast_amount_is_remaining_balance(db):
    now = datetime.now(timezone.utc)
    db.add(Invoice(id=1, number="INV-1", client_id=1, amount=1000.0, subtotal=1000.0,
                   currency="USD", status="partially_paid", is_deleted=False,
                   created_at=now - timedelta(days=5), due_date=now + timedelta(days=25)))
    db.add(Payment(invoice_id=1, amount=900.0, currency="USD", payment_method="x", payment_date=now))
    # A payment in another currency doesn't reduce the USD balance.
    db.add(Payment(invoice_id=1, amount=50.0, currency="EUR", payment_method="x", payment_date=now))
    db.commit()

    items = PaymentDatePredictor(db).predict_outstanding(today=date.today())["items"]
    assert len(items) == 1
    assert items[0]["amount"] == 100.0
    assert items[0]["invoice_amount"] == 1000.0
