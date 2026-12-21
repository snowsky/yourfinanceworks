"""Batch uploads, export destinations and the email (IMAP) integration: roles, limits, scoping, safe connections."""
from __future__ import annotations

import asyncio
import inspect
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

batch = pytest.importorskip("commercial.batch_processing.router")
export_router = pytest.importorskip("commercial.export.router")
email_router = pytest.importorskip("commercial.integrations.email.router")
email_service = pytest.importorskip("commercial.integrations.email.service")
from commercial.batch_processing.service import BatchProcessingService  # noqa: E402


def run(coro):
    return asyncio.run(coro)


def _user(role="user"):
    return SimpleNamespace(id=7, role=role, is_superuser=False, email="u@example.com", tenant_id=5)


class _Upload:
    """Stands in for UploadFile; honours read(n) like the real one."""

    def __init__(self, name, data):
        self.filename, self.content_type, self._data = name, "application/pdf", data

    async def read(self, size=-1):
        return self._data if size is None or size < 0 else self._data[:size]


# ------------------------------------------------------------------ batch: roles and limits

def test_viewers_cannot_start_a_batch():
    kwargs = dict(
        files=[_Upload("a.pdf", b"x")], export_destination_id=None, document_types=None, client_id=None,
        custom_fields=None, webhook_url=None, card_type="auto",
        batch_context=(_user("viewer"), MagicMock()),
    )
    with pytest.raises(HTTPException) as exc:
        run(batch.upload_authenticated_batch(**kwargs))
    assert exc.value.status_code == 403


def test_file_reader_accepts_normal_files():
    infos = run(batch._read_upload_files([_Upload("a.pdf", b"abc"), _Upload("", b"de")]))
    assert [(i["filename"], i["size"]) for i in infos] == [("a.pdf", 3), ("file_1", 2)]


def test_file_reader_rejects_empty_file():
    with pytest.raises(HTTPException) as exc:
        run(batch._read_upload_files([_Upload("a.pdf", b"")]))
    assert exc.value.status_code == 400


def test_file_reader_stops_an_oversized_file_early(monkeypatch):
    monkeypatch.setattr(batch, "MAX_FILE_BYTES", 10)
    with pytest.raises(HTTPException) as exc:
        run(batch._read_upload_files([_Upload("big.pdf", b"x" * 500)]))
    assert exc.value.status_code == 413 and "20MB" in exc.value.detail


def test_file_reader_caps_the_whole_batch(monkeypatch):
    monkeypatch.setattr(batch, "MAX_BATCH_BYTES", 25)
    files = [_Upload(f"{i}.pdf", b"x" * 10) for i in range(3)]
    with pytest.raises(HTTPException) as exc:
        run(batch._read_upload_files(files))
    assert exc.value.status_code == 413 and "total size" in exc.value.detail


class _CountQuery:
    def __init__(self, n):
        self.n = n

    def filter(self, *a, **k):
        return self

    def count(self):
        return self.n


def _service(active_jobs):
    return SimpleNamespace(db=SimpleNamespace(query=lambda *a: _CountQuery(active_jobs)))


def _create(service, **over):
    kwargs = dict(
        files=[_Upload("a.pdf", b"x")], export_destination_id=1, document_types=None, client_id=None,
        custom_fields=None, webhook_url=None, card_type="auto", tenant_id=5, user_id=7,
        api_client_id="user:7", service=service,
    )
    kwargs.update(over)
    return run(batch._create_batch_upload(**kwargs))


@pytest.fixture(autouse=True)
def _feature_on(monkeypatch):
    import core.utils.feature_gate as gate
    monkeypatch.setattr(gate, "check_feature", lambda *a, **k: None)


def test_a_user_with_too_many_running_jobs_is_told_to_wait():
    with pytest.raises(HTTPException) as exc:
        _create(_service(active_jobs=batch.MAX_ACTIVE_USER_JOBS))
    assert exc.value.status_code == 429


