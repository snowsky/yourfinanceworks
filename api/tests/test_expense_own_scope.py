"""Members limited to their own expenses (mobile self-signups) stay limited on
every expense endpoint, whatever headers the client sends."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import sessionmaker

from core.models.models_per_tenant import Expense, ExpenseAttachment, User as TenantUser
from core.routers.expenses import _shared
from core.routers.expenses._shared import BulkDeleteRequest


# ── pure helpers (no database) ───────────────────────────────────────────────


def test_unresolved_dependency_means_no_restriction():
    from fastapi.params import Depends as DependsMarker

    assert _shared.resolved_scope(7) == 7
    assert _shared.resolved_scope(None) is None
    assert _shared.resolved_scope(DependsMarker(_shared.expense_scope)) is None


def _request(headers=None):
    return SimpleNamespace(headers=headers or {})


def test_mobile_header_limits_scope_without_db_lookup():
    class _NoDb:
        def query(self, *a, **k):
            raise AssertionError("header alone decides")

    user = SimpleNamespace(id=5)
    assert _shared.expense_scope(_request({"X-Mobile-Expense-App-ID": "a"}), _NoDb(), user) == 5


# ── database-backed (Postgres fixtures) ──────────────────────────────────────


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


@pytest.fixture
def _clean(db_session):
    yield
    db_session.rollback()
    db_session.query(ExpenseAttachment).delete()
    db_session.query(Expense).delete()
    db_session.commit()


def _member(db, email, role="user", own_only=False):
    u = TenantUser(email=email, hashed_password="x", is_active=True, role=role,
                   own_expenses_only=own_only)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _expense(db, user, **kw):
    now = datetime.now(timezone.utc)
    data = dict(amount=10.0, currency="USD", expense_date=now, category="Meals", vendor="Vendor Co",
                status="recorded", user_id=user.id, created_by_user_id=user.id,
                created_at=now, updated_at=now)
    data.update(kw)
    e = Expense(**data)
    db.add(e)
    db.commit()
    db.refresh(e)
    return e


def _as(user):
    return SimpleNamespace(id=user.id, email=user.email, role=user.role, is_superuser=False, tenant_id=1)


def test_flag_limits_scope_without_header(db_session, sample_user):
    limited = _member(db_session, "limited@example.com", own_only=True)
    assert _shared.expense_scope(_request(), db_session, _as(limited)) == limited.id
    assert _shared.expense_scope(_request(), db_session, _as(sample_user)) is None


def test_limited_member_sees_only_own_expenses(db_session, sample_user, _clean):
    from core.routers.expenses import analytics, crud, recycle_bin

    limited = _member(db_session, "limited2@example.com", own_only=True)
    mine = _expense(db_session, limited, amount=5.0)
    other = _expense(db_session, sample_user, amount=500.0)
    _expense(db_session, sample_user, is_deleted=True)
    gone_mine = _expense(db_session, limited, is_deleted=True)
    who, scope = _as(limited), limited.id

    listed = asyncio.run(crud.list_expenses(
        skip=0, limit=100, category=None, label=None, invoice_id=None, unlinked_only=False,
        exclude_status=None, status=None, search=None, created_by_user_id=None,
        include_total=True, request=None, db=db_session, master_db=db_session,
        current_user=who, scope_user_id=scope,
    ))
    ids = [e.id for e in listed["expenses"]]
    assert ids == [mine.id]

    with pytest.raises(HTTPException) as exc:
        asyncio.run(crud.get_expense(other.id, request=None, db=db_session, master_db=db_session,
                                     current_user=who, scope_user_id=scope))
    assert exc.value.status_code == 404

    summary = asyncio.run(analytics.get_expense_summary(
        period="month", compare_with_previous=False, start_date=None, end_date=None,
        request=None, db=db_session, current_user=who, scope_user_id=scope,
    ))
    assert summary["current_period"]["total_amount"] == pytest.approx(5.0)

    deleted = asyncio.run(recycle_bin.get_deleted_expenses(
        skip=0, limit=100, db=db_session, current_user=who, scope_user_id=scope))
    deleted_ids = [e["id"] for e in deleted["items"]]
    assert deleted_ids == [gone_mine.id]


def test_limited_member_cannot_change_others_expenses(db_session, sample_user, _clean):
    from core.routers.expenses import attachments, crud, merge

    limited = _member(db_session, "limited3@example.com", own_only=True)
    mine = _expense(db_session, limited)
    other = _expense(db_session, sample_user)
    who, scope = _as(limited), limited.id

    with pytest.raises(HTTPException) as exc:
        asyncio.run(crud.bulk_delete_expenses(BulkDeleteRequest(expense_ids=[other.id]),
                                              db=db_session, current_user=who, scope_user_id=scope))
    assert exc.value.status_code == 404
    db_session.refresh(other)
    assert other.is_deleted is False

    with pytest.raises(HTTPException) as exc:
        asyncio.run(crud.delete_expense(other.id, request=None, db=db_session,
                                        current_user=who, scope_user_id=scope))
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        asyncio.run(attachments.list_expense_attachments(other.id, db=db_session,
                                                         current_user=who, scope_user_id=scope))
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc:
        asyncio.run(merge.merge_preview(
            merge.MergePreviewRequest(expense_ids=[mine.id, other.id]),
            db=db_session, current_user=who, scope_user_id=scope))
    assert exc.value.status_code == 404


def test_full_member_is_not_limited(db_session, sample_user, _clean):
    from core.routers.expenses import crud

    member = _member(db_session, "full@example.com")
    other = _expense(db_session, sample_user)
    scope = _shared.expense_scope(_request(), db_session, _as(member))
    got = asyncio.run(crud.get_expense(other.id, request=None, db=db_session, master_db=db_session,
                                       current_user=_as(member), scope_user_id=scope))
    assert got.id == other.id


def test_mobile_signup_member_is_limited(db_session, sample_user, monkeypatch):
    from core.routers import mobile_expense

    member = _member(db_session, "mobile@example.com")
    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(mobile_expense.tenant_db_manager, "get_tenant_session", lambda tid: factory)

    mobile_expense._limit_to_own_expenses(1, member.id)
    db_session.expire_all()
    assert db_session.get(TenantUser, member.id).own_expenses_only is True

    # A user joining through the app gets the limit on their new membership row.
    joining = SimpleNamespace(id=member.id + 1000, email="joiner@example.com", hashed_password="x",
                              first_name=None, last_name=None, is_active=True, is_superuser=False)
    mobile_expense._ensure_tenant_user(joining, 1, "user", own_expenses_only=True)
    db_session.expire_all()
    assert db_session.get(TenantUser, joining.id).own_expenses_only is True

    # An existing member re-confirming through the app keeps full access.
    existing = SimpleNamespace(id=sample_user.id, email=sample_user.email, hashed_password="x",
                               is_active=True, is_superuser=False)
    mobile_expense._ensure_tenant_user(existing, 1, sample_user.role)
    db_session.expire_all()
    assert db_session.get(TenantUser, sample_user.id).own_expenses_only is False
