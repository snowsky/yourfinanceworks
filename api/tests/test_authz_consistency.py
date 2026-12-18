"""Authorization consistency: per-tenant roles, tenant-user sync role, license gate
fail-closed, share-link RBAC.

Pure unit tests (mocked sessions), runnable with ``--noconftest``.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

org_join = pytest.importorskip("core.routers.organization_join")
user_sync = pytest.importorskip("core.utils.user_sync")
fg = pytest.importorskip("core.utils.feature_gate")
share_tokens = pytest.importorskip("core.routers.share_tokens")
from core.schemas.share_token import ShareTokenCreate  # noqa: E402


def _run(coro):
    return asyncio.run(coro)


def _cu(role="admin", tenant_id=2, superuser=False, uid=7):
    """A current_user as get_current_user returns it: role/tenant_id are the ACTIVE tenant's."""
    return SimpleNamespace(id=uid, email="u@x.co", role=role, tenant_id=tenant_id, is_superuser=superuser)


# ------------------------------------------------------------------ org join uses per-tenant role

def test_pending_join_requests_denied_for_viewer_in_active_tenant():
    # The user may be admin of their primary tenant, but is a viewer in tenant 2.
    with patch.object(org_join, "OrganizationJoinService") as svc:
        with pytest.raises(HTTPException) as exc:
            _run(org_join.get_pending_requests(_cu(role="viewer"), MagicMock()))
    assert exc.value.status_code == 403
    svc.assert_not_called()


def test_pending_join_requests_for_admin_of_active_tenant():
    with patch.object(org_join, "OrganizationJoinService") as svc:
        svc.return_value.get_pending_requests.return_value = ["req"]
        assert _run(org_join.get_pending_requests(_cu(role="admin"), MagicMock())) == ["req"]
    svc.return_value.get_pending_requests.assert_called_once_with(tenant_id=2)


def test_admin_cannot_approve_other_tenant_request():
    req = SimpleNamespace(tenant_id=99)
    with patch.object(org_join, "OrganizationJoinService") as svc:
        svc.return_value.get_request_by_id.return_value = req
        with pytest.raises(HTTPException) as exc:
            _run(org_join.approve_join_request(1, MagicMock(), _cu(role="admin"), MagicMock()))
    assert exc.value.status_code == 403
    svc.return_value.approve_join_request.assert_not_called()


def test_superuser_can_approve_any_tenant_request_whatever_their_role():
    req = SimpleNamespace(tenant_id=99)
    with patch.object(org_join, "OrganizationJoinService") as svc:
        svc.return_value.get_request_by_id.return_value = req
        _run(org_join.approve_join_request(1, MagicMock(), _cu(role="admin", superuser=True), MagicMock()))
    svc.return_value.approve_join_request.assert_called_once()


def test_reminders_no_longer_use_primary_tenant_role_service():
    import core.routers.reminders as reminders
    assert not hasattr(reminders, "UserRoleService")


# ------------------------------------------------------------------ tenant user sync role

def _master_user(**kw):
    base = dict(id=9, tenant_id=1, role="admin")
    base.update(kw)
    return SimpleNamespace(**base)


def _master_session(membership):
    session = MagicMock()
    session.execute.return_value.first.return_value = membership
    return session


def test_sync_role_in_primary_tenant_is_master_role():
    assert user_sync._role_for_tenant(_master_user(), 1) == "admin"


def test_sync_role_in_other_tenant_comes_from_membership_not_primary_role():
    with patch("core.models.database.SessionLocal", return_value=_master_session(SimpleNamespace(role="viewer"))):
        assert user_sync._role_for_tenant(_master_user(role="admin"), 2) == "viewer"


def test_sync_role_without_membership_falls_back_to_least_privilege():
    with patch("core.models.database.SessionLocal", return_value=_master_session(None)):
        assert user_sync._role_for_tenant(_master_user(role="admin"), 2) == "viewer"


# ------------------------------------------------------------------ license gate fails closed

