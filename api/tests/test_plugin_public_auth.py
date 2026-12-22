"""Public plugin accounts: sign-up, sign-in and SSO."""
import asyncio
import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from commercial.plugin_management import auth
from commercial.plugin_management.router import (
    IncrementUsageRequest,
    CheckoutRequest,
    _ensure_token_current,
    increment_plugin_usage,
    plugin_paywall_status,
)
from core.models.models import PluginUser, Tenant, TenantPluginSettings
from core.utils.auth import ALGORITHM, SECRET_KEY

PLUGIN = "time-tracking"
TENANT = 1


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Tenant.metadata.create_all(
        engine, tables=[Tenant.__table__, TenantPluginSettings.__table__, PluginUser.__table__]
    )
    session = sessionmaker(bind=engine)()
    session.add(Tenant(id=TENANT, name="Acme", is_active=True, is_enabled=True))
    session.add(TenantPluginSettings(
        tenant_id=TENANT,
        enabled_plugins=[PLUGIN],
        plugin_config={PLUGIN: {"public_access": {"enabled": True}}},
    ))
    session.commit()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture(autouse=True)
def limiter(monkeypatch):
    """A deterministic attempt counter instead of Redis."""
    counts = {}

    def record(key, max_attempts, window_seconds):
        counts[key] = counts.get(key, 0) + 1
        return counts[key] > max_attempts

    def release(key):
        if counts.get(key):
            counts[key] -= 1

    monkeypatch.setattr(auth, "record_and_check", record)
    monkeypatch.setattr(auth, "release_attempt", release)
    return counts


def req(ip="203.0.113.5", cookies=None):
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers={}, cookies=cookies or {})


def claims(token):
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])


def signup(db, email="Pat@Example.invalid", password="correct-horse", ip="203.0.113.5", plugin="time_tracking"):
    payload = auth.PluginSignupRequest(email=email, password=password, tenant_id=TENANT)
    return run(auth.plugin_local_signup(plugin, payload, req(ip), db))


def login(db, email="pat@example.invalid", password="correct-horse", ip="203.0.113.5", plugin=PLUGIN):
    payload = auth.PluginLoginRequest(email=email, password=password, tenant_id=TENANT)
    return run(auth.plugin_local_login(plugin, payload, req(ip), db))


def code_of(exc):
    return exc.value.status_code


# ---------------------------------------------------------------------------
# "Is public access on for this organization?"
# ---------------------------------------------------------------------------

def test_every_reason_for_refusal_looks_the_same(db):
    details = set()
    for mutate in (
        lambda: db.query(Tenant).update({"is_active": False}),
        lambda: db.query(Tenant).update({"is_enabled": False}),
        lambda: db.query(TenantPluginSettings).update({"enabled_plugins": []}),
        lambda: db.query(TenantPluginSettings).update({"plugin_config": {PLUGIN: {"public_access": {"enabled": False}}}}),
        lambda: db.query(TenantPluginSettings).update({"plugin_config": {}}),
    ):
        db.rollback()
        db.query(Tenant).update({"is_active": True, "is_enabled": True})
        db.query(TenantPluginSettings).update({
            "enabled_plugins": [PLUGIN],
            "plugin_config": {PLUGIN: {"public_access": {"enabled": True}}},
        })
        mutate()
        db.commit()
        with pytest.raises(HTTPException) as exc:
            auth._require_public_plugin(db, TENANT, PLUGIN)
        assert code_of(exc) == 403
        details.add(exc.value.detail)
    with pytest.raises(HTTPException) as exc:
        auth._require_public_plugin(db, 999, PLUGIN)
    details.add(exc.value.detail)
    assert details == {"Plugin not available"}


def test_plugin_spelling_is_normalized(db):
    assert auth._require_public_plugin(db, TENANT, "Time_Tracking") == PLUGIN


def test_signup_and_login_refuse_when_public_access_is_off(db):
    db.query(TenantPluginSettings).update({"plugin_config": {}})
    db.commit()
    with pytest.raises(HTTPException) as exc:
        signup(db)
    assert code_of(exc) == 403
    with pytest.raises(HTTPException) as exc:
        login(db)
    assert code_of(exc) == 403


