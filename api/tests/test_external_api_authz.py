"""External API authorization: write permission, sandbox keys, reviewer roles, tier limits."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from core.schemas.api_schemas import (
    APIClientUpdateRequest,
    APIKeyCreateRequest,
    ExternalTransactionCreate,
    ExternalTransactionUpdate,
)
from core.services.external_api_auth_service import AuthContext, Permission

ext = pytest.importorskip("commercial.external_transactions.router")
keys = pytest.importorskip("commercial.api_access.router")


def run(coro):
    return asyncio.run(coro)


def _ctx(permissions=(Permission.READ, Permission.WRITE), sandbox=False):
    return AuthContext(
        user_id="1",
        permissions=set(permissions),
        api_key_id="client_abc",
        is_authenticated=True,
        is_sandbox=sandbox,
        tenant_id=5,
    )


def _payload():
    return ExternalTransactionCreate(
        transaction_type="expense", amount=10, currency="USD",
        date="2026-12-01T00:00:00Z", description="lunch", source_system="test-suite",
    )


def _request(auth):
    return SimpleNamespace(state=SimpleNamespace(auth=auth))


def _user(role, superuser=False):
    return SimpleNamespace(id=7, role=role, is_superuser=superuser, email="u@example.com", tenant_id=5)


# --------------------------------------------------------------- API-client writes

def test_sandbox_key_cannot_create_a_transaction():
    payload = _payload()
    with pytest.raises(HTTPException) as exc:
        # a plain object as db: a MagicMock would fake an `is_sandbox` attribute
        run(ext.create_external_transaction(payload, _request(_ctx(sandbox=True)), SimpleNamespace()))
    assert exc.value.status_code == 403
    assert "Sandbox" in exc.value.detail


def test_read_only_key_cannot_create_a_transaction():
    payload = _payload()
    with pytest.raises(HTTPException) as exc:
        run(ext.create_external_transaction(payload, _request(_ctx({Permission.READ})), SimpleNamespace()))
    assert exc.value.status_code == 403
    assert "write access" in exc.value.detail


@pytest.mark.parametrize("auth", [_ctx(sandbox=True), _ctx({Permission.READ})])
def test_update_is_refused_for_sandbox_and_read_only_keys(auth):
    with pytest.raises(HTTPException) as exc:
        run(ext.update_external_transaction(
            "tx1", ExternalTransactionUpdate(description="x"), _request(auth), MagicMock()))
    assert exc.value.status_code == 403


class _SeqDB:
    """query().filter().first() returns the given rows in order."""

    def __init__(self, *rows):
        self._rows = list(rows)
        self.commits = 0

    def query(self, *a):
        return self

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._rows.pop(0) if self._rows else None

    def commit(self):
        self.commits += 1

    def refresh(self, *_):
        pass


def test_api_client_cannot_set_review_fields_on_its_own_transaction(monkeypatch):
    client = SimpleNamespace(id=1, tenant_id=5, webhook_url=None, webhook_secret=None)
    tx = SimpleNamespace(status="pending", review_notes=None, description="old",
                         external_transaction_id="tx1", updated_at=None)
    monkeypatch.setattr(ext.ExternalTransactionResponse, "model_validate", staticmethod(lambda t: t))
    db = _SeqDB(client, tx)
    run(ext.update_external_transaction(
        "tx1",
        ExternalTransactionUpdate(description="new", status="approved", review_notes="self-approved"),
        _request(_ctx()), db))
    assert tx.description == "new"
    assert tx.status == "pending"
    assert tx.review_notes is None


# --------------------------------------------------------------- reviewer endpoints

@pytest.mark.parametrize("role", ["viewer", "user"])
def test_only_admins_can_review(role):
    with pytest.raises(HTTPException) as exc:
        run(ext.ui_review_external_transaction(
            "tx1", ExternalTransactionUpdate(status="approved"), _user(role), MagicMock()))
    assert exc.value.status_code == 403


def test_review_status_must_be_a_known_value():
    with pytest.raises(HTTPException) as exc:
        run(ext.ui_review_external_transaction(
            "tx1", ExternalTransactionUpdate(status="whatever"), _user("admin"), MagicMock()))
    assert exc.value.status_code == 400


def test_admin_review_passes_the_gates_and_reaches_the_lookup():
    with pytest.raises(HTTPException) as exc:
        run(ext.ui_review_external_transaction(
            "missing", ExternalTransactionUpdate(status="approved"), _user("admin"), _SeqDB()))
    assert exc.value.status_code == 404


def test_viewer_cannot_list_external_transactions():
    with pytest.raises(HTTPException) as exc:
        run(ext.ui_list_external_transactions(current_user=_user("viewer"), db=MagicMock()))
    assert exc.value.status_code == 403


# --------------------------------------------------------------- key management

@pytest.fixture
def gate_open(monkeypatch):
    from core.utils import feature_gate
    monkeypatch.setattr(feature_gate, "check_feature", lambda *a, **k: None)


def test_viewer_cannot_create_an_api_key(gate_open):
    req = APIKeyCreateRequest(client_name="ci", allowed_document_types=["invoice"])
    with pytest.raises(HTTPException) as exc:
        run(keys.create_api_key(req, current_user=_user("viewer"), db=MagicMock(), tenant_db=MagicMock()))
    assert exc.value.status_code == 403


def test_viewer_cannot_regenerate_an_api_key(gate_open):
    with pytest.raises(HTTPException) as exc:
        run(keys.regenerate_api_key("client_abc", current_user=_user("viewer"), db=MagicMock(), tenant_db=MagicMock()))
    assert exc.value.status_code == 403


def _owned_client():
    return SimpleNamespace(client_id="client_abc", revoked_at=None)


@pytest.mark.parametrize("field,value", [
    ("rate_limit_per_minute", 5000),
    ("rate_limit_per_hour", 50000),
    ("rate_limit_per_day", 900000),
])
def test_owner_cannot_raise_rate_limits_above_the_plan(gate_open, field, value):
    with pytest.raises(HTTPException) as exc:
        run(keys.update_api_key(
            "client_abc", APIClientUpdateRequest(**{field: value}),
            current_user=_user("user"), db=_SeqDB(_owned_client()), tenant_db=MagicMock()))
    assert exc.value.status_code == 400
    assert "cannot exceed" in exc.value.detail


def test_update_normalises_document_types_like_create(gate_open):
    client = SimpleNamespace(**{
        "id": 1, "client_id": "client_abc", "client_name": "ci", "client_description": None,
        "user_id": 7, "api_key_prefix": "ak_", "allowed_document_types": [],
        "max_transaction_amount": None, "rate_limit_per_minute": 120, "rate_limit_per_hour": 2000,
        "rate_limit_per_day": 20000, "is_active": True, "is_sandbox": False, "total_requests": 0,
        "total_transactions_submitted": 0, "last_used_at": None, "created_at": None, "updated_at": None,
        "custom_quotas": {}, "expires_at": None, "revoked_at": None,
    })
    try:
        run(keys.update_api_key(
            "client_abc", APIClientUpdateRequest(allowed_document_types=["Invoice", " EXPENSE "]),
            current_user=_user("user"), db=_SeqDB(client), tenant_db=MagicMock()))
    except Exception:
        pass  # response building needs real timestamps; the stored value is what matters
    assert client.allowed_document_types == ["invoice", "expense"]


# --------------------------------------------------------------- removed surface

def test_fake_oauth_and_unused_admin_key_routes_are_gone():
    paths = {r.path for r in keys.router.routes}
    assert not any("oauth" in p for p in paths)
    assert not any("/admin/" in p for p in paths)
    assert "/external-auth/api-keys" in paths
    assert "/external-auth/permissions" in paths
