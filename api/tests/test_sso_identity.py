"""SSO identity resolution and login checks.

Pure unit tests (mocked DB/OAuth clients), runnable with ``--noconftest``.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

identity = pytest.importorskip("commercial.sso.identity")
sso_router = pytest.importorskip("commercial.sso.router")

UNTRUSTED_TID = "11111111-2222-3333-4444-555555555555"
ORG_TID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _run(coro):
    return asyncio.run(coro)


def _db(*first_results):
    """Mock session whose successive .query().filter().first() calls return first_results."""
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = list(first_results) + [None] * 5
    return db


def _user(**kw):
    base = dict(id=1, email="victim@corp.com", google_id=None, azure_ad_id=None, azure_tenant_id=None,
                is_active=True, tenant_id=10, is_superuser=False)
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture(autouse=True)
def _azure_env(monkeypatch):
    monkeypatch.setenv("AZURE_TENANT_ID", "common")
    monkeypatch.delenv("AZURE_ALLOWED_TENANT_IDS", raising=False)


# ------------------------------------------------------------------ Google

def test_google_matches_linked_account_by_id():
    linked = _user(google_id="g1")
    res = identity.resolve_google_user(_db(linked), "g1", "whatever@x.com", verified_email=False)
    assert res.outcome == "matched" and res.user is linked


def test_google_unverified_email_never_links_existing_account():
    existing = _user()
    res = identity.resolve_google_user(_db(None, existing), "attacker", "victim@corp.com", verified_email=False)
    assert res.outcome == "untrusted_email" and not res.ok


def test_google_verified_email_links_unlinked_account():
    existing = _user()
    res = identity.resolve_google_user(_db(None, existing), "g2", "victim@corp.com", verified_email=True)
    assert res.outcome == "link" and res.user is existing


def test_google_refuses_relinking_account_bound_to_other_google_id():
    existing = _user(google_id="g-original")
    res = identity.resolve_google_user(_db(None, existing), "g-other", "victim@corp.com", verified_email=True)
    assert res.outcome == "conflict" and not res.ok


def test_google_new_user_requires_verified_email():
    assert identity.resolve_google_user(_db(None, None), "g3", "new@x.com", True).outcome == "create"
    assert identity.resolve_google_user(_db(None, None), "g3", "new@x.com", False).outcome == "untrusted_email"


# ------------------------------------------------------------------ Azure

def _claims(tid=UNTRUSTED_TID, oid="oid-1", **extra):
    return {"oid": oid, "tid": tid, "email": "victim@corp.com", **extra}


def test_azure_matches_by_oid_and_tid():
    linked = _user(azure_ad_id="oid-1", azure_tenant_id=UNTRUSTED_TID)
    res = identity.resolve_azure_user(_db(linked), _claims(), "victim@corp.com")
    assert res.outcome == "matched" and res.user is linked


def test_azure_foreign_directory_email_claim_cannot_take_over_account():
    """nOAuth: attacker's own Azure directory sets email=victim@corp.com."""
    existing = _user(is_superuser=True)
    res = identity.resolve_azure_user(_db(None, existing), _claims(tid=UNTRUSTED_TID), "victim@corp.com")
    assert res.outcome == "untrusted_email" and not res.ok


def test_azure_untrusted_directory_cannot_create_or_take_invite():
    res = identity.resolve_azure_user(_db(None, None), _claims(tid=UNTRUSTED_TID), "invited@corp.com")
    assert res.outcome == "untrusted_email"


def test_azure_allowed_tenant_ids_env_trusts_directory(monkeypatch):
    monkeypatch.setenv("AZURE_ALLOWED_TENANT_IDS", f" {ORG_TID.upper()} , other")
    existing = _user()
    res = identity.resolve_azure_user(_db(None, existing), _claims(tid=ORG_TID), "victim@corp.com")
    assert res.outcome == "link"


def test_azure_single_tenant_authority_is_trusted(monkeypatch):
    monkeypatch.setenv("AZURE_TENANT_ID", ORG_TID)
    assert identity.azure_email_is_trusted(_claims(tid=ORG_TID))
    assert not identity.azure_email_is_trusted(_claims(tid=UNTRUSTED_TID))


@pytest.mark.parametrize("authority", ["common", "organizations", "consumers"])
def test_multi_tenant_authorities_are_not_trusted_directories(monkeypatch, authority):
    monkeypatch.setenv("AZURE_TENANT_ID", authority)
    assert identity.azure_trusted_tenant_ids() == {identity.MSA_CONSUMER_TENANT_ID}


def test_azure_xms_edov_and_personal_accounts_are_trusted():
    assert identity.azure_email_is_trusted(_claims(xms_edov=True))
    assert identity.azure_email_is_trusted(_claims(xms_edov="true"))
    assert not identity.azure_email_is_trusted(_claims(xms_edov=False))
    assert identity.azure_email_is_trusted(_claims(tid=identity.MSA_CONSUMER_TENANT_ID))


