"""Client-portal authentication core.

Passwordless magic-link login for a tenant's *clients* (not staff). Kept
deliberately separate from staff auth:

- Login tokens are one-time, short-lived ``ClientLoginToken`` rows (master DB).
- The session JWT carries ``type="client"`` and is only ever accepted by
  ``get_current_client`` — a staff token can never satisfy it, and a client
  token can never satisfy a staff dependency (its ``sub`` is an email hash, not
  a MasterUser email, and the type guard rejects it).
- The portal only ever trusts ``client_id``/``tenant_id`` from the *verified
  token*, never from request input.
"""

import hashlib
import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from fastapi import Depends, Header, HTTPException
import jwt
from jwt import InvalidTokenError as JWTError
from sqlalchemy.orm import Session

from core.models.database import (
    get_master_db,
    set_tenant_context,
    clear_tenant_context,
)
from core.models.models import Tenant, ClientLoginToken
from core.models.models_per_tenant import Client
from core.services.tenant_database_manager import tenant_db_manager
from core.utils.auth import SECRET_KEY, ALGORITHM, create_access_token
from core.utils.feature_gate import check_feature

logger = logging.getLogger(__name__)

CLIENT_TOKEN_TYPE = "client"
SESSION_TTL_HOURS = 24
LOGIN_LINK_TTL_MINUTES = 60


# --- Tenant portal slug -------------------------------------------------------

def get_or_create_portal_public_id(tenant: Tenant, master_db: Session) -> str:
    """Opaque, non-sequential public id used in the portal URL."""
    if not tenant.portal_public_id:
        tenant.portal_public_id = uuid.uuid4().hex
        master_db.commit()
    return tenant.portal_public_id


def resolve_tenant_by_portal_id(master_db: Session, portal_public_id: str) -> Optional[Tenant]:
    if not portal_public_id:
        return None
    return (
        master_db.query(Tenant)
        .filter(Tenant.portal_public_id == portal_public_id, Tenant.is_enabled == True)
        .first()
    )


# --- Magic-link login tokens --------------------------------------------------

def _hash_login_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_login_token(master_db: Session, tenant_id: int, client_id: int) -> Tuple[ClientLoginToken, str]:
    """Create a login link token. Returns the stored row and the raw token to email.

    Only a hash of the token is stored, so a copy of the table can't be used to log in.
    """
    raw_token = secrets.token_urlsafe(32)
    token = ClientLoginToken(
        token=_hash_login_token(raw_token),
        tenant_id=tenant_id,
        client_id=client_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=LOGIN_LINK_TTL_MINUTES),
        is_used=False,
    )
    master_db.add(token)
    master_db.commit()
    master_db.refresh(token)
    return token, raw_token


def consume_login_token(master_db: Session, raw_token: str) -> ClientLoginToken:
    """Validate + single-use-consume a magic-link token. Raises 400 if invalid.

    The check and the "used" mark are one UPDATE, so two simultaneous requests with
    the same link can't both succeed.
    """
    hashed = _hash_login_token(raw_token or "")
    now = datetime.now(timezone.utc)
    claimed = (
        master_db.query(ClientLoginToken)
        .filter(
            ClientLoginToken.token == hashed,
            ClientLoginToken.is_used == False,  # noqa: E712
            ClientLoginToken.expires_at >= now,
        )
        .update({ClientLoginToken.is_used: True, ClientLoginToken.used_at: now}, synchronize_session=False)
    )
    master_db.commit()
    if not claimed:
        expired = (
            master_db.query(ClientLoginToken)
            .filter(ClientLoginToken.token == hashed, ClientLoginToken.is_used == False)  # noqa: E712
            .first()
        )
        if expired:
            raise HTTPException(status_code=400, detail="This login link has expired. Please request a new one.")
        raise HTTPException(status_code=400, detail="This login link is invalid or has already been used.")
    return master_db.query(ClientLoginToken).filter(ClientLoginToken.token == hashed).one()


# --- Session JWT --------------------------------------------------------------

def mint_client_session_token(client_id: int, tenant_id: int, email_hash: Optional[str]) -> str:
    return create_access_token(
        data={
            "sub": email_hash or f"client:{tenant_id}:{client_id}",
            "type": CLIENT_TOKEN_TYPE,
            "client_id": client_id,
            "tenant_id": tenant_id,
        },
        expires_delta=timedelta(hours=SESSION_TTL_HOURS),
    )


def decode_client_session_token(token: str) -> dict:
    """Decode + validate a client session JWT. Raises 401 on anything wrong,
    including a non-client (staff) token."""
    try:
        claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired session")
    if claims.get("type") != CLIENT_TOKEN_TYPE:
        raise HTTPException(status_code=401, detail="Invalid session")
    if not claims.get("client_id") or not claims.get("tenant_id"):
        raise HTTPException(status_code=401, detail="Invalid session")
    return claims


# --- Dependency: current authenticated client ---------------------------------

@dataclass
class ClientContext:
    client: Client
    db: Session
    tenant_id: int


def get_current_client(
    authorization: Optional[str] = Header(None),
    master_db: Session = Depends(get_master_db),
):
    """Validate the live tenant before opening portal data, and clean up on failure."""
    db = None
    try:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Not authenticated")
        claims = decode_client_session_token(authorization.split(" ", 1)[1])
        try:
            tenant_id = int(claims["tenant_id"])
            client_id = int(claims["client_id"])
            if tenant_id <= 0 or client_id <= 0:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise HTTPException(status_code=401, detail="Invalid session")
        tenant = master_db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if (not tenant or not tenant.is_active or not tenant.is_enabled
                or tenant.archived_at is not None):
            raise HTTPException(status_code=401, detail="Invalid session")

        set_tenant_context(tenant_id)
        TenantSession = tenant_db_manager.get_tenant_session(tenant_id)
        db = TenantSession()
        # A session issued before the portal was switched off stops working at once.
        try:
            check_feature("client_portal", db)
        except HTTPException as gate:
            if gate.status_code not in (402, 403):
                raise  # a licence-check outage is a service error, not a reason to log the client out
            raise HTTPException(status_code=401, detail="Invalid session")
        client = db.query(Client).filter(Client.id == client_id).first()
        if not client:
            raise HTTPException(status_code=401, detail="Invalid session")
        yield ClientContext(client=client, db=db, tenant_id=tenant_id)
    finally:
        clear_tenant_context()
        if db is not None:
            db.close()
