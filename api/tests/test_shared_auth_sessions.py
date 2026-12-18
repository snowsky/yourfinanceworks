"""Login MFA and device-code sessions must work across API workers (shared Redis store),
plus the atomic Redis rate-limit window.

A fake Redis stands in for the shared server; the per-process fallback store stays empty,
so each step behaves as if it ran on a different worker. Runnable with ``--noconftest``.
"""

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyotp
import pytest
from fastapi import HTTPException

mfa_utils = pytest.importorskip("commercial.mfa_chain.utils")
device = pytest.importorskip("core.routers.auth.device")
from core.utils import rate_limiter, shared_state  # noqa: E402


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.exp = {}
        self._mutex = threading.Lock()  # SET NX must be atomic, as in Redis

    def _alive(self, k):
        if k in self.exp and self.exp[k] <= time.time():
            self.data.pop(k, None)
            self.exp.pop(k, None)
        return k in self.data

    def set(self, k, v, ex=None, nx=False):
        with self._mutex:
            if nx and self._alive(k):
                return None
            self.data[k] = str(v)
            if ex:
                self.exp[k] = time.time() + ex
            return True

    def eval(self, script, numkeys, key, token):
        # Only the lock-release script is used: delete if the token still matches.
        with self._mutex:
            if self.get(key) == token:
                self.delete(key)
                return 1
            return 0

    def get(self, k):
        return self.data.get(k) if self._alive(k) else None

    def getdel(self, k):
        v = self.get(k)
        self.data.pop(k, None)
        self.exp.pop(k, None)
        return v

    def delete(self, *ks):
        for k in ks:
            self.data.pop(k, None)
            self.exp.pop(k, None)

    def ttl(self, k):
        if not self._alive(k):
            return -2
        return int(self.exp[k] - time.time()) if k in self.exp else -1

    def incr(self, k):
        self.data[k] = str(int(self.get(k) or 0) + 1)
        return int(self.data[k])

    def sadd(self, k, *vals):
        s = self.data.setdefault(k, set())
        s.update(vals)

    def smembers(self, k):
        return set(self.data.get(k, set())) if self._alive(k) else set()

    def expire(self, k, ttl):
        if k in self.data:
            self.exp[k] = time.time() + ttl

    def pipeline(self):
        redis = self

        class _Pipe:
            def __init__(self):
                self.calls = []

            def __getattr__(self, name):
                def queue(*a, **kw):
                    self.calls.append((name, a, kw))
                    return self
                return queue

            def execute(self):
                return [getattr(redis, n)(*a, **kw) for n, a, kw in self.calls]

        return _Pipe()


@pytest.fixture
def fake_redis(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(shared_state, "_redis", lambda: r)
    shared_state._memory.clear()
    shared_state._memory_index.clear()
    yield r
    assert not shared_state._memory, "state leaked into the per-process store"


def _code(secret):
    return pyotp.TOTP(secret).now()


def _user(factors, secrets, mode="fixed", uid=42):
    return SimpleNamespace(id=uid, email="u@example.com", tenant_id=1, is_active=True,
                           mfa_chain_enabled=True, mfa_chain_mode=mode,
                           mfa_chain_factors=factors, mfa_factor_secrets=secrets)


# ------------------------------------------------------------------ MFA login sessions

def test_mfa_session_started_on_one_worker_verifies_on_another(fake_redis):
    g, m = pyotp.random_base32(), pyotp.random_base32()
    user = _user(["google_auth", "ms_auth"], {"google_auth": g, "ms_auth": m})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]

    step1 = mfa_utils.verify_mfa_step(sid, "google_auth", _code(g), user)
    assert step1["success"] and not step1["is_complete"] and step1["next_factor_id"] == "ms_auth"
    assert mfa_utils.get_session_prompt(sid)["current_factor_id"] == "ms_auth"

    done = mfa_utils.verify_mfa_step(sid, "ms_auth", _code(m), user)
    assert done["is_complete"] and done["user_id"] == 42
    with pytest.raises(KeyError):  # consumed
        mfa_utils.get_session_user_id(sid)


