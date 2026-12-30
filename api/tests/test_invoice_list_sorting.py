"""Sorting and the cross-page review count of the invoice list."""
from datetime import datetime, timezone

import pytest

from core.models.models_per_tenant import Client, Invoice, Payment
from tests.test_invoices import auth_headers  # noqa: F401  (fixture)

LABEL = "sorting-test"


@pytest.fixture
def invoices(db_session):
    """Three labelled invoices, so rows left by other tests stay out of the way."""
    client = Client(name="Sorting client", email="sorting@example.com")
    db_session.add(client)
    db_session.flush()

    def make(number: str, amount: float, day: int, **extra) -> Invoice:
        invoice = Invoice(
            number=number, amount=amount, subtotal=amount, currency="USD", client_id=client.id,
            due_date=datetime(2027, 1, day), labels=[LABEL],
            created_at=datetime(2026, 12, day, tzinfo=timezone.utc),
            **{"status": "pending", **extra},
        )
        db_session.add(invoice)
        return invoice

    rows = [
        make("SORT-A", 300, 3, review_status="pending"),
        make("SORT-B", 200, 1, review_status="diff_found"),
        make("SORT-C", 900, 2, status="cancelled", review_status="no_diff"),
    ]
    db_session.flush()
    # A is paid in two parts, leaving less outstanding (50) than B (200).
    for amount in (150, 100):
        db_session.add(Payment(
            invoice_id=rows[0].id, amount=amount, currency="USD",
            payment_date=datetime(2027, 1, 5, tzinfo=timezone.utc), payment_method="manual",
        ))
    db_session.commit()
    yield rows
    ids = [row.id for row in rows]
    db_session.query(Payment).filter(Payment.invoice_id.in_(ids)).delete()
    db_session.query(Invoice).filter(Invoice.id.in_(ids)).delete()
    db_session.query(Client).filter(Client.id == client.id).delete()
    db_session.commit()


def fetch(client, headers, **params) -> dict:
    response = client.get("/api/v1/invoices/", params={"label": LABEL, **params}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("params,expected", [
    ({}, "ACB"),
    ({"sort_by": "due_date", "sort_dir": "asc"}, "BCA"),
    ({"sort_by": "amount"}, "CAB"),
    ({"sort_by": "number", "sort_dir": "asc"}, "ABC"),
    ({"sort_by": "outstanding"}, "BAC"),
    ({"sort_by": "outstanding", "sort_dir": "asc"}, "CAB"),
])
def test_sorting(client, auth_headers, invoices, params, expected):  # noqa: F811
    items = fetch(client, auth_headers, **params)["items"]
    assert "".join(item["number"][-1] for item in items) == expected


def test_review_count_covers_every_page(client, auth_headers, invoices):  # noqa: F811
    page = fetch(client, auth_headers, limit=1)
    assert len(page["items"]) == 1
    assert page["total"] == 3
    assert page["pending_review_total"] == 2


def test_unknown_sort_field_is_refused(client, auth_headers, invoices):  # noqa: F811
    response = client.get("/api/v1/invoices/", params={"sort_by": "notes"}, headers=auth_headers)
    assert response.status_code == 400  # the app reports validation errors as 400
