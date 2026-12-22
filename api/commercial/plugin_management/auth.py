from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Optional, Dict, Any
from urllib.parse import quote
import hashlib
import hmac
import secrets
import json
import base64
import jwt
from pydantic import BaseModel, Field
import os

from core.models.database import get_master_db
from core.models.models import Tenant, PluginUser, TenantPluginSettings
from core.utils.advisory_lock import LockTimeout, lock_until_commit
from core.utils.auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    ALGORITHM,
    SECRET_KEY,
    create_access_token,
    get_password_hash,
    verify_password,
)
from core.utils.client_ip import get_client_ip
from core.utils.rate_limiter import record_and_check, release_attempt
from commercial.sso.identity import azure_email_is_trusted
from config import config
import logging

try:
    from httpx_oauth.clients.google import GoogleOAuth2
except ImportError:
    GoogleOAuth2 = None

logger = logging.getLogger(__name__)

router = APIRouter(tags=["plugin_auth"])

# --- Google OAuth2 (SSO) setup ---
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")
GOOGLE_OAUTH_SCOPES = [
    "openid", "email", "profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile"
]

google_oauth_client: Optional[GoogleOAuth2] = None
if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and GoogleOAuth2:
    google_oauth_client = GoogleOAuth2(client_id=GOOGLE_CLIENT_ID, client_secret=GOOGLE_CLIENT_SECRET)

# --- Azure AD OAuth2 (SSO) setup ---
AZURE_CLIENT_ID = os.getenv("AZURE_CLIENT_ID")
AZURE_CLIENT_SECRET = os.getenv("AZURE_CLIENT_SECRET")
AZURE_TENANT_ID = os.getenv("AZURE_TENANT_ID", "common")
AZURE_OAUTH_SCOPES = []

azure_oauth_client = None
if AZURE_CLIENT_ID and AZURE_CLIENT_SECRET:
    try:
        from msal import ConfidentialClientApplication
        azure_oauth_client = ConfidentialClientApplication(
            client_id=AZURE_CLIENT_ID,
            client_credential=AZURE_CLIENT_SECRET,
            authority=f"https://login.microsoftonline.com/{AZURE_TENANT_ID}"
        )
    except ImportError:
        logger.warning("MSAL library not available. Azure AD SSO will be disabled.")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_MIN_PASSWORD_LENGTH = 8
_MAX_PASSWORD_LENGTH = 128
_OAUTH_STATE_TTL_SECONDS = 600
_OAUTH_NONCE_COOKIE = "yfw_plugin_oauth"
_PLUGIN_USER_LOCK_NAMESPACE = 7710204

# Attempt limits (per window).  Wrong passwords count; a correct login gives its
# attempt back, so a busy shared address is not locked out by legitimate use.
_LOGIN_IP_LIMIT = (30, 600)
_LOGIN_ACCOUNT_LIMIT = (10, 600)
_SIGNUP_IP_LIMIT = (10, 3600)


def _normalize_plugin_id(plugin_id: str) -> str:
    return plugin_id.strip().lower().replace("_", "-")


def _clean_email(raw: str) -> str:
    email = (raw or "").strip().lower()
    if not email or len(email) > 254 or "@" not in email or any(c.isspace() for c in email):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    return email


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    # Verified against when the account does not exist, so a login for an unknown
    # email takes as long as one for a known email.
    return get_password_hash("not-a-real-password")


def _throttle(key: str, limit: tuple[int, int]) -> None:
    if record_and_check(key, limit[0], limit[1]):
        raise HTTPException(status_code=429, detail="Too many attempts. Please try again later.")


def _require_public_plugin(db: Session, tenant_id: int, plugin_id: str) -> str:
    """Return the normalized plugin id, or refuse unless this organization has the
    plugin enabled with public access switched on.

    Every public sign-up, sign-in and SSO step goes through here.  One message for
    every reason, so the response does not say which organizations exist or which
    have which plugins.
    """
    plugin_id = _normalize_plugin_id(plugin_id)
    unavailable = HTTPException(status_code=403, detail="Plugin not available")

    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant or not tenant.is_active or not tenant.is_enabled:
        raise unavailable
    settings = db.query(TenantPluginSettings).filter(TenantPluginSettings.tenant_id == tenant_id).first()
    if not settings or plugin_id not in (settings.enabled_plugins or []):
        raise unavailable
    public_access = ((settings.plugin_config or {}).get(plugin_id) or {}).get("public_access") or {}
    if not public_access.get("enabled", False):
        raise unavailable
    return plugin_id