# ---------------------------------------------------------------------------
# Sign-up
# ---------------------------------------------------------------------------

def test_signup_creates_a_normalized_account_and_token(db):
    out = signup(db)
    user = db.query(PluginUser).one()
    assert user.email == "pat@example.invalid" and user.plugin_id == PLUGIN
    assert user.hashed_password and user.hashed_password != "correct-horse"
    c = claims(out["access_token"])
    assert (c["type"], c["plugin_id"], c["tenant_id"], c["plugin_user_id"]) == ("plugin", PLUGIN, TENANT, user.id)


def test_signup_refuses_a_duplicate_email_in_any_case_without_saying_why(db):
    signup(db)
    with pytest.raises(HTTPException) as exc:
        signup(db, email="PAT@example.invalid")
    assert code_of(exc) == 400 and "exist" not in exc.value.detail.lower()
    assert db.query(PluginUser).count() == 1


@pytest.mark.parametrize("password", ["short", "x" * 129])
def test_signup_password_length_is_checked(password):
    with pytest.raises(ValidationError):
        auth.PluginSignupRequest(email="a@example.invalid", password=password, tenant_id=TENANT)


@pytest.mark.parametrize("email", ["", "no-at-sign", "a b@example.invalid", "a@" + "x" * 260])
def test_signup_email_is_checked(db, email):
    with pytest.raises(HTTPException) as exc:
        signup(db, email=email)
    assert code_of(exc) == 400
    assert db.query(PluginUser).count() == 0


def test_signup_is_limited_per_address(db):
    for i in range(10):
        signup(db, email=f"user{i}@example.invalid")
    with pytest.raises(HTTPException) as exc:
        signup(db, email="one-more@example.invalid")
    assert code_of(exc) == 429
    signup(db, email="elsewhere@example.invalid", ip="198.51.100.9")  # another address is unaffected


# ---------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------

def test_login_with_the_right_password(db, limiter):
    signup(db)
    out = login(db)
    assert claims(out["access_token"])["plugin_id"] == PLUGIN
    # A correct sign-in gives its attempts back.
    assert all(v == 0 for k, v in limiter.items() if "login" in k)


def test_login_wrong_password_and_unknown_email_look_the_same(db):
    signup(db)
    seen = []
    for email, password in (("pat@example.invalid", "wrong-password"), ("nobody@example.invalid", "whatever-1")):
        with pytest.raises(HTTPException) as exc:
            login(db, email=email, password=password)
        seen.append((code_of(exc), exc.value.detail))
    assert seen[0] == seen[1] == (401, "Invalid credentials")


def test_login_checks_a_password_even_when_the_account_does_not_exist(db, monkeypatch):
    checked = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda plain, hashed: checked.append(hashed) or real(plain, hashed))
    with pytest.raises(HTTPException):
        login(db, email="nobody@example.invalid")
    assert checked == [auth._dummy_password_hash()]


def test_login_refuses_a_deactivated_account_even_with_the_right_password(db):
    signup(db)
    db.query(PluginUser).update({"is_active": False})
    db.commit()
    with pytest.raises(HTTPException) as exc:
        login(db)
    assert (code_of(exc), exc.value.detail) == (401, "Invalid credentials")


def test_login_account_is_locked_after_repeated_failures_from_anywhere(db):
    signup(db)
    for i in range(10):
        with pytest.raises(HTTPException) as exc:
            login(db, password="wrong-password", ip=f"198.51.100.{i + 1}")
        assert code_of(exc) == 401
    with pytest.raises(HTTPException) as exc:
        login(db, password="wrong-password", ip="198.51.100.200")
    assert code_of(exc) == 429
    with pytest.raises(HTTPException) as exc:  # even the right password waits out the window
        login(db, ip="198.51.100.201")
    assert code_of(exc) == 429


def test_login_address_is_limited_across_accounts(db):
    for i in range(30):
        with pytest.raises(HTTPException) as exc:
            login(db, email=f"user{i}@example.invalid", password="wrong-password")
        assert code_of(exc) == 401
    with pytest.raises(HTTPException) as exc:
        login(db, email="user99@example.invalid", password="wrong-password")
    assert code_of(exc) == 429


