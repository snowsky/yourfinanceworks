"""Invite / register flow hardening.

Pure unit tests (mocked sessions), runnable with ``--noconftest``.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

invites = pytest.importorskip("core.routers.auth.invites")
login_register = pytest.importorskip("core.routers.auth.login_register")
from core.schemas.user import InviteAccept, InviteCreate, UserCreate, UserRoleUpdate  # noqa: E402

STRONG_PW = "Str0ng!Passw0rd#"


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _limiter(monkeypatch):
    """In-memory stand-in for the Redis limiter, shared by every password check."""
    counts = {}

    def fake(key, max_attempts, window_seconds):
        counts[key] = counts.get(key, 0) + 1
        return counts[key] > max_attempts

    monkeypatch.setattr("core.utils.rate_limiter.record_and_check", fake)
    return counts


def _invite(**kw):
    base = dict(id=5, email="joiner@corp.com", tenant_id=20, role="user", token="tok",
                is_accepted=False, accepted_at=None, first_name=None, last_name=None,
                expires_at=datetime.now(timezone.utc) + timedelta(days=1), invited_by_id=1)
    base.update(kw)
    return SimpleNamespace(**base)


def _master(**kw):
    base = dict(id=9, email="joiner@corp.com", hashed_password="hash", is_active=True,
                mfa_chain_enabled=False, tenant_id=10, role="admin", first_name=None, last_name=None,
                is_superuser=False, is_verified=True, theme="system", google_id=None,
                created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
    base.update(kw)
    return SimpleNamespace(**base)


def _db(first_results, membership=None):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = list(first_results) + [None] * 5
    db.execute.return_value.first.return_value = membership
    return db


def _tenant_session(fail=False):
    tdb = MagicMock()
    if fail:
        tdb.query.side_effect = RuntimeError("tenant db down")
    else:
        tdb.query.return_value.filter.return_value.first.return_value = None
    return MagicMock(return_value=tdb)


def _inserted_membership(db):
    return any("INSERT" in str(c.args[0]).upper() for c in db.execute.call_args_list if c.args)


# ------------------------------------------------------------------ schemas

def test_invite_and_role_update_reject_unknown_roles():
    with pytest.raises(ValidationError):
        InviteCreate(email="a@b.co", role="superadmin")
    with pytest.raises(ValidationError):
        UserRoleUpdate(role="owner")
    assert UserRoleUpdate(role="viewer").role == "viewer"


# ------------------------------------------------------------------ accept invite (existing account)

def _accept(db, password=STRONG_PW, fail_tenant=False):
    payload = InviteAccept(token="tok", password=password)
    with patch.object(invites.tenant_db_manager, "get_tenant_session", return_value=_tenant_session(fail_tenant)), \
         patch.object(invites, "set_tenant_context"), \
         patch.object(invites, "log_audit_event"), \
         patch.object(invites, "create_access_token", return_value="jwt") as mint:
        return _run(invites.accept_invite(payload, db)), mint


def test_accept_invite_existing_account_requires_its_password():
    existing = _master()
    db = _db([_invite(), None, existing])
    with patch.object(invites, "verify_password", return_value=False):
        with pytest.raises(HTTPException) as exc:
            _accept(db)
    assert exc.value.status_code == 401
    assert not _inserted_membership(db)


def test_accept_invite_existing_account_password_guessing_is_throttled():
    existing = _master()
    statuses = []
    with patch.object(invites, "verify_password", return_value=False):
        for _ in range(login_register.MAX_LOGIN_ATTEMPTS + 1):
            try:
                _accept(_db([_invite(), None, existing]))
            except HTTPException as exc:
                statuses.append(exc.status_code)
    assert statuses[-1] == 429


def test_accept_invite_existing_mfa_account_gets_no_token():
    existing = _master(mfa_chain_enabled=True)
    db = _db([_invite(), None, existing])
    with patch.object(invites, "verify_password", return_value=True):
        with pytest.raises(HTTPException) as exc:
            _accept(db)
    assert exc.value.status_code == 403
    assert not _inserted_membership(db)


def test_accept_invite_existing_account_with_password_joins():
    existing = _master()
    invite = _invite()
    db = _db([invite, None, existing])
    with patch.object(invites, "verify_password", return_value=True):
        result, mint = _accept(db)
    assert result["access_token"] == "jwt"
    assert invite.is_accepted is True
    assert _inserted_membership(db)


def test_existing_account_with_a_pre_policy_password_can_still_accept():
    # The account's current password may be weaker than today's creation policy.
    existing = _master()
    invite = _invite()
    db = _db([invite, None, existing])
    with patch.object(invites, "verify_password", return_value=True):
        result, _mint = _accept(db, password="short1")
    assert result["access_token"] == "jwt"


def test_new_account_still_needs_a_strong_password():
    invite = _invite()
    db = _db([invite, None, None])
    with pytest.raises(HTTPException) as exc:
        _accept(db, password="short1")
    assert exc.value.status_code == 422
    db.add.assert_not_called()


def test_failed_accept_never_deletes_preexisting_account():
    existing = _master()
    invite = _invite()
    db = _db([invite, None, existing])
    with patch.object(invites, "verify_password", return_value=True):
        with pytest.raises(HTTPException) as exc:
            _accept(db, fail_tenant=True)
    assert exc.value.status_code == 500
    db.delete.assert_not_called()
    assert invite.is_accepted is False
    # the membership this request inserted is rolled back
    assert any("DELETE" in str(c.args[0]).upper() for c in db.execute.call_args_list if c.args)


def test_failed_accept_removes_account_it_created():
    invite = _invite()
    db = _db([invite, None, None])
    with pytest.raises(HTTPException):
        _accept(db, fail_tenant=True)
    db.delete.assert_called_once()
    assert invite.is_accepted is False


# ------------------------------------------------------------------ admin activation

def test_failed_activation_keeps_invite_and_existing_account():
    existing = _master()
    invite = _invite(tenant_id=10)
    db = _db([invite, None, existing])
    admin = SimpleNamespace(id=1, email="admin@corp.com", tenant_id=10, role="admin", is_superuser=False)
    with patch.object(invites, "require_component_permission"), \
         patch.object(invites.tenant_db_manager, "get_tenant_session", return_value=_tenant_session(fail=True)), \
         patch.object(invites, "set_tenant_context"):
        with pytest.raises(HTTPException):
            _run(invites.admin_activate_user(5, invites.AdminActivateUser(password="abcdefgh"), db, admin, MagicMock()))
    assert invite.is_accepted is False
    db.delete.assert_not_called()


# ------------------------------------------------------------------ role update

def _admin(tenant_id=10, superuser=False):
    return SimpleNamespace(id=1, email="admin@corp.com", tenant_id=tenant_id, role="admin", is_superuser=superuser)


def _role_update(db, user_id=9, role="admin", tenant_id=None, current=None):
    tdb = MagicMock()
    tdb.query.return_value.filter.return_value.first.return_value = SimpleNamespace(role="admin")
    with patch.object(invites, "require_component_permission"), \
         patch("core.models.database.get_tenant_context", return_value=10), \
         patch.object(invites.tenant_db_manager, "get_tenant_session", return_value=MagicMock(return_value=tdb)), \
         patch.object(invites, "log_audit_event"), patch.object(invites, "log_audit_event_master"):
        return _run(invites.update_user_role(user_id, UserRoleUpdate(role=role), tenant_id, db,
                                             current or _admin(), MagicMock()))


def test_role_update_cannot_add_non_member_from_another_tenant():
    outsider = _master(tenant_id=77)  # belongs to another organization only
    db = _db([outsider], membership=None)
    with pytest.raises(HTTPException) as exc:
        _role_update(db)
    assert exc.value.status_code == 404
    assert not _inserted_membership(db)
    db.commit.assert_not_called()


def test_role_update_ignores_tenant_param_for_non_superusers():
    member = _master(tenant_id=77)
    db = _db([member], membership=SimpleNamespace(role="user"))
    with patch.object(invites.tenant_db_manager, "get_tenant_session") as gts:
        tdb = MagicMock()
        tdb.query.return_value.filter.return_value.first.return_value = SimpleNamespace(role="admin")
        gts.return_value = MagicMock(return_value=tdb)
        with patch.object(invites, "require_component_permission"), \
             patch("core.models.database.get_tenant_context", return_value=10), \
             patch.object(invites, "log_audit_event"), patch.object(invites, "log_audit_event_master"):
            _run(invites.update_user_role(9, UserRoleUpdate(role="viewer"), 999, db, _admin(), MagicMock()))
    assert all(c.args[0] == 10 for c in gts.call_args_list)


def test_role_update_for_existing_member_succeeds():
    member = _master(tenant_id=77)
    db = _db([member], membership=SimpleNamespace(role="user"))
    result = _role_update(db, role="viewer")
    assert result.role == "viewer"
    db.commit.assert_called()


def test_superuser_role_update_of_primary_tenant_user_sets_master_role():
    owner = _master(tenant_id=10, role="admin")
    db = _db([owner], membership=None)
    _role_update(db, role="user", current=_admin(superuser=True))
    assert owner.role == "user"
    assert not _inserted_membership(db)


# ------------------------------------------------------------------ register

def test_register_existing_email_password_guessing_is_throttled():
    existing = _master()
    statuses = []
    license_service = MagicMock()
    license_service.get_license_status.return_value = {"allow_password_signup": True}
    with patch("core.services.license_service.LicenseService", return_value=license_service), \
         patch.object(login_register, "verify_password", return_value=False):
        for _ in range(login_register.MAX_LOGIN_ATTEMPTS + 1):
            db = MagicMock()
            db.query.return_value.count.return_value = 3
            db.query.return_value.filter.return_value.first.return_value = existing
            try:
                _run(login_register._register_user(
                    UserCreate(email="joiner@corp.com", password=STRONG_PW), db))
            except HTTPException as exc:
                statuses.append(exc.status_code)
    assert statuses[:-1] == [400] * login_register.MAX_LOGIN_ATTEMPTS
    assert statuses[-1] == 429


def test_register_shares_budget_with_login(_limiter):
    """Attempts already spent on /login count against register's password check."""
    _limiter["login:joiner@corp.com"] = login_register.MAX_LOGIN_ATTEMPTS
    license_service = MagicMock()
    license_service.get_license_status.return_value = {"allow_password_signup": True}
    db = MagicMock()
    db.query.return_value.count.return_value = 3
    db.query.return_value.filter.return_value.first.return_value = _master()
    with patch("core.services.license_service.LicenseService", return_value=license_service):
        with pytest.raises(HTTPException) as exc:
            _run(login_register._register_user(UserCreate(email="Joiner@corp.com", password=STRONG_PW), db))
    assert exc.value.status_code == 429
