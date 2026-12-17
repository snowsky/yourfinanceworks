"""Regression tests for the domain-1 review "broken / dangerous endpoints" fixes.

See docs/reviews/2026-12-17-auth-tenant-isolation.md (T2, T3, B1, B2).

These are pure unit tests (mocked DB sessions), runnable with ``--noconftest``. They
import router modules, which need SECRET_KEY etc.; they skip when those are unavailable.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

tenant_router = pytest.importorskip("core.routers.tenant")
auth_utils = pytest.importorskip("core.utils.auth_utils")
sa_tenants = pytest.importorskip("core.routers.super_admin.tenants")

from core.schemas.tenant import TenantUpdate  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


def _user(role="admin", tenant_id=1, is_superuser=False):
    return SimpleNamespace(
        id=7, email="u@example.com", role=role, tenant_id=tenant_id, is_superuser=is_superuser
    )


def _master_db_with(tenant_row, clash=None):
    """First .first() returns the tenant row; later ones (uniqueness checks) return `clash`."""
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = [tenant_row] + [clash] * 5
    return db


# ---------------------------------------------------------------- T2: import-sql removed

def test_import_sql_endpoint_is_gone():
    paths = {getattr(r, "path", "") for r in tenant_router.router.routes}
    assert not any("import-sql" in p for p in paths)
    assert not hasattr(tenant_router, "import_sql_to_tenant")


# ---------------------------------------------------------------- T3: PUT /tenants/{id}

def test_update_tenant_rejects_non_admin_member():
    db = _master_db_with(SimpleNamespace(id=1, subdomain=None))
    with pytest.raises(HTTPException) as exc:
        _run(tenant_router.update_tenant(1, TenantUpdate(name="X"), db, _user(role="viewer")))
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def test_update_tenant_rejects_other_tenant():
    db = _master_db_with(SimpleNamespace(id=2, subdomain=None))
    with pytest.raises(HTTPException) as exc:
        _run(tenant_router.update_tenant(2, TenantUpdate(name="X"), db, _user(tenant_id=1)))
    assert exc.value.status_code == 403


def test_update_tenant_admin_cannot_toggle_is_active():
    db = _master_db_with(SimpleNamespace(id=1, subdomain=None, is_active=True))
    with pytest.raises(HTTPException) as exc:
        _run(tenant_router.update_tenant(1, TenantUpdate(is_active=False), db, _user()))
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def test_update_tenant_admin_updates_own_tenant_from_payload():
    row = SimpleNamespace(id=1, name="Old", subdomain=None, phone=None)
    db = _master_db_with(row)
    result = _run(tenant_router.update_tenant(1, TenantUpdate(name="New", phone="555"), db, _user()))
    assert result is row
    assert row.name == "New" and row.phone == "555"
    db.commit.assert_called_once()


def test_update_tenant_validates_payload_currency_not_db_row():
    row = SimpleNamespace(id=1, name="Old", subdomain=None, default_currency="USD")
    db = _master_db_with(row)
    with patch.object(tenant_router, "CurrencyService") as cs:
        cs.return_value.validate_currency_code.return_value = False
        with pytest.raises(HTTPException) as exc:
            _run(tenant_router.update_tenant(1, TenantUpdate(default_currency="ZZZ"), db, _user()))
    assert exc.value.status_code == 400
    cs.return_value.validate_currency_code.assert_called_once_with("ZZZ")


def test_update_tenant_superuser_can_toggle_is_active_on_any_tenant():
    row = SimpleNamespace(id=5, subdomain=None, is_active=True)
    db = _master_db_with(row)
    _run(tenant_router.update_tenant(5, TenantUpdate(is_active=False), db,
                                     _user(role="user", tenant_id=1, is_superuser=True)))
    assert row.is_active is False


def test_update_tenant_admin_cannot_change_subdomain():
    db = _master_db_with(SimpleNamespace(id=1, name="Acme", subdomain="acme"))
    with pytest.raises(HTTPException) as exc:
        _run(tenant_router.update_tenant(1, TenantUpdate(subdomain="admin"), db, _user()))
    assert exc.value.status_code == 403
    db.commit.assert_not_called()


def test_update_tenant_rejects_null_name():
    db = _master_db_with(SimpleNamespace(id=1, name="Acme", subdomain=None))
    with pytest.raises(HTTPException) as exc:
        _run(tenant_router.update_tenant(1, TenantUpdate(name=None), db, _user()))
    assert exc.value.status_code == 400


def test_update_tenant_rejects_duplicate_name():
    db = _master_db_with(SimpleNamespace(id=1, name="Acme", subdomain=None),
                         clash=SimpleNamespace(id=2, name="Taken"))
    with pytest.raises(HTTPException) as exc:
        _run(tenant_router.update_tenant(1, TenantUpdate(name="Taken"), db, _user()))
    assert exc.value.status_code == 400
    db.commit.assert_not_called()


# ---------------------------------------------------------------- B1: /sync auth

def test_sync_auth_passes_request_to_get_current_user():
    request = SimpleNamespace(client=None, cookies={})
    credentials = SimpleNamespace(credentials="jwt.token.value")
    db = MagicMock()
    seen = {}

    def fake_get_current_user(request, credentials, db):
        seen.update(request=request, credentials=credentials, db=db)
        return _user(tenant_id=3)

    with patch.object(auth_utils, "get_current_user", fake_get_current_user), \
         patch.object(auth_utils, "set_tenant_context") as set_ctx:
        user = _run(auth_utils.get_current_sync_auth(request, credentials, db))

    assert user.tenant_id == 3
    assert seen == {"request": request, "credentials": credentials, "db": db}
    set_ctx.assert_called_once_with(3)


def test_sync_auth_api_key_scopes_to_key_tenant():
    request = SimpleNamespace(client=SimpleNamespace(host="1.2.3.4"), cookies={})
    credentials = SimpleNamespace(credentials="ak_secret")
    # Tenant-scoped owner as built by ExternalAPIAuthService._selected_tenant_user:
    # tenant_id is the key's tenant and role is the membership role there.
    scoped_owner = SimpleNamespace(id=9, is_active=True, tenant_id=4, role="viewer")
    db = MagicMock()

    def jwt_fails(request, credentials, db):
        raise HTTPException(status_code=401)

    async def fake_auth_key(db, key, ip):
        return SimpleNamespace(is_authenticated=True, user_id="9", tenant_id=4, user=scoped_owner)

    with patch.object(auth_utils, "get_current_user", jwt_fails), \
         patch.object(auth_utils.external_auth_service, "authenticate_api_key", fake_auth_key), \
         patch.object(auth_utils, "set_tenant_context") as set_ctx:
        user = _run(auth_utils.get_current_sync_auth(request, credentials, db))

    # Role checks downstream must see the key-tenant role, not the primary-tenant role
    assert user is scoped_owner and user.role == "viewer"
    set_ctx.assert_called_once_with(4)
    db.query.assert_not_called()


# ---------------------------------------------------------------- B2: super-admin licence endpoints

@pytest.mark.parametrize("call", [
    lambda db, u: sa_tenants.get_tenant_status(db, u),
    lambda db, u: sa_tenants.enforce_tenant_limits(db, u),
    lambda db, u: sa_tenants.select_enabled_tenants(SimpleNamespace(tenant_ids=[1]), db, u),
])
def test_super_admin_licence_endpoints_use_admin_tenant_and_valid_audit_call(call):
    admin = _user(tenant_id=11, is_superuser=True)
    master_db = MagicMock()
    svc_result = {"success": True, "message": "ok"}

    with patch.object(sa_tenants, "tenant_db_manager") as mgr, \
         patch.object(sa_tenants, "TenantManagementService") as svc, \
         patch.object(sa_tenants, "log_audit_event_master") as audit:
        svc.return_value.get_tenant_status.return_value = svc_result
        svc.return_value.enforce_tenant_limits.return_value = svc_result
        svc.return_value.select_enabled_tenants.return_value = svc_result
        result = _run(call(master_db, admin))

    assert result == svc_result
    mgr.get_tenant_session.assert_called_once_with(11)
    for c in audit.call_args_list:
        assert c.kwargs["db"] is master_db
        assert c.kwargs["user_email"] == admin.email
        assert "master_db" not in c.kwargs