def test_sso_only_account_cannot_log_in_with_a_password(db):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="sso@example.invalid", google_id="g1", is_active=True))
    db.commit()
    with pytest.raises(HTTPException) as exc:
        login(db, email="sso@example.invalid")
    assert code_of(exc) == 401


# ---------------------------------------------------------------------------
# OAuth state and redirect targets
# ---------------------------------------------------------------------------

def test_state_round_trip_needs_the_same_browser():
    state = auth._oauth_state(PLUGIN, TENANT, "/p/time-tracking/reports", "nonce-1")
    data = auth._read_oauth_state(state, PLUGIN, req(cookies={auth._OAUTH_NONCE_COOKIE: "nonce-1"}))
    assert (data["tid"], data["next"]) == (TENANT, "/p/time-tracking/reports")
    for cookies in ({}, {auth._OAUTH_NONCE_COOKIE: "someone-elses"}):
        with pytest.raises(HTTPException) as exc:
            auth._read_oauth_state(state, PLUGIN, req(cookies=cookies))
        assert code_of(exc) == 400


def test_state_is_bound_to_plugin_signature_and_expiry():
    cookie = {auth._OAUTH_NONCE_COOKIE: "n"}
    state = auth._oauth_state(PLUGIN, TENANT, None, "n")
    with pytest.raises(HTTPException):
        auth._read_oauth_state(state, "other-plugin", req(cookies=cookie))
    with pytest.raises(HTTPException):
        auth._read_oauth_state(state[:-3] + "abc", PLUGIN, req(cookies=cookie))
    expired = jwt.encode(
        {"typ": "plugin_oauth_state", "pid": PLUGIN, "tid": TENANT, "next": "/", "n": "n",
         "exp": datetime.now(timezone.utc) - timedelta(seconds=1)},
        SECRET_KEY, algorithm=ALGORITHM)
    with pytest.raises(HTTPException):
        auth._read_oauth_state(expired, PLUGIN, req(cookies=cookie))
    # A login token is not a state value.
    with pytest.raises(HTTPException):
        auth._read_oauth_state(jwt.encode({"sub": "x", "pid": PLUGIN}, SECRET_KEY, algorithm=ALGORITHM),
                               PLUGIN, req(cookies=cookie))


@pytest.mark.parametrize("target", [None, "", "//evil.example/x", "https://evil.example", "/\\evil.example",
                                    "evil", "/ok\nHeader: x"])
def test_next_must_stay_on_this_site(target):
    assert auth._safe_next(target, PLUGIN) == f"/p/{PLUGIN}"


def test_next_keeps_a_local_path():
    assert auth._safe_next("/p/time-tracking/reports?x=1", PLUGIN) == "/p/time-tracking/reports?x=1"


# ---------------------------------------------------------------------------
# Google
# ---------------------------------------------------------------------------

class FakeGoogle:
    async def get_access_token(self, code, redirect_uri):
        return {"access_token": "tok"}

    async def get_authorization_url(self, redirect_uri, scope, state):
        return f"https://accounts.example.invalid/auth?state={state}&x=1"


def google_callback(db, monkeypatch, userinfo, tenant=TENANT, plugin=PLUGIN):
    monkeypatch.setattr(auth, "google_oauth_client", FakeGoogle())

    async def fake_userinfo(_token):
        return userinfo

    monkeypatch.setattr(auth, "_fetch_google_userinfo", fake_userinfo)
    state = auth._oauth_state(plugin, tenant, "/p/time-tracking/reports", "n")
    return run(auth.plugin_google_callback(
        plugin, req(cookies={auth._OAUTH_NONCE_COOKIE: "n"}), code="c", state=state, db=db))


def landing(response):
    parts = urlsplit(response.headers["location"])
    query = parse_qs(parts.query)
    data = json.loads(base64.urlsafe_b64decode(query["token_data"][0]))
    return parts.path, query["next"][0], data


