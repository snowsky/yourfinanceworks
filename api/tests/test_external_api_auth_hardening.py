"""External API auth hardening: sidecar secret, key expiry/revocation, trusted-proxy client
IP + CIDR allow-lists, per-key rate limits, tools-API client domain scoping.

Pure unit tests (mocked sessions), runnable with ``--noconftest``.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

client_ip_mod = pytest.importorskip("core.utils.client_ip")
svc_mod = pytest.importorskip("core.services.external_api_auth_service")
mw_mod = pytest.importorskip("core.middleware.external_api_auth_middleware")

ExternalAPIAuthService = svc_mod.ExternalAPIAuthService
AuthContext = svc_mod.AuthContext

PRIVATE = "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"


def _run(coro):
    # Own loop, then leave a fresh one installed: other test modules in the same
    # process call asyncio.get_event_loop().
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())


def _request(peer, xff=None, path="/api/v1/tools/invoices/"):
    headers = {"X-Forwarded-For": xff} if xff else {}
    return SimpleNamespace(client=SimpleNamespace(host=peer) if peer else None,
                           headers=headers, url=SimpleNamespace(path=path))


@pytest.fixture(autouse=True)
def _trusted(monkeypatch):
    monkeypatch.setattr(client_ip_mod, "_trusted_proxy_cidrs", lambda: PRIVATE)


# ------------------------------------------------------------------ client IP

def test_xff_ignored_when_peer_is_not_a_trusted_proxy():
    assert client_ip_mod.get_client_ip(_request("203.0.113.9", "1.2.3.4")) == "203.0.113.9"


def test_xff_from_trusted_proxy_resolves_real_client():
    assert client_ip_mod.get_client_ip(_request("172.18.0.5", "198.51.100.7")) == "198.51.100.7"


def test_spoofed_leftmost_xff_entry_is_not_trusted():
    # Client sent "X-Forwarded-For: 10.0.0.1"; the proxy appended the real address.
    ip = client_ip_mod.get_client_ip(_request("172.18.0.5", "10.0.0.1, 198.51.100.7"))
    assert ip == "198.51.100.7"


def test_attacker_cannot_claim_allowlisted_public_ip_through_proxy():
    ip = client_ip_mod.get_client_ip(_request("172.18.0.5", "192.0.2.50, 198.51.100.7"))
    assert ip == "198.51.100.7"


def test_all_trusted_chain_returns_rightmost_hop_not_client_supplied_entry():
    # Internal attacker 10.5.5.5 prepends an allow-listed internal address.
    ip = client_ip_mod.get_client_ip(_request("172.18.0.5", "10.1.2.3, 10.5.5.5"))
    assert ip == "10.5.5.5"


def test_default_trust_is_loopback_only(monkeypatch):
    monkeypatch.undo()  # drop the PRIVATE override from the autouse fixture
    from config import config
    monkeypatch.setattr(config, "TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128")
    # A private-network peer is not trusted by default: its X-Forwarded-For is ignored.
    assert client_ip_mod.get_client_ip(_request("10.0.0.7", "198.51.100.7")) == "10.0.0.7"
    assert client_ip_mod.get_client_ip(_request("127.0.0.1", "198.51.100.7")) == "198.51.100.7"


def test_no_xff_returns_peer():
    assert client_ip_mod.get_client_ip(_request("172.18.0.5")) == "172.18.0.5"


def test_missing_client_returns_unknown():
    assert client_ip_mod.get_client_ip(_request(None)) == "unknown"


# ------------------------------------------------------------------ allow-lists

def test_allowlist_matches_exact_ip_and_cidr():
    assert client_ip_mod.ip_in_allowlist("198.51.100.7", ["198.51.100.7"])
    assert client_ip_mod.ip_in_allowlist("198.51.100.7", ["198.51.100.0/24"])
    assert not client_ip_mod.ip_in_allowlist("198.51.101.7", ["198.51.100.0/24"])


def test_empty_allowlist_allows_everyone_and_bad_ip_is_denied():
    assert client_ip_mod.ip_in_allowlist("198.51.100.7", [])
    assert client_ip_mod.ip_in_allowlist("198.51.100.7", None)
    assert not client_ip_mod.ip_in_allowlist("unknown", ["198.51.100.0/24"])


def test_validate_allowlist_normalises_and_rejects_garbage():
    assert client_ip_mod.validate_allowlist(["10.0.0.1", "10.0.0.0/8"]) == ["10.0.0.1/32", "10.0.0.0/8"]
    with pytest.raises(ValueError):
        client_ip_mod.validate_allowlist(["10.0.0.1", "not-an-ip"])


# ------------------------------------------------------------------ key usability

def _api_client(**kw):
    base = dict(is_active=True, revoked_at=None, status="active", expires_at=None,
                allowed_ip_addresses=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_active_key_is_usable():
    assert ExternalAPIAuthService.api_client_usable(_api_client(), "198.51.100.7")


@pytest.mark.parametrize("overrides", [
    {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)},
    {"expires_at": datetime.utcnow() - timedelta(minutes=1)},  # naive timestamp
    {"revoked_at": datetime.now(timezone.utc)},
    {"is_active": False},
    {"status": "suspended"},
    {"allowed_ip_addresses": ["10.9.0.0/16"]},
])
def test_unusable_keys_are_rejected(overrides):
    assert not ExternalAPIAuthService.api_client_usable(_api_client(**overrides), "198.51.100.7")


def test_future_expiry_and_matching_cidr_are_usable():
    client = _api_client(expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                         allowed_ip_addresses=["198.51.100.0/24"])
    assert ExternalAPIAuthService.api_client_usable(client, "198.51.100.7")


def test_authenticate_api_key_rejects_expired_key_without_touching_usage():
    expired = _api_client(expires_at=datetime.now(timezone.utc) - timedelta(days=1),
                          total_requests=0, last_used_at=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = expired
    assert _run(ExternalAPIAuthService().authenticate_api_key(db, "ak_x", "198.51.100.7")) is None
    assert expired.total_requests == 0
    db.commit.assert_not_called()


# ------------------------------------------------------------------ sidecar secret

def _service_with_secrets(yfw="", secret="jwt-signing-key-" + "k" * 30):
    from config import config
    with patch.object(config, "YFW_SECRET_KEY", yfw), patch.object(config, "SECRET_KEY", secret):
        return ExternalAPIAuthService()


def test_internal_secret_disabled_when_yfw_secret_unset():
    svc = _service_with_secrets(yfw="")
    assert _run(svc.authenticate_internal_secret(MagicMock(), "anything", 1, None)) is None


def test_jwt_signing_key_is_not_accepted_as_internal_secret():
    jwt_key = "jwt-signing-key-" + "k" * 30
    svc = _service_with_secrets(yfw="sidecar-secret-" + "s" * 30, secret=jwt_key)
    assert _run(svc.authenticate_internal_secret(MagicMock(), jwt_key, 1, None)) is None


def test_yfw_secret_is_accepted_as_internal_secret():
    yfw = "sidecar-secret-" + "s" * 30
    svc = _service_with_secrets(yfw=yfw)
    ctx = _run(svc.authenticate_internal_secret(MagicMock(), yfw, None, None, "plugin"))
    assert ctx is not None and ctx.is_authenticated


def test_dead_oauth_token_helpers_are_gone():
    for name in ("create_oauth_access_token", "verify_oauth_token", "authenticate_oauth_token",
                 "refresh_oauth_token", "create_oauth_refresh_token", "validate_webhook_signature"):
        assert not hasattr(ExternalAPIAuthService, name), name


# ------------------------------------------------------------------ middleware rate limit

def _mw(limiter_result):
    mw = mw_mod.ExternalAPIAuthMiddleware.__new__(mw_mod.ExternalAPIAuthMiddleware)
    mw.auth_service = MagicMock()

    async def _check(db, client):
        mw.last_client = client
        return limiter_result

    mw.auth_service.check_rate_limits = _check
    return mw


def _ctx():
    return AuthContext(is_authenticated=True, client_id="client_1",
                       rate_limits={"per_minute": 2, "per_hour": 10, "per_day": 100},
                       custom_quotas={"rate_limit_per_minute": 1})


def test_rate_limited_key_gets_429_with_retry_after():
    mw = _mw((False, "Rate limit exceeded: 2 requests per minute", 30))
    resp = _run(mw._enforce_rate_limit(_request("1.1.1.1"), _ctx(), MagicMock()))
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "30"
    assert mw.last_client.custom_quotas == {"rate_limit_per_minute": 1}  # tier quotas apply


def test_key_under_limit_passes():
    assert _run(_mw((True, None, None))._enforce_rate_limit(_request("1.1.1.1"), _ctx(), MagicMock())) is None


@pytest.mark.parametrize("path", ["/api/v1/external-transactions/batch-processing/upload",
                                  "/api/v1/external/statements/process"])
def test_self_rate_limited_endpoints_are_not_double_counted(path):
    mw = _mw((False, "limited", 1))
    assert _run(mw._enforce_rate_limit(_request("1.1.1.1", path=path), _ctx(), MagicMock())) is None


# ------------------------------------------------------------------ tools API clients domain

def test_tools_clients_require_invoice_domain():
    clients = pytest.importorskip("commercial.tools_api.clients")
    master_db = MagicMock()
    master_db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
        allowed_document_types=["expense"])
    tenant_db = MagicMock()
    with pytest.raises(HTTPException) as exc:
        _run(clients.list_clients(0, 100, tenant_db, AuthContext(api_key_id="client_1"), master_db))
    assert exc.value.status_code == 403
    tenant_db.query.assert_not_called()


# ------------------------------------------------------------------ key management

def test_revoked_key_cannot_be_reenabled_or_rotated():
    router = pytest.importorskip("commercial.api_access.router")
    with pytest.raises(HTTPException) as exc:
        router._ensure_not_revoked(SimpleNamespace(revoked_at=datetime.now(timezone.utc)))
    assert exc.value.status_code == 409
    router._ensure_not_revoked(SimpleNamespace(revoked_at=None))  # no raise


def test_invalid_ip_allowlist_is_a_400():
    router = pytest.importorskip("commercial.api_access.router")
    with pytest.raises(HTTPException) as exc:
        router._normalise_ip_allowlist(["300.1.1.1"])
    assert exc.value.status_code == 400
    assert router._normalise_ip_allowlist(["10.0.0.0/8"]) == ["10.0.0.0/8"]


def test_unknown_api_key_is_rejected_not_an_error():
    import asyncio
    from unittest.mock import MagicMock

    assert not ExternalAPIAuthService.api_client_usable(None, "198.51.100.7")
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    assert asyncio.run(ExternalAPIAuthService().authenticate_api_key(db, "ak_unknown", "198.51.100.7")) is None
