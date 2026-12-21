"""Client portal login links and sessions, share-link reading, and the failed-only limiter helpers."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.routers.client_portal as portal
import core.routers.share_tokens as st
import core.services.client_portal_auth as auth
from core.models.models import ClientLoginToken, Tenant
from core.utils import rate_limiter


@pytest.fixture
def master():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in (Tenant.__table__, ClientLoginToken.__table__):
        table.create(engine)
    session = sessionmaker(bind=engine)()
    session.add(Tenant(id=1, name="Org", is_active=True, is_enabled=True))
    session.commit()
    yield session
    session.close()


# ------------------------------------------------------------------ login links

def test_only_a_hash_of_the_login_token_is_stored(master):
    record, raw = auth.create_login_token(master, 1, 9)
    assert raw and record.token != raw
    assert record.token == hashlib.sha256(raw.encode()).hexdigest()


def test_the_emailed_token_logs_in_once(master):
    _, raw = auth.create_login_token(master, 1, 9)
    first = auth.consume_login_token(master, raw)
    assert first.client_id == 9 and first.is_used is True and first.used_at is not None
    with pytest.raises(HTTPException) as exc:
        auth.consume_login_token(master, raw)
    assert exc.value.status_code == 400 and "already been used" in exc.value.detail


def test_a_copy_of_the_table_cannot_be_used_to_log_in(master):
    record, _ = auth.create_login_token(master, 1, 9)
    with pytest.raises(HTTPException) as exc:
        auth.consume_login_token(master, record.token)  # the stored hash is not a valid link
    assert exc.value.status_code == 400


def test_an_expired_link_says_so_and_is_not_consumed(master):
    record, raw = auth.create_login_token(master, 1, 9)
    record.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    master.commit()
    with pytest.raises(HTTPException) as exc:
        auth.consume_login_token(master, raw)
    assert exc.value.status_code == 400 and "expired" in exc.value.detail
    assert master.query(ClientLoginToken).one().is_used is False


@pytest.mark.parametrize("raw", ["", "nope", "x" * 200])
def test_unknown_links_are_invalid(master, raw):
    with pytest.raises(HTTPException) as exc:
        auth.consume_login_token(master, raw)
    assert exc.value.status_code == 400 and "invalid" in exc.value.detail


# ------------------------------------------------------------------ portal sessions

class _Q:
    def __init__(self, value):
        self.value = value

    def filter(self, *a, **k):
        return self

    def first(self):
        return self.value


def _session(monkeypatch, feature_on: bool):
    tenant = SimpleNamespace(is_active=True, is_enabled=True, archived_at=None)
    client = SimpleNamespace(id=4)
    closed = []
    tenant_db = SimpleNamespace(query=lambda *a: _Q(client), close=lambda: closed.append(1))
    monkeypatch.setattr(auth, "set_tenant_context", lambda _t: None)
    monkeypatch.setattr(auth, "clear_tenant_context", lambda: None)
    monkeypatch.setattr(auth.tenant_db_manager, "get_tenant_session", lambda _t: (lambda: tenant_db))

    def gate(name, db):
        if not feature_on:
            raise HTTPException(status_code=403, detail="feature off")

    monkeypatch.setattr(auth, "check_feature", gate)
    token = auth.mint_client_session_token(4, 1, "hash")
    gen = auth.get_current_client(authorization=f"Bearer {token}", master_db=SimpleNamespace(query=lambda *a: _Q(tenant)))
    return gen, closed


def test_a_portal_session_works_while_the_feature_is_on(monkeypatch):
    gen, _ = _session(monkeypatch, feature_on=True)
    ctx = next(gen)
    assert ctx.client.id == 4 and ctx.tenant_id == 1


def test_a_portal_session_stops_when_the_feature_is_switched_off(monkeypatch):
    gen, closed = _session(monkeypatch, feature_on=False)
    with pytest.raises(HTTPException) as exc:
        next(gen)
    assert exc.value.status_code == 401
    assert closed == [1]  # the tenant session is still closed


@pytest.mark.parametrize("gate_status", [402, 403])
def test_a_feature_that_is_off_logs_the_client_out(monkeypatch, gate_status):
    gen, _ = _session(monkeypatch, feature_on=True)
    monkeypatch.setattr(auth, "check_feature", lambda *a, **k: (_ for _ in ()).throw(HTTPException(status_code=gate_status, detail="off")))
    with pytest.raises(HTTPException) as exc:
        next(gen)
    assert exc.value.status_code == 401


def test_a_licence_check_outage_is_a_service_error_not_a_logout(monkeypatch):
    gen, closed = _session(monkeypatch, feature_on=True)
    monkeypatch.setattr(auth, "check_feature", lambda *a, **k: (_ for _ in ()).throw(HTTPException(status_code=503, detail="LICENSE_CHECK_UNAVAILABLE")))
    with pytest.raises(HTTPException) as exc:
        next(gen)
    assert exc.value.status_code == 503
    assert closed == [1]


# ------------------------------------------------------------------ request-link

def _request(host="198.51.100.9", forwarded=None):
    headers = {"x-forwarded-for": forwarded} if forwarded else {}
    return SimpleNamespace(client=SimpleNamespace(host=host), headers=headers)


def test_a_spoofed_forwarded_header_does_not_change_the_rate_limit_address():
    assert portal._client_ip(_request(forwarded="203.0.113.77")) == "198.51.100.9"


class _RequestLinkEnv:
    def __init__(self, monkeypatch, client):
        self.sent_inline = []
        self.client = client
        tenant = SimpleNamespace(id=1, name="Org <b>")
        monkeypatch.setattr(portal, "resolve_tenant_by_portal_id", lambda db, pid: tenant)
        monkeypatch.setattr(portal, "record_and_check", lambda *a, **k: False)
        monkeypatch.setattr(portal, "set_tenant_context", lambda _t: None)
        monkeypatch.setattr(portal, "clear_tenant_context", lambda: None)
        monkeypatch.setattr(portal, "check_feature", lambda *a, **k: None)
        monkeypatch.setattr(portal, "backfill_client_email_hashes", lambda *a, **k: None)
        monkeypatch.setattr(portal, "compute_email_hash", lambda email, tid: "h")
        tenant_db = SimpleNamespace(query=lambda *a: _Q(client), close=lambda: None)
        monkeypatch.setattr(portal.tenant_db_manager, "get_tenant_session", lambda _t: (lambda: tenant_db))
        monkeypatch.setattr(portal, "create_login_token", lambda db, t, c: (SimpleNamespace(), "RAWTOKEN"))
        monkeypatch.setattr(portal, "_send_magic_link", lambda *a, **k: self.sent_inline.append(a))

    def call(self, email="a@example.com"):
        tasks = BackgroundTasks()
        out = portal.request_login_link(
            portal_public_id="pid", body=portal.RequestLinkBody(email=email),
            request=_request(), background_tasks=tasks, master_db=SimpleNamespace(),
        )
        return out, tasks


def test_a_matching_address_gets_its_email_after_the_response(monkeypatch):
    env = _RequestLinkEnv(monkeypatch, client=SimpleNamespace(id=4))
    out, tasks = env.call()
    assert out == portal._GENERIC_LINK_RESPONSE
    assert env.sent_inline == []  # nothing is sent while the request is open
    assert [t.func for t in tasks.tasks] == [portal._deliver_login_link]
    assert tasks.tasks[0].args == (1, "Org <b>", "a@example.com", "RAWTOKEN")


def test_an_unknown_address_gets_the_same_answer_and_no_email(monkeypatch):
    env = _RequestLinkEnv(monkeypatch, client=None)
    out, tasks = env.call("nobody@example.com")
    assert out == portal._GENERIC_LINK_RESPONSE
    assert tasks.tasks == []


def test_background_delivery_uses_its_own_session_and_closes_it(monkeypatch):
    sent, closed = [], []
    tenant_db = SimpleNamespace(close=lambda: closed.append(1))
    monkeypatch.setattr(portal, "set_tenant_context", lambda _t: None)
    monkeypatch.setattr(portal, "clear_tenant_context", lambda: None)
    monkeypatch.setattr(portal.tenant_db_manager, "get_tenant_session", lambda _t: (lambda: tenant_db))
    monkeypatch.setattr(portal, "_send_magic_link", lambda db, tenant, email, raw: sent.append((tenant.id, tenant.name, email, raw)))
    portal._deliver_login_link(1, "Org", "a@example.com", "RAW")
    assert sent == [(1, "Org", "a@example.com", "RAW")] and closed == [1]


def test_background_delivery_never_raises(monkeypatch):
    monkeypatch.setattr(portal, "set_tenant_context", lambda _t: None)
    monkeypatch.setattr(portal, "clear_tenant_context", lambda: None)

    def boom(_t):
        raise RuntimeError("db down")

    monkeypatch.setattr(portal.tenant_db_manager, "get_tenant_session", boom)
    portal._deliver_login_link(1, "Org", "a@example.com", "RAW")  # must not raise


# ------------------------------------------------------------------ reading share links

def _share():
    return SimpleNamespace(
        token="T0KEN", record_type="invoice", record_id=3, created_at=datetime.now(timezone.utc),
        expires_at=None, is_active=True, access_type="public", security_question=None,
        max_access_count=None, access_count=0,
    )


def _read(role, superuser=False):
    master_db = SimpleNamespace(query=lambda *a: _Q(_share()))
    user = SimpleNamespace(id=7, role=role, is_superuser=superuser, tenant_id=1, email="u@example.com")
    return st.get_share_token(record_type="invoice", record_id=3, current_user=user, master_db=master_db)


@pytest.mark.parametrize("role", ["admin", "user"])
def test_people_who_can_share_can_read_the_link(role):
    assert _read(role).token == "T0KEN"


def test_viewers_cannot_read_share_links():
    assert _read("viewer") is None


def test_superusers_can_read_share_links():
    assert _read("viewer", superuser=True).token == "T0KEN"


# ------------------------------------------------------------------ reserve-then-refund limiter helper

@pytest.fixture
def limiter(monkeypatch):
    rate_limiter._in_memory_store.clear()
    monkeypatch.setattr(rate_limiter, "_get_redis", lambda: None)
    yield rate_limiter
    rate_limiter._in_memory_store.clear()


def test_a_released_attempt_does_not_count(limiter):
    for _ in range(3):
        assert limiter.record_and_check("k", 3, 60) is False
        limiter.release_attempt("k")
    # nothing is left reserved, so three more still fit
    assert [limiter.record_and_check("k", 3, 60) for _ in range(4)] == [False, False, False, True]


def test_releasing_an_unknown_key_is_harmless(limiter):
    limiter.release_attempt("never-used")
    assert limiter.record_and_check("never-used", 1, 60) is False


class _FakeRedis:
    def __init__(self):
        self.calls = []

    def eval(self, script, numkeys, *keys):
        self.calls.append((script, numkeys, keys))


def test_the_redis_refund_is_one_atomic_script_that_never_recreates_a_key(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(rate_limiter, "_get_redis", lambda: fake)
    rate_limiter.release_attempt("share_fail:1:x")
    (script, numkeys, keys), = fake.calls
    assert numkeys == 1 and keys == ("rl:share_fail:1:x",)
    assert "EXISTS" in script and "KEEPTTL" in script and script.index("EXISTS") < script.index("DECR")


def test_keys_are_independent(limiter):
    for _ in range(4):
        limiter.record_and_check("a", 3, 60)
    assert limiter.record_and_check("a", 3, 60) is True
    assert limiter.record_and_check("b", 3, 60) is False
