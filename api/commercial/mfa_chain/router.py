from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from core.models.database import get_master_db
from core.models.models import MasterUser
from core.models.models_per_tenant import User as TenantUser
from core.routers.auth._shared import AUTH_COOKIE_NAME, _is_production, get_current_user, get_user_organizations
from core.schemas.user import UserRead
from core.services.tenant_database_manager import tenant_db_manager
from core.utils.auth import ACCESS_TOKEN_EXPIRE_MINUTES
from core.utils.feature_gate import check_feature
from core.utils.rate_limiter import record_and_check

from commercial.mfa_chain.utils import (
    finalize_mfa_login,
    get_session_prompt,
    get_user_mfa_settings,
    normalize_factor_ids,
    validate_settings_payload,
    verify_mfa_step,
    create_mfa_enrollment,
    verify_factor_enrollment,
    verify_current_mfa_code,
    mfa_change_requires_code,
    active_chain_secrets,
    get_session_user_id,
    clear_mfa_sessions_for_user,
    MFASessionLocked,
    MFA_LOGIN_SESSIONS,
)

router = APIRouter(prefix="/auth", tags=["authentication"])


# Per-user attempt budgets (fixed window). Login verification is additionally capped per
# session (MAX_SESSION_FAILURES in utils), so re-logging-in does not reset the budget.
MFA_VERIFY_MAX_ATTEMPTS = 10
MFA_ENROLL_VERIFY_MAX_ATTEMPTS = 10
MFA_MANAGE_MAX_ATTEMPTS = 10
MFA_RATE_WINDOW_SECONDS = 900


class MFAChainSettingsUpdate(BaseModel):
    enabled: bool = False
    mode: str = Field(default="fixed")
    factors: list[str] = Field(default_factory=list)
    # Required when MFA is currently enabled: a code from any authenticator in the chain.
    current_code: str | None = None


# Note: clients previously sent a `window` field; it is now ignored (extra fields are
# dropped) and the drift window is fixed server-side.
class MFAChainVerifyRequest(BaseModel):
    session_id: str = Field(min_length=1)
    factor_id: str = Field(min_length=1)
    user_input: str = Field(min_length=1)


class MFAEnrollmentVerifyRequest(BaseModel):
    user_input: str = Field(min_length=1)
    current_code: str | None = None


class MFAEnrollRequest(BaseModel):
    current_code: str | None = None


def _too_many(key: str, max_attempts: int) -> None:
    if record_and_check(key, max_attempts, MFA_RATE_WINDOW_SECONDS):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many MFA attempts. Please wait a few minutes and try again.",
        )


def _require_current_mfa_code(user: MasterUser, current_code: str | None) -> None:
    """Changing an active MFA setup requires proof of possession of a current factor."""
    if not mfa_change_requires_code(user):
        return
    if not current_code:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Enter a current authenticator code to change MFA settings.",
        )
    _too_many(f"mfa_manage:{user.id}", MFA_MANAGE_MAX_ATTEMPTS)
    if not verify_current_mfa_code(user, current_code):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid current authenticator code.",
        )


def _sync_tenant_mfa(db_user: MasterUser, *, settings: bool) -> None:
    tenant_session = tenant_db_manager.get_tenant_session(db_user.tenant_id)
    tenant_db = tenant_session()
    try:
        tenant_user = tenant_db.query(TenantUser).filter(TenantUser.id == db_user.id).first()
        if tenant_user:
            if settings:
                tenant_user.mfa_chain_enabled = db_user.mfa_chain_enabled
                tenant_user.mfa_chain_mode = db_user.mfa_chain_mode
                tenant_user.mfa_chain_factors = db_user.mfa_chain_factors
            tenant_user.mfa_factor_secrets = db_user.mfa_factor_secrets
            tenant_db.commit()
    finally:
        tenant_db.close()


def _check_mfa_chain_feature_for_tenant(tenant_id: int) -> None:
    tenant_session = tenant_db_manager.get_tenant_session(tenant_id)
    tenant_db = tenant_session()
    try:
        check_feature("mfa_chain", tenant_db)
    finally:
        tenant_db.close()


