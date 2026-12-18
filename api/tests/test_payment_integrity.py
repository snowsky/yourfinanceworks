"""Payment integrity: validation, currency rules, locked statuses, atomic status updates."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.routers.payments as payments
from core.models.models_per_tenant import Invoice, Payment
from core.schemas.payment import PaymentCreate, PaymentUpdate
from core.utils.payment_status import resolve_invoice_status

USER = SimpleNamespace(id=1, email="u@example.com", role="user", is_superuser=False)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Invoice.__table__, Payment.__table__):
        table.create(engine)
    session = sessionmaker(bind=engine)()

    monkeypatch.setattr(payments, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(payments, "log_audit_event", lambda **k: None)
    monkeypatch.setattr(
        payments, "get_tenant_timezone_aware_datetime", lambda _db: datetime.now(timezone.utc)
    )
    monkeypatch.setattr(
        payments.CurrencyService, "validate_currency_code", lambda self, code: len(code or "") == 3
    )
    thanked = []
    import core.services.thank_you_email as tye
    monkeypatch.setattr(tye, "send_invoice_paid_thank_you", lambda _db, inv: thanked.append(inv.id))
    session.thanked = thanked
    yield session
    session.close()


def _invoice(db, id=1, amount=100.0, currency="USD", status="sent", deleted=False):
    db.add(Invoice(
        id=id, number=f"INV-{id}", client_id=1, amount=amount, currency=currency,
        status=status, is_deleted=deleted, subtotal=amount,
        due_date=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    db.commit()


def _create(db, invoice_id=1, amount=100.0, currency=None):
    body = PaymentCreate(invoice_id=invoice_id, amount=amount, currency=currency,
                         payment_method="bank", payment_date=date.today())
    return _run(payments.create_payment(body, db=db, current_user=USER))


def _status(db, invoice_id=1):
    db.expire_all()
    return db.query(Invoice).filter(Invoice.id == invoice_id).one().status


def _http(fn):
    with pytest.raises(HTTPException) as exc:
        fn()
    return exc.value.status_code


# --- schema -------------------------------------------------------------

@pytest.mark.parametrize("amount", [0, -5])
def test_create_rejects_non_positive_amount(amount):
    with pytest.raises(ValidationError):
        PaymentCreate(invoice_id=1, amount=amount, payment_method="bank")


def test_update_rejects_non_positive_amount():
    with pytest.raises(ValidationError):
        PaymentUpdate(amount=0)


def test_currency_defaults_to_none_not_usd():
    assert PaymentCreate(invoice_id=1, amount=1, payment_method="x").currency is None


# --- create -------------------------------------------------------------

def test_full_payment_marks_paid_in_same_commit(db):
    _invoice(db)
    p = _create(db)
    assert p.currency == "USD"
    assert _status(db) == "paid"
    assert db.thanked == [1]


def test_payment_defaults_to_invoice_currency(db):
    _invoice(db, currency="EUR")
    assert _create(db, amount=10).currency == "EUR"
    assert _status(db) == "partially_paid"


def test_explicit_usd_on_eur_invoice_is_rejected(db):
    _invoice(db, currency="EUR")
    assert _http(lambda: _create(db, currency="USD")) == 400
    assert db.query(Payment).count() == 0


def test_currency_match_is_case_insensitive(db):
    _invoice(db, currency="EUR")
    assert _create(db, currency="eur").currency == "EUR"


def test_payment_on_deleted_invoice_is_rejected(db):
    _invoice(db, deleted=True)
    assert _http(lambda: _create(db)) == 404


@pytest.mark.parametrize("status", ["cancelled", "rejected", "pending_approval"])
def test_payment_on_locked_status_is_rejected(db, status):
    _invoice(db, status=status)
    assert _http(lambda: _create(db)) == 409
    assert db.query(Payment).count() == 0
    assert _status(db) == status


def test_draft_invoice_accepts_deposit(db):
    _invoice(db, status="draft")
    _create(db, amount=30)
    assert _status(db) == "partially_paid"


def test_failed_status_update_rolls_back_payment(db, monkeypatch):
    _invoice(db)

    def boom(_db, _inv):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(payments, "_recompute_invoice_status", boom)
    assert _http(lambda: _create(db)) == 500
    db.rollback()
    assert db.query(Payment).count() == 0
    assert _status(db) == "sent"


def test_other_currency_payments_do_not_count(db):
    _invoice(db, amount=100, currency="USD")
    # A legacy payment in another currency already on the invoice.
    db.add(Payment(invoice_id=1, amount=100, currency="JPY", payment_method="x",
                   payment_date=datetime.now(timezone.utc)))
    db.commit()
    _create(db, amount=10)
    assert _status(db) == "partially_paid"


# --- update -------------------------------------------------------------

def test_moving_payment_to_another_invoice_is_rejected(db):
    _invoice(db, id=1)
    _invoice(db, id=2)
    p = _create(db, invoice_id=1)
    code = _http(lambda: _run(payments.update_payment(
        p.id, PaymentUpdate(invoice_id=2), db=db, current_user=USER)))
    assert code == 400
    assert _status(db, 1) == "paid" and _status(db, 2) == "sent"


def test_resending_same_invoice_id_is_allowed(db):
    _invoice(db)
    p = _create(db, amount=40)
    _run(payments.update_payment(p.id, PaymentUpdate(invoice_id=1, amount=100), db=db, current_user=USER))
    assert _status(db) == "paid"


def test_update_rejects_explicit_null_amount(db):
    _invoice(db)
    p = _create(db, amount=40)
    body = PaymentUpdate.model_validate({"amount": None})
    assert _http(lambda: _run(payments.update_payment(p.id, body, db=db, current_user=USER))) == 400


def test_update_currency_must_match(db):
    _invoice(db, currency="EUR")
    p = _create(db, amount=40)
    body = PaymentUpdate(currency="USD")
    assert _http(lambda: _run(payments.update_payment(p.id, body, db=db, current_user=USER))) == 400


def test_lowering_amount_reverts_to_partially_paid(db):
    _invoice(db)
    p = _create(db)
    _run(payments.update_payment(p.id, PaymentUpdate(amount=50), db=db, current_user=USER))
    assert _status(db) == "partially_paid"


# --- delete -------------------------------------------------------------

def test_delete_restores_pre_payment_status(db):
    _invoice(db, status="overdue")
    p = _create(db)
    assert _status(db) == "paid"
    _run(payments.delete_payment(p.id, db=db, current_user=USER))
    assert _status(db) == "overdue"


def test_delete_on_cancelled_invoice_keeps_cancelled(db):
    _invoice(db)
    p = _create(db, amount=40)
    db.query(Invoice).filter(Invoice.id == 1).update({"status": "cancelled"})
    db.commit()
    _run(payments.delete_payment(p.id, db=db, current_user=USER))
    assert _status(db) == "cancelled"


# --- list ---------------------------------------------------------------

def test_sync_invoice_status_propagates_errors(db, monkeypatch):
    _invoice(db)

    def boom(_db, _inv):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(payments, "_recompute_invoice_status", boom)
    with pytest.raises(RuntimeError):
        payments.sync_invoice_status(db, 1)


# --- resolver -----------------------------------------------------------

def test_zero_amount_invoice_without_payments_is_not_paid():
    assert resolve_invoice_status(current_status="sent", pre_payment_status=None,
                                  total_paid=0, amount=0) == ("sent", None)


@pytest.mark.parametrize("status", ["cancelled", "rejected", "pending_approval"])
def test_locked_statuses_never_change(status):
    assert resolve_invoice_status(current_status=status, pre_payment_status=None,
                                  total_paid=500, amount=100) == (status, None)
