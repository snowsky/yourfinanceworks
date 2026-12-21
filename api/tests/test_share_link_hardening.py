"""Public share-link hardening: throttling, one-time links, disabled orgs, audit refs."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.routers.share_tokens as st
from core.models.models import MasterUser, ShareToken, Tenant
from core.schemas.share_token import PublicClientView, ShareTokenAccessRequest
from core.utils import rate_limiter
from core.utils.auth import get_password_hash


@pytest.fixture
def master_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Tenant.__table__, MasterUser.__table__, ShareToken.__table__):
        table.create(engine)
    return sessionmaker(bind=engine)


@pytest.fixture
def env(master_factory, monkeypatch):
    rate_limiter._in_memory_store.clear()
    monkeypatch.setattr(rate_limiter, "_get_redis", lambda: None)
    monkeypatch.setattr(st._db_module, "SessionLocal", master_factory)

    tenant_db = MagicMock()
    manager = MagicMock()
    manager.get_tenant_session.return_value = lambda: tenant_db
    monkeypatch.setattr(
        "core.services.tenant_database_manager.tenant_db_manager", manager
    )
    monkeypatch.setattr(st, "set_tenant_context", lambda _tid: None)
    monkeypatch.setattr(st, "clear_tenant_context", lambda: None)
    monkeypatch.setattr(
        st,
        "_fetch_public_record",
        lambda _db, _t, rid: PublicClientView(id=rid, name="Acme", company=None, created_at=datetime.now(timezone.utc)),
    )

    db = master_factory()
    db.add(Tenant(id=1, name="Org", is_active=True, is_enabled=True))
    db.commit()
    db.close()
    yield SimpleNamespace(factory=master_factory, tenant_db=tenant_db)
    rate_limiter._in_memory_store.clear()


def _make_share(factory, **kw):
    db = factory()
    fields = dict(
        token=kw.pop("token", "tok-" + str(len(kw)) + datetime.now().isoformat()),
        tenant_id=1,
        record_type="client",
        record_id=7,
        is_active=True,
        access_type="public",
        access_count=0,
    )
    fields.update(kw)
    share = ShareToken(**fields)
    db.add(share)
    db.commit()
    token = share.token
    db.close()
    return token


def _request():
    return SimpleNamespace(client=SimpleNamespace(host="198.51.100.9"), headers={})


def _call(token, payload=None):
    return st._get_shared_record_response(token, _request(), payload)


def _status(fn):
    with pytest.raises(HTTPException) as exc:
        fn()
    return exc.value.status_code


def test_public_link_returns_record_and_counts_view(env):
    token = _make_share(env.factory, token="pub")
    assert _call(token).id == 7
    db = env.factory()
    assert db.query(ShareToken).filter_by(token=token).one().access_count == 1


def test_one_time_link_works_once(env):
    token = _make_share(env.factory, token="once", max_access_count=1)
    _call(token, ShareTokenAccessRequest())  # the recipient confirms
    assert _status(lambda: _call(token, ShareTokenAccessRequest())) == 410
    assert _status(lambda: _call(token)) == 410


def test_a_prefetch_does_not_use_up_a_one_time_link(env):
    """Mail scanners and link previews send a plain GET; the recipient must still get the link."""
    token = _make_share(env.factory, token="scan", max_access_count=1)
    for _ in range(3):
        with pytest.raises(HTTPException) as exc:
            _call(token)  # the prefetch
        assert exc.value.status_code == 401
        assert exc.value.detail["code"] == "share_confirm_required"
    db = env.factory()
    assert db.query(ShareToken).filter_by(token=token).one().access_count == 0
    assert _call(token, ShareTokenAccessRequest()).id == 7  # the recipient's click
    db = env.factory()
    assert db.query(ShareToken).filter_by(token=token).one().access_count == 1


def test_consume_access_is_conditional_update(env):
    """A stale in-memory share (count read before a concurrent view) is still refused."""
    token = _make_share(env.factory, token="race", max_access_count=1)
    db = env.factory()
    stale = db.query(ShareToken).filter_by(token=token).one()
    other = env.factory()
    assert st._consume_access(other, other.query(ShareToken).filter_by(token=token).one())
    assert stale.access_count == 0  # this session still sees the old count
    assert st._consume_access(db, stale) is False


def test_disabled_tenant_link_is_not_found(env):
    db = env.factory()
    db.query(Tenant).filter_by(id=1).update({"is_enabled": False})
    db.commit()
    token = _make_share(env.factory, token="off")
    assert _status(lambda: _call(token)) == 404


def test_inactive_tenant_link_is_not_found(env):
    db = env.factory()
    db.query(Tenant).filter_by(id=1).update({"is_active": False})
    db.commit()
    token = _make_share(env.factory, token="inactive")
    assert _status(lambda: _call(token)) == 404


def test_expired_link_writes_no_audit_row(env):
    token = _make_share(
        env.factory, token="old", expires_at=datetime.now(timezone.utc) - timedelta(hours=1)
    )
    assert _status(lambda: _call(token)) == 410
    env.tenant_db.add.assert_not_called()


def test_password_guessing_is_throttled_per_link(env):
    token = _make_share(
        env.factory,
        token="pw",
        access_type="password",
        password_hash=get_password_hash("right-pass"),
    )
    wrong = ShareTokenAccessRequest(password="nope")
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS):
        assert _status(lambda: _call(token, wrong)) == 403
    # Even the correct password is refused once the link is throttled.
    with pytest.raises(HTTPException) as exc:
        _call(token, ShareTokenAccessRequest(password="right-pass"))
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == str(st.SHARE_ACCESS_WINDOW_SECONDS)


def test_question_link_throttled_and_other_links_unaffected(env):
    q = _make_share(
        env.factory,
        token="q",
        access_type="question",
        security_question="Pet?",
        security_answer_hash=get_password_hash("rex"),
    )
    other = _make_share(
        env.factory,
        token="q2",
        access_type="question",
        security_question="Pet?",
        security_answer_hash=get_password_hash("rex"),
    )
    wrong = ShareTokenAccessRequest(security_answer="cat")
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS):
        _status(lambda: _call(q, wrong))
    assert _status(lambda: _call(q, wrong)) == 429
    assert _call(other, ShareTokenAccessRequest(security_answer="Rex ")).id == 7


def test_protected_link_without_payload_is_not_throttled_or_counted(env):
    token = _make_share(
        env.factory, token="pw2", access_type="password", password_hash=get_password_hash("x")
    )
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS + 3):
        assert _status(lambda: _call(token)) == 401
    db = env.factory()
    assert db.query(ShareToken).filter_by(token=token).one().access_count == 0


def test_access_audit_row_has_token_ref_not_token(env):
    token = _make_share(env.factory, token="secret-token-value")
    _call(token)
    row = env.tenant_db.add.call_args[0][0]
    assert row.action == "SHARE_TOKEN_ACCESSED"
    assert "token" not in row.details
    assert row.details["token_ref"] == st._token_ref(token)
    assert token not in str(row.details)


def test_token_ref_is_short_and_stable():
    assert st._token_ref("abc") == st._token_ref("abc")
    assert len(st._token_ref("abc")) == 12
    assert st._token_ref("abc") != st._token_ref("abd")


# --- wrong answers only, per caller, plus a per-link brake -------------------

def _call_from(host, token, payload=None):
    request = SimpleNamespace(client=SimpleNamespace(host=host), headers={})
    return st._get_shared_record_response(token, request, payload)


def test_correct_answers_never_use_up_the_allowance(env):
    token = _make_share(
        env.factory, token="pw-ok", access_type="password", password_hash=get_password_hash("right-pass")
    )
    right = ShareTokenAccessRequest(password="right-pass")
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS * 3):
        assert _call(token, right).id == 7


def test_one_callers_wrong_guesses_do_not_lock_out_the_recipient(env):
    token = _make_share(
        env.factory, token="pw-ip", access_type="password", password_hash=get_password_hash("right-pass")
    )
    wrong = ShareTokenAccessRequest(password="nope")
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS):
        assert _status(lambda: _call_from("203.0.113.5", token, wrong)) == 403
    assert _status(lambda: _call_from("203.0.113.5", token, wrong)) == 429
    # the recipient, from another address, still gets in
    assert _call_from("198.51.100.20", token, ShareTokenAccessRequest(password="right-pass")).id == 7


def test_guessing_spread_over_many_addresses_hits_the_link_wide_brake(env, monkeypatch):
    monkeypatch.setattr(st, "SHARE_ACCESS_LINK_MAX_FAILURES", 4)
    token = _make_share(
        env.factory, token="pw-wide", access_type="password", password_hash=get_password_hash("right-pass")
    )
    wrong = ShareTokenAccessRequest(password="nope")
    for i in range(4):
        assert _status(lambda: _call_from(f"203.0.113.{i + 1}", token, wrong)) == 403
    assert _status(lambda: _call_from("203.0.113.99", token, wrong)) == 429
    assert _status(lambda: _call_from("198.51.100.20", token, ShareTokenAccessRequest(password="right-pass"))) == 429


def test_a_wrong_password_is_still_a_403_before_the_limit(env):
    token = _make_share(
        env.factory, token="pw-403", access_type="password", password_hash=get_password_hash("right-pass")
    )
    assert _status(lambda: _call(token, ShareTokenAccessRequest(password="nope"))) == 403


def test_the_attempt_is_reserved_before_the_answer_is_checked(env, monkeypatch):
    """Simultaneous guesses must be counted before verification, not after it."""
    token = _make_share(
        env.factory, token="pw-rsv", access_type="password", password_hash=get_password_hash("right-pass")
    )
    seen = []
    real = st._validate_share_access

    def spy(share, payload):
        seen.append(sum(len(v) for k, v in rate_limiter._in_memory_store.items() if k.startswith("share_fail")))
        return real(share, payload)

    monkeypatch.setattr(st, "_validate_share_access", spy)
    assert _call(token, ShareTokenAccessRequest(password="right-pass")).id == 7
    assert seen == [3]  # reserved on the caller, link and day keys while checking
    # ... and a right answer gives all of them back
    assert sum(len(v) for k, v in rate_limiter._in_memory_store.items() if k.startswith("share_fail")) == 0


def test_a_wrong_answer_keeps_its_strike(env):
    token = _make_share(
        env.factory, token="pw-strike", access_type="password", password_hash=get_password_hash("right-pass")
    )
    assert _status(lambda: _call(token, ShareTokenAccessRequest(password="nope"))) == 403
    assert sum(len(v) for k, v in rate_limiter._in_memory_store.items() if k.startswith("share_fail")) == 3


def test_an_empty_answer_is_not_a_strike(env):
    token = _make_share(
        env.factory, token="pw-empty", access_type="password", password_hash=get_password_hash("right-pass")
    )
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS * 2):
        assert _status(lambda: _call(token, ShareTokenAccessRequest(password=""))) == 401
    assert _call(token, ShareTokenAccessRequest(password="right-pass")).id == 7


def test_the_daily_cap_stops_slow_guessing_across_many_addresses(env, monkeypatch):
    monkeypatch.setattr(st, "SHARE_ACCESS_LINK_MAX_FAILURES", 1000)
    monkeypatch.setattr(st, "SHARE_ACCESS_LINK_DAILY_MAX_FAILURES", 5)
    token = _make_share(
        env.factory, token="pw-day", access_type="password", password_hash=get_password_hash("right-pass")
    )
    wrong = ShareTokenAccessRequest(password="nope")
    for i in range(5):
        assert _status(lambda: _call_from(f"203.0.113.{i + 1}", token, wrong)) == 403
    assert _status(lambda: _call_from("203.0.113.200", token, wrong)) == 429


def test_ipv6_callers_are_grouped_by_their_64():
    assert st._caller_key("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == st._caller_key("2001:db8:1:2:1111:2222:3333:4444")
    assert st._caller_key("2001:db8:1:2::1") != st._caller_key("2001:db8:1:3::1")
    assert st._caller_key("198.51.100.9") == "198.51.100.9"
    assert st._caller_key("unknown") == "unknown"


def test_one_ipv6_prefix_cannot_dodge_the_per_caller_limit(env):
    token = _make_share(
        env.factory, token="pw-v6", access_type="password", password_hash=get_password_hash("right-pass")
    )
    wrong = ShareTokenAccessRequest(password="nope")
    for i in range(st.SHARE_ACCESS_MAX_ATTEMPTS):
        assert _status(lambda: _call_from(f"2001:db8:1:2::{i + 1}", token, wrong)) == 403
    assert _status(lambda: _call_from("2001:db8:1:2:ffff::9", token, wrong)) == 429


def _held():
    return sum(len(v) for k, v in rate_limiter._in_memory_store.items() if k.startswith("share_fail"))


def test_a_server_error_after_reserving_does_not_count_as_a_guess(env, monkeypatch):
    token = _make_share(
        env.factory, token="pw-err", access_type="password", password_hash=get_password_hash("right-pass")
    )

    def boom(*a, **k):
        raise RuntimeError("tenant database unavailable")

    monkeypatch.setattr(st, "set_tenant_context", boom)
    with pytest.raises(RuntimeError):
        _call(token, ShareTokenAccessRequest(password="right-pass"))
    assert _held() == 0


def test_a_used_link_does_not_leave_strikes(env):
    token = _make_share(
        env.factory, token="pw-used", access_type="password", password_hash=get_password_hash("right-pass"),
        max_access_count=1, access_count=1,
    )
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS * 2):
        assert _status(lambda: _call(token, ShareTokenAccessRequest(password="whatever"))) == 410
    assert _held() == 0


def test_the_429_itself_leaves_nothing_reserved_beyond_the_strikes(env):
    token = _make_share(
        env.factory, token="pw-429", access_type="password", password_hash=get_password_hash("right-pass")
    )
    wrong = ShareTokenAccessRequest(password="nope")
    for _ in range(st.SHARE_ACCESS_MAX_ATTEMPTS):
        _status(lambda: _call(token, wrong))
    held = _held()
    for _ in range(5):
        assert _status(lambda: _call(token, wrong)) == 429
    assert _held() == held  # refused attempts are given back, the lock does not grow


def test_ipv4_mapped_ipv6_callers_share_the_ipv4_limit():
    assert st._caller_key("::ffff:198.51.100.9") == "198.51.100.9"