def test_internal_server_errors_do_not_leak_details():
    class Boom:
        db = SimpleNamespace(query=lambda *a: _CountQuery(0))

        async def create_batch_job(self, **kw):
            raise RuntimeError("secret connection string postgres://u:p@host/db")

    with pytest.raises(HTTPException) as exc:
        _create(Boom())
    assert exc.value.status_code == 500
    assert "postgres" not in exc.value.detail and "secret" not in exc.value.detail


def test_a_failed_enqueue_fails_the_job_and_its_waiting_files():
    updates = []

    class Q:
        def filter(self, *a, **k):
            return self

        def update(self, values, **kw):
            updates.append(values)

    committed = []
    service = SimpleNamespace(db=SimpleNamespace(query=lambda *a: Q(), commit=lambda: committed.append(1)))
    job = SimpleNamespace(job_id="j1", status="pending", completed_at=None)
    batch._fail_job_after_enqueue_error(service, job)
    assert job.status == "failed" and job.completed_at is not None
    assert updates and updates[0]["status"] == "failed" and committed


# ------------------------------------------------------------------ batch: job ownership

class _CapturingQuery:
    def __init__(self, seen):
        self.seen = seen

    def filter(self, *criteria):
        self.seen.extend(str(c) for c in criteria)
        return self

    def first(self):
        return None

    def all(self):
        return []

    def order_by(self, *a):
        return self


def _batch_service():
    seen = []
    service = BatchProcessingService.__new__(BatchProcessingService)
    service.db = SimpleNamespace(query=lambda *a: _CapturingQuery(seen), commit=lambda: None)
    return service, seen


def test_job_status_is_limited_to_the_callers_own_jobs():
    service, seen = _batch_service()
    assert service.get_job_status("j1", 5, ["client-A", "user:3"]) is None
    assert any("api_client_id" in c for c in seen)


def test_job_status_without_owner_is_tenant_wide_for_trusted_internal_calls():
    service, seen = _batch_service()
    service.get_job_status("j1", 5)
    assert not any("api_client_id" in c for c in seen)


def test_cancel_is_limited_to_the_callers_own_jobs():
    service, seen = _batch_service()
    ok, message = service.cancel_job("j1", 5, ["client-A", "user:3"])
    assert ok is False and message == "Job not found"
    assert any("api_client_id" in c for c in seen)


def test_owner_scope_helper():
    assert batch._owner_scope("internal_trust", 3) is None
    # an API key keeps access to its owner's first-party uploads (the CLI uploads with a
    # bearer token but polls status with its API key)
    assert batch._owner_scope("client-A", 3) == ["client-A", "user:3"]


# ------------------------------------------------------------------ export destinations: admin only

def _record_permission(monkeypatch):
    levels = []

    def fake(db, user, component, level, action):
        levels.append((component, level, action))
        raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(export_router, "require_component_permission", fake)
    monkeypatch.setattr(export_router, "check_feature", lambda *a, **k: None)
    return levels


@pytest.mark.parametrize("name,kwargs,action", [
    ("update_export_destination", dict(destination_id=1, updates=MagicMock()), "update export destinations"),
    ("test_export_destination", dict(destination_id=1), "test export destinations"),
])
def test_changing_or_testing_a_destination_needs_admin(monkeypatch, name, kwargs, action):
    levels = _record_permission(monkeypatch)
    handler = getattr(export_router, name)
    params = {p: MagicMock() for p in inspect.signature(handler).parameters}
    params.update(kwargs)
    params["current_user"] = _user("user")
    with pytest.raises(HTTPException) as exc:
        run(handler(**params))
    assert exc.value.status_code == 403
    assert levels == [("integrations", "admin", action)]


def test_creating_a_destination_needs_admin():
    source = inspect.getsource(export_router)
    assert '"integrations", "admin", "create export destinations"' in source
    assert '"integrations", "user"' not in source


# ------------------------------------------------------------------ email integration

