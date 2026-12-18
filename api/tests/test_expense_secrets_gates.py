"""Expense AI endpoints: credential pairing, license/role gates, bounded reads,
and escaping in the digest email and exports."""
import asyncio
import csv
import io
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from core.routers.expenses import _shared, scan, voice
from core.services import expense_export_service as export
from core.services.expense_digest_service import ExpenseDigestService


def _cfg(source, provider="openai", key="tenant-key", url="https://tenant.example/v1"):
    return SimpleNamespace(
        source=source, provider_name=provider, api_key=key, provider_url=url, model_name="m"
    )


@pytest.fixture
def platform_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "platform-openai")
    monkeypatch.setenv("LLM_API_KEY", "platform-llm")


def test_tenant_url_never_receives_platform_key(platform_env):
    # No tenant key: an explicit placeholder stops LiteLLM's env-key fallback.
    creds = voice._whisper_credentials(_cfg("database", key=None))
    assert creds == {"api_base": "https://tenant.example/v1", "api_key": voice._NO_KEY}
    opts = voice._completion_options(_cfg("database", key=None))
    assert opts["api_key"] == voice._NO_KEY and opts["api_base"] == "https://tenant.example/v1"


def test_transcribe_sends_no_platform_key_to_tenant_url(platform_env, monkeypatch):
    import litellm

    sent = {}

    async def fake_transcription(**kw):
        sent.update(kw)
        return SimpleNamespace(text="hi")

    monkeypatch.setattr(litellm, "atranscription", fake_transcription)
    monkeypatch.setattr(_shared, "ai_expense_licensed", lambda db: True)
    monkeypatch.setattr(voice, "_get_ai_config", lambda db: _cfg("database", key=None))
    user = SimpleNamespace(role="user", is_superuser=False)
    res = asyncio.run(
        voice.transcribe_audio(file=_Upload(b"x", "audio/mp4"), db=MagicMock(), current_user=user)
    )
    assert res.transcript == "hi"
    assert sent["api_base"] == "https://tenant.example/v1"
    assert sent["api_key"] not in ("platform-openai", "platform-llm")


def test_tenant_config_used_as_a_pair(platform_env):
    creds = voice._whisper_credentials(_cfg("database"))
    assert creds == {"api_key": "tenant-key", "api_base": "https://tenant.example/v1"}


def test_platform_key_goes_to_default_endpoint(platform_env):
    assert voice._whisper_credentials(None) == {"api_key": "platform-openai"}
    # Tenant uses Ollama: Whisper falls back to the platform key, default endpoint.
    assert voice._whisper_credentials(_cfg("database", provider="ollama")) == {
        "api_key": "platform-openai"
    }


def test_env_config_keeps_its_own_base(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    creds = voice._whisper_credentials(_cfg("environment", key="env-key", url="https://env/v1"))
    assert creds == {"api_key": "env-key", "api_base": "https://env/v1"}


class _Upload:
    def __init__(self, data: bytes, content_type="image/png", filename="r.png"):
        self._data = data
        self.content_type = content_type
        self.filename = filename
        self.requested = None

    async def read(self, n=-1):
        self.requested = n
        return self._data if n < 0 else self._data[:n]


def test_read_upload_limited():
    f = _Upload(b"x" * 10)
    assert asyncio.run(_shared.read_upload_limited(f, 10, "big")) == b"x" * 10
    assert f.requested == 11
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_shared.read_upload_limited(_Upload(b"x" * 11), 10, "big"))
    assert exc.value.status_code == 400


def test_scan_receipt_requires_license_and_role(monkeypatch):
    called = []

    async def fake_scan(*a):
        called.append(a)
        return {"ok": True}

    monkeypatch.setattr(scan, "scan_receipt_bytes", fake_scan)
    user = SimpleNamespace(role="viewer", is_superuser=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(scan.scan_receipt(file=_Upload(b"x"), db=MagicMock(), current_user=user))
    assert exc.value.status_code == 403

    user.role = "user"
    monkeypatch.setattr(_shared, "ai_expense_licensed", lambda db: False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(scan.scan_receipt(file=_Upload(b"x"), db=MagicMock(), current_user=user))
    assert exc.value.status_code == 402
    assert not called

    monkeypatch.setattr(_shared, "ai_expense_licensed", lambda db: True)
    assert asyncio.run(scan.scan_receipt(file=_Upload(b"x"), db=MagicMock(), current_user=user)) == {"ok": True}


def test_transcribe_requires_license(monkeypatch):
    monkeypatch.setattr(_shared, "ai_expense_licensed", lambda db: False)
    user = SimpleNamespace(role="user", is_superuser=False)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(voice.transcribe_audio(file=_Upload(b"x", "audio/mp4"), db=MagicMock(), current_user=user))
    assert exc.value.status_code == 402


def test_parse_voice_unlicensed_uses_heuristic_only(monkeypatch):
    monkeypatch.setattr(voice, "ai_expense_licensed", lambda db: False)
    monkeypatch.setattr(voice, "_get_ai_config", lambda db: pytest.fail("LLM config must not load"))
    user = SimpleNamespace(role="user", is_superuser=False)
    res = asyncio.run(
        voice.parse_voice_expense(
            request=voice.ParseVoiceRequest(transcript="lunch 12 dollars"), db=MagicMock(), current_user=user
        )
    )
    assert res.parser_used == "heuristic"

    user.role = "viewer"
    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            voice.parse_voice_expense(
                request=voice.ParseVoiceRequest(transcript="x"), db=MagicMock(), current_user=user
            )
        )
    assert exc.value.status_code == 403


def test_digest_html_escapes_vendor():
    svc = ExpenseDigestService.__new__(ExpenseDigestService)
    svc.email_service = None
    payload = '<a href="https://phish.example">Verify</a>'
    msg = svc._create_digest_message(
        "a@example.com", "Ann", "Acme", "daily",
        datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 2, tzinfo=timezone.utc),
        {"expense_count": 1, "total_amount": 5, "currency": "USD",
         "top_vendors": [{"vendor": payload, "amount": 5, "count": 1}]},
    )
    assert payload not in msg.html_body
    assert "&lt;a href=" in msg.html_body


def _expense(**kw):
    base = dict(
        id=7, expense_date=date(2026, 12, 1), vendor="Shop", category="Travel", amount=10,
        currency="USD", tax_amount=None, total_amount=None, payment_method=None,
        reference_number=None, status="recorded", labels=None, notes=None,
        created_at=None, updated_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_csv_export_neutralizes_formulas():
    row = export.build_expense_csv_row(
        _expense(vendor='=HYPERLINK("http://x","y")', notes="@SUM(A1)", labels=["+x"]), 0
    )
    data = list(csv.reader(io.StringIO(row.decode())))[1]
    assert data[2].startswith("'=")
    assert "'@SUM(A1)" in data
    assert "'+x" in data


def test_pdf_export_handles_markup_in_text():
    pdf = export.build_expense_pdf(
        _expense(vendor='A & B <img src="http://example.invalid/x.png"/>', notes="<b>unclosed", labels=["<x>"]),
        [],
    )
    assert pdf.startswith(b"%PDF")