def _find_by_email(db: Session, tenant_id: int, plugin_id: str, email: str) -> Optional[PluginUser]:
    return db.query(PluginUser).filter(
        PluginUser.tenant_id == tenant_id,
        PluginUser.plugin_id == plugin_id,
        func.lower(PluginUser.email) == email,
    ).first()


def credential_stamp(user: PluginUser) -> str:
    """A short fingerprint of what a token for this account depends on.

    It changes when the password is replaced or discarded and when the account is
    deactivated or reactivated, so tokens issued before that no longer match.
    """
    material = f"{user.hashed_password or ''}|{'1' if user.is_active else '0'}"
    return hmac.new(SECRET_KEY.encode(), material.encode(), hashlib.sha256).hexdigest()[:20]


def _issue_token(user: PluginUser, plugin_id: str, tenant_id: int) -> str:
    return create_access_token(
        data={"sub": user.email, "type": "plugin", "plugin_id": plugin_id,
              "tenant_id": tenant_id, "plugin_user_id": user.id, "cv": credential_stamp(user)},
        expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    )


def _lock_account(db: Session, tenant_id: int, plugin_id: str, email: str) -> None:
    """Serialize concurrent creation of the same account (there is no unique index)."""
    try:
        lock_until_commit(db, _PLUGIN_USER_LOCK_NAMESPACE, f"{tenant_id}:{plugin_id}:{email}")
    except LockTimeout:
        raise HTTPException(status_code=503, detail="Please try again")


def _drop_unproven_password(user: PluginUser) -> None:
    """Linking an SSO identity to an account that already has a password.

    Sign-up does not check that the person owns the mailbox, so that password may have
    been set by someone else (they sign up with a victim's address first, the victim
    later signs in with Google).  The mailbox owner has just proven the address through
    the provider, so the earlier password is discarded; they can keep using SSO.
    """
    user.hashed_password = None


def _require_active(user: PluginUser) -> None:
    if not user.is_active:
        raise HTTPException(status_code=403, detail="This account is disabled")


def _safe_next(next_path: Optional[str], plugin_id: str) -> str:
    """Only a path inside this site; anything else falls back to the plugin's page."""
    default = f"/p/{plugin_id}"
    if not next_path or not next_path.startswith("/") or next_path.startswith("//"):
        return default
    if "\\" in next_path or any(ord(c) < 32 for c in next_path):
        return default
    return next_path