@router.get("/mfa-chain/settings")
async def get_mfa_chain_settings(
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    _check_mfa_chain_feature_for_tenant(current_user.tenant_id)
    db_user = db.query(MasterUser).filter(MasterUser.id == current_user.id).first()
    if not db_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return get_user_mfa_settings(db_user)


@router.put("/mfa-chain/settings")
async def update_mfa_chain_settings(
    payload: MFAChainSettingsUpdate,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    _check_mfa_chain_feature_for_tenant(current_user.tenant_id)
    db_user = db.query(MasterUser).filter(MasterUser.id == current_user.id).first()
    if not db_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    new_mode = payload.mode if payload.mode in ("fixed", "random") else "fixed"
    new_factors = normalize_factor_ids(payload.factors)
    changed = (
        bool(payload.enabled) != bool(db_user.mfa_chain_enabled)
        or new_mode != (db_user.mfa_chain_mode or "fixed")
        or new_factors != normalize_factor_ids(db_user.mfa_chain_factors or [])
    )
    if changed:
        _require_current_mfa_code(db_user, payload.current_code)

    secrets = dict(db_user.mfa_factor_secrets or {})
    ok, message = validate_settings_payload(payload.model_dump(), secrets)
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)

    db_user.mfa_chain_enabled = bool(payload.enabled)
    db_user.mfa_chain_mode = new_mode
    db_user.mfa_chain_factors = new_factors

    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    if changed:
        # In-flight login MFA sessions snapshot the old chain; void them.
        clear_mfa_sessions_for_user(db_user.id)

    _sync_tenant_mfa(db_user, settings=True)
    return get_user_mfa_settings(db_user)


@router.post("/mfa-chain/factors/{factor_id}/enroll")
async def enroll_mfa_factor(
    factor_id: str,
    payload: MFAEnrollRequest | None = None,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    _check_mfa_chain_feature_for_tenant(current_user.tenant_id)
    db_user = db.query(MasterUser).filter(MasterUser.id == current_user.id).first()
    if not db_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Re-enrolling a factor that currently protects login replaces its secret once verified.
    if factor_id in active_chain_secrets(db_user):
        _require_current_mfa_code(db_user, payload.current_code if payload else None)

    try:
        enrollment = create_mfa_enrollment(db_user, factor_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    db_user.mfa_factor_secrets = enrollment["secrets"]
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    _sync_tenant_mfa(db_user, settings=False)

    return {
        "factor_id": enrollment["factor_id"],
        "factor_label": enrollment["factor_label"],
        "otpauth_uri": enrollment["otpauth_uri"],
        "secret": enrollment["secret"],
        "qr_png_base64": enrollment["qr_png_base64"],
    }


@router.post("/mfa-chain/factors/{factor_id}/verify-enrollment")
async def verify_enrolled_mfa_factor(
    factor_id: str,
    payload: MFAEnrollmentVerifyRequest,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    _check_mfa_chain_feature_for_tenant(current_user.tenant_id)
    db_user = db.query(MasterUser).filter(MasterUser.id == current_user.id).first()
    if not db_user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    _too_many(f"mfa_enroll_verify:{db_user.id}", MFA_ENROLL_VERIFY_MAX_ATTEMPTS)
    # Promoting a pending secret over a factor that currently protects login needs the
    # same proof of possession as starting the re-enroll.
    if factor_id in active_chain_secrets(db_user):
        _require_current_mfa_code(db_user, payload.current_code)

    previous_secrets = dict(db_user.mfa_factor_secrets or {})
    try:
        success, secrets = verify_factor_enrollment(
            db_user,
            factor_id=factor_id,
            user_input=payload.user_input,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not success:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid authenticator code")

    if secrets != previous_secrets:
        db_user.mfa_factor_secrets = secrets
        db.add(db_user)
        db.commit()
        db.refresh(db_user)
        # In-flight login MFA sessions snapshot the old secret; void them.
        clear_mfa_sessions_for_user(db_user.id)
        _sync_tenant_mfa(db_user, settings=False)

    return {
        "success": True,
        "factor_id": factor_id,
        "message": "Authenticator enrollment verified",
    }


@router.get("/mfa-chain/attempt/{session_id}")
async def get_mfa_attempt(session_id: str):
    try:
        return get_session_prompt(session_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/mfa-chain/attempt/verify")
async def verify_mfa_attempt(
    payload: MFAChainVerifyRequest,
    response: Response,
    db: Session = Depends(get_master_db),
):
    try:
        session_user_id = get_session_user_id(payload.session_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    # Per-user budget across sessions, so logging in again does not grant fresh guesses.
    _too_many(f"mfa_verify:{session_user_id}", MFA_VERIFY_MAX_ATTEMPTS)

    try:
        result = verify_mfa_step(
            session_id=payload.session_id,
            factor_id=payload.factor_id,
            user_input=payload.user_input,
        )
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MFASessionLocked as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if not result.get("is_complete"):
        return result

    state = MFA_LOGIN_SESSIONS.get(payload.session_id)
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown or expired MFA session")

    user = db.query(MasterUser).filter(MasterUser.id == state["user_id"]).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User no longer exists")

    login_payload = finalize_mfa_login(payload.session_id, user)
    organizations = get_user_organizations(db, user)
    user_response = UserRead.model_validate(user)
    user_response.organizations = organizations

    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=login_payload["access_token"],
        httponly=True,
        samesite="lax",
        secure=_is_production,
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )

    return {
        "success": True,
        "is_complete": True,
        "access_token": login_payload["access_token"],
        "token_type": "bearer",
        "user": user_response,
    }