def test_session_state_holds_no_totp_secrets(fake_redis):
    secret = pyotp.random_base32()
    sid = mfa_utils.maybe_start_mfa_session(_user(["google_auth"], {"google_auth": secret}))["session_id"]
    raw = fake_redis.data[f"ss:{mfa_utils.MFA_SESSION_NAMESPACE}:{sid}"]
    assert secret not in raw


def test_out_of_order_factor_is_rejected(fake_redis):
    user = _user(["google_auth", "ms_auth"], {"google_auth": pyotp.random_base32(), "ms_auth": pyotp.random_base32()})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]
    with pytest.raises(ValueError):
        mfa_utils.verify_mfa_step(sid, "ms_auth", "123456", user)


def test_failure_resets_chain_and_counts_across_workers(fake_redis):
    g, m = pyotp.random_base32(), pyotp.random_base32()
    user = _user(["google_auth", "ms_auth"], {"google_auth": g, "ms_auth": m})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]
    mfa_utils.verify_mfa_step(sid, "google_auth", _code(g), user)
    res = mfa_utils.verify_mfa_step(sid, "ms_auth", "000000", user)
    assert res["reset"] and res["next_factor_id"] == "google_auth"
    for _ in range(mfa_utils.MAX_SESSION_FAILURES - 2):
        mfa_utils.verify_mfa_step(sid, "google_auth", "000000", user)
    with pytest.raises(mfa_utils.MFASessionLocked):
        mfa_utils.verify_mfa_step(sid, "google_auth", "000000", user)


def test_changed_secret_invalidates_session(fake_redis):
    user = _user(["google_auth"], {"google_auth": pyotp.random_base32()})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]
    user.mfa_factor_secrets = {}
    with pytest.raises(KeyError):
        mfa_utils.verify_mfa_step(sid, "google_auth", "123456", user)


def test_session_is_bound_to_its_user(fake_redis):
    secret = pyotp.random_base32()
    sid = mfa_utils.maybe_start_mfa_session(_user(["google_auth"], {"google_auth": secret}))["session_id"]
    other = _user(["google_auth"], {"google_auth": secret}, uid=99)
    with pytest.raises(KeyError):
        mfa_utils.verify_mfa_step(sid, "google_auth", _code(secret), other)


def test_progress_does_not_extend_session_lifetime(fake_redis):
    g, m = pyotp.random_base32(), pyotp.random_base32()
    user = _user(["google_auth", "ms_auth"], {"google_auth": g, "ms_auth": m})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]
    key = f"ss:{mfa_utils.MFA_SESSION_NAMESPACE}:{sid}"
    fake_redis.exp[key] -= 300  # pretend 5 minutes passed
    state = shared_state.get(mfa_utils.MFA_SESSION_NAMESPACE, sid)
    state["created_at"] -= 300
    shared_state.put(mfa_utils.MFA_SESSION_NAMESPACE, sid, state, fake_redis.ttl(key))
    mfa_utils.verify_mfa_step(sid, "google_auth", _code(g), user)
    assert fake_redis.ttl(key) <= mfa_utils.MFA_SESSION_TTL_SECONDS - 300


def test_clear_sessions_for_user_works_across_workers(fake_redis):
    user = _user(["google_auth"], {"google_auth": pyotp.random_base32()})
    sids = [mfa_utils.maybe_start_mfa_session(user)["session_id"] for _ in range(3)]
    mfa_utils.clear_mfa_sessions_for_user(42)
    for sid in sids:
        with pytest.raises(KeyError):
            mfa_utils.get_session_user_id(sid)


