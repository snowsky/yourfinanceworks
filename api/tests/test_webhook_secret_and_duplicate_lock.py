"""API-client webhook signing secret, failed-delivery logging, and the duplicate-transaction lock."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from core.schemas.api_schemas import APIKeyCreateRequest, APIKeyResponse, APIClientResponse
from core.services import external_api_auth_service as svc
from core.utils import advisory_lock
from core.utils.advisory_lock import LockTimeout, lock_until_commit

ext = pytest.importorskip("commercial.external_transactions.router")
keys = pytest.importorskip("commercial.api_access.router")


def run(coro):
    return asyncio.run(coro)


def _user(role="user"):
    return SimpleNamespace(id=7, role=role, is_superuser=False, email="u@example.com", tenant_id=5)


@pytest.fixture
def gate_open(monkeypatch):
    from core.utils import feature_gate
    monkeypatch.setattr(feature_gate, "check_feature", lambda *a, **k: None)


class _Chain:
    """query().filter()...: every step returns itself; the end of the chain returns canned data."""

    def __init__(self, rows=(), count=0):
        self.rows = list(rows)
        self._count = count
        self.added = []
        self.commits = 0
        self.rollbacks = 0
        self.events = []

    def query(self, *a):
        return self

    def filter(self, *a, **k):
        return self

    def order_by(self, *a):
        return self

    def all(self):
        return list(self.rows)

    def count(self):
        return self._count

    def first(self):
        self.events.append("query")
        return self.rows.pop(0) if self.rows else None

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, obj):
        obj.created_at = datetime.now(timezone.utc)
        obj.updated_at = obj.created_at


# ----------------------------------------------------------------- the signing secret

def test_creating_a_key_returns_the_webhook_secret_once_and_stores_it(gate_open):
    db = _Chain(count=0)
    req = APIKeyCreateRequest(client_name="ci", allowed_document_types=["invoice"], webhook_url="https://hooks.example.test/x")
    resp = run(keys.create_api_key(req, current_user=_user(), db=db, tenant_db=MagicMock()))
    stored = db.added[0]
    assert resp.webhook_secret and resp.webhook_secret.startswith("whsec_")
    assert stored.webhook_secret == resp.webhook_secret
    assert len(resp.webhook_secret) >= 40


def test_each_client_gets_its_own_secret(gate_open):
    secrets_seen = set()
    for _ in range(3):
        db = _Chain(count=0)
        req = APIKeyCreateRequest(client_name="ci", allowed_document_types=["invoice"])
        secrets_seen.add(run(keys.create_api_key(req, current_user=_user(), db=db, tenant_db=MagicMock())).webhook_secret)
    assert len(secrets_seen) == 3


def _client_row(secret="whsec_stored_value", url="https://hooks.example.test/x"):
    return SimpleNamespace(
        id=1, client_id="client_abc", client_name="ci", client_description=None, user_id=7,
        api_key_prefix="ak_", allowed_document_types=["invoice"], max_transaction_amount=None,
        rate_limit_per_minute=120, rate_limit_per_hour=2000, rate_limit_per_day=20000,
        is_active=True, is_sandbox=False, total_requests=0, total_transactions_submitted=0,
        last_used_at=None, created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
        custom_quotas={}, expires_at=None, revoked_at=None, webhook_url=url, webhook_secret=secret,
    )


def test_the_list_says_whether_a_client_is_signed_but_never_returns_the_secret(gate_open):
    db = _Chain(rows=[_client_row(), _client_row(secret=None)])
    out = run(keys.list_api_keys(current_user=_user(), db=db, tenant_db=MagicMock()))
    assert [c.has_webhook_secret for c in out] == [True, False]
    assert out[0].webhook_url == "https://hooks.example.test/x"
    assert "whsec_stored_value" not in out[0].model_dump_json()


def test_the_response_schemas_carry_no_secret_by_default():
    assert APIClientResponse.model_fields["has_webhook_secret"].default is False
    assert APIKeyResponse.model_fields["webhook_secret"].default is None


def test_rotating_gives_a_new_secret_and_replaces_the_old_one(gate_open):
    client = _client_row(secret="whsec_old")
    db = _Chain(rows=[client])
    out = run(keys.rotate_webhook_secret("client_abc", current_user=_user(), db=db, tenant_db=MagicMock()))
    assert out.webhook_secret.startswith("whsec_") and out.webhook_secret != "whsec_old"
    assert client.webhook_secret == out.webhook_secret
    assert db.commits == 1


def test_a_viewer_cannot_rotate_and_a_stranger_gets_not_found(gate_open):
    with pytest.raises(HTTPException) as exc:
        run(keys.rotate_webhook_secret("client_abc", current_user=_user("viewer"), db=_Chain(rows=[_client_row()]), tenant_db=MagicMock()))
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        run(keys.rotate_webhook_secret("client_abc", current_user=_user(), db=_Chain(rows=[]), tenant_db=MagicMock()))
    assert exc.value.status_code == 404


def test_a_revoked_client_cannot_get_a_new_secret(gate_open):
    revoked = _client_row()
    revoked.revoked_at = datetime.now(timezone.utc)
    with pytest.raises(HTTPException):
        run(keys.rotate_webhook_secret("client_abc", current_user=_user(), db=_Chain(rows=[revoked]), tenant_db=MagicMock()))


# ----------------------------------------------------------------- delivery

class _FakeResponse:
    def __init__(self, status):
        self.status_code = status


class _FakeHTTP:
    posts = []
    status = 200

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, content=None, headers=None, extensions=None):
        _FakeHTTP.posts.append({"url": url, "content": content, "headers": headers})
        return _FakeResponse(_FakeHTTP.status)


@pytest.fixture
def delivery(monkeypatch):
    _FakeHTTP.posts = []
    _FakeHTTP.status = 200
    target = SimpleNamespace(httpx_requests=lambda: [("https://203.0.113.9/hook", {"Host": "hooks.example.test"}, {})])

    async def fake_resolve(url):
        return target

    monkeypatch.setattr(svc, "resolve_public_webhook_target", fake_resolve)
    monkeypatch.setattr(svc.httpx, "AsyncClient", _FakeHTTP)
    return svc.ExternalAPIAuthService()


def test_a_webhook_is_signed_with_the_clients_secret(delivery):
    ok = run(delivery.send_webhook_notification(
        "https://hooks.example.test/in?token=abc", "whsec_test_secret", "transaction.created", {"id": 1}))
    assert ok is True
    sent = _FakeHTTP.posts[0]
    expected = hmac.new(b"whsec_test_secret", sent["content"], hashlib.sha256).hexdigest()
    assert sent["headers"]["X-Webhook-Signature"] == f"sha256={expected}"


def test_a_failed_delivery_is_logged_with_event_and_host_only(delivery, caplog):
    _FakeHTTP.status = 500
    with caplog.at_level(logging.WARNING, logger=svc.logger.name):
        ok = run(delivery.send_webhook_notification(
            "https://hooks.example.test/private/path?token=hunter2", "whsec_test_secret", "transaction.created", {"id": 1}))
    assert ok is False
    text = caplog.text
    assert "transaction.created" in text and "hooks.example.test" in text and "500" in text
    assert "hunter2" not in text and "private/path" not in text and "whsec_test_secret" not in text


def test_an_unreachable_receiver_is_logged_too(monkeypatch, caplog):
    async def boom(url):
        raise OSError("name resolution failed")

    monkeypatch.setattr(svc, "resolve_public_webhook_target", boom)
    with caplog.at_level(logging.WARNING, logger=svc.logger.name):
        ok = run(svc.ExternalAPIAuthService().send_webhook_notification(
            "https://hooks.example.test/x", None, "transaction.created", {}))
    assert ok is False
    assert "hooks.example.test" in caplog.text and "OSError" in caplog.text


# ----------------------------------------------------------------- the duplicate lock helper

class _LockDB:
    def __init__(self, dialect="postgresql", raises=None):
        self.statements = []
        self._dialect = dialect
        self._raises = raises

    def get_bind(self):
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    def execute(self, stmt, params=None):
        self.statements.append((str(stmt), params))
        if self._raises and "advisory" in str(stmt):
            raise self._raises


def _op_error(pgcode):
    return OperationalError("SELECT", {}, SimpleNamespace(pgcode=pgcode))


def test_the_lock_waits_inside_the_transaction_with_a_timeout():
    db = _LockDB()
    lock_until_commit(db, 7710203, "client-1:abc", timeout_ms=2500)
    assert "SET LOCAL lock_timeout = 2500" in db.statements[0][0]
    assert "pg_advisory_xact_lock" in db.statements[1][0]
    assert db.statements[1][1]["ns"] == 7710203


def test_the_same_name_gives_the_same_key_and_other_names_differ():
    a, b, c = _LockDB(), _LockDB(), _LockDB()
    lock_until_commit(a, 1, "client-1:abc")
    lock_until_commit(b, 1, "client-1:abc")
    lock_until_commit(c, 1, "client-1:other")
    assert a.statements[1][1] == b.statements[1][1]
    assert a.statements[1][1]["key"] != c.statements[1][1]["key"]


def test_a_database_that_is_not_postgres_has_nothing_to_lock():
    db = _LockDB(dialect="sqlite")
    lock_until_commit(db, 1, "x")
    assert db.statements == []


def test_waiting_too_long_raises_lock_timeout_and_other_errors_pass_through():
    with pytest.raises(LockTimeout):
        lock_until_commit(_LockDB(raises=_op_error("55P03")), 1, "x")
    with pytest.raises(OperationalError):
        lock_until_commit(_LockDB(raises=_op_error("57P01")), 1, "x")


@pytest.mark.skipif(not os.environ.get("DATABASE_URL", "").startswith("postgresql"), reason="needs Postgres")
def test_on_postgres_a_second_request_waits_until_the_first_commits():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine(os.environ["DATABASE_URL"])
    first, second, third = Session(engine), Session(engine), Session(engine)
    try:
        lock_until_commit(first, advisory_lock.EXTERNAL_TRANSACTION_NAMESPACE, "client-9:hash-a")

        # the same transaction waits (and gives up) while the first holds the lock
        with pytest.raises(LockTimeout):
            lock_until_commit(second, advisory_lock.EXTERNAL_TRANSACTION_NAMESPACE, "client-9:hash-a", timeout_ms=300)
        second.rollback()

        # a different transaction is not held up
        lock_until_commit(third, advisory_lock.EXTERNAL_TRANSACTION_NAMESPACE, "client-9:hash-b", timeout_ms=300)
        third.rollback()

        # once the first commits, the same transaction can proceed (and would now find the row)
        first.commit()
        lock_until_commit(second, advisory_lock.EXTERNAL_TRANSACTION_NAMESPACE, "client-9:hash-a", timeout_ms=300)
    finally:
        for s in (first, second, third):
            s.rollback()
            s.close()
        engine.dispose()


# ----------------------------------------------------------------- the create handler

def _ctx():
    from core.services.external_api_auth_service import AuthContext, Permission
    return AuthContext(user_id="1", permissions={Permission.READ, Permission.WRITE}, api_key_id="client_abc",
                       is_authenticated=True, is_sandbox=False, tenant_id=5)


def _handler_inputs():
    from core.schemas.api_schemas import ExternalTransactionCreate
    payload = ExternalTransactionCreate(
        transaction_type="expense", amount=10, currency="USD",
        date="2026-12-01T00:00:00Z", description="lunch", source_system="test-suite")
    return payload, SimpleNamespace(state=SimpleNamespace(auth=_ctx()), client=None)


def _api_client():
    return SimpleNamespace(id=1, tenant_id=5, user_id=7, webhook_url=None, webhook_secret=None,
                           total_transactions_submitted=0, is_active=True)


@pytest.fixture
def handler_env(monkeypatch):
    async def allowed(*a, **k):
        return True, None

    monkeypatch.setattr(ext, "check_feature", lambda *a, **k: None)
    monkeypatch.setattr(ext.auth_service, "check_api_client_permissions", allowed)


def test_the_lock_is_taken_before_looking_for_an_existing_copy(handler_env, monkeypatch):
    payload, request = _handler_inputs()
    db = _Chain(rows=[_api_client()])  # first(): the client; second(): no duplicate
    monkeypatch.setattr(ext, "lock_until_commit", lambda d, ns, name, **k: db.events.append("lock"))
    monkeypatch.setattr(ext.ExternalTransactionResponse, "model_validate", staticmethod(lambda t: t))
    run(ext.create_external_transaction(payload, request, db))
    assert db.events == ["query", "lock", "query"]  # client, lock, duplicate look-up
    assert db.commits == 1


def test_the_lock_is_named_for_this_client_and_this_transaction(handler_env, monkeypatch):
    payload, request = _handler_inputs()
    names = []
    monkeypatch.setattr(ext, "lock_until_commit", lambda d, ns, name, **k: names.append((ns, name)))
    monkeypatch.setattr(ext.ExternalTransactionResponse, "model_validate", staticmethod(lambda t: t))
    run(ext.create_external_transaction(payload, request, _Chain(rows=[_api_client()])))
    assert names[0][0] == advisory_lock.EXTERNAL_TRANSACTION_NAMESPACE
    assert names[0][1].startswith("1:") and len(names[0][1]) == 2 + 64  # client id : sha256 of the transaction


def test_a_request_that_waits_too_long_gets_503_and_rolls_back(handler_env, monkeypatch):
    payload, request = _handler_inputs()
    db = _Chain(rows=[_api_client()])

    def timeout(*a, **k):
        raise LockTimeout("x")

    monkeypatch.setattr(ext, "lock_until_commit", timeout)
    with pytest.raises(HTTPException) as exc:
        run(ext.create_external_transaction(payload, request, db))
    assert exc.value.status_code == 503
    assert db.rollbacks == 1 and db.commits == 0 and db.added == []