class _Boom:
    def __init__(self, exc):
        self.exc = exc

    def __call__(self, *a, **k):
        raise self.exc


@pytest.fixture
def _no_master(monkeypatch):
    monkeypatch.setattr(fg, "SessionLocal", lambda: MagicMock())


@pytest.mark.parametrize("check", ["check_feature", "check_feature_read_only"])
def test_license_db_error_denies_access(monkeypatch, _no_master, check):
    from sqlalchemy.exc import OperationalError
    monkeypatch.setattr(fg, "LicenseService", _Boom(OperationalError("SELECT 1", {}, Exception("pool timeout"))))
    with pytest.raises(HTTPException) as exc:
        getattr(fg, check)("ai_chat", db="tenant-db")
    assert exc.value.status_code == 503
    assert exc.value.detail["error"] == "LICENSE_CHECK_UNAVAILABLE"


def test_unexpected_error_denies_access(monkeypatch, _no_master):
    monkeypatch.setattr(fg, "LicenseService", _Boom(RuntimeError("boom")))
    with pytest.raises(HTTPException) as exc:
        fg.check_feature("ai_chat", db="tenant-db")
    assert exc.value.status_code == 503


def test_missing_license_schema_still_allows_bootstrap(monkeypatch, _no_master):
    from sqlalchemy.exc import ProgrammingError

    orig = Exception('relation "installation_info" does not exist')
    orig.pgcode = "42P01"
    monkeypatch.setattr(fg, "LicenseService", _Boom(ProgrammingError("SELECT", {}, orig)))
    fg.check_feature("ai_chat", db="tenant-db")  # no raise


def test_sqlite_missing_table_still_allows_bootstrap(monkeypatch, _no_master):
    from sqlalchemy.exc import OperationalError
    monkeypatch.setattr(fg, "LicenseService",
                        _Boom(OperationalError("SELECT", {}, Exception("no such table: installation_info"))))
    fg.check_feature("ai_chat", db="tenant-db")  # no raise


# ------------------------------------------------------------------ share links

def _create(current_user, record_exists=True):
    payload = ShareTokenCreate(record_type="invoice", record_id=5)
    fetch = MagicMock() if record_exists else MagicMock(side_effect=HTTPException(status_code=404, detail="Record not found"))
    master_db = MagicMock()
    with patch.object(share_tokens, "_enforce_sharing_settings"), \
         patch.object(share_tokens, "_fetch_public_record", fetch), \
         patch.object(share_tokens, "_token_to_response", side_effect=lambda s: s):
        return share_tokens.create_share_token(payload, MagicMock(client=None, headers={}),
                                               current_user, MagicMock(), master_db), master_db


def test_viewer_cannot_create_share_link():
    with pytest.raises(HTTPException) as exc:
        _create(_cu(role="viewer"))
    assert exc.value.status_code == 403


def test_share_link_for_missing_record_is_refused():
    with pytest.raises(HTTPException) as exc:
        _create(_cu(role="user"), record_exists=False)
    assert exc.value.status_code == 404


def test_user_can_create_share_link_for_existing_record():
    share, master_db = _create(_cu(role="user"))
    assert share.record_id == 5 and share.created_by_user_id == 7
    master_db.commit.assert_called()


def _revoke(current_user, creator_id):
    share = SimpleNamespace(token="t", record_type="invoice", record_id=5, is_active=True,
                            created_by_user_id=creator_id)
    master_db = MagicMock()
    master_db.query.return_value.filter.return_value.first.return_value = share
    share_tokens.revoke_share_token("t", MagicMock(client=None, headers={}), current_user, MagicMock(), master_db)
    return share


def test_non_creator_user_cannot_revoke_someone_elses_link():
    with pytest.raises(HTTPException) as exc:
        _revoke(_cu(role="user", uid=7), creator_id=8)
    assert exc.value.status_code == 403


def test_creator_and_admin_can_revoke():
    assert _revoke(_cu(role="user", uid=7), creator_id=7).is_active is False
    assert _revoke(_cu(role="admin", uid=1), creator_id=8).is_active is False
