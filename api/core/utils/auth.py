from passlib.context import CryptContext
import jwt
from jwt import InvalidTokenError as JWTError
from datetime import datetime, timedelta, timezone
from typing import Optional
import os

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

# JWT settings
DEBUG = os.getenv("DEBUG", "False").lower() == "true"
SECRET_KEY = os.getenv("SECRET_KEY") or ("dev-insecure-key" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY must be set in the environment for production use")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24  # 24 hours

def verify_password(plain_password, hashed_password):
    return pwd_context.verify(plain_password, hashed_password)

def get_password_hash(password):
    return pwd_context.hash(password)

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    # Issued-at lets sessions be revoked by a later password change (see token_revoked).
    now = datetime.now(timezone.utc)
    # Standard ``iat`` is whole seconds; ``iat_us`` lets a password change revoke a
    # session issued earlier in the same second. A caller-supplied ``iat`` wins.
    if "iat" in to_encode:
        to_encode.setdefault("iat_us", int(to_encode["iat"]) * 1_000_000)
    else:
        to_encode["iat"] = int(now.timestamp())
        to_encode.setdefault("iat_us", _epoch_us(now))
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def _epoch_us(moment: datetime) -> int:
    """Microseconds since the epoch, exact (no float rounding)."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    delta = moment - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def mark_password_changed(user) -> None:
    """Record a password change so every session issued before now stops working."""
    user.password_changed_at = datetime.now(timezone.utc)


def token_revoked(payload: dict, user) -> bool:
    """True when the token was issued before the user's last password change.

    Tokens carry ``iat_us`` (microseconds) and are compared exactly, so a session
    issued earlier in the same second as the change is revoked too. Tokens with only
    the whole-second ``iat`` predate ``iat_us`` and so predate any change made since
    it shipped: a change in the same second revokes them. Tokens without ``iat`` are
    only accepted for users who have not changed their password since.
    """
    changed_at = getattr(user, "password_changed_at", None)
    if changed_at is None:
        return False
    if changed_at.tzinfo is None:
        changed_at = changed_at.replace(tzinfo=timezone.utc)
    issued_us = payload.get("iat_us")
    if isinstance(issued_us, int) and not isinstance(issued_us, bool):
        return issued_us < _epoch_us(changed_at)
    issued_at = payload.get("iat")
    if not isinstance(issued_at, (int, float)):
        return True
    return int(issued_at) <= int(changed_at.timestamp())

def validate_staff_claims(payload: dict) -> str:
    """Accept staff sessions, including legacy untyped sessions, only."""
    if payload.get("type") not in (None, "staff"):
        raise JWTError("Not a staff session")
    if any(key in payload for key in ("plugin_id", "client_id", "scope", "purpose")):
        raise JWTError("Not a staff session")
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise JWTError("Missing staff subject")
    return subject
