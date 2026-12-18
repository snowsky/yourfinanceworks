# Copyright (c) 2026 YourFinanceWORKS
# This file is part of the Core module of YourFinanceWORKS.
# Licensed under the GNU Affero General Public License v3.0 (AGPL-3.0).
# See LICENSE-AGPLv3.txt for details.

"""Device/browser login flow for first-party CLI clients."""

from __future__ import annotations

import os
import secrets
import string
from urllib.parse import quote
from html import escape
import time
from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse
import jwt
from jwt import InvalidTokenError as JWTError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.models.database import get_master_db
from core.models.models import MasterUser, Tenant
from core.routers.auth._shared import AUTH_COOKIE_NAME
from core.utils import shared_state
from core.utils.auth import (
    ALGORITHM, SECRET_KEY, ACCESS_TOKEN_EXPIRE_MINUTES, create_access_token, token_revoked, validate_staff_claims,
)

router = APIRouter(prefix="/device")

DEVICE_CODE_TTL_SECONDS = 600
DEVICE_POLL_INTERVAL_SECONDS = 5
# Device sessions live in the shared store (Redis when configured): /start, /verify and
# /token are usually served by different API workers.
_NS = "device_login"
_NS_CODE = "device_user_code"  # user_code -> device_code


class DeviceTokenRequest(BaseModel):
    device_code: str


def _session_by_user_code(user_code: str) -> tuple[Optional[str], Optional[dict[str, Any]]]:
    alias = shared_state.get(_NS_CODE, user_code)
    if not alias:
        return None, None
    device_code = alias["device_code"]
    return device_code, shared_state.get(_NS, device_code)


def _save(device_code: str, session: dict[str, Any]) -> None:
    remaining = int(session["expires_at"] - time.time())
    if remaining > 0:
        shared_state.put(_NS, device_code, session, remaining)


def _update_session(device_code: str, change) -> Optional[dict[str, Any]]:
    """Re-read the session under its lock, apply ``change`` and save it.

    Returns None (and saves nothing) when the session is gone, e.g. already exchanged
    for a token, so a stale request can never bring a consumed session back. ``change``
    may raise to refuse the update.
    """
    try:
        with shared_state.locked(_NS, device_code):
            session = shared_state.get(_NS, device_code)
            if not session:
                return None
            change(session)
            _save(device_code, session)
            return session
    except shared_state.StateBusy:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Device login busy; try again.")


def _generate_user_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "-".join(
        "".join(secrets.choice(alphabet) for _ in range(4))
        for _ in range(2)
    )


def _api_base_url(request: Request) -> str:
    configured = os.getenv("INVOICE_API_BASE_URL") or os.getenv("API_BASE_URL")
    if configured:
        return configured.rstrip("/").removesuffix("/api/v1").removesuffix("/api")
    return str(request.base_url).rstrip("/").removesuffix("/api/v1")


def _ui_base_url() -> str:
    return (os.getenv("UI_BASE_URL") or "http://localhost:8080").rstrip("/")


def _current_browser_user(request: Request, db: Session) -> MasterUser | None:
    token = request.cookies.get(AUTH_COOKIE_NAME)
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header.split(" ", 1)[1]
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email = validate_staff_claims(payload)
    except JWTError:
        return None
    if not email:
        return None
    user = db.query(MasterUser).filter(MasterUser.email == email).first()
    if not user or not user.is_active or token_revoked(payload, user):
        return None
    return user


@router.post("/start")
async def start_device_login(request: Request):
    """Start a CLI browser/device login session."""
    device_code = secrets.token_urlsafe(32)
    user_code = _generate_user_code()
    while shared_state.get(_NS_CODE, user_code) is not None:
        user_code = _generate_user_code()
    shared_state.put(_NS, device_code, {
        "user_code": user_code,
        "expires_at": time.time() + DEVICE_CODE_TTL_SECONDS,
        "approved_email": None,
        "approved_at": None,
    }, DEVICE_CODE_TTL_SECONDS)
    shared_state.put(_NS_CODE, user_code, {"device_code": device_code}, DEVICE_CODE_TTL_SECONDS)

    api_base = _api_base_url(request)
    verification_uri = f"{api_base}/api/v1/auth/device/verify"
    verification_uri_complete = f"{verification_uri}?user_code={user_code}"
    return {
        "device_code": device_code,
        "user_code": user_code,
        "verification_uri": verification_uri,
        "verification_uri_complete": verification_uri_complete,
        "expires_in": DEVICE_CODE_TTL_SECONDS,
        "interval": DEVICE_POLL_INTERVAL_SECONDS,
    }


