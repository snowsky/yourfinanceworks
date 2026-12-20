"""Email / notification endpoints: roles, secret masking, honest test-send."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.routers import email as email_router
from core.routers import notifications as notif_router
from core.routers import settings as settings_router
from core.schemas.email import EmailTestRequest
from core.schemas.email_notifications import (
    EmailNotificationSettingsCreate,
    EmailNotificationSettingsUpdate,
)
from core.utils.secret_settings import MASK, mask_setting_value, merge_secret_fields

SECRET = "sk-live-0123456789"
CONFIG = {
    "provider": "mailgun",
    "enabled": True,
    "from_email": "billing@example.com",
    "from_name": "Billing",
    "mailgun_api_key": SECRET,
    "mailgun_domain": "mg.example.com",
    "aws_secret_access_key": "",
}


def _user(role: str, superuser: bool = False, uid: int = 7):
    return SimpleNamespace(
        id=uid, role=role, is_superuser=superuser, email="u@example.com", tenant_id=5
    )


def run(coro):
    return asyncio.run(coro)


class _Query:
    def __init__(self, row):
        self._row = row

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._row


class _DB:
    """Returns ``rows[model_or_column_owner]`` – good enough for these handlers."""

    def __init__(self, row=None):
        self.row = row
        self.committed = False

    def query(self, *a, **k):
        return _Query(self.row)

    def commit(self):
        self.committed = True

    def refresh(self, _):
        pass

    def rollback(self):
        pass

    def add(self, _):
        pass


# ── routes that must be gone ────────────────────────────────────────────────


def test_legacy_email_config_routes_removed():
    paths = {r.path for r in email_router.router.routes}
    assert "/email/config" not in paths
    assert "/email/config/validate" not in paths
    assert "/email/test" in paths and "/email/send-invoice" in paths


# ── /email/send-invoice ─────────────────────────────────────────────────────


def test_send_invoice_refused_for_viewer():
    req = SimpleNamespace(invoice_id=1)
    with pytest.raises(HTTPException) as exc:
        run(
            email_router.send_invoice_email(
                req, db=None, master_db=None, current_user=_user("viewer"), email_service=None
            )
        )
    assert exc.value.status_code == 403


# ── /email/test ─────────────────────────────────────────────────────────────


class _FakeEmailService:
    ok = True
    raise_with = None

    def __init__(self, config):
        self.config = config

    def test_email_connection(self, to):
        if self.raise_with:
            raise RuntimeError(self.raise_with)
        return self.ok


def test_email_test_refused_for_non_admin():
    with pytest.raises(HTTPException) as exc:
        run(
            email_router.test_email_configuration(
                EmailTestRequest(test_email="x@example.com"),
                db=_DB(SimpleNamespace(value=CONFIG)),
                current_user=_user("user"),
            )
        )
    assert exc.value.status_code == 403


def test_email_test_hides_internal_error_text(monkeypatch):
    monkeypatch.setattr(email_router, "EmailService", _FakeEmailService)
    _FakeEmailService.raise_with = f"boom {SECRET}"
    try:
        res = run(
            email_router.test_email_configuration(
                EmailTestRequest(test_email="x@example.com"),
                db=_DB(SimpleNamespace(value=CONFIG)),
                current_user=_user("admin"),
            )
        )
    finally:
        _FakeEmailService.raise_with = None
    assert res.success is False
    assert SECRET not in res.message and "boom" not in res.message


def test_email_test_request_has_no_caller_supplied_config():
    assert "config" not in EmailTestRequest.model_fields


# ── /notifications/test and /send-digest ────────────────────────────────────


def test_notification_test_and_digest_refused_for_non_admin():
    for role in ("user", "viewer"):
        with pytest.raises(HTTPException) as exc:
            run(notif_router.test_notification(db=_DB(), current_user=_user(role)))
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc:
            run(notif_router.send_approval_digest(db=_DB(), current_user=_user(role)))
        assert exc.value.status_code == 403


def test_notification_test_really_sends_and_reports_failure(monkeypatch):
    svc = _FakeEmailService(None)
    sent = []

    def fake_send(to):
        sent.append(to)
        return svc.ok

    svc.test_email_connection = fake_send
    monkeypatch.setattr(notif_router, "_build_email_service", lambda db: svc)
    # the fake DB returns one row for every query: it plays user and settings
    row = SimpleNamespace(id=7, email="admin@example.com", notification_email=None)
    db = _DB(row)

    svc.ok = True
    res = run(notif_router.test_notification(db=db, current_user=_user("admin")))
    assert res["message"].startswith("Test notification sent")
    assert sent == ["admin@example.com"]  # falls back to the account email

    row.notification_email = "alerts@example.com"
    run(notif_router.test_notification(db=db, current_user=_user("admin")))
    assert sent[-1] == "alerts@example.com"  # preferred address wins

    svc.ok = False
    with pytest.raises(HTTPException) as exc:
        run(notif_router.test_notification(db=db, current_user=_user("admin")))
    assert exc.value.status_code == 502


def test_notification_test_needs_enabled_email(monkeypatch):
    monkeypatch.setattr(notif_router, "_build_email_service", lambda db: None)
    with pytest.raises(HTTPException) as exc:
        run(notif_router.test_notification(db=_DB(), current_user=_user("admin")))
    assert exc.value.status_code == 400


# ── notification settings write ─────────────────────────────────────────────


def test_notification_email_validated_on_write_only():
    assert EmailNotificationSettingsUpdate(notification_email="").notification_email is None
    assert (
        EmailNotificationSettingsUpdate(notification_email=" a@example.com ").notification_email
        == "a@example.com"
    )
    for bad in ("nope", "a@example.com\r\nBcc: v@example.com"):
        with pytest.raises(ValueError):
            EmailNotificationSettingsUpdate(notification_email=bad)
    # rows saved before this check still load through the base/response schema
    from core.schemas.email_notifications import EmailNotificationSettingsBase

    assert EmailNotificationSettingsBase(notification_email="legacy-value").notification_email


def test_settings_put_cannot_move_server_managed_digest_schedule(monkeypatch):
    monkeypatch.setattr(notif_router, "log_audit_event", lambda **k: None)
    last_sent = datetime(2026, 1, 1, tzinfo=timezone.utc)
    next_run = datetime(2026, 2, 1, tzinfo=timezone.utc)
    row = SimpleNamespace(
        id=1,
        expense_digest_last_sent_at=last_sent,
        expense_digest_next_run_at=next_run,
        notification_email=None,
    )
    update = EmailNotificationSettingsUpdate(
        expense_digest_last_sent_at=None,
        expense_digest_next_run_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
        notification_email="me@example.com",
    )
    run(
        notif_router.update_notification_settings(
            update, db=_DB(row), current_user=_user("user")
        )
    )
    assert row.expense_digest_last_sent_at == last_sent
    assert row.expense_digest_next_run_at == next_run
    assert row.notification_email == "me@example.com"


# ── secret masking ──────────────────────────────────────────────────────────


def test_mask_and_keep_helpers():
    masked = mask_setting_value("email_config", CONFIG)
    assert masked["mailgun_api_key"] == MASK
    assert masked["aws_secret_access_key"] == ""  # nothing stored -> blank, not mask
    assert masked["from_email"] == CONFIG["from_email"]
    assert CONFIG["mailgun_api_key"] == SECRET  # input not mutated

    kept = merge_secret_fields("email_config", {**masked, "from_name": "New"}, CONFIG)
    assert kept["mailgun_api_key"] == SECRET and kept["from_name"] == "New"

    replaced = merge_secret_fields("email_config", {"mailgun_api_key": "new-key"}, CONFIG)
    assert replaced["mailgun_api_key"] == "new-key"

    # saving the mask back while pointing at a different destination must NOT
    # carry the stored secret along
    moved = merge_secret_fields(
        "email_config", {**masked, "mailgun_domain": "evil.example.net"}, CONFIG
    )
    assert "mailgun_api_key" not in moved
    switched = merge_secret_fields("email_config", {**masked, "provider": "aws_ses"}, CONFIG)
    assert "mailgun_api_key" not in switched

    imap = {"imap_host": "imap.example.com", "imap_port": 993, "username": "u", "password": "pw"}
    blank = {"imap_host": "imap.example.com", "imap_port": 993, "username": "u", "password": ""}
    assert merge_secret_fields("email_integration_config", blank, imap)["password"] == "pw"
    imap["verify_ssl"] = True
    blank["verify_ssl"] = True
    for changed in (
        {"imap_host": "imap.evil.test"},
        {"imap_port": 143},
        {"username": "other"},
        {"verify_ssl": False},  # TLS downgrade also needs the password re-typed
    ):
        out = merge_secret_fields("email_integration_config", {**blank, **changed}, imap)
        assert not out.get("password")

    # other keys are untouched
    assert mask_setting_value("invoice_settings", {"a": 1}) == {"a": 1}
    assert merge_secret_fields("invoice_settings", {"a": 2}, {"a": 1}) == {"a": 2}


def test_settings_get_never_returns_the_secret(monkeypatch):
    monkeypatch.setattr(settings_router, "require_component_permission", lambda *a, **k: None)
    row = SimpleNamespace(value=dict(CONFIG))
    res = run(
        settings_router.get_setting_value(
            "email_config", db=_DB(row), current_user=_user("admin")
        )
    )
    assert SECRET not in repr(res)
    assert res["value"]["mailgun_api_key"] == MASK


def test_settings_put_keeps_stored_secret_and_audit_has_no_secret(monkeypatch):
    monkeypatch.setattr(settings_router, "require_component_permission", lambda *a, **k: None)
    audit = []
    monkeypatch.setattr(settings_router, "log_audit_event", lambda **k: audit.append(k))
    row = SimpleNamespace(value=dict(CONFIG), updated_at=None)
    db = _DB(row)

    # what the UI does: load (masked), edit a non-secret field, save back
    shown = mask_setting_value("email_config", CONFIG)
    res = run(
        settings_router.update_setting_value(
            "email_config",
            {"value": {**shown, "from_name": "Renamed"}},
            db=db,
            current_user=_user("admin"),
        )
    )
    assert row.value["mailgun_api_key"] == SECRET  # still stored
    assert row.value["from_name"] == "Renamed"
    assert SECRET not in repr(res)
    assert SECRET not in repr(audit)