def test_imap_test_does_not_send_the_stored_password_to_a_new_host(monkeypatch):
    stored = SimpleNamespace(value={"imap_host": "mail.corp.example", "imap_port": 993,
                                    "username": "bob", "password": "stored-pass", "verify_ssl": True})
    db = SimpleNamespace(query=lambda *a: SimpleNamespace(filter=lambda *c: SimpleNamespace(first=lambda: stored)))
    seen = []
    monkeypatch.setattr(email_router, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(email_router.EmailIngestionService, "__init__", lambda self, *a, **k: None)
    monkeypatch.setattr(email_router.EmailIngestionService, "validate_config",
                        lambda self, cfg: (seen.append(dict(cfg)) or (True, None)))

    def test(host):
        cfg = email_router.EmailConfig(imap_host=host, username="bob", password="")
        return run(email_router.test_connection(config=cfg, db=db, current_user=_user("admin")))

    test("attacker.example")
    assert seen[-1]["password"] == ""
    test("mail.corp.example")
    assert seen[-1]["password"] == "stored-pass"


def test_imap_refuses_internal_hosts(monkeypatch):
    monkeypatch.delenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", raising=False)

    def internal(host, port):
        raise ValueError("Webhook URL must point to a public address")

    monkeypatch.setattr(email_service, "_resolve_public", internal)
    with pytest.raises(ValueError, match="public mail server"):
        email_service.EmailIngestionService._open_imap("db.internal", 5432, MagicMock())


def test_imap_unresolvable_host_has_its_own_message(monkeypatch):
    monkeypatch.delenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", raising=False)

    def gone(host, port):
        raise email_service.WebhookUnresolvable("x")

    monkeypatch.setattr(email_service, "_resolve_public", gone)
    with pytest.raises(ValueError, match="could not be resolved"):
        email_service.EmailIngestionService._open_imap("nope.example", 993, MagicMock())


def test_imap_connects_to_the_validated_address_and_falls_back(monkeypatch):
    monkeypatch.delenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", raising=False)
    monkeypatch.setattr(email_service, "_resolve_public", lambda h, p: ("93.184.216.34", "93.184.216.35"))
    tried = []

    class Fake:
        def __init__(self, host, port, address, ctx):
            tried.append(address)
            if address == "93.184.216.34":
                raise OSError("unreachable")

    monkeypatch.setattr(email_service, "_PinnedIMAP4_SSL", Fake)
    conn = email_service.EmailIngestionService._open_imap("mail.example.com", 993, MagicMock())
    assert isinstance(conn, Fake) and tried == ["93.184.216.34", "93.184.216.35"]


def test_imap_private_hosts_allowed_only_with_the_explicit_switch(monkeypatch):
    monkeypatch.setenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", "true")
    created = []
    monkeypatch.setattr(email_service.imaplib, "IMAP4_SSL", lambda *a, **k: created.append((a, k)) or "conn")
    assert email_service.EmailIngestionService._open_imap("mail.lan", 993, MagicMock()) == "conn"
    assert created and created[0][1]["timeout"] == email_service.IMAP_TIMEOUT_SECONDS


def test_pinned_socket_uses_the_address_but_verifies_the_host_name(monkeypatch):
    calls = {}
    monkeypatch.setattr(socket, "create_connection", lambda addr, timeout=None: calls.setdefault("addr", addr) and "raw")
    ctx = SimpleNamespace(wrap_socket=lambda sock, server_hostname: calls.update(sock=sock, sni=server_hostname) or "tls")
    conn = email_service._PinnedIMAP4_SSL.__new__(email_service._PinnedIMAP4_SSL)
    conn._pinned_address, conn.port, conn.host, conn.ssl_context = "93.184.216.34", 993, "mail.example.com", ctx
    assert conn._create_socket(30) == "tls"
    assert calls == {"addr": ("93.184.216.34", 993), "sock": "raw", "sni": "mail.example.com"}


def test_email_expenses_no_longer_crash_on_a_missing_logger_attribute():
    assert "self.logger" not in inspect.getsource(email_service)