def test_owner_index_never_outlived_by_a_session(fake_redis):
    user = _user(["google_auth"], {"google_auth": pyotp.random_base32()})
    old = mfa_utils.maybe_start_mfa_session(user)["session_id"]
    new = mfa_utils.maybe_start_mfa_session(user)["session_id"]
    # The older session saves progress with little lifetime left...
    shared_state.put(mfa_utils.MFA_SESSION_NAMESPACE, old,
                     shared_state.get(mfa_utils.MFA_SESSION_NAMESPACE, old), 5, owner="42")
    idx = f"ss:{mfa_utils.MFA_SESSION_NAMESPACE}:owner:42"
    new_key = f"ss:{mfa_utils.MFA_SESSION_NAMESPACE}:{new}"
    # ...but the index still lives at least as long as the newer session.
    assert fake_redis.ttl(idx) >= fake_redis.ttl(new_key)
    mfa_utils.clear_mfa_sessions_for_user(42)
    with pytest.raises(KeyError):
        mfa_utils.get_session_user_id(new)


# ------------------------------------------------------------------ device-code sessions

def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())


class _FormRequest:
    def __init__(self, form):
        self._form = form

    async def form(self):
        return self._form


def test_device_login_across_workers_and_single_use_token(fake_redis, monkeypatch):
    user = SimpleNamespace(id=7, email="cli@example.com", tenant_id=3, is_active=True)
    tenant = SimpleNamespace(is_active=True, is_enabled=True)
    monkeypatch.setattr(device, "_current_browser_user", lambda request, db: user)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = lambda: tenant
    start_req = SimpleNamespace(base_url="http://api/", url=None)
    started = _run(device.start_device_login(start_req))

    # Token is pending before approval.
    with pytest.raises(HTTPException) as exc:
        _run(device.exchange_device_token(device.DeviceTokenRequest(device_code=started["device_code"]), db))
    assert exc.value.status_code == 428

    page = _run(device.verify_device_login(SimpleNamespace(), started["user_code"], db))
    nonce = page.body.decode().split('name="csrf_token" value="')[1].split('"')[0]
    _run(device.approve_device_login(_FormRequest({"user_code": started["user_code"], "csrf_token": nonce}), db))

    db.query.return_value.filter.return_value.first.side_effect = [user, tenant]
    token = _run(device.exchange_device_token(device.DeviceTokenRequest(device_code=started["device_code"]), db))
    assert token["access_token"]

    with pytest.raises(HTTPException) as exc:  # second poll (any worker) gets nothing
        _run(device.exchange_device_token(device.DeviceTokenRequest(device_code=started["device_code"]), db))
    assert exc.value.status_code == 400


def test_device_approval_requires_matching_nonce(fake_redis, monkeypatch):
    user = SimpleNamespace(id=7, email="cli@example.com", tenant_id=3, is_active=True)
    monkeypatch.setattr(device, "_current_browser_user", lambda request, db: user)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(is_active=True, is_enabled=True)
    started = _run(device.start_device_login(SimpleNamespace(base_url="http://api/", url=None)))
    _run(device.verify_device_login(SimpleNamespace(), started["user_code"], db))
    with pytest.raises(HTTPException) as exc:
        _run(device.approve_device_login(_FormRequest({"user_code": started["user_code"], "csrf_token": "x"}), db))
    assert exc.value.status_code == 403


def _approved_device(monkeypatch):
    user = SimpleNamespace(id=7, email="cli@example.com", tenant_id=3, is_active=True)
    tenant = SimpleNamespace(is_active=True, is_enabled=True)
    monkeypatch.setattr(device, "_current_browser_user", lambda request, db: user)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = lambda: tenant
    started = _run(device.start_device_login(SimpleNamespace(base_url="http://api/", url=None)))
    page = _run(device.verify_device_login(SimpleNamespace(), started["user_code"], db))
    nonce = page.body.decode().split('name="csrf_token" value="')[1].split('"')[0]
    _run(device.approve_device_login(_FormRequest({"user_code": started["user_code"], "csrf_token": nonce}), db))
    return started, db, user, tenant


def test_stale_browser_update_cannot_restore_a_consumed_session(fake_redis, monkeypatch):
    started, db, user, tenant = _approved_device(monkeypatch)
    code = started["device_code"]
    db.query.return_value.filter.return_value.first.side_effect = [user, tenant]
    assert _run(device.exchange_device_token(device.DeviceTokenRequest(device_code=code), db))["access_token"]

    # A browser request that read the session before the exchange saves afterwards.
    assert device._update_session(code, lambda s: s.update(approval_nonce="late")) is None
    assert shared_state.get(device._NS, code) is None
    with pytest.raises(HTTPException) as exc:
        _run(device.exchange_device_token(device.DeviceTokenRequest(device_code=code), db))
    assert exc.value.status_code == 400