def test_google_login_start_needs_public_access_and_sets_a_binding_cookie(db, monkeypatch):
    monkeypatch.setattr(auth, "google_oauth_client", FakeGoogle())
    response = run(auth.plugin_google_login(PLUGIN, TENANT, req(), next="//evil.example", db=db))
    assert response.status_code in (302, 307)
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    cookie = response.headers["set-cookie"]
    assert auth._OAUTH_NONCE_COOKIE in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    nonce = cookie.split(f"{auth._OAUTH_NONCE_COOKIE}=")[1].split(";")[0]
    assert auth._read_oauth_state(state, PLUGIN, req(cookies={auth._OAUTH_NONCE_COOKIE: nonce}))["next"] == f"/p/{PLUGIN}"

    db.query(TenantPluginSettings).update({"plugin_config": {}})
    db.commit()
    with pytest.raises(HTTPException) as exc:
        run(auth.plugin_google_login(PLUGIN, TENANT, req(), next=None, db=db))
    assert code_of(exc) == 403


def test_google_creates_an_account_for_a_verified_email(db, monkeypatch):
    response = google_callback(db, monkeypatch, {"id": "g-1", "email": "New@Example.invalid", "verified_email": True})
    path, nxt, data = landing(response)
    user = db.query(PluginUser).one()
    assert (user.email, user.google_id, user.hashed_password) == ("new@example.invalid", "g-1", None)
    assert path == f"/p/{PLUGIN}/auth-callback" and nxt == "/p/time-tracking/reports"
    assert claims(data["access_token"])["plugin_user_id"] == user.id


def test_google_refuses_an_unverified_email(db, monkeypatch):
    with pytest.raises(HTTPException) as exc:
        google_callback(db, monkeypatch, {"id": "g-1", "email": "x@example.invalid", "verified_email": False})
    assert code_of(exc) == 400 and db.query(PluginUser).count() == 0


def test_google_links_a_verified_email_to_the_existing_account(db, monkeypatch):
    signup(db)
    google_callback(db, monkeypatch, {"id": "g-9", "email": "pat@example.invalid", "verified_email": True})
    user = db.query(PluginUser).one()
    assert user.google_id == "g-9"
    assert user.hashed_password is None  # a password set before the mailbox was proven is discarded


def test_a_password_set_by_someone_else_stops_working_once_the_owner_signs_in_with_google(db, monkeypatch):
    signup(db, password="attackers-password")
    google_callback(db, monkeypatch, {"id": "g-9", "email": "pat@example.invalid", "verified_email": True})
    with pytest.raises(HTTPException) as exc:
        login(db, password="attackers-password")
    assert code_of(exc) == 401


def test_google_never_relinks_an_account_to_a_different_google_identity(db, monkeypatch):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="pat@example.invalid", google_id="g-old", is_active=True))
    db.commit()
    with pytest.raises(HTTPException) as exc:
        google_callback(db, monkeypatch, {"id": "g-new", "email": "pat@example.invalid", "verified_email": True})
    assert code_of(exc) == 403
    assert db.query(PluginUser).one().google_id == "g-old"


def test_google_matches_by_google_id_not_email(db, monkeypatch):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="old@example.invalid", google_id="g-1", is_active=True))
    db.commit()
    google_callback(db, monkeypatch, {"id": "g-1", "email": "changed@example.invalid", "verified_email": False})
    assert db.query(PluginUser).count() == 1


def test_google_refuses_a_deactivated_account(db, monkeypatch):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="off@example.invalid", google_id="g-1", is_active=False))
    db.commit()
    with pytest.raises(HTTPException) as exc:
        google_callback(db, monkeypatch, {"id": "g-1", "email": "off@example.invalid", "verified_email": True})
    assert code_of(exc) == 403


def test_google_callback_rechecks_public_access(db, monkeypatch):
    db.query(TenantPluginSettings).update({"enabled_plugins": []})
    db.commit()
    with pytest.raises(HTTPException) as exc:
        google_callback(db, monkeypatch, {"id": "g-1", "email": "x@example.invalid", "verified_email": True})
    assert code_of(exc) == 403 and db.query(PluginUser).count() == 0