def test_azure_same_oid_in_other_directory_is_not_a_match(monkeypatch):
    monkeypatch.setenv("AZURE_ALLOWED_TENANT_IDS", ORG_TID)
    existing = _user(azure_ad_id="oid-1", azure_tenant_id=UNTRUSTED_TID)
    res = identity.resolve_azure_user(_db(None, existing), _claims(tid=ORG_TID, oid="oid-1"), "victim@corp.com")
    assert res.outcome == "conflict"


# ------------------------------------------------------------------ login checks (shared tail)

def _tenant_db(tenant):
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = tenant
    return db


def test_disabled_user_gets_error_redirect_and_no_session_cookie():
    resp = sso_router._complete_sso_login(_tenant_db(SimpleNamespace(is_active=True)),
                                          _user(is_active=False), "/dashboard")
    assert "error=account_disabled" in resp.headers["location"]
    assert "set-cookie" not in resp.headers


def test_disabled_organization_gets_error_redirect():
    resp = sso_router._complete_sso_login(_tenant_db(SimpleNamespace(is_active=False)), _user(), "/dashboard")
    assert "error=organization_disabled" in resp.headers["location"]
    assert "set-cookie" not in resp.headers


def test_active_user_gets_cookie_and_quoted_next():
    with patch.object(sso_router, "_maybe_require_mfa_for_user", return_value=None), \
         patch.object(sso_router, "build_user_b64", return_value="b64"), \
         patch.object(sso_router, "create_access_token", return_value="tok"):
        resp = sso_router._complete_sso_login(_tenant_db(SimpleNamespace(is_active=True)), _user(),
                                              "/invoices?x=1&user=evil")
    loc = resp.headers["location"]
    assert loc.endswith("next=/invoices%3Fx%3D1%26user%3Devil")
    assert "tok" in resp.headers["set-cookie"]


# ------------------------------------------------------------------ callbacks end-to-end (mocked)

def test_azure_callback_refuses_foreign_directory_takeover():
    existing = _user(email="admin@corp.com", is_superuser=True)
    db = _db(None, existing)
    client = MagicMock()
    client.acquire_token_by_authorization_code.return_value = {
        "access_token": "x",
        "id_token_claims": {"oid": "attacker-oid", "tid": UNTRUSTED_TID, "email": "admin@corp.com"},
    }
    with patch.object(sso_router, "azure_oauth_client", client), \
         patch.object(sso_router, "_oauth_state_pop", return_value={"next": "/dashboard"}), \
         patch.object(sso_router, "create_access_token") as mint:
        resp = _run(sso_router.azure_callback(MagicMock(), code="c", state="s", db=db))
    assert "error=sso_email_unverified" in resp.headers["location"]
    assert existing.azure_ad_id is None
    mint.assert_not_called()
    db.commit.assert_not_called()


def test_google_callback_refuses_unverified_email_link():
    existing = _user(email="admin@corp.com")
    db = _db(None, existing)
    google = MagicMock()
    google.get_access_token = AsyncMock(return_value={"access_token": "x"})
    with patch.object(sso_router, "google_oauth_client", google), \
         patch.object(sso_router, "_oauth_state_pop", return_value={"next": "/dashboard"}), \
         patch.object(sso_router, "_fetch_google_userinfo",
                      AsyncMock(return_value={"id": "g-attacker", "email": "admin@corp.com",
                                              "verified_email": False})), \
         patch.object(sso_router, "create_access_token") as mint:
        resp = _run(sso_router.google_callback(MagicMock(), code="c", state="s", db=db))
    assert "error=sso_email_unverified" in resp.headers["location"]
    assert existing.google_id is None
    mint.assert_not_called()


def test_google_callback_links_verified_email_and_logs_in():
    existing = _user(email="me@corp.com", is_superuser=True)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.side_effect = [None, existing, SimpleNamespace(is_active=True)]
    google = MagicMock()
    google.get_access_token = AsyncMock(return_value={"access_token": "x"})
    with patch.object(sso_router, "google_oauth_client", google), \
         patch.object(sso_router, "_oauth_state_pop", return_value={"next": "/dashboard"}), \
         patch.object(sso_router, "_fetch_google_userinfo",
                      AsyncMock(return_value={"id": "g-me", "email": "me@corp.com", "verified_email": True})), \
         patch.object(sso_router, "_maybe_require_mfa_for_user", return_value=None), \
         patch.object(sso_router, "build_user_b64", return_value="b64"), \
         patch.object(sso_router, "create_access_token", return_value="tok"):
        resp = _run(sso_router.google_callback(MagicMock(), code="c", state="s", db=db))
    assert existing.google_id == "g-me"
    assert "/oauth-callback" in resp.headers["location"]
    assert "tok" in resp.headers["set-cookie"]