def test_reopening_an_approved_device_page_changes_nothing(fake_redis, monkeypatch):
    started, db, _user_, _tenant = _approved_device(monkeypatch)
    before = shared_state.get(device._NS, started["device_code"])
    page = _run(device.verify_device_login(SimpleNamespace(), started["user_code"], db))
    assert page.status_code == 409 and b"already approved" in page.body
    assert shared_state.get(device._NS, started["device_code"]) == before


# ------------------------------------------------------------------ rate limiter window

def test_redis_rate_limit_window_always_has_expiry(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(rate_limiter, "_get_redis", lambda: r)
    results = [rate_limiter.record_and_check("login:a@b.co", 2, 60) for _ in range(3)]
    assert results == [False, False, True]
    assert 0 < r.ttl("rl:login:a@b.co") <= 60


# ------------------------------------------------------------------ concurrent checks

def _run_together(n, fn):
    barrier = threading.Barrier(n)
    out = []

    def worker():
        barrier.wait()
        try:
            out.append(("ok", fn()))
        except Exception as exc:  # collect for assertions
            out.append(("err", exc))

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    return out


def test_simultaneous_wrong_codes_are_all_counted(fake_redis, monkeypatch):
    secret = pyotp.random_base32()
    user = _user(["google_auth"], {"google_auth": secret})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]

    def slow_wrong(*_a):
        time.sleep(0.03)  # widen the read-modify-write window
        return False

    monkeypatch.setattr(mfa_utils, "_totp_matches", slow_wrong)
    results = _run_together(8, lambda: mfa_utils.verify_mfa_step(sid, "google_auth", "000000", user))

    resets = [r for kind, r in results if kind == "ok"]
    locked = [e for kind, e in results if kind == "err" and isinstance(e, mfa_utils.MFASessionLocked)]
    gone = [e for kind, e in results if kind == "err" and isinstance(e, KeyError)]
    # Exactly MAX_SESSION_FAILURES guesses are judged; the rest find the session gone.
    assert len(resets) == mfa_utils.MAX_SESSION_FAILURES - 1
    assert len(locked) == 1
    assert len(gone) == 8 - mfa_utils.MAX_SESSION_FAILURES


def test_only_one_simultaneous_final_step_completes(fake_redis, monkeypatch):
    secret = pyotp.random_base32()
    user = _user(["google_auth"], {"google_auth": secret})
    sid = mfa_utils.maybe_start_mfa_session(user)["session_id"]

    def slow_right(*_a):
        time.sleep(0.03)
        return True

    monkeypatch.setattr(mfa_utils, "_totp_matches", slow_right)
    results = _run_together(4, lambda: mfa_utils.verify_mfa_step(sid, "google_auth", "123456", user))
    completed = [r for kind, r in results if kind == "ok" and r.get("is_complete")]
    assert len(completed) == 1
    assert all(isinstance(e, KeyError) for kind, e in results if kind == "err")


def test_lock_is_released_and_reusable(fake_redis):
    with shared_state.locked("ns", "k"):
        assert any(k.startswith("ss:ns:lock:") for k in fake_redis.data)
    assert not any(k.startswith("ss:ns:lock:") for k in fake_redis.data)
    with shared_state.locked("ns", "k"):
        pass


def test_busy_lock_times_out(fake_redis):
    with shared_state.locked("ns", "k"):
        with pytest.raises(shared_state.StateBusy):
            with shared_state.locked("ns", "k", wait_seconds=0.05):
                pass


def test_in_process_lock_serializes_without_redis(monkeypatch):
    monkeypatch.setattr(shared_state, "_redis", lambda: None)
    with shared_state.locked("ns", "k"):
        with pytest.raises(shared_state.StateBusy):
            with shared_state.locked("ns", "k", wait_seconds=0.05):
                pass
