"""Importing a backup keeps what the export wrote."""

from datetime import datetime, timezone

import pytest

from core.models.models_per_tenant import Client, Expense
from core.routers.settings import _carry_over


def test_columns_not_set_explicitly_are_copied():
    deleted_at = datetime(2027, 1, 1, tzinfo=timezone.utc)
    source = Expense(id=7, amount=5.0, category="x", is_deleted=True, deleted_at=deleted_at, client_id=3)
    target = Expense(amount=9.0)

    _carry_over(target, source)

    assert (target.amount, target.is_deleted, target.deleted_at) == (9.0, True, deleted_at)
    # keys belong to the new database
    assert target.id is None and target.client_id is None


def test_references_to_data_not_in_the_backup_are_dropped():
    source = Expense(id=7, amount=5.0, project_id=4, is_inventory_purchase=True, is_audited=True,
                     inventory_items=[{"item_id": 9, "quantity": 1}])
    target = Expense(amount=5.0)

    _carry_over(target, source)

    assert (target.project_id, target.inventory_items) == (None, None)
    assert not target.is_inventory_purchase and not target.is_audited


def test_client_details_survive():
    source = Client(id=1, name="Acme", company="Acme Ltd", is_sample=True)
    target = Client(name="Acme")

    _carry_over(target, source)

    assert (target.company, target.is_sample) == ("Acme Ltd", True)


def test_restore_from_export_restores_deleted_flags_and_references(db_session, create_test_user, monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session, sessionmaker

    from core.models.models_per_tenant import Base, Invoice
    from core.routers import settings as settings_router
    from core.services.tenant_database_manager import tenant_db_manager

    admin = create_test_user(email="admin@test.com")
    path = tmp_path / "backup.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    with Session(engine) as backup:
        backup.add(Client(id=40, name="Acme", company="Acme Ltd"))
        backup.add(Invoice(id=50, number="INV-9", amount=10.0, subtotal=10.0, currency="USD",
                           due_date=now, status="sent", client_id=40))
        backup.add(Expense(id=60, amount=5.0, currency="USD", category="x", expense_date=now,
                           status="recorded", client_id=40, is_deleted=True, deleted_at=now))
        backup.commit()

    monkeypatch.setattr(settings_router, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(tenant_db_manager, "get_tenant_session",
                        lambda tenant_id: sessionmaker(bind=db_session.get_bind()))
    with open(path, "rb") as handle:
        result = asyncio.run(settings_router._restore_from_export(
            file=SimpleNamespace(filename="backup.sqlite", file=handle),
            current_user=SimpleNamespace(id=admin.id, tenant_id=1, email=admin.email),
            db=db_session,
        ))

    assert result["success"] is True
    db_session.expire_all()
    client = db_session.query(Client).one()
    expense = db_session.query(Expense).one()
    assert client.company == "Acme Ltd"
    assert (expense.is_deleted, expense.client_id) == (True, client.id)


def test_import_endpoint_is_disabled():
    import asyncio

    from fastapi import HTTPException

    from core.routers import settings as settings_router

    routes = [r for r in settings_router.router.routes if r.path.endswith("/import-data")]
    assert len(routes) == 1
    with pytest.raises(HTTPException) as refused:
        asyncio.run(routes[0].endpoint())
    assert refused.value.status_code == 410
