from datetime import datetime
from types import SimpleNamespace

import pytest

from core.models.models_per_tenant import Client, Invoice, Payment
from core.routers.clients import read_client, read_clients
from core.services.client_record_service import ClientRecordService


@pytest.mark.asyncio
async def test_search_matches_encrypted_fields_before_pagination(db_session):
    db_session.add_all([
        Client(name="Alpha", email="alpha@example.com"),
        Client(name="Beta", email="target@example.com"),
        Client(name="Gamma", email="gamma@example.com"),
    ])
    db_session.commit()
    result = await read_clients(skip=0, limit=1, search="TARGET", db=db_session, current_user=SimpleNamespace())
    assert result["total"] == 1
    assert [item["name"] for item in result["items"]] == ["Beta"]

@pytest.mark.asyncio
async def test_client_balances_count_principal_once_and_keep_currencies_separate(db_session):
    client = Client(name="Alpha")
    other = Client(name="Other")
    db_session.add_all([client, other])
    db_session.flush()

    def invoice(number, amount, currency="USD", **kwargs):
        return Invoice(
            client_id=client.id, number=number, status="partially_paid",
            amount=amount, subtotal=amount, currency=currency, due_date=datetime(2026, 5, 10), **kwargs
        )

    usd = invoice("USD-1", 100)
    eur = invoice("EUR-1", 50, "EUR")
    deleted = invoice("DEL-1", 500, is_deleted=True)
    db_session.add_all([usd, eur, deleted])
    db_session.flush()
    db_session.add_all([
        Payment(invoice_id=usd.id, amount=20),
        Payment(invoice_id=usd.id, amount=10),
        Payment(invoice_id=eur.id, amount=12, currency="EUR"),
        Payment(invoice_id=usd.id, amount=3, currency="CAD"),
        Payment(invoice_id=deleted.id, amount=99),
    ])
    db_session.commit()

    args = {"db": db_session, "current_user": SimpleNamespace()}
    listing = await read_clients(**args)
    detail = await read_client(client.id, **args)
    record = ClientRecordService(db_session).get_client_record(client.id)
    assert listing["total"] == 2
    assert listing["items"][1]["outstanding_by_currency"] == {}
    for item in (listing["items"][0], detail, record.client.model_dump()):
        assert item["paid_by_currency"] == {"USD": 30, "EUR": 12, "CAD": 3}
        assert item["outstanding_by_currency"] == {"USD": 70, "EUR": 38}
    assert detail["outstanding_balance"] == record.summary.total_outstanding