@router.get("/verify", response_class=HTMLResponse)
async def verify_device_login(
    request: Request,
    user_code: str,
    db: Session = Depends(get_master_db),
):
    """Approve a device login from an already-authenticated browser session."""
    normalized_code = user_code.strip().upper()
    device_code, session = _session_by_user_code(normalized_code)
    if not session:
        return HTMLResponse("<h1>Device login expired</h1><p>Return to the CLI and start login again.</p>", status_code=404)

    user = _current_browser_user(request, db)
    if not user:
        next_path = request.url.path
        if request.url.query:
            next_path = f"{next_path}?{request.url.query}"
        login_url = f"{_ui_base_url()}/login?next={quote(next_path, safe='')}"
        return HTMLResponse(
            f"""
            <h1>Sign in to approve CLI access</h1>
            <p>Device code: <strong>{escape(normalized_code)}</strong></p>
            <p><a href="{escape(login_url, quote=True)}">Continue to login</a>, then return to this page.</p>
            """,
            status_code=401,
        )

    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    if not user.is_active or not tenant or not tenant.is_active or not tenant.is_enabled:
        return HTMLResponse("<h1>Device login denied</h1><p>Your account or organization is disabled.</p>", status_code=403)

    csrf_token = secrets.token_urlsafe(32)

    def _offer(current: dict[str, Any]) -> None:
        if current.get("approved_at"):
            raise HTTPException(status_code=409, detail="This device login is already approved.")
        current["approval_nonce"] = csrf_token
        current["approval_user_id"] = user.id

    try:
        offered = _update_session(device_code, _offer)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return HTMLResponse("<h1>CLI login already approved</h1><p>Return to the CLI.</p>", status_code=409)
    if offered is None:
        return HTMLResponse("<h1>Device login expired</h1><p>Return to the CLI and start login again.</p>", status_code=404)
    return HTMLResponse(
        f'<h1>Approve CLI login?</h1><p>Device code: {escape(normalized_code)}</p>'
        f'<p>Account: {escape(user.email)}</p>'
        '<form method="post" action="/api/v1/auth/device/verify">'
        f'<input type="hidden" name="user_code" value="{escape(normalized_code)}">'
        f'<input type="hidden" name="csrf_token" value="{csrf_token}">'
        '<button type="submit">Approve CLI access</button></form>',
        headers={"Cache-Control": "no-store", "Content-Security-Policy": "frame-ancestors 'none'"},
    )


@router.post("/verify", response_class=HTMLResponse)
async def approve_device_login(request: Request, db: Session = Depends(get_master_db)):
    form = await request.form()
    code = str(form.get("user_code", "")).strip().upper()
    nonce = str(form.get("csrf_token", ""))
    user = _current_browser_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in to approve CLI access.")
    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    if not tenant or not tenant.is_active or not tenant.is_enabled:
        raise HTTPException(status_code=403, detail="Organization disabled.")
    device_code, _ = _session_by_user_code(code)

    def _approve(session: dict[str, Any]) -> None:
        if (session.get("approved_at") or not nonce
                or session.get("approval_user_id") != user.id
                or not secrets.compare_digest(session.get("approval_nonce", ""), nonce)):
            raise HTTPException(status_code=403, detail="Invalid device approval.")
        session.pop("approval_nonce", None)
        session["approved_email"] = user.email
        session["approved_tenant_id"] = user.tenant_id
        session["approved_at"] = time.time()

    if not device_code or _update_session(device_code, _approve) is None:
        raise HTTPException(status_code=403, detail="Invalid device approval.")
    return HTMLResponse("<h1>CLI login approved</h1><p>Return to the CLI.</p>")


@router.post("/token")
async def exchange_device_token(
    request: DeviceTokenRequest,
    db: Session = Depends(get_master_db),
):
    """Poll for the token after the browser approves a device login."""
    pending = shared_state.get(_NS, request.device_code)
    if not pending:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="expired_token")
    if not pending.get("approved_email"):
        raise HTTPException(status_code=status.HTTP_428_PRECONDITION_REQUIRED, detail="authorization_pending")
    # Atomic consume: only one poller (on any worker) receives the token. Under the
    # session lock, so an in-flight browser update can't save it back afterwards.
    try:
        with shared_state.locked(_NS, request.device_code):
            session = shared_state.pop(_NS, request.device_code)
    except shared_state.StateBusy:
        raise HTTPException(status_code=status.HTTP_428_PRECONDITION_REQUIRED, detail="authorization_pending")
    if not session or not session.get("approved_email"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="expired_token")
    shared_state.delete(_NS_CODE, session["user_code"])

    user = db.query(MasterUser).filter(MasterUser.email == session["approved_email"]).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_user")

    tenant = db.query(Tenant).filter(Tenant.id == user.tenant_id).first()
    if (user.tenant_id != session.get("approved_tenant_id") or not tenant
            or not tenant.is_active or not tenant.is_enabled):
        raise HTTPException(status_code=403, detail="invalid_organization")

    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": user.email},
        expires_delta=access_token_expires,
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "user": {"email": user.email},
    }
