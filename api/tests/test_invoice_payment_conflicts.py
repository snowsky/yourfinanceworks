"""Saving an invoice must not undo payments recorded since the page was opened."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from core.constants.error_codes import INVOICE_PAYMENTS_CHANGED
from core.models.models_per_tenant import Invoice, InvoiceHistory, Payment
from tests.test_approval_workflow_integrity import _plain_columns, _put, approval_optional, world  # noqa: F401

pytestmark = pytest.mark.usefixtures("approval_optional")


def _pay(world, invoice, amount, days_ago=0):
    world.db.add(Payment(invoice_id=invoice.id, amount=amount, currency="USD", payment_method="bank",
                         payment_date=datetime.now(timezone.utc) - timedelta(days=days_ago)))
    world.db.commit()


def _state(world, invoice_id):
    world.db.expire_all()
    amounts = [p.amount for p in world.db.query(Payment).filter(Payment.invoice_id == invoice_id)]
    return world.db.get(Invoice, invoice_id).status, sorted(amounts)


@pytest.mark.parametrize("fields", [{"paid_amount": 0}, {"paid_amount": 60}, {"status": "cancelled"}])
def test_stale_payment_or_status_change_is_refused(world, fields):
    inv = world.invoice(status="partially_paid")
    _pay(world, inv, 40, days_ago=1)
    _pay(world, inv, 30)  # arrived after the page loaded with 40

    with pytest.raises(HTTPException) as exc:
        _put(world, inv.id, notes="mine", expected_paid_amount=40, **fields)

    assert (exc.value.status_code, exc.value.detail) == (409, INVOICE_PAYMENTS_CHANGED)
    assert _state(world, inv.id) == ("partially_paid", [30, 40])


def test_up_to_date_change_is_saved(world):
    inv = world.invoice(status="partially_paid")
    _pay(world, inv, 40)
    _put(world, inv.id, paid_amount=70, expected_paid_amount=40)
    assert _state(world, inv.id) == ("partially_paid", [30, 40])


def test_other_edits_leave_new_payments_alone(world):
    inv = world.invoice(status="partially_paid")
    _pay(world, inv, 40, days_ago=1)
    _pay(world, inv, 30)
    _put(world, inv.id, notes="mine", amount=100)
    assert _state(world, inv.id) == ("partially_paid", [30, 40])


def test_overdue_survives_a_save_that_changes_no_money(world):
    inv = world.invoice(status="overdue")
    _pay(world, inv, 40)
    _put(world, inv.id, notes="touched", amount=100, paid_amount=40)
    assert _state(world, inv.id) == ("overdue", [40])


def test_overdue_follows_a_new_payment_or_total(world):
    inv = world.invoice(status="overdue")
    _pay(world, inv, 40)
    _put(world, inv.id, paid_amount=60)
    assert _state(world, inv.id)[0] == "partially_paid"

    other = world.invoice(status="overdue", number="INV-2")
    _pay(world, other, 40)
    _put(world, other.id, amount=40)
    assert _state(world, other.id)[0] == "paid"


def test_reducing_a_payment_does_not_log_a_new_total(world):
    inv = world.invoice(status="partially_paid")
    _pay(world, inv, 40)
    _put(world, inv.id, paid_amount=10, notes="touched")
    assert _state(world, inv.id) == ("partially_paid", [10])
    details = [h.details for h in world.db.query(InvoiceHistory).filter(InvoiceHistory.invoice_id == inv.id)]
    assert not any("Amount changed" in d for d in details)
