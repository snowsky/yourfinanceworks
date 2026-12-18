"""Sessions end on password change/reset; login gives no account enumeration.

Pure unit tests (mocked sessions), runnable with ``--noconftest``.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException

auth_utils = pytest.importorskip("core.utils.auth")
shared = pytest.importorskip("core.routers.auth._shared")
login_register = pytest.importorskip("core.routers.auth.login_register")
password_router = pytest.importorskip("core.routers.auth.password")
device = pytest.importorskip("core.routers.auth.device")

from core.constants.error_codes import INVALID_CREDENTIALS  # noqa: E402


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())


def _token(email="u@x.co", iat=None, omit_iat=False):
    data = {"sub": email}
    if iat is not None:
        data["iat"] = iat
    token = auth_utils.create_access_token(data, timedelta(minutes=5))
    if omit_iat:
        payload = jwt.decode(token, auth_utils.SECRET_KEY, algorithms=[auth_utils.ALGORITHM])
        payload.pop("iat")
        token = jwt.encode(payload, auth_utils.SECRET_KEY, algorithm=auth_utils.ALGORITHM)
    return token


def _now_ts():
    return int(datetime.now(timezone.utc).timestamp())


# ------------------------------------------------------------------ token_revoked

def test_tokens_are_stamped_with_issued_at():
    payload = jwt.decode(_token(), auth_utils.SECRET_KEY, algorithms=[auth_utils.ALGORITHM])
    assert abs(payload["iat"] - _now_ts()) <= 2


def test_no_password_change_never_revokes():
    assert not auth_utils.token_revoked({"iat": 1}, SimpleNamespace(password_changed_at=None))
    assert not auth_utils.token_revoked({}, SimpleNamespace(password_changed_at=None))


def test_token_issued_before_change_is_revoked():
    changed = datetime.now(timezone.utc)
    user = SimpleNamespace(password_changed_at=changed)
    assert auth_utils.token_revoked({"iat": int(changed.timestamp()) - 60}, user)


def test_whole_second_token_from_the_change_second_is_revoked():
    # Tokens with only ``iat`` predate ``iat_us``; one stamped in the change's second
    # may have been issued just before it, so it is revoked.
    changed = datetime.now(timezone.utc)
    user = SimpleNamespace(password_changed_at=changed)
    assert auth_utils.token_revoked({"iat": int(changed.timestamp())}, user)
    assert not auth_utils.token_revoked({"iat": int(changed.timestamp()) + 5}, user)


def test_session_from_earlier_in_the_same_second_is_revoked():
    changed = datetime(2026, 12, 17, 12, 0, 0, 900_000, tzinfo=timezone.utc)
    user = SimpleNamespace(password_changed_at=changed)
    issued = datetime(2026, 12, 17, 12, 0, 0, 100_000, tzinfo=timezone.utc)
    assert auth_utils.token_revoked({"iat": int(issued.timestamp()), "iat_us": auth_utils._epoch_us(issued)}, user)


def test_session_issued_after_the_change_stays_valid():
    user = SimpleNamespace(password_changed_at=None)
    auth_utils.mark_password_changed(user)
    payload = jwt.decode(_token(), auth_utils.SECRET_KEY, algorithms=[auth_utils.ALGORITHM])
    assert payload["iat_us"] >= auth_utils._epoch_us(user.password_changed_at)
    assert not auth_utils.token_revoked(payload, user)


def test_legacy_token_without_iat_is_revoked_once_password_changed():
    assert auth_utils.token_revoked({}, SimpleNamespace(password_changed_at=datetime.now(timezone.utc)))


def test_naive_change_timestamp_is_treated_as_utc():
    changed = datetime.utcnow()
    user = SimpleNamespace(password_changed_at=changed)
    assert auth_utils.token_revoked({"iat": _now_ts() - 120}, user)


# ------------------------------------------------------------------ get_current_user

def _user(**kw):
    base = dict(id=5, email="u@x.co", is_active=True, tenant_id=1, password_changed_at=None,
                hashed_password="h", must_reset_password=False)
    base.update(kw)
    return SimpleNamespace(**base)


def _db_with(user):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user
    return db


def _request(cookie):
    return SimpleNamespace(cookies={shared.AUTH_COOKIE_NAME: cookie}, headers={})


def test_get_current_user_rejects_session_older_than_password_change():
    user = _user(password_changed_at=datetime.now(timezone.utc))
    token = _token(iat=_now_ts() - 3600)
    with patch("core.models.database.get_tenant_context", return_value=None):
        with pytest.raises(HTTPException) as exc:
            shared.get_current_user(_request(token), None, _db_with(user))
    assert exc.value.status_code == 401


def test_get_current_user_accepts_session_issued_after_change():
    user = _user(password_changed_at=datetime.now(timezone.utc) - timedelta(hours=1))
    with patch("core.models.database.get_tenant_context", return_value=None):
        assert shared.get_current_user(_request(_token()), None, _db_with(user)) is user


def test_device_approval_ignores_revoked_browser_session():
    user = _user(password_changed_at=datetime.now(timezone.utc))
    req = SimpleNamespace(cookies={device.AUTH_COOKIE_NAME: _token(iat=_now_ts() - 3600)}, headers={})
    assert device._current_browser_user(req, _db_with(user)) is None


# ------------------------------------------------------------------ change / reset password

def test_change_password_updates_persisted_row_and_reissues_cookie(monkeypatch):
    stored = _user(hashed_password=auth_utils.get_password_hash("Old-pass-123!"))
    detached_copy = _user(tenant_id=9)  # what get_current_user returns in a non-primary org
    monkeypatch.setattr(password_router, "tenant_db_manager", MagicMock())
    payload = SimpleNamespace(current_password="Old-pass-123!", new_password="New-pass-456!xyz",
                              confirm_password="New-pass-456!xyz")
    response = MagicMock()
    _run(password_router.change_password(payload, response, _db_with(stored), detached_copy))
    assert auth_utils.verify_password("New-pass-456!xyz", stored.hashed_password)
    assert stored.password_changed_at is not None
    assert not hasattr(detached_copy, "password_changed_at") or detached_copy.password_changed_at is None
    cookie = response.set_cookie.call_args.kwargs
    assert cookie["key"] == password_router.AUTH_COOKIE_NAME
    # The re-issued session survives the revocation it just triggered.
    new_payload = jwt.decode(cookie["value"], auth_utils.SECRET_KEY, algorithms=[auth_utils.ALGORITHM])
    assert not auth_utils.token_revoked(new_payload, stored)


def test_change_password_wrong_current_password_changes_nothing(monkeypatch):
    stored = _user(hashed_password=auth_utils.get_password_hash("Old-pass-123!"))
    payload = SimpleNamespace(current_password="nope", new_password="x", confirm_password="x")
    with pytest.raises(HTTPException) as exc:
        _run(password_router.change_password(payload, MagicMock(), _db_with(stored), stored))
    assert exc.value.status_code == 401
    assert stored.password_changed_at is None


# ------------------------------------------------------------------ login enumeration

@pytest.fixture
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(login_register, "record_and_check", lambda *a, **k: False)


def _login(db, email="u@x.co", password="whatever"):
    creds = SimpleNamespace(email=email, password=password)
    return _run(login_register.login(creds, MagicMock(), db))


def test_unknown_email_and_wrong_password_look_identical(_no_rate_limit, monkeypatch):
    burned = []
    monkeypatch.setattr(login_register, "_burn_password_check", lambda pw: burned.append(pw))
    with pytest.raises(HTTPException) as unknown:
        _login(_db_with(None))
    known = _user(hashed_password=auth_utils.get_password_hash("Right-pass-1!"))
    with pytest.raises(HTTPException) as wrong:
        _login(_db_with(known), password="Wrong-pass-1!")
    assert unknown.value.status_code == wrong.value.status_code == 401
    assert unknown.value.detail == wrong.value.detail == INVALID_CREDENTIALS
    assert burned == ["whatever"]  # unknown email still pays the bcrypt cost


def test_burn_password_check_never_matches():
    login_register._burn_password_check("anything")  # no exception, no match