def test_google_callback_without_the_matching_cookie_is_refused(db, monkeypatch):
    monkeypatch.setattr(auth, "google_oauth_client", FakeGoogle())
    state = auth._oauth_state(PLUGIN, TENANT, None, "n")
    with pytest.raises(HTTPException) as exc:
        run(auth.plugin_google_callback(PLUGIN, req(), code="c", state=state, db=db))
    assert code_of(exc) == 400


# ---------------------------------------------------------------------------
# Azure AD
# ---------------------------------------------------------------------------

class FakeAzure:
    def __init__(self, id_token_claims):
        self.result = {"id_token_claims": id_token_claims}

    def acquire_token_by_authorization_code(self, code, scopes, redirect_uri):
        return self.result

    def get_authorization_request_url(self, scopes, state, redirect_uri):
        return f"https://login.example.invalid/authorize?state={state}"


def azure_callback(db, monkeypatch, token_claims, trusted=True):
    monkeypatch.setattr(auth, "azure_oauth_client", FakeAzure(token_claims))
    monkeypatch.setattr(auth, "azure_email_is_trusted", lambda c: trusted)
    state = auth._oauth_state(PLUGIN, TENANT, None, "n")
    return run(auth.plugin_azure_callback(
        PLUGIN, req(cookies={auth._OAUTH_NONCE_COOKIE: "n"}), code="c", state=state, db=db))


def test_azure_account_is_identified_by_directory_and_object_id(db, monkeypatch):
    azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-1", "email": "Ann@Example.invalid"})
    user = db.query(PluginUser).one()
    assert (user.email, user.azure_ad_id) == ("ann@example.invalid", "t-1:o-1")


def test_azure_same_object_id_in_another_directory_is_a_different_person(db, monkeypatch):
    azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-1", "email": "ann@example.invalid"})
    with pytest.raises(HTTPException) as exc:  # same email, other directory: not linked automatically
        azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-OTHER", "email": "ann@example.invalid"})
    assert code_of(exc) == 403
    assert db.query(PluginUser).one().azure_ad_id == "t-1:o-1"


def test_azure_untrusted_email_cannot_create_or_take_over_an_account(db, monkeypatch):
    signup(db)  # a password account for the email the attacker claims
    with pytest.raises(HTTPException) as exc:
        azure_callback(db, monkeypatch, {"oid": "o-evil", "tid": "t-evil", "email": "pat@example.invalid"}, trusted=False)
    assert code_of(exc) == 403
    user = db.query(PluginUser).one()
    assert user.azure_ad_id is None and user.hashed_password


def test_azure_known_identity_signs_in_even_if_the_email_claim_is_untrusted(db, monkeypatch):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="ann@example.invalid", azure_ad_id="t-1:o-1", is_active=True))
    db.commit()
    azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-1", "email": "anything@else.invalid"}, trusted=False)
    assert db.query(PluginUser).count() == 1


def test_azure_legacy_account_with_a_bare_object_id_is_found_and_upgraded(db, monkeypatch):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="ann@example.invalid", azure_ad_id="o-1", is_active=True))
    db.commit()
    azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-1", "email": "ann@example.invalid"}, trusted=False)
    assert db.query(PluginUser).one().azure_ad_id == "t-1:o-1"


def test_azure_links_a_trusted_email_to_an_unlinked_account(db, monkeypatch):
    signup(db)
    azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-1", "email": "pat@example.invalid"})
    user = db.query(PluginUser).one()
    assert user.azure_ad_id == "t-1:o-1" and user.hashed_password is None


@pytest.mark.parametrize("token_claims", [{"tid": "t-1", "email": "a@example.invalid"},
                                          {"oid": "o-1", "email": "a@example.invalid"}])
def test_azure_needs_both_directory_and_object_id(db, monkeypatch, token_claims):
    with pytest.raises(HTTPException) as exc:
        azure_callback(db, monkeypatch, token_claims)
    assert code_of(exc) == 400


def test_azure_refuses_a_deactivated_account(db, monkeypatch):
    db.add(PluginUser(tenant_id=TENANT, plugin_id=PLUGIN, email="ann@example.invalid", azure_ad_id="t-1:o-1", is_active=False))
    db.commit()
    with pytest.raises(HTTPException) as exc:
        azure_callback(db, monkeypatch, {"oid": "o-1", "tid": "t-1", "email": "ann@example.invalid"})
    assert code_of(exc) == 403


