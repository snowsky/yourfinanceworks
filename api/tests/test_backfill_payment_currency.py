"""Backfill only rewrites legacy USD-default payments; dry run changes nothing."""

from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.models.models_per_tenant import Invoice, Payment
from scripts.backfill_payment_currency import backfill_tenant

DUE = datetime(2026, 1, 1)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Invoice.__table__.create(engine)
    Payment.__table__.create(engine)
    session = sessionmaker(bind=engine)()
    session.add_all([
        Invoice(id=1, number="A", amount=100, currency="EUR", client_id=1, due_date=DUE, subtotal=100),
        Invoice(id=2, number="B", amount=100, currency="GBP", client_id=1, due_date=DUE, subtotal=100),
        Invoice(id=3, number="C", amount=100, currency="USD", client_id=1, due_date=DUE, subtotal=100),
    ])
    session.add_all([
        Payment(id=1, invoice_id=1, amount=40, currency="USD"),  # legacy default
        Payment(id=2, invoice_id=2, amount=40, currency="EUR"),  # deliberate
        Payment(id=3, invoice_id=3, amount=40, currency="USD"),  # already matches
    ])
    session.commit()
    yield session
    session.close()


def _currencies(db):
    return {p.id: p.currency for p in db.query(Payment)}


def test_dry_run_reports_without_writing(db):
    assert backfill_tenant(db, apply=False) == (1, 1)
    assert _currencies(db) == {1: "USD", 2: "EUR", 3: "USD"}


def test_apply_fixes_only_legacy_rows(db):
    assert backfill_tenant(db, apply=True) == (1, 1)
    assert _currencies(db) == {1: "EUR", 2: "EUR", 3: "USD"}
