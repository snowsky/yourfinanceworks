"""Client data integrity: open statuses, computed balances everywhere, safe client delete."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.routers.clients as clients_router
import core.services.client_balances as cb
from core.models.models_per_tenant import Client, Invoice, Payment
from core.schemas.client import Client as ClientSchema, ClientCreate, ClientUpdate
from core.services import payment_predictor


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture
def tdb():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Invoice.__table__, Payment.__table__):
        table.create(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _invoice(db, id, client_id=1, amount=100.0, status="sent", currency="USD", deleted=False):
    db.add(Invoice(
        id=id, number=f"INV-{id}", client_id=client_id, amount=amount, subtotal=amount,
        currency=currency, status=status, is_deleted=deleted,
        due_date=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    db.commit()


# --- open statuses ------------------------------------------------------

def test_open_statuses_include_sent_and_match_forecast():
    assert "sent" in cb.OPEN_INVOICE_STATUSES
    assert cb.OPEN_STATUSES == cb.OPEN_INVOICE_STATUSES
    assert payment_predictor.OUTSTANDING_STATUSES == cb.OPEN_INVOICE_STATUSES
    for not_owed in ("draft", "approved", "pending_approval", "paid", "cancelled"):
        assert not_owed not in cb.OPEN_INVOICE_STATUSES


def test_sent_invoice_counts_as_outstanding(tdb):
    _invoice(tdb, 1, amount=500, status="sent")
    _invoice(tdb, 2, amount=50, status="draft")
    _invoice(tdb, 3, amount=70, status="sent", deleted=True)
    fields = cb.client_balances(tdb, [1])[1].fields()
    assert fields["outstanding_balance"] == 500
    assert fields["outstanding_by_currency"] == {"USD": 500}


# --- computed balances --------------------------------------------------

def test_clients_with_outstanding_sorted_and_filtered(monkeypatch):
    a, b, c = (SimpleNamespace(id=i) for i in (1, 2, 3))
    db = MagicMock()
    db.query.return_value.all.return_value = [a, b, c]

    def fake_balances(_db, ids):
        out = {1: {"USD": 10.0}, 2: {}, 3: {"USD": 99.0}}
        return {i: cb.ClientBalances(outstanding=out[i]) for i in ids}

    monkeypatch.setattr(cb, "client_balances", fake_balances)
    result = cb.clients_with_outstanding(db)
    assert [client.id for client, _ in result] == [3, 1]
    assert result[0][1]["outstanding_by_currency"] == {"USD": 99.0}


def test_client_response_balance_is_computed_not_stored():
    client = SimpleNamespace(
        id=1, name="A", email=None, phone=None, address=None, company=None, balance=12345.0,
        preferred_currency="USD", labels=[], owner_user_id=None, stage="active_client",
        relationship_status="healthy", source=None, last_contact_at=None,
        next_follow_up_at=None, created_at=None, updated_at=None,
    )
    balances = cb.ClientBalances(outstanding={"USD": 40.0}, paid={"USD": 60.0})
    data = clients_router._client_to_dict(client, balances)
    assert data["balance"] == 40.0
    assert data["outstanding_balance"] == 40.0


def test_client_update_no_longer_accepts_balance_fields():
    update = ClientUpdate(name="A", balance=999, paid_amount=999)
    assert "balance" not in update.model_dump(exclude_unset=True)
    assert "paid_amount" not in update.model_dump(exclude_unset=True)


@pytest.mark.parametrize("schema", [ClientCreate, ClientUpdate])
def test_blank_client_name_is_refused_and_padding_trimmed(schema):
    for blank in ("", "   "):
        with pytest.raises(ValueError, match="Name is required"):
            schema(name=blank)
    assert schema(name="  Acme  ").name == "Acme"


def test_partial_update_does_not_need_a_name():
    assert ClientUpdate(phone="1").model_dump(exclude_unset=True) == {"phone": "1"}


def test_clients_already_saved_with_a_blank_name_still_load():
    now = datetime.now(timezone.utc)
    assert ClientSchema(id=1, name=" ", created_at=now, updated_at=now).name == " "


def test_invoice_activity_carries_what_the_page_needs_to_translate_it():
    from core.services.client_record_service import ClientRecordService

    invoice = SimpleNamespace(
        id=7, number="INV-7", status="overdue", amount=120.0, currency="EUR", created_by=None,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )
    items = ClientRecordService(MagicMock())._build_recent_activity(
        notes=[], invoices=[invoice], payments=[], reminders=[], audit_logs=[],
    )
    assert {item.type for item in items} == {"invoice_created", "invoice_overdue"}
    for item in items:
        assert item.metadata == {"number": "INV-7", "amount": 120.0, "currency": "EUR", "status": "overdue"}


def test_report_balance_filter_uses_computed_balances(monkeypatch):
    from core.services.report_data_aggregator import ReportDataAggregator
    from core.schemas.report import ClientReportFilters

    clients = [
        SimpleNamespace(id=i, name=f"C{i}", email=None, phone=None, address=None,
                        balance=0.0, paid_amount=0.0, preferred_currency="USD",
                        created_at=None, updated_at=None,
                        invoices=[SimpleNamespace(amount=100.0, is_deleted=False),
                                  SimpleNamespace(amount=999.0, is_deleted=True)])
        for i in (1, 2)
    ]
    db = MagicMock()
    q = db.query.return_value.options.return_value
    q.filter.return_value = q
    q.all.return_value = clients

    def fake_balances(_db, ids):
        return {1: cb.ClientBalances(outstanding={"USD": 300.0}),
                2: cb.ClientBalances(outstanding={"USD": 5.0})}

    monkeypatch.setattr(cb, "client_balances", fake_balances)
    agg = ReportDataAggregator.__new__(ReportDataAggregator)
    agg.db = db
    result = agg.aggregate_client_data(filters=ClientReportFilters(balance_min=100))
    assert [c["id"] for c in result.clients] == [1]
    assert result.clients[0]["balance"] == 300.0
    assert result.clients[0]["total_invoice_amount"] == 100.0  # recycle bin excluded
    assert result.total_balance == 300.0


# --- client delete ------------------------------------------------------

class _DeleteDB:
    """Real SQLite for invoices; the (encrypted) client row is faked."""

    def __init__(self, real, client, commit_error=None):
        self.real, self.client, self.commit_error = real, client, commit_error
        self.deleted, self.rolled_back = [], False

    def query(self, *entities):
        if entities and entities[0] is Client:
            q = MagicMock()
            q.filter.return_value.first.return_value = self.client
            return q
        return self.real.query(*entities)

    def delete(self, obj):
        self.deleted.append(obj)

    def commit(self):
        if self.commit_error:
            raise self.commit_error

    def rollback(self):
        self.rolled_back = True


@pytest.fixture
def delete_env(monkeypatch):
    monkeypatch.setattr(clients_router, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(clients_router, "log_audit_event", lambda **k: None)
    return SimpleNamespace(id=1, email="u@example.com")


def test_delete_blocked_by_recycle_bin_invoice(tdb, delete_env):
    _invoice(tdb, 1, client_id=7, deleted=True)
    db = _DeleteDB(tdb, SimpleNamespace(id=7, name="A"))
    with pytest.raises(HTTPException) as exc:
        _run(clients_router.delete_client(7, db=db, current_user=delete_env))
    assert exc.value.status_code == 400
    assert exc.value.detail == "CLIENT_HAS_INVOICES"
    assert db.deleted == []


def test_delete_client_without_invoices(tdb, delete_env):
    db = _DeleteDB(tdb, SimpleNamespace(id=8, name="A"))
    _run(clients_router.delete_client(8, db=db, current_user=delete_env))
    assert len(db.deleted) == 1


def test_delete_referenced_client_returns_409(tdb, delete_env):
    err = IntegrityError("DELETE", {}, Exception("fk"))
    db = _DeleteDB(tdb, SimpleNamespace(id=9, name="A"), commit_error=err)
    with pytest.raises(HTTPException) as exc:
        _run(clients_router.delete_client(9, db=db, current_user=delete_env))
    assert exc.value.status_code == 409
    assert db.rolled_back


def test_client_invoices_relationship_does_not_cascade_delete():
    cascade = Client.invoices.property.cascade
    assert not cascade.delete
    assert not cascade.delete_orphan