def test_azure_login_start_needs_public_access(db, monkeypatch):
    monkeypatch.setattr(auth, "azure_oauth_client", FakeAzure({}))
    response = run(auth.plugin_azure_login(PLUGIN, TENANT, req(), next=None, db=db))
    assert "state=" in response.headers["location"] and auth._OAUTH_NONCE_COOKIE in response.headers["set-cookie"]
    db.query(Tenant).update({"is_enabled": False})
    db.commit()
    with pytest.raises(HTTPException) as exc:
        run(auth.plugin_azure_login(PLUGIN, TENANT, req(), next=None, db=db))
    assert code_of(exc) == 403


# ---------------------------------------------------------------------------
# Usage counter
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("amount", [-100000, -1, 0, 101])
def test_usage_amount_must_be_small_and_positive(amount):
    with pytest.raises(ValidationError):
        IncrementUsageRequest(tenant_id=1, plugin_user_id=1, access_token="t", amount=amount)


def test_usage_amount_defaults_to_one():
    assert IncrementUsageRequest(tenant_id=1, plugin_user_id=1, access_token="t").amount == 1
    assert IncrementUsageRequest(tenant_id=1, plugin_user_id=1, access_token="t", amount=100).amount == 100


# ---------------------------------------------------------------------------
# Tokens stop working when the account's credentials change
# ---------------------------------------------------------------------------

def use(db, out, user_id, tenant=TENANT):
    payload = IncrementUsageRequest(tenant_id=tenant, plugin_user_id=user_id, access_token=out["access_token"])
    return run(increment_plugin_usage(PLUGIN, payload, db))


def test_a_fresh_token_works_on_the_paywall(db):
    out = signup(db)
    assert use(db, out, out["user"]["id"]) == {"usage_count": 1}


def test_tokens_carry_a_credential_fingerprint(db):
    out = signup(db)
    user = db.query(PluginUser).one()
    assert claims(out["access_token"])["cv"] == auth.credential_stamp(user)


def test_the_fingerprint_changes_with_the_password_and_the_active_flag(db):
    signup(db)
    user = db.query(PluginUser).one()
    before = auth.credential_stamp(user)
    user.is_active = False
    off = auth.credential_stamp(user)
    user.is_active = True
    user.hashed_password = None
    assert len({before, off, auth.credential_stamp(user)}) == 3


def test_a_session_started_before_the_owner_linked_google_is_ended(db, monkeypatch):
    """Someone signs up with another person's address; the owner then signs in with Google."""
    attacker = signup(db, password="attackers-password")
    uid = attacker["user"]["id"]
    assert use(db, attacker, uid) == {"usage_count": 1}
    google_callback(db, monkeypatch, {"id": "g-9", "email": "pat@example.invalid", "verified_email": True})
    with pytest.raises(HTTPException) as exc:
        use(db, attacker, uid)
    assert code_of(exc) == 401
    assert db.query(PluginUser).one().usage_count == 1  # nothing was counted


def test_a_deactivated_account_s_token_stops_working(db):
    out = signup(db)
    db.query(PluginUser).update({"is_active": False})
    db.commit()
    with pytest.raises(HTTPException) as exc:
        use(db, out, out["user"]["id"])
    assert code_of(exc) == 401


def test_the_status_endpoint_also_refuses_a_stale_token(db):
    out = signup(db)
    db.query(PluginUser).update({"hashed_password": None})
    db.commit()
    payload = CheckoutRequest(tenant_id=TENANT, plugin_user_id=out["user"]["id"], access_token=out["access_token"])
    with pytest.raises(HTTPException) as exc:
        run(plugin_paywall_status(PLUGIN, payload, db))
    assert code_of(exc) == 401


def test_a_token_without_a_fingerprint_is_refused(db):
    signup(db)
    user = db.query(PluginUser).one()
    for data in ({}, {"cv": ""}, {"cv": "0" * 20}):
        with pytest.raises(HTTPException) as exc:
            _ensure_token_current(data, user)
        assert code_of(exc) == 401
    _ensure_token_current({"cv": auth.credential_stamp(user)}, user)
