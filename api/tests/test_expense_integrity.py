"""Expense integrity: approval statuses, approval-locked fields, deletes keep
files restorable, idempotent stock sync, and merge guards."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.models.models_per_tenant import Expense, ExpenseAttachment
from core.routers.expenses import _integrity
from core.routers.expenses._shared import BulkDeleteRequest
from core.services.inventory_integration_service import InventoryIntegrationService


# ── pure helpers (no database) ───────────────────────────────────────────────


@pytest.mark.parametrize("status", ["pending_approval", "approved", "rejected", "resubmitted"])
def test_workflow_statuses_not_client_writable(status):
    with pytest.raises(HTTPException) as exc:
        _integrity.require_client_writable_status(status)
    assert exc.value.status_code == 400


@pytest.mark.parametrize("status", [None, "draft", "recorded", "reimbursed"])
def test_plain_statuses_client_writable(status):
    _integrity.require_client_writable_status(status)


def test_initial_analysis_status():
    assert _integrity.initial_analysis_status("queued") == "queued"
    assert _integrity.initial_analysis_status("done") == "not_started"
    assert _integrity.initial_analysis_status(None) == "not_started"


def test_ocr_keeps_locked_fields_but_fills_blanks():
    from commercial.ai.services.ocr_service import expense_extraction as ex

    expense = SimpleNamespace(status="approved", amount=50.0, total_amount=50.0, vendor=None,
                              currency="USD", category="Travel")
    snap = ex._snapshot_locked_fields(expense)
    expense.amount, expense.total_amount, expense.vendor, expense.category = 550.0, 550.0, "Shop", "Meals"
    ex._restore_locked_fields(expense, snap)
    assert (expense.amount, expense.total_amount, expense.category) == (50.0, 50.0, "Travel")
    assert expense.vendor == "Shop"  # was empty: OCR may fill it

    recorded = SimpleNamespace(status="recorded", amount=50.0)
    assert ex._snapshot_locked_fields(recorded) == {}


class _FakeStock:
    def __init__(self, existing=()):
        self.movements = [SimpleNamespace(item_id=i, quantity=q) for i, q in existing]

    def get_movements_by_reference(self, ref_type, ref_id):
        return list(self.movements)

    def record_movement(self, create):
        m = SimpleNamespace(item_id=create.item_id, quantity=create.quantity, movement_type=create.movement_type)
        self.movements.append(m)
        return m


def _inventory_service(stock):
    svc = InventoryIntegrationService.__new__(InventoryIntegrationService)
    svc.stock_service = stock
    svc.inventory_service = SimpleNamespace(get_item=lambda item_id: SimpleNamespace(track_stock=True))
    return svc


def _consumption_expense(items, deleted=False):
    return SimpleNamespace(
        id=9, is_deleted=deleted, is_inventory_purchase=False, inventory_items=None,
        is_inventory_consumption=True, consumption_items=items,
    )


def test_stock_sync_is_idempotent():
    stock = _FakeStock(existing=[(1, -3)])  # created with 3 consumed
    svc = _inventory_service(stock)
    exp = _consumption_expense([{"item_id": 1, "quantity": 3}])
    for _ in range(3):  # saving again and again changes nothing
        assert svc.sync_expense_inventory(exp, user_id=1) == []

    exp.consumption_items = [{"item_id": 1, "quantity": 5}]
    [m] = svc.sync_expense_inventory(exp, user_id=1)
    assert m.quantity == -2 and m.movement_type == "adjustment"


def test_stock_sync_reverses_on_delete_and_reapplies_on_restore():
    stock = _FakeStock(existing=[(1, -3), (2, 4)])
    svc = _inventory_service(stock)
    exp = _consumption_expense([{"item_id": 1, "quantity": 3}], deleted=True)
    exp.is_inventory_purchase, exp.inventory_items = True, [{"item_id": 2, "quantity": 4}]

    svc.sync_expense_inventory(exp, user_id=1)
    net = {}
    for m in stock.movements:
        net[m.item_id] = net.get(m.item_id, 0) + m.quantity
    assert net == {1: 0, 2: 0}

    exp.is_deleted = False
    svc.sync_expense_inventory(exp, user_id=1)
    net = {}
    for m in stock.movements:
        net[m.item_id] = net.get(m.item_id, 0) + m.quantity
    assert net == {1: -3, 2: 4}


# ── database-backed (Postgres fixtures) ──────────────────────────────────────


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    # The test database has no tenant key material; store encrypted columns in
    # plain text (read per call by EncryptionConfig). Autouse fixtures run
    # before sample_user creates its row.
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")



@pytest.fixture
def _clean(db_session):
    yield
    db_session.rollback()
    db_session.query(ExpenseAttachment).delete()
    db_session.query(Expense).delete()
    db_session.commit()


def _expense(db, user, **kw):
    now = datetime.now(timezone.utc)
    data = dict(amount=10.0, currency="USD", expense_date=now, category="Meals", vendor="V",
                status="recorded", user_id=user.id, created_by_user_id=user.id,
                created_at=now, updated_at=now)
    data.update(kw)
    e = Expense(**data)
    db.add(e)
    db.commit()
    db.refresh(e)
    return e


def _attach(db, expense_id, path):
    a = ExpenseAttachment(expense_id=expense_id, filename="r.pdf", content_type="application/pdf",
                          file_size=1, file_path=path)
    db.add(a)
    db.commit()
    return a


def _admin(user):
    return SimpleNamespace(id=user.id, email=user.email, role="admin", is_superuser=True, tenant_id=1)


def test_bulk_soft_delete_keeps_files(db_session, sample_user, _clean, monkeypatch):
    from core.routers.expenses import crud

    deleted = []

    async def fake_delete(path, *a, **k):
        deleted.append(path)

    from core.utils import file_deletion

    # Patch at the source, so any import path to the deleter is caught.
    monkeypatch.setattr(file_deletion, "delete_file_from_storage", fake_delete)
    monkeypatch.setattr(crud, "delete_file_from_storage", fake_delete, raising=False)
    e = _expense(db_session, sample_user, amount=None, receipt_path="/r/1.pdf")
    _attach(db_session, e.id, "/a/1.pdf")

    asyncio.run(crud.bulk_delete_expenses(
        BulkDeleteRequest(expense_ids=[e.id]), db=db_session, current_user=_admin(sample_user)
    ))
    db_session.refresh(e)
    assert e.is_deleted is True
    assert deleted == []


def test_permanent_delete_skips_files_still_referenced(db_session, sample_user, _clean, monkeypatch):
    from core.routers.expenses import recycle_bin

    deleted = []

    async def fake_delete(path, *a, **k):
        deleted.append(path)

    monkeypatch.setattr(recycle_bin, "delete_file_from_storage", fake_delete)
    gone = _expense(db_session, sample_user, is_deleted=True, receipt_path="/r/own.pdf")
    keep = _expense(db_session, sample_user)
    _attach(db_session, gone.id, "/a/shared.pdf")
    _attach(db_session, keep.id, "/a/shared.pdf")  # e.g. a merged copy

    asyncio.run(recycle_bin.permanently_delete_expense(gone.id, db=db_session, current_user=_admin(sample_user)))
    assert deleted == ["/r/own.pdf"]


def test_merge_refuses_locked_sources(db_session, sample_user, _clean):
    from core.services.expense_merge_service import MergeValidationError, build_merge_preview

    a = _expense(db_session, sample_user)
    b = _expense(db_session, sample_user, status="approved")
    with pytest.raises(MergeValidationError) as exc:
        build_merge_preview(db_session, [a.id, b.id])
    assert exc.value.code == "in_approval"

    c = _expense(db_session, sample_user, is_inventory_consumption=True,
                 consumption_items=[{"item_id": 1, "quantity": 1}])
    with pytest.raises(MergeValidationError) as exc:
        build_merge_preview(db_session, [a.id, c.id])
    assert exc.value.code == "inventory_linked"


def test_merge_carries_tax_and_totals(db_session, sample_user, _clean):
    from core.services.expense_merge_service import merge_expenses

    a = _expense(db_session, sample_user, amount=100.0, tax_amount=10.0, total_amount=110.0, payment_method="Card")
    b = _expense(db_session, sample_user, amount=50.0, payment_method="Card")
    merged = merge_expenses(db_session, [a.id, b.id], sample_user.id)
    assert merged.amount == 150.0
    assert merged.tax_amount == 10.0
    assert merged.total_amount == 160.0
    assert merged.payment_method == "Card"


def test_shared_files_survive_attachment_delete(db_session, sample_user, _clean, monkeypatch):
    from core.routers.expenses import attachments as att_router
    from core.services.expense_merge_service import merge_expenses

    deleted = []

    async def fake_delete(path, *a, **k):
        deleted.append(path)

    monkeypatch.setattr(att_router, "delete_file_from_storage", fake_delete)
    a = _expense(db_session, sample_user)
    b = _expense(db_session, sample_user)
    src_att = _attach(db_session, a.id, "/a/receipt.pdf")
    merge_expenses(db_session, [a.id, b.id], sample_user.id, keep_sources=True)

    asyncio.run(att_router.delete_expense_attachment(
        a.id, src_att.id, db=db_session, current_user=_admin(sample_user)
    ))
    assert deleted == []  # the merged copy still points at the file


def test_restore_is_undone_when_stock_cannot_be_reapplied(db_session, sample_user, _clean, monkeypatch):
    import asyncio

    from fastapi import HTTPException

    from core.routers.expenses import recycle_bin

    gone = datetime.now(timezone.utc)
    e = _expense(db_session, sample_user, is_deleted=True, deleted_at=gone, deleted_by=sample_user.id,
                 status="recorded", is_inventory_consumption=True)
    calls = []

    def fake_sync(db, expense, user_id, strict=False):
        calls.append((strict, expense.is_deleted))
        if strict:
            raise ValueError("Insufficient stock. Current: 0, Requested: 2")

    monkeypatch.setattr(recycle_bin, "sync_expense_stock", fake_sync)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(recycle_bin.restore_expense(e.id, recycle_bin.RestoreExpenseRequest(), db=db_session,
                                                current_user=_admin(sample_user), scope_user_id=None))
    assert exc.value.status_code == 409 and "Insufficient stock" in exc.value.detail
    db_session.expire_all()
    fresh = db_session.get(Expense, e.id)
    assert fresh.is_deleted and fresh.deleted_by == sample_user.id and fresh.deleted_at is not None
    # strict attempt on the restored expense, then a best-effort re-sync of the deleted one
    assert calls == [(True, False), (False, True)]