def _oauth_state(plugin_id: str, tenant_id: int, next_path: Optional[str], nonce: str) -> str:
    """A signed, expiring state value.  Nothing is stored on the server, so it works
    across API replicas and cannot be used to fill memory."""
    return jwt.encode(
        {
            "typ": "plugin_oauth_state",
            "pid": plugin_id,
            "tid": tenant_id,
            "next": _safe_next(next_path, plugin_id),
            "n": nonce,
            "exp": datetime.now(timezone.utc) + timedelta(seconds=_OAUTH_STATE_TTL_SECONDS),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )


def _read_oauth_state(state: str, plugin_id: str, request: Request) -> Dict[str, Any]:
    invalid = HTTPException(status_code=400, detail="Invalid state")
    try:
        data = jwt.decode(state, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:
        raise invalid
    if data.get("typ") != "plugin_oauth_state" or data.get("pid") != plugin_id:
        raise invalid
    # The browser that started the sign-in must be the one that finishes it.
    cookie = request.cookies.get(_OAUTH_NONCE_COOKIE) or ""
    if not cookie or not hmac.compare_digest(cookie, str(data.get("n", ""))):
        raise invalid
    return data


def _start_oauth(plugin_id: str, tenant_id: int, next_path: Optional[str], authorization_url) -> RedirectResponse:
    """Redirect to the provider with a signed state and the browser-binding cookie.

    ``authorization_url`` is a function that takes the state and returns the URL.
    """
    nonce = secrets.token_urlsafe(24)
    response = RedirectResponse(url=authorization_url(_oauth_state(plugin_id, tenant_id, next_path, nonce)))
    response.set_cookie(
        key=_OAUTH_NONCE_COOKIE,
        value=nonce,
        max_age=_OAUTH_STATE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=str(config.UI_BASE_URL or "").startswith("https"),
        path=f"/api/v1/plugins/{plugin_id}/public-auth",
    )
    return response


def _finish_oauth(user: PluginUser, plugin_id: str, tenant_id: int, next_path: str, ui_base: str) -> RedirectResponse:
    token_url_encoded = base64.urlsafe_b64encode(json.dumps({
        "access_token": _issue_token(user, plugin_id, tenant_id),
        "user": {"id": user.id, "email": user.email},
    }).encode()).decode()
    redirect = RedirectResponse(
        url=f"{ui_base}/p/{plugin_id}/auth-callback?token_data={token_url_encoded}&next={quote(next_path, safe='/')}"
    )
    redirect.delete_cookie(_OAUTH_NONCE_COOKIE, path=f"/api/v1/plugins/{plugin_id}/public-auth")
    return redirect


class PluginLoginRequest(BaseModel):
    email: str
    password: str = Field(max_length=_MAX_PASSWORD_LENGTH)
    tenant_id: int


class PluginSignupRequest(BaseModel):
    email: str
    password: str = Field(min_length=_MIN_PASSWORD_LENGTH, max_length=_MAX_PASSWORD_LENGTH)
    tenant_id: int
    first_name: Optional[str] = Field(default=None, max_length=100)
    last_name: Optional[str] = Field(default=None, max_length=100)


# ---------------------------------------------------------------------------
# Email + password
# ---------------------------------------------------------------------------

@router.post("/{plugin_id}/public-auth/signup")
async def plugin_local_signup(
    plugin_id: str,
    payload: PluginSignupRequest,
    request: Request,
    db: Session = Depends(get_master_db),
):
    plugin_id = _require_public_plugin(db, payload.tenant_id, plugin_id)
    email = _clean_email(payload.email)
    _throttle(f"plugin-auth:signup:{get_client_ip(request)}", _SIGNUP_IP_LIMIT)

    _lock_account(db, payload.tenant_id, plugin_id, email)
    if _find_by_email(db, payload.tenant_id, plugin_id, email):
        raise HTTPException(status_code=400, detail="Could not create an account with these details")

    user = PluginUser(
        tenant_id=payload.tenant_id,
        plugin_id=plugin_id,
        email=email,
        hashed_password=get_password_hash(payload.password),
        first_name=payload.first_name,
        last_name=payload.last_name,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return {"access_token": _issue_token(user, plugin_id, payload.tenant_id), "token_type": "bearer",
            "user": {"id": user.id, "email": user.email}}


@router.post("/{plugin_id}/public-auth/login")
async def plugin_local_login(
    plugin_id: str,
    payload: PluginLoginRequest,
    request: Request,
    db: Session = Depends(get_master_db),
):
    plugin_id = _require_public_plugin(db, payload.tenant_id, plugin_id)
    invalid = HTTPException(status_code=401, detail="Invalid credentials")
    try:
        email = _clean_email(payload.email)
    except HTTPException:
        raise invalid

    # Reserve both attempts first; a correct login gives them back below.
    ip_key = f"plugin-auth:login-ip:{get_client_ip(request)}"
    account_key = "plugin-auth:login-acct:" + hashlib.sha256(
        f"{payload.tenant_id}:{plugin_id}:{email}".encode()
    ).hexdigest()[:32]
    _throttle(ip_key, _LOGIN_IP_LIMIT)
    try:
        _throttle(account_key, _LOGIN_ACCOUNT_LIMIT)
    except HTTPException:
        release_attempt(ip_key)
        raise

    user = _find_by_email(db, payload.tenant_id, plugin_id, email)
    stored_hash = user.hashed_password if user and user.hashed_password else _dummy_password_hash()
    password_ok = verify_password(payload.password, stored_hash)
    if not user or not user.hashed_password or not password_ok or not user.is_active:
        raise invalid

    release_attempt(ip_key)
    release_attempt(account_key)
    return {"access_token": _issue_token(user, plugin_id, payload.tenant_id), "token_type": "bearer",
            "user": {"id": user.id, "email": user.email}}


# ---------------------------------------------------------------------------
# Google
# ---------------------------------------------------------------------------

async def _fetch_google_userinfo(access_token: str) -> Dict[str, Any]:
    """Google userinfo: the account id plus ``verified_email``."""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except Exception as e:
        logger.error(f"Google userinfo request failed: {e}")
        raise HTTPException(status_code=400, detail="Sign-in with Google failed")
    if response.status_code != 200:
        logger.error(f"Google userinfo failed: {response.status_code}")
        raise HTTPException(status_code=400, detail="Sign-in with Google failed")
    return response.json()


@router.get("/{plugin_id}/public-auth/google/login")
async def plugin_google_login(plugin_id: str, tenant_id: int, request: Request,
                              next: Optional[str] = None, db: Session = Depends(get_master_db)):
    if not google_oauth_client:
        raise HTTPException(status_code=503, detail="Google SSO is not configured")
    plugin_id = _require_public_plugin(db, tenant_id, plugin_id)

    callback_url = f"{config.UI_BASE_URL}/api/v1/plugins/{plugin_id}/public-auth/google/callback"

    # The provider URL is built asynchronously, so build it once with a placeholder
    # state and swap the real one in.
    placeholder = "__state__"
    template = await google_oauth_client.get_authorization_url(
        redirect_uri=callback_url, scope=GOOGLE_OAUTH_SCOPES, state=placeholder
    )
    return _start_oauth(plugin_id, tenant_id, next, lambda state: template.replace(placeholder, quote(state, safe="")))


@router.get("/{plugin_id}/public-auth/google/callback")
async def plugin_google_callback(plugin_id: str, request: Request, code: Optional[str] = None,
                                 state: Optional[str] = None, db: Session = Depends(get_master_db)):
    if not google_oauth_client:
        raise HTTPException(status_code=503, detail="Google SSO not configured")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state")

    plugin_id = _normalize_plugin_id(plugin_id)
    state_data = _read_oauth_state(state, plugin_id, request)
    tenant_id = state_data["tid"]
    _require_public_plugin(db, tenant_id, plugin_id)

    ui_base = config.UI_BASE_URL
    callback_url = f"{ui_base}/api/v1/plugins/{plugin_id}/public-auth/google/callback"
    try:
        token = await google_oauth_client.get_access_token(code, redirect_uri=callback_url)
    except Exception as e:
        logger.error(f"Google OAuth error: {e}")
        raise HTTPException(status_code=400, detail="Sign-in with Google failed")
    info = await _fetch_google_userinfo(token["access_token"])
    google_id = str(info.get("id") or "")
    if not google_id or not info.get("email"):
        raise HTTPException(status_code=400, detail="Sign-in with Google failed")
    email = _clean_email(info["email"])

    user = db.query(PluginUser).filter(
        PluginUser.tenant_id == tenant_id,
        PluginUser.plugin_id == plugin_id,
        PluginUser.google_id == google_id,
    ).first()
    if not user:
        # Only an email Google vouches for may be used to find, link or create an account.
        if not info.get("verified_email"):
            raise HTTPException(status_code=400, detail="Your Google email address is not verified")
        _lock_account(db, tenant_id, plugin_id, email)
        user = _find_by_email(db, tenant_id, plugin_id, email)
        if user and user.google_id and user.google_id != google_id:
            raise HTTPException(status_code=403, detail="This email is already linked to a different Google account")
        if user:
            _drop_unproven_password(user)
            user.google_id = google_id
        else:
            user = PluginUser(tenant_id=tenant_id, plugin_id=plugin_id, email=email,
                              google_id=google_id, is_active=True)
            db.add(user)
        db.commit()
        db.refresh(user)
    _require_active(user)
    return _finish_oauth(user, plugin_id, tenant_id, state_data.get("next") or f"/p/{plugin_id}", ui_base)


# ---------------------------------------------------------------------------
# Azure AD
# ---------------------------------------------------------------------------

@router.get("/{plugin_id}/public-auth/azure/login")
async def plugin_azure_login(plugin_id: str, tenant_id: int, request: Request,
                             next: Optional[str] = None, db: Session = Depends(get_master_db)):
    if not azure_oauth_client:
        raise HTTPException(status_code=503, detail="Azure AD SSO is not configured")
    plugin_id = _require_public_plugin(db, tenant_id, plugin_id)

    callback_url = f"{config.UI_BASE_URL}/api/v1/plugins/{plugin_id}/public-auth/azure/callback"
    return _start_oauth(
        plugin_id, tenant_id, next,
        lambda state: azure_oauth_client.get_authorization_request_url(
            scopes=AZURE_OAUTH_SCOPES, state=state, redirect_uri=callback_url
        ),
    )


@router.get("/{plugin_id}/public-auth/azure/callback")
async def plugin_azure_callback(plugin_id: str, request: Request, code: Optional[str] = None,
                                state: Optional[str] = None, db: Session = Depends(get_master_db)):
    if not azure_oauth_client:
        raise HTTPException(status_code=503, detail="Azure AD SSO not configured")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state")

    plugin_id = _normalize_plugin_id(plugin_id)
    state_data = _read_oauth_state(state, plugin_id, request)
    tenant_id = state_data["tid"]
    _require_public_plugin(db, tenant_id, plugin_id)

    ui_base = config.UI_BASE_URL
    callback_url = f"{ui_base}/api/v1/plugins/{plugin_id}/public-auth/azure/callback"
    try:
        result = azure_oauth_client.acquire_token_by_authorization_code(
            code=code, scopes=AZURE_OAUTH_SCOPES, redirect_uri=callback_url
        )
        if "error" in result:
            logger.error(f"Azure AD error: {result.get('error')}")
            raise ValueError("azure error")
        claims = result.get("id_token_claims") or {}
    except Exception as e:
        logger.error(f"Azure AD error: {e}")
        raise HTTPException(status_code=400, detail="Sign-in with Microsoft failed")

    oid, tid = claims.get("oid"), claims.get("tid")
    if not oid or not tid:
        raise HTTPException(status_code=400, detail="Sign-in with Microsoft failed")
    # The same object id means nothing across directories: identify by directory + object.
    azure_id = f"{tid}:{oid}"
    raw_email = claims.get("email") or claims.get("preferred_username")

    # Accounts linked before directories were recorded hold the bare object id.
    user = db.query(PluginUser).filter(
        PluginUser.tenant_id == tenant_id,
        PluginUser.plugin_id == plugin_id,
        PluginUser.azure_ad_id.in_([azure_id, str(oid)]),
    ).first()
    if user:
        if user.azure_ad_id != azure_id:
            user.azure_ad_id = azure_id
            db.commit()
    else:
        # The email claim can be set by the admin of any Azure directory, so it is only
        # used when this deployment trusts the directory (or Microsoft vouches for it).
        if not raw_email or not azure_email_is_trusted(claims):
            raise HTTPException(status_code=403, detail="Your Microsoft account's email address could not be verified")
        email = _clean_email(raw_email)
        _lock_account(db, tenant_id, plugin_id, email)
        user = _find_by_email(db, tenant_id, plugin_id, email)
        if user and user.azure_ad_id and user.azure_ad_id not in (azure_id, str(oid)):
            raise HTTPException(status_code=403, detail="This email is already linked to a different Microsoft account")
        if user:
            _drop_unproven_password(user)
            user.azure_ad_id = azure_id
        else:
            user = PluginUser(tenant_id=tenant_id, plugin_id=plugin_id, email=email,
                              azure_ad_id=azure_id, is_active=True)
            db.add(user)
        db.commit()
        db.refresh(user)
    _require_active(user)
    return _finish_oauth(user, plugin_id, tenant_id, state_data.get("next") or f"/p/{plugin_id}", ui_base)
