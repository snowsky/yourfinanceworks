"""Clients/CRM security: tenant membership for assignees, note permissions,
Stripe history access, and no client PII in audit details."""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.routers.clients as clients_router
import core.routers.crm as crm
import core.routers.payments as payments
import core.utils.tenant_members as tm
from core.models.models import MasterUser, Tenant, user_tenant_association


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ---------------------------------------------------------------------------
# ensure_tenant_member_user
# ---------------------------------------------------------------------------

@pytest.fixture
def master(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Tenant.__table__, MasterUser.__table__, user_tenant_association):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    for tid in (1, 2):
        db.add(Tenant(id=tid, name=f"Org{tid}", is_active=True, is_enabled=True))
    users = [
        # id, primary tenant, role, active
        (10, 1, "admin", True),   # primary member of tenant 1, no membership row
        (11, 2, "user", True),    # member of tenant 1 via membership row (viewer)
        (12, 2, "admin", True),   # other organization only
        (13, 2, "user", True),    # membership in tenant 1 deactivated
        (14, 1, "user", False),   # inactive account
    ]
    for uid, tid, role, active in users:
        db.add(MasterUser(id=uid, email=f"u{uid}@example.com", hashed_password=f"hash{uid}",
                          first_name="F", last_name="L", tenant_id=tid, role=role,
                          is_active=active))
    db.commit()
    db.execute(user_tenant_association.insert().values(user_id=11, tenant_id=1, role="viewer", is_active=True))
    db.execute(user_tenant_association.insert().values(user_id=13, tenant_id=1, role="user", is_active=False))
    db.commit()
    db.close()

    def fake_get_master_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(tm, "get_master_db", fake_get_master_db)
    return factory


def _tenant_db(existing=None):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = existing
    return db


def test_existing_active_tenant_user_is_returned(master):
    row = SimpleNamespace(id=10, is_active=True)
    db = _tenant_db(row)
    assert tm.ensure_tenant_member_user(db, 10, tenant_id=1) is row
    db.add.assert_not_called()


def test_existing_inactive_tenant_user_is_refused(master):
    db = _tenant_db(SimpleNamespace(id=10, is_active=False))
    with pytest.raises(tm.NotATenantMember):
        tm.ensure_tenant_member_user(db, 10, tenant_id=1)


def test_primary_member_is_created_with_role(master):
    db = _tenant_db()
    user = tm.ensure_tenant_member_user(db, 10, tenant_id=1)
    assert user.id == 10 and user.role == "admin" and user.is_active
    db.add.assert_called_once()


def test_membership_row_member_gets_membership_role(master):
    db = _tenant_db()
    user = tm.ensure_tenant_member_user(db, 11, tenant_id=1)
    assert user.role == "viewer"


@pytest.mark.parametrize("user_id", [12, 13, 14, 999])
def test_non_members_are_never_copied(master, user_id):
    db = _tenant_db()
    with pytest.raises(tm.NotATenantMember):
        tm.ensure_tenant_member_user(db, user_id, tenant_id=1)
    db.add.assert_not_called()


def test_no_tenant_context_is_refused(master, monkeypatch):
    monkeypatch.setattr(tm, "get_tenant_context", lambda: None)
    db = _tenant_db()
    with pytest.raises(tm.NotATenantMember):
        tm.ensure_tenant_member_user(db, 10)
    db.add.assert_not_called()


def test_client_task_assignee_must_be_member(master, monkeypatch):
    from core.services.client_record_service import ClientRecordService

    monkeypatch.setattr(tm, "get_tenant_context", lambda: 1)
    svc = ClientRecordService(_tenant_db())
    with pytest.raises(ValueError, match="Assigned user not found"):
        svc._ensure_tenant_user(12)


# ---------------------------------------------------------------------------
# Client notes
# ---------------------------------------------------------------------------

def _user(uid=5, role="user", superuser=False):
    return SimpleNamespace(id=uid, role=role, is_superuser=superuser, email="x@example.com")


def _deny(*_a, **_k):
    raise HTTPException(status_code=403, detail="ROLE_NOT_ALLOWED")


