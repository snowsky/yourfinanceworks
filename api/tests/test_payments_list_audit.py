from datetime import datetime, timezone

import pytest

from core.models.models_per_tenant import Client, Invoice, Payment
from core.routers.payments import read_payments


@pytest.mark.asyncio
async def test_search_and_currency_totals_cover_all_matching_pages(db_session):
    client = Client(name="Acme Widgets")
    other = Client(name="Other Client")
    db_session.add_all([client, other])
    db_session.flush()
    now = datetime.now(timezone.utc)
    invoice = Invoice(number="INV-ACME-1", client_id=client.id, amount=100, subtotal=100, due_date=now)
    other_invoice = Invoice(number="INV-OTHER-1", client_id=other.id, amount=100, subtotal=100, due_date=now)
    db_session.add_all([invoice, other_invoice])
    db_session.flush()
    db_session.add_all([
        Payment(invoice_id=invoice.id, amount=10, currency="USD", payment_method="cash", payment_date=now),
        Payment(invoice_id=invoice.id, amount=20, currency="CAD", payment_method="cash", payment_date=now),
        Payment(invoice_id=other_invoice.id, amount=30, currency="USD", payment_method="stripe", payment_date=now),
    ])
    db_session.flush()

    result = await read_payments(skip=0, limit=1, payment_method="cash", search="acme widgets", db=db_session, current_user=None)

    assert result["count"] == 2
    assert len(result["data"]) == 1
    assert {item["currency"]: item["amount"] for item in result["totals_by_currency"]} == {"USD": 10, "CAD": 20}
    no_match = await read_payments(skip=0, limit=10, payment_method="stripe", search="acme widgets", db=db_session, current_user=None)
    assert no_match["count"] == 0
    assert no_match["totals_by_currency"] == []


@pytest.mark.asyncio
async def test_search_treats_like_wildcards_as_literal(db_session):
    client = Client(name="Plain Client")
    db_session.add(client)
    db_session.flush()
    now = datetime.now(timezone.utc)
    invoice = Invoice(number="INV-PLAIN", client_id=client.id, amount=1, subtotal=1, due_date=now)
    db_session.add(invoice)
    db_session.flush()
    db_session.add(Payment(invoice_id=invoice.id, amount=1, currency="USD", payment_method="cash", payment_date=now))
    db_session.flush()
    result = await read_payments(skip=0, limit=10, payment_method=None, search="%", db=db_session, current_user=None)
    assert result["count"] == 0
