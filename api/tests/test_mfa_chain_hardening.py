"""MFA chain hardening: fixed TOTP window, attempt limits, pending enrollment, and
proof-of-possession for changing an active MFA setup.

Pure unit tests (mocked DB), runnable with ``--noconftest``.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pyotp
import pytest
from fastapi import HTTPException

mfa_utils = pytest.importorskip("commercial.mfa_chain.utils")
mfa_router = pytest.importorskip("commercial.mfa_chain.router")


def _run(coro):
    return asyncio.run(coro)


def _code(secret: str, offset_steps: int = 0) -> str:
    totp = pyotp.TOTP(secret)
    import time

    return totp.at(int(time.time()) + offset_steps * totp.interval)


def _user(**kw):
    base = dict(
        id=42, email="u@example.com", tenant_id=1,
        mfa_chain_enabled=False, mfa_chain_mode="fixed", mfa_chain_factors=[], mfa_factor_secrets={},
    )
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    from core.utils import shared_state
    monkeypatch.setattr(shared_state, "_redis", lambda: None)
    shared_state._memory.clear()
    shared_state._memory_index.clear()
    store = {}

    def fake_record_and_check(key, max_attempts, window_seconds):
        store[key] = store.get(key, 0) + 1
        return store[key] > max_attempts

    monkeypatch.setattr(mfa_router, "record_and_check", fake_record_and_check)
    monkeypatch.setattr(mfa_router, "_check_mfa_chain_feature_for_tenant", lambda tenant_id: None)
    monkeypatch.setattr(mfa_router, "_sync_tenant_mfa", lambda user, settings: None)
    yield store
    shared_state._memory.clear()
    shared_state._memory_index.clear()


def _session(sid):
    from core.utils import shared_state
    return shared_state.get(mfa_utils.MFA_SESSION_NAMESPACE, sid)


def _db_returning(user):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = user
    return db


# ------------------------------------------------------------------ window is server-side

def test_request_models_ignore_client_window():
    req = mfa_router.MFAChainVerifyRequest(session_id="s", factor_id="google_auth", user_input="123456", window=10000)
    assert not hasattr(req, "window")
    req2 = mfa_router.MFAEnrollmentVerifyRequest(user_input="123456", window=10000)
    assert not hasattr(req2, "window")


def test_codes_outside_fixed_window_rejected():
    secret = pyotp.random_base32()
    user = _user(mfa_factor_secrets={"google_auth": secret})
    ok_now, _ = mfa_utils.verify_factor_enrollment(user, "google_auth", _code(secret))
    ok_far, _ = mfa_utils.verify_factor_enrollment(user, "google_auth", _code(secret, offset_steps=5))
    assert ok_now is True
    assert ok_far is False


# ------------------------------------------------------------------ login attempt limits

def _start_session(secret):
    user = _user(mfa_chain_enabled=True, mfa_chain_factors=["google_auth"], mfa_factor_secrets={"google_auth": secret})
    prompt = mfa_utils.maybe_start_mfa_session(user)
    return user, prompt["session_id"]


def test_session_discarded_after_max_failures():
    secret = pyotp.random_base32()
    user, sid = _start_session(secret)
    for _ in range(mfa_utils.MAX_SESSION_FAILURES - 1):
        res = mfa_utils.verify_mfa_step(sid, "google_auth", "000000", user)
        assert res["success"] is False
    with pytest.raises(mfa_utils.MFASessionLocked):
        mfa_utils.verify_mfa_step(sid, "google_auth", "000000", user)
    assert _session(sid) is None
    # A correct code can no longer complete the discarded session
    with pytest.raises(KeyError):
        mfa_utils.verify_mfa_step(sid, "google_auth", _code(secret), user)


def test_router_returns_429_when_session_locked():
    secret = pyotp.random_base32()
    user, sid = _start_session(secret)
    user.is_active = True
    payload = mfa_router.MFAChainVerifyRequest(session_id=sid, factor_id="google_auth", user_input="000000")
    statuses = []
    for _ in range(mfa_utils.MAX_SESSION_FAILURES):
        try:
            _run(mfa_router.verify_mfa_attempt(payload, MagicMock(), _db_returning(user)))
            statuses.append(200)
        except HTTPException as exc:
            statuses.append(exc.status_code)
    assert statuses[-1] == 429


def test_per_user_budget_spans_sessions(_isolate):
    secret = pyotp.random_base32()
    codes = []
    for _ in range(mfa_router.MFA_VERIFY_MAX_ATTEMPTS + 1):
        user, sid = _start_session(secret)  # attacker re-logs-in for a fresh session each time
        user.is_active = True
        payload = mfa_router.MFAChainVerifyRequest(session_id=sid, factor_id="google_auth", user_input="000000")
        try:
            _run(mfa_router.verify_mfa_attempt(payload, MagicMock(), _db_returning(user)))
            codes.append(200)
        except HTTPException as exc:
            codes.append(exc.status_code)
    assert codes[-1] == 429
    assert codes[:-1] == [200] * mfa_router.MFA_VERIFY_MAX_ATTEMPTS


# ------------------------------------------------------------------ pending enrollment

def test_enroll_stores_pending_secret_and_keeps_active_one():
    active = pyotp.random_base32()
    user = _user(mfa_factor_secrets={"google_auth": active})
    enrollment = mfa_utils.create_mfa_enrollment(user, "google_auth")
    secrets = enrollment["secrets"]
    assert secrets["google_auth"] == active
    assert secrets["google_auth:pending"] == enrollment["secret"]


def test_verify_promotes_pending_secret():
    pending = pyotp.random_base32()
    user = _user(mfa_factor_secrets={"google_auth:pending": pending})
    ok, secrets = mfa_utils.verify_factor_enrollment(user, "google_auth", _code(pending))
    assert ok is True
    assert secrets == {"google_auth": pending}


def test_unverified_pending_secret_cannot_enable_mfa():
    user = _user(mfa_factor_secrets={"google_auth:pending": pyotp.random_base32()})
    ok, msg = mfa_utils.validate_settings_payload(
        {"enabled": True, "factors": ["google_auth"], "mode": "fixed"}, user.mfa_factor_secrets
    )
    assert ok is False and "Missing enrollment" in msg


# ------------------------------------------------------------------ proof of possession

def _protected_user():
    secret = pyotp.random_base32()
    return secret, _user(mfa_chain_enabled=True, mfa_chain_factors=["google_auth"],
                         mfa_factor_secrets={"google_auth": secret})


def test_disable_mfa_requires_current_code():
    _, user = _protected_user()
    db = _db_returning(user)
    payload = mfa_router.MFAChainSettingsUpdate(enabled=False, mode="fixed", factors=[])
    with pytest.raises(HTTPException) as exc:
        _run(mfa_router.update_mfa_chain_settings(payload, db, user))
    assert exc.value.status_code == 403
    assert user.mfa_chain_enabled is True
    db.commit.assert_not_called()


def test_disable_mfa_with_wrong_code_rejected():
    _, user = _protected_user()
    payload = mfa_router.MFAChainSettingsUpdate(enabled=False, factors=[], current_code="000000")
    with pytest.raises(HTTPException) as exc:
        _run(mfa_router.update_mfa_chain_settings(payload, _db_returning(user), user))
    assert exc.value.status_code == 403
    assert user.mfa_chain_enabled is True


def test_disable_mfa_with_valid_code_succeeds():
    secret, user = _protected_user()
    payload = mfa_router.MFAChainSettingsUpdate(enabled=False, factors=[], current_code=_code(secret))
    result = _run(mfa_router.update_mfa_chain_settings(payload, _db_returning(user), user))
    assert result["enabled"] is False


def test_unchanged_settings_save_needs_no_code():
    _, user = _protected_user()
    payload = mfa_router.MFAChainSettingsUpdate(enabled=True, mode="fixed", factors=["google_auth"])
    result = _run(mfa_router.update_mfa_chain_settings(payload, _db_returning(user), user))
    assert result["enabled"] is True


def test_first_time_enable_needs_no_code():
    secret = pyotp.random_base32()
    user = _user(mfa_factor_secrets={"google_auth": secret})
    payload = mfa_router.MFAChainSettingsUpdate(enabled=True, factors=["google_auth"])
    result = _run(mfa_router.update_mfa_chain_settings(payload, _db_returning(user), user))
    assert result["enabled"] is True


def test_reenroll_active_factor_requires_current_code():
    _, user = _protected_user()
    with pytest.raises(HTTPException) as exc:
        _run(mfa_router.enroll_mfa_factor("google_auth", None, _db_returning(user), user))
    assert exc.value.status_code == 403


def test_reenroll_active_factor_with_code_keeps_active_secret_until_verified():
    secret, user = _protected_user()
    db = _db_returning(user)
    out = _run(mfa_router.enroll_mfa_factor(
        "google_auth", mfa_router.MFAEnrollRequest(current_code=_code(secret)), db, user))
    assert user.mfa_factor_secrets["google_auth"] == secret
    assert user.mfa_factor_secrets["google_auth:pending"] == out["secret"]


def test_promote_over_active_factor_requires_current_code():
    secret, user = _protected_user()
    pending = pyotp.random_base32()
    user.mfa_factor_secrets["google_auth:pending"] = pending
    payload = mfa_router.MFAEnrollmentVerifyRequest(user_input=_code(pending))
    with pytest.raises(HTTPException) as exc:
        _run(mfa_router.verify_enrolled_mfa_factor("google_auth", payload, _db_returning(user), user))
    assert exc.value.status_code == 403
    assert user.mfa_factor_secrets["google_auth"] == secret


def test_enrolling_new_factor_needs_no_code():
    _, user = _protected_user()
    out = _run(mfa_router.enroll_mfa_factor("ms_auth", None, _db_returning(user), user))
    assert user.mfa_factor_secrets["ms_auth:pending"] == out["secret"]


# ------------------------------------------------------------------ stale login sessions

def test_promoting_new_secret_voids_in_flight_login_sessions():
    old_secret = pyotp.random_base32()
    _, sid = _start_session(old_secret)
    user = _user(id=42, mfa_factor_secrets={"ms_auth:pending": pyotp.random_base32()})
    payload = mfa_router.MFAEnrollmentVerifyRequest(user_input=_code(user.mfa_factor_secrets["ms_auth:pending"]))
    _run(mfa_router.verify_enrolled_mfa_factor("ms_auth", payload, _db_returning(user), user))
    assert _session(sid) is None


def test_settings_change_voids_in_flight_login_sessions():
    secret, user = _protected_user()
    _, sid = _start_session(secret)
    payload = mfa_router.MFAChainSettingsUpdate(enabled=False, factors=[], current_code=_code(secret))
    _run(mfa_router.update_mfa_chain_settings(payload, _db_returning(user), user))
    assert _session(sid) is None