@pytest.mark.parametrize("call", [
    lambda db, u: crm.create_client_note(1, crm.ClientNoteCreate(note="hi"), db=db, current_user=u),
    lambda db, u: crm.update_client_note(1, 2, crm.ClientNoteCreate(note="hi"), db=db, current_user=u),
    lambda db, u: crm.delete_client_note(1, 2, db=db, current_user=u),
])
def test_note_writes_require_customer_permission(monkeypatch, call):
    monkeypatch.setattr(crm, "require_component_permission", _deny)
    db = MagicMock()
    with pytest.raises(HTTPException) as exc:
        _run(call(db, _user(role="viewer")))
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def _notes_db(note):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = [SimpleNamespace(id=1), note]
    return db


def _note(author):
    return SimpleNamespace(id=2, user_id=author, client_id=1, note="old",
                           created_at=None, updated_at=None)


@pytest.mark.parametrize("user,allowed", [
    (_user(uid=5), True),                       # author
    (_user(uid=6, role="admin"), True),         # admin
    (_user(uid=7, superuser=True), True),       # super admin
    (_user(uid=8, role="user"), False),         # colleague
])
def test_note_edit_and_delete_limited_to_author_or_admin(monkeypatch, user, allowed):
    monkeypatch.setattr(crm, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(crm, "log_audit_event", lambda **k: None)
    for action in ("update", "delete"):
        db = _notes_db(_note(author=5))
        if action == "update":
            coro = crm.update_client_note(1, 2, crm.ClientNoteCreate(note="new"), db=db, current_user=user)
        else:
            coro = crm.delete_client_note(1, 2, db=db, current_user=user)
        if allowed:
            _run(coro)
            db.commit.assert_called_once()
        else:
            with pytest.raises(HTTPException) as exc:
                _run(coro)
            assert exc.value.status_code == 403
            db.commit.assert_not_called()


def test_note_audit_has_no_note_text(monkeypatch):
    monkeypatch.setattr(crm, "require_component_permission", lambda *a, **k: None)
    captured = {}
    monkeypatch.setattr(crm, "log_audit_event", lambda **k: captured.update(k))
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=1)
    db.refresh.side_effect = lambda n: setattr(n, "id", 3)
    _run(crm.create_client_note(1, crm.ClientNoteCreate(note="secret text"), db=db, current_user=_user()))
    assert "secret text" not in str(captured["details"])
    assert captured["details"] == {"client_id": 1, "note_id": 3}


def test_new_note_is_not_marked_edited(monkeypatch):
    monkeypatch.setattr(crm, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(crm, "log_audit_event", lambda **k: None)
    added = []
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=1)
    db.add.side_effect = added.append
    _run(crm.create_client_note(1, crm.ClientNoteCreate(note="n"), db=db, current_user=_user()))
    assert added[0].created_at == added[0].updated_at


# ---------------------------------------------------------------------------
# Stripe history
# ---------------------------------------------------------------------------

def _stripe_settings_db():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        value={"stripe": {"enabled": True, "secretKey": "sk_test_tenant"}}
    )
    return db


def test_stripe_history_requires_permission(monkeypatch):
    monkeypatch.setattr(payments, "require_component_permission", _deny)
    called = MagicMock()
    monkeypatch.setattr(payments.stripe.Charge, "list", called)
    with pytest.raises(HTTPException) as exc:
        _run(payments.get_stripe_history(limit=5, db=_stripe_settings_db(), current_user=_user(role="viewer")))
    assert exc.value.status_code == 403
    called.assert_not_called()


def test_stripe_history_passes_key_per_call(monkeypatch):
    monkeypatch.setattr(payments, "require_component_permission", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(
        payments.stripe.Charge, "list",
        lambda **kw: calls.append(kw) or SimpleNamespace(data=[]),
    )
    monkeypatch.setattr(payments.stripe, "api_key", "untouched")
    result = _run(payments.get_stripe_history(limit=5, db=_stripe_settings_db(), current_user=_user()))
    assert result == {"success": True, "data": []}
    assert calls == [{"limit": 5, "api_key": "sk_test_tenant"}]
    assert payments.stripe.api_key == "untouched"


# ---------------------------------------------------------------------------
# Client audit details
# ---------------------------------------------------------------------------

def test_client_audit_details_list_fields_not_values():
    details = clients_router._audit_fields(
        {"name": "Jane Doe", "email": "jane@example.com", "phone": None}
    )
    assert details == {"fields": ["email", "name", "phone"]}
    assert "jane@example.com" not in str(details)
