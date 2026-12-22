"""
Plugin management router for handling plugin settings and configuration.
Commercial feature - requires plugin_management license.
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from typing import Optional, Dict, Any
from datetime import datetime, timezone, timedelta
import hmac
import json
import re
import stripe
import logging

from core.models.models import Tenant, TenantPluginSettings, MasterUser, PluginUser, ServerPluginAccess
from core.models.models_per_tenant import Settings as TenantSettings
from core.models.database import get_db, get_master_db
from core.routers.auth import get_current_user
from core.services.plugin_access_control_service import PluginAccessControlService
from core.services.tenant_database_manager import tenant_db_manager
from plugins.loader import plugin_loader
from commercial.plugin_management.services.git_installer import (
    start_install,
    run_install,
    get_job,
    get_install_meta,
    uninstall_plugin,
)
from core.utils.plugin_access_guard import (
    invalidate_enabled_plugins_cache,
    is_plugin_enabled_for_tenant,
)
from config import config

logger = logging.getLogger(__name__)

router = APIRouter(tags=["plugins"])

from commercial.plugin_management.auth import router as auth_router

router.include_router(auth_router)


def _valid_plugins() -> set[str]:
    """Return the set of valid plugin IDs discovered on disk."""
    return plugin_loader.get_valid_plugin_ids()


def _normalize_plugin_id(plugin_id: str) -> str:
    return plugin_id.strip().lower().replace("_", "-")


# Plugin settings can hold credentials (API keys, tokens).  They are returned
# masked, and a masked value sent back unchanged keeps the stored secret.
_SECRET_KEY_RE = re.compile(
    r"(secret|token|password|passwd|api[_-]?key|private[_-]?key|credential)", re.IGNORECASE
)
_SECRET_MASK = "********"
_MAX_PLUGIN_CONFIG_BYTES = 64 * 1024


def _mask_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: (
                _SECRET_MASK
                if isinstance(k, str) and _SECRET_KEY_RE.search(k) and isinstance(v, str) and v
                else _mask_secrets(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_mask_secrets(v) for v in value]
    return value


def _restore_masked(incoming: Any, existing: Any) -> Any:
    """Put back stored secrets wherever the client sent the mask unchanged."""
    if isinstance(incoming, dict):
        stored = existing if isinstance(existing, dict) else {}
        restored = {}
        for k, v in incoming.items():
            if v == _SECRET_MASK:
                if k in stored:
                    restored[k] = stored[k]
                continue  # a mask with nothing behind it is not a value
            restored[k] = _restore_masked(v, stored.get(k))
        return restored
    if isinstance(incoming, list):
        # Entries are matched with the stored ones by position.
        stored_items = existing if isinstance(existing, list) else []
        return [
            _restore_masked(v, stored_items[i] if i < len(stored_items) else None)
            for i, v in enumerate(incoming)
        ]
    return incoming


def _is_admin(user: MasterUser) -> bool:
    return user.role in {"admin", "superuser"}


def _is_superuser(user: MasterUser) -> bool:
    """Returns True only for platform-level super admins."""
    return bool(user.is_superuser)


def _get_allowed_plugin_ids_for_tenant(db: Session, tenant_id: int) -> set[str]:
    """Return plugin IDs that a super admin has granted to the given tenant."""
    grants = db.query(ServerPluginAccess).filter(
        ServerPluginAccess.tenant_id == tenant_id
    ).all()
    return {g.plugin_id for g in grants}


def _validate_plugin_id(plugin_id: str, field_name: str = "plugin_id") -> str:
    normalized = _normalize_plugin_id(plugin_id)
    if normalized not in _valid_plugins():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {field_name}: {plugin_id}",
        )
    return normalized


def _validate_plugin_user_token(
    access_token: str,
    tenant_id: int,
    plugin_user_id: int,
) -> None:
    """Verify that ``access_token`` is bound to ``(tenant_id, plugin_user_id)``.

    Raises 401 on a missing/undecodable token, 403 on a claim mismatch. The
    same check is used by every public-paywall endpoint that reads or mutates
    billing state — without it, the ``tenant_id`` and ``plugin_user_id`` taken
    from the request body are entirely caller-controlled and any anonymous
    request can read or modify another user's usage counter and subscription.
    """
    import jwt
    from jwt import InvalidTokenError as JWTError
    from core.routers.auth import SECRET_KEY, ALGORITHM

    if not access_token:
        raise HTTPException(status_code=401, detail="Plugin access token required")
    try:
        token_data = jwt.decode(access_token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired plugin token")
    if (
        token_data.get("plugin_user_id") != plugin_user_id
        or token_data.get("tenant_id") != tenant_id
    ):
        raise HTTPException(
            status_code=403,
            detail="Token does not match the requested plugin user",
        )
    return token_data


def _ensure_token_current(token_data: dict, plugin_user: "PluginUser") -> None:
    """Refuse a token issued before the account's credentials changed.

    The token carries a fingerprint of the account's password and active flag. When an
    SSO identity is linked (which discards a password nobody proved they own) or the
    account is deactivated, every earlier token stops working instead of living out its
    24 hours.
    """
    from commercial.plugin_management.auth import credential_stamp

    if not hmac.compare_digest(str(token_data.get("cv") or ""), credential_stamp(plugin_user)):
        raise HTTPException(status_code=401, detail="Invalid or expired plugin token")


@router.post("/token/{plugin_id}", tags=["plugin_auth"])
async def generate_plugin_sidecar_token(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Generate a short-lived authentication token for a sidecar plugin.
    This token is signed with the YFW_SECRET_KEY shared with trusted sidecars.
    Dashboard-only, requires valid user session.
    """
    import jwt
    from core.utils.auth import ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES
    
    plugin_id = _validate_plugin_id(plugin_id)

    if not is_plugin_enabled_for_tenant(current_user.tenant_id, plugin_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"The '{plugin_id}' plugin is not enabled for your organization.",
        )

    # Resolve the per-tenant user ID so sidecars can use it directly without
    # having to do a fragile cross-DB email lookup on every API call.
    # MasterUser.id != per-tenant User.id because each tenant DB has its own
    # auto-increment sequence.
    per_tenant_user_id: int = current_user.id  # fallback
    try:
        import contextlib
        from core.models.database import set_tenant_context, get_db as get_tenant_db
        from core.models.models_per_tenant import User as TenantUser
        set_tenant_context(current_user.tenant_id)
        with contextlib.closing(next(get_tenant_db())) as t_db:
            # Fast path: same ID (works when admin user was seeded with matching ID)
            t_user = t_db.query(TenantUser).filter(TenantUser.id == current_user.id).first()
            if not t_user:
                # Slow path: decrypted email scan
                for u in t_db.query(TenantUser).filter(TenantUser.is_active == True).all():
                    try:
                        if u.email == current_user.email:
                            t_user = u
                            break
                    except Exception:
                        continue
            if t_user:
                per_tenant_user_id = t_user.id
    except Exception as e:
        logger.warning(f"Could not resolve per-tenant user ID for {current_user.email}: {e}")

    # Payload for the sidecar JWT
    # We use 'sub' for email and include tenant_id/user_id for context.
    # per_tenant_user_id is the users.id in the tenant DB (not the master DB id).
    to_encode = {
        "sub": current_user.email,
        "tenant_id": current_user.tenant_id,
        "user_id": current_user.id,
        "per_tenant_user_id": per_tenant_user_id,
        "type": "plugin",
        "plugin_id": plugin_id,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    }

    if not config.YFW_SECRET_KEY:
        logger.error("YFW_SECRET_KEY is not set in Config. Cannot generate sidecar tokens.")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Plugin authentication is misconfigured on the server."
        )

    token = jwt.encode(to_encode, config.YFW_SECRET_KEY, algorithm=ALGORITHM)
    return {"token": token}


@router.get("/registry")
async def get_plugin_registry():
    """
    Return SAFE metadata for all plugins discovered on disk.

    This endpoint is exempt from auth (the UI uses it to bootstrap the
    plugin sidebar before login). Sensitive fields — private git URLs,
    raw load-error strings, ``permitted_core_tables`` capability lists —
    are stripped; a boolean ``has_load_error`` replaces the error string
    so the UI can still render a generic failure state.

    Admin consumers that need the full payload (e.g. the super-admin
    Plugins tab, which renders the reinstall button) call
    ``GET /plugins/registry/full`` below.
    """
    return {"plugins": plugin_loader.get_public_registry()}


@router.get("/registry/full")
async def get_plugin_registry_full(
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Return the full plugin manifest including ``git_source``, raw
    ``load_error`` strings, and ``permitted_core_tables``.

    Administrators get the full payload.  Every other signed-in user gets the
    same list without the sensitive fields (private git URLs, raw load errors,
    permitted core tables), which is all the plugin sidebar needs.
    """
    if _is_admin(current_user) or _is_superuser(current_user):
        return {"plugins": plugin_loader.get_registry()}
    return {"plugins": plugin_loader.get_public_registry()}


@router.post("/access/check")
async def check_cross_plugin_access(
    payload: dict,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Check whether the current user already approved cross-plugin access.
    If not approved, a pending request is created and returned.
    """
    source_plugin = _validate_plugin_id(payload.get("source_plugin", ""), "source_plugin")
    target_plugin = _validate_plugin_id(payload.get("target_plugin", ""), "target_plugin")
    access_type = str(payload.get("access_type", "read")).lower()
    if access_type not in {"read", "write"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="access_type must be either 'read' or 'write'",
        )

    access_service = PluginAccessControlService(db)
    decision = access_service.check_or_request_access(
        tenant_id=current_user.tenant_id,
        user_id=current_user.id,
        source_plugin=source_plugin,
        target_plugin=target_plugin,
        access_type=access_type,
        reason=payload.get("reason"),
        requested_path=payload.get("requested_path"),
    )

    return {
        "granted": decision.granted,
        "requires_approval": not decision.granted,
        "grant": decision.grant,
        "request": decision.request,
    }


@router.get("/access-requests")
async def list_access_requests(
    status_filter: Optional[str] = Query(None, alias="status"),
    mine_only: bool = Query(True),
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    List cross-plugin access requests for this tenant.
    Non-admin users can only list their own requests.
    """
    if not mine_only and not _is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can list all access requests",
        )

    requested_by_user_id = current_user.id if mine_only or not _is_admin(current_user) else None
    access_service = PluginAccessControlService(db)
    requests = access_service.list_requests(
        tenant_id=current_user.tenant_id,
        status_filter=status_filter,
        requested_by_user_id=requested_by_user_id,
    )
    return {"requests": requests}


@router.get("/access-grants")
async def list_access_grants(
    mine_only: bool = Query(True),
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    List cross-plugin access grants for this tenant.
    Non-admin users can only list their own grants.
    """
    if not mine_only and not _is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can list all access grants",
        )

    granted_user_id = current_user.id if mine_only or not _is_admin(current_user) else None
    access_service = PluginAccessControlService(db)
    grants = access_service.list_grants(
        tenant_id=current_user.tenant_id,
        user_id=granted_user_id,
    )
    return {"grants": grants}


@router.delete("/access-grants/{grant_id}")
async def revoke_access_grant(
    grant_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Revoke an active cross-plugin access grant.
    Only administrators can revoke grants.
    """
    if not _is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can revoke access grants",
        )

    access_service = PluginAccessControlService(db)
    try:
        access_service.revoke_grant(
            tenant_id=current_user.tenant_id,
            grant_id=grant_id,
        )
        return {"message": "Access grant revoked successfully"}
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(e),
        )


@router.post("/access-requests/{request_id}/approve")
async def approve_access_request(
    request_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Approve a pending cross-plugin access request.
    Admin users can approve any request; others can approve their own.
    """
    access_service = PluginAccessControlService(db)
    try:
        request_obj, grant = access_service.approve_request(
            tenant_id=current_user.tenant_id,
            request_id=request_id,
            resolver_user_id=current_user.id,
            enforce_owner=not _is_admin(current_user),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return {
        "message": "Access request approved",
        "request": request_obj,
        "grant": grant,
    }


@router.post("/access-requests/{request_id}/deny")
async def deny_access_request(
    request_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Deny a pending cross-plugin access request.
    Admin users can deny any request; others can deny their own.
    """
    access_service = PluginAccessControlService(db)
    try:
        request_obj = access_service.deny_request(
            tenant_id=current_user.tenant_id,
            request_id=request_id,
            resolver_user_id=current_user.id,
            enforce_owner=not _is_admin(current_user),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return {
        "message": "Access request denied",
        "request": request_obj,
    }


@router.get("/settings")
async def get_plugin_settings(
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """
    Get enabled and available plugins for the current tenant.
    Super admins see all discovered plugins as available.
    Tenant admins see only plugins that a super admin has granted to their tenant.
    """
    tenant_id = current_user.tenant_id

    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).first()

    if not settings:
        settings = TenantPluginSettings(
            tenant_id=tenant_id,
            enabled_plugins=[]
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)

    if _is_superuser(current_user):
        available_plugins = list(_valid_plugins())
    else:
        available_plugins = list(_get_allowed_plugin_ids_for_tenant(db, tenant_id))

    return {
        "tenant_id": tenant_id,
        "enabled_plugins": settings.enabled_plugins or [],
        "available_plugins": available_plugins,
        "updated_at": settings.updated_at
    }


@router.post("/settings")
async def update_plugin_settings(
    payload: dict,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """
    Update enabled plugins for the current tenant.
    Requires admin role.

    Payload:
    {
        "enabled_plugins": ["investments", "reports"]
    }
    """
    tenant_id = current_user.tenant_id

    # Check if user is admin in the tenant
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage plugin settings"
        )

    enabled_plugins = payload.get("enabled_plugins", [])

    # Validate that enabled_plugins is a list
    if not isinstance(enabled_plugins, list):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="enabled_plugins must be a list of plugin IDs"
        )

    # Validate plugin IDs against discovered plugins
    valid = _valid_plugins()
    invalid_plugins = [p for p in enabled_plugins if p not in valid]

    if invalid_plugins:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid plugin IDs: {', '.join(invalid_plugins)}"
        )

    # Enforce super-admin allowlist for non-superusers
    if not _is_superuser(current_user):
        allowed = _get_allowed_plugin_ids_for_tenant(db, tenant_id)
        disallowed = [p for p in enabled_plugins if p not in allowed]
        if disallowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Plugin(s) not granted to your organization: {', '.join(disallowed)}",
            )

    # Get or create settings with row lock to prevent race conditions
    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).with_for_update().first()

    if not settings:
        settings = TenantPluginSettings(
            tenant_id=tenant_id,
            enabled_plugins=enabled_plugins
        )
        db.add(settings)
    else:
        settings.enabled_plugins = enabled_plugins
        settings.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(settings)
    invalidate_enabled_plugins_cache(tenant_id)

    # Trigger schema migration to ensure tables exist for enabled plugins
    if enabled_plugins:
        try:
            tenant_db_manager.migrate_tenant_schema(tenant_id)
        except Exception as e:
            # Log but don't fail the request - tables might already exist or migration might be partial
            import logging
            logging.getLogger(__name__).error(f"Failed to migrate schema for tenant {tenant_id} on plugin enablement: {e}")

    return {
        "tenant_id": tenant_id,
        "enabled_plugins": settings.enabled_plugins,
        "updated_at": settings.updated_at,
        "message": "Plugin settings updated successfully"
    }


@router.post("/settings/{plugin_id}/enable")
async def enable_plugin(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """
    Enable a specific plugin for the current tenant.
    Requires admin role.
    """
    tenant_id = current_user.tenant_id

    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage plugin settings"
        )

    # Validate plugin ID
    # Normalize and validate. The previous bare ``plugin_id in _valid_plugins()``
    # check accepted unnormalized variants like "investments_foo" because the
    # discovered-plugin set is hyphen-normalized; ``_validate_plugin_id`` fixes
    # that by normalizing first, so the allowlist check below operates on the
    # same canonical form.
    plugin_id = _validate_plugin_id(plugin_id)

    # Enforce super-admin allowlist for non-superusers
    if not _is_superuser(current_user):
        allowed = _get_allowed_plugin_ids_for_tenant(db, tenant_id)
        if plugin_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Plugin '{plugin_id}' has not been granted to your organization by a super administrator",
            )

    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).with_for_update().first()

    if not settings:
        settings = TenantPluginSettings(
            tenant_id=tenant_id,
            enabled_plugins=[plugin_id]
        )
        db.add(settings)
    else:
        if plugin_id not in settings.enabled_plugins:
            # Create a new list to ensure SQLAlchemy detects the change
            settings.enabled_plugins = list(settings.enabled_plugins) + [plugin_id]
            settings.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(settings)
    invalidate_enabled_plugins_cache(tenant_id)

    # Automatically grant any required access defined in the plugin manifest
    manifest = next((p for p in plugin_loader.get_registry() if p.get("name") == plugin_id), None)
    if manifest and "required_access" in manifest:
        access_service = PluginAccessControlService(db)
        access_service.ensure_required_access(
            tenant_id=tenant_id,
            source_plugin=plugin_id,
            required_access=manifest["required_access"],
            resolver_user_id=current_user.id
        )

    # Trigger schema migration to ensure tables exist for the enabled plugin
    try:
        tenant_db_manager.migrate_tenant_schema(tenant_id)
    except Exception as e:
        # Log but don't fail the request
        import logging
        logging.getLogger(__name__).error(f"Failed to migrate schema for tenant {tenant_id} on plugin '{plugin_id}' enable: {e}")

    return {
        "tenant_id": tenant_id,
        "enabled_plugins": settings.enabled_plugins,
        "message": f"Plugin '{plugin_id}' enabled successfully"
    }


@router.post("/settings/{plugin_id}/disable")
async def disable_plugin(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """
    Disable a specific plugin for the current tenant.
    Requires admin role.
    """
    tenant_id = current_user.tenant_id

    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage plugin settings"
        )

    # Same spelling as enable ('foo_bar' and 'foo-bar' are one plugin).
    plugin_id = _normalize_plugin_id(plugin_id)

    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).with_for_update().first()

    if not settings:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plugin settings not found for this tenant"
        )

    if plugin_id in settings.enabled_plugins:
        # Create a new list to ensure SQLAlchemy detects the change
        settings.enabled_plugins = [p for p in settings.enabled_plugins if p != plugin_id]
        settings.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(settings)
        invalidate_enabled_plugins_cache(tenant_id)

    return {
        "tenant_id": tenant_id,
        "enabled_plugins": settings.enabled_plugins,
        "message": f"Plugin '{plugin_id}' disabled successfully"
    }


@router.get("/settings/{plugin_id}/config")
async def get_plugin_config(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """
    Get configuration for a specific plugin.
    Returns the plugin-specific configuration object (administrators only;
    values that look like credentials are masked).
    """
    tenant_id = current_user.tenant_id

    if current_user.role != "admin" and not _is_superuser(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can view plugin settings",
        )

    # Validate plugin ID
    # Normalize and validate. The previous bare ``plugin_id in _valid_plugins()``
    # check accepted unnormalized variants like "investments_foo" because the
    # discovered-plugin set is hyphen-normalized; ``_validate_plugin_id`` fixes
    # that by normalizing first, so the allowlist check below operates on the
    # same canonical form.
    plugin_id = _validate_plugin_id(plugin_id)

    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).first()

    if not settings:
        # Return empty config if settings don't exist
        return {
            "plugin_id": plugin_id,
            "config": {}
        }

    plugin_config = settings.plugin_config or {}
    shown = dict(plugin_config.get(plugin_id, {}))
    # Public-access settings (billing ids, the service account) are managed and
    # read through their own admin endpoint, not through this one.
    shown.pop(_PUBLIC_ACCESS_KEY, None)
    return {
        "plugin_id": plugin_id,
        "config": _mask_secrets(shown),
    }


@router.put("/settings/{plugin_id}/config")
async def update_plugin_config(
    plugin_id: str,
    payload: dict,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """
    Update configuration for a specific plugin.
    Requires admin role.

    Payload:
    {
        "config": {
            "enable_ai_import": true,  // Enable AI-powered import of holdings + transactions
            ...
        }
    }
    """

    tenant_id = current_user.tenant_id

    # Check if user is admin
    if current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can manage plugin settings"
        )

    # Normalize and validate. The previous bare ``plugin_id in _valid_plugins()``
    # check accepted unnormalized variants like "investments_foo" because the
    # discovered-plugin set is hyphen-normalized; ``_validate_plugin_id`` fixes
    # that by normalizing first, so the allowlist check below operates on the
    # same canonical form.
    plugin_id = _validate_plugin_id(plugin_id)

    # Same rule as enabling: an organization can only configure plugins a
    # super administrator granted to it.
    if not _is_superuser(current_user):
        if plugin_id not in _get_allowed_plugin_ids_for_tenant(db, tenant_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Plugin '{plugin_id}' has not been granted to your organization by a super administrator",
            )

    config = payload.get("config", {})
    if not isinstance(config, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="config must be a dictionary"
        )
    try:
        too_big = len(json.dumps(config)) > _MAX_PLUGIN_CONFIG_BYTES
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="config must be JSON-serializable",
        )
    if too_big:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="config is too large",
        )
    # Public access is changed only through /public-access, which validates it.
    config = {k: v for k, v in config.items() if k != _PUBLIC_ACCESS_KEY}

    # Get or create settings with a lock for update to prevent concurrent modification races
    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).with_for_update().first()

    if not settings:
        config = _restore_masked(config, {})
        settings = TenantPluginSettings(
            tenant_id=tenant_id,
            enabled_plugins=[],
            plugin_config={plugin_id: config}
        )
        db.add(settings)
    else:
        # Update plugin_config safely
        current_config = settings.plugin_config or {}
        existing_plugin_cfg = current_config.get(plugin_id, {})

        # Secrets the client sent back as the mask keep their stored value
        config = _restore_masked(config, existing_plugin_cfg)

        # Merge the new config, but preserve public_access which is managed separately
        new_plugin_cfg = dict(config)
        if _PUBLIC_ACCESS_KEY in existing_plugin_cfg:
            new_plugin_cfg[_PUBLIC_ACCESS_KEY] = existing_plugin_cfg[_PUBLIC_ACCESS_KEY]

        current_config[plugin_id] = new_plugin_cfg
        settings.plugin_config = current_config
        # Mark the column as modified so SQLAlchemy detects the change
        flag_modified(settings, 'plugin_config')
        settings.updated_at = datetime.now(timezone.utc)


    db.commit()
    db.refresh(settings)

    return {
        "plugin_id": plugin_id,
        "config": _mask_secrets(config),
        "message": f"Configuration for plugin '{plugin_id}' updated successfully"
    }


# ---------------------------------------------------------------------------
# Plugin public access configuration
# ---------------------------------------------------------------------------

_PUBLIC_ACCESS_KEY = "public_access"
_PUBLIC_ACCESS_DEFAULTS = {"enabled": False, "require_login": True, "stripe_price_id": None, "free_clicks": 0, "show_sidebar": False, "show_header": False}


class PublicAccessUpdate(BaseModel):
    enabled: bool
    require_login: bool
    stripe_price_id: str | None = None
    free_clicks: int = 0
    show_sidebar: bool = False
    show_header: bool = False
    manual_usage_tracking: bool = False
    service_user_email: str | None = None


def _get_public_access_config(plugin_config: dict | None, plugin_id: str) -> dict:
    """Extract public_access settings for a plugin, returning safe defaults."""
    cfg = (plugin_config or {}).get(plugin_id, {})
    pa = cfg.get(_PUBLIC_ACCESS_KEY, {})
    return {
        "enabled": bool(pa.get("enabled", False)),
        "require_login": bool(pa.get("require_login", True)),
        "stripe_price_id": pa.get("stripe_price_id", None),
        "free_clicks": int(pa.get("free_clicks", 0)),
        "show_sidebar": bool(pa.get("show_sidebar", False)),
        "show_header": bool(pa.get("show_header", False)),
        "manual_usage_tracking": bool(pa.get("manual_usage_tracking", False)),
        "service_user_email": pa.get("service_user_email", None),
    }


@router.get("/{plugin_id}/public-access")
async def get_plugin_public_access(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Get the public-access configuration for a plugin.
    Returns whether the plugin's public page is enabled and whether login is required.
    Admin-only.
    """
    if not _is_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only")

    plugin_id = _normalize_plugin_id(plugin_id)
    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == current_user.tenant_id
    ).first()

    pa = _get_public_access_config(settings.plugin_config if settings else None, plugin_id)

    # Include manifest public_page metadata so the UI knows the target path/label
    manifest = next((p for p in plugin_loader.get_registry() if p.get("name") == plugin_id), {})
    return {
        "plugin_id": plugin_id,
        "enabled": pa["enabled"],
        "require_login": pa["require_login"],
        "stripe_price_id": pa.get("stripe_price_id"),
        "free_clicks": pa.get("free_clicks", 0),
        "show_sidebar": pa.get("show_sidebar", False),
        "show_header": pa.get("show_header", False),
        "manual_usage_tracking": pa.get("manual_usage_tracking", False),
        "service_user_email": pa.get("service_user_email"),
        "public_page": manifest.get("public_page"),
    }


@router.put("/{plugin_id}/public-access")
async def update_plugin_public_access(
    plugin_id: str,
    payload: PublicAccessUpdate,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Update the public-access configuration for a plugin.
    Admin-only.
    """
    if not _is_admin(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only")

    if payload.show_sidebar and payload.show_header:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="show_sidebar and show_header are mutually exclusive. Enable only one.",
        )

    plugin_id = _normalize_plugin_id(plugin_id)

    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == current_user.tenant_id
    ).with_for_update().first()

    new_pa_config = {
        "enabled": payload.enabled,
        "require_login": payload.require_login,
        "stripe_price_id": payload.stripe_price_id,
        "free_clicks": payload.free_clicks,
        "show_sidebar": payload.show_sidebar,
        "show_header": payload.show_header,
        "manual_usage_tracking": payload.manual_usage_tracking,
        "service_user_email": payload.service_user_email,
    }

    if not settings:
        settings = TenantPluginSettings(
            tenant_id=current_user.tenant_id,
            enabled_plugins=[],
            plugin_config={plugin_id: {_PUBLIC_ACCESS_KEY: new_pa_config}},
        )
        db.add(settings)
    else:
        cfg = settings.plugin_config or {}
        plugin_cfg = cfg.get(plugin_id, {})
        plugin_cfg[_PUBLIC_ACCESS_KEY] = new_pa_config
        cfg[plugin_id] = plugin_cfg
        settings.plugin_config = cfg
        flag_modified(settings, "plugin_config")
        settings.updated_at = datetime.now(timezone.utc)

    db.commit()
    return {
        "plugin_id": plugin_id,
        "enabled": payload.enabled,
        "require_login": payload.require_login,
        "stripe_price_id": payload.stripe_price_id,
        "free_clicks": payload.free_clicks,
        "show_sidebar": payload.show_sidebar,
        "show_header": payload.show_header,
        "message": f"Public access for plugin '{plugin_id}' updated",
    }


@router.get("/public-config/{plugin_id}")
async def get_plugin_public_config(
    request: Request,
    plugin_id: str,
    tenant_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_master_db),
):
    """
    Return the public-access config for a plugin + tenant.
    No authentication required — used by the frontend to decide whether to render
    the public plugin page and whether to enforce login.

    tenant_id is optional: when omitted the tenant is resolved from the Host header
    subdomain (e.g. demo.yourfinanceworks.com → subdomain 'demo').
    """
    from core.models.models import Tenant

    # Normalize without validating against discovered plugins —
    # the plugin may be a sidecar not fully registered yet.
    plugin_id = plugin_id.strip().lower().replace("_", "-")

    # Prioritize explicitly passed tenant_id (for single-domain multi-org sharing via ?t=)
    resolved_tenant_id = tenant_id

    # Fallback to resolving from subdomain in Host header if no explicit tenant passed
    if resolved_tenant_id is None:
        host = request.headers.get("host", "").split(":")[0]  # strip port
        subdomain = host.split(".")[0] if "." in host else None

        if subdomain and subdomain != "localhost":
            tenant = db.query(Tenant).filter(Tenant.subdomain == subdomain).first()
            if tenant:
                resolved_tenant_id = tenant.id

    if resolved_tenant_id is None:
        return {"plugin_id": plugin_id, "enabled": False, "require_login": True, "public_page": None}

    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == resolved_tenant_id
    ).first()

    pa = _get_public_access_config(settings.plugin_config if settings else None, plugin_id)

    manifest = next((p for p in plugin_loader.get_registry() if p.get("name") == plugin_id), {})
    # ``stripe_price_id`` is intentionally not returned here. ``tenant_id`` is
    # an integer that an attacker can enumerate via the ``?tenant_id=`` query
    # param or by guessing subdomains, and the price ID is per-tenant pricing
    # data the public portal does not need — the UI only checks whether a
    # paywall is configured (truthiness) to decide whether to render the
    # paywall affordance. ``has_paywall: bool`` preserves that signal without
    # leaking the actual price ID.
    return {
        "plugin_id": plugin_id,
        "enabled": pa["enabled"],
        "require_login": pa["require_login"],
        "has_paywall": bool(pa.get("stripe_price_id")),
        "free_clicks": pa.get("free_clicks", 0),
        "show_sidebar": pa.get("show_sidebar", False),
        "show_header": pa.get("show_header", False),
        "manual_usage_tracking": pa.get("manual_usage_tracking", False),
        "public_page": manifest.get("public_page"),
    }


# ---------------------------------------------------------------------------
# Git-based plugin installation
# ---------------------------------------------------------------------------

@router.post("/install", status_code=status.HTTP_202_ACCEPTED)
async def install_plugin_from_git(
    payload: dict,
    background_tasks: BackgroundTasks,
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Start a background job that clones a git repository and installs it as a plugin.
    A server restart (and frontend rebuild if the plugin includes UI) is required
    after installation to activate the plugin.

    Payload:
    {
        "git_url": "https://github.com/org/my-plugin",
        "ref": "main"          // branch, tag, or commit (default: "main")
    }
    """
    if not _is_superuser(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only super administrators can install plugins",
        )

    git_url = str(payload.get("git_url", "")).strip()
    ref = str(payload.get("ref", "main")).strip() or "main"
    github_token = str(payload["github_token"]).strip() if payload.get("github_token") else None

    if not git_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="git_url is required",
        )

    try:
        job = start_install(git_url=git_url, ref=ref, github_token=github_token)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    background_tasks.add_task(run_install, job.job_id)

    return {
        "job_id": job.job_id,
        "message": "Installation started",
        "status_url": f"/api/v1/plugins/install/status/{job.job_id}",
    }


@router.get("/install/status/{job_id}")
async def get_install_status(
    job_id: str,
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Poll the status of a plugin installation job.
    Returns step-by-step progress and final result.
    """
    if not _is_superuser(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only super administrators can view installation status",
        )

    job = get_job(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Install job '{job_id}' not found",
        )

    return job.to_dict()


@router.post("/{plugin_id}/reinstall", status_code=status.HTTP_202_ACCEPTED)
async def reinstall_plugin_endpoint(
    plugin_id: str,
    payload: dict,
    background_tasks: BackgroundTasks,
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Re-install an externally installed plugin from its original git source.
    Requires admin role. Uses the URL and ref recorded at install time.
    A server restart is required after reinstallation.
    """
    if not _is_superuser(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only super administrators can reinstall plugins",
        )

    normalized = _normalize_plugin_id(plugin_id)

    if not plugin_loader.is_dynamic_plugin(normalized):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only externally installed plugins can be reinstalled",
        )

    # Prefer stored metadata; fall back to URL supplied in the request body
    # (needed for plugins installed before metadata tracking was added).
    meta = get_install_meta(normalized)
    git_url = (meta or {}).get("git_url") or str(payload.get("git_url", "")).strip()
    ref = (meta or {}).get("ref") or str(payload.get("ref", "main")).strip() or "main"

    if not git_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="git_url is required — install metadata not found for this plugin.",
        )

    github_token = str(payload["github_token"]).strip() if payload.get("github_token") else None

    try:
        job = start_install(git_url=git_url, ref=ref, github_token=github_token)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    background_tasks.add_task(run_install, job.job_id)

    return {
        "job_id": job.job_id,
        "message": "Reinstallation started",
        "status_url": f"/api/v1/plugins/install/status/{job.job_id}",
    }


@router.delete("/{plugin_id}/uninstall", status_code=status.HTTP_200_OK)
async def uninstall_plugin_endpoint(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Remove a plugin from disk and disable it for all tenants.
    Requires admin role. A server restart is required after uninstallation.
    """
    if not _is_superuser(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only super administrators can uninstall plugins",
        )

    normalized = _normalize_plugin_id(plugin_id)

    # Remove the files first and only then touch any organization's settings:
    # an unknown or built-in id must not wipe grants and then answer 404.
    try:
        uninstall_plugin(normalized)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Plugin '{normalized}' is not installed",
        )
    except Exception as exc:
        logger.error("Uninstall of plugin '%s' failed: %s", normalized, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Uninstall failed",
        )

    # Disable the plugin for all tenants that have it enabled
    all_settings = db.query(TenantPluginSettings).all()
    for ts in all_settings:
        if ts.enabled_plugins and normalized in ts.enabled_plugins:
            ts.enabled_plugins = [p for p in ts.enabled_plugins if p != normalized]
            ts.updated_at = datetime.now(timezone.utc)

    # Remove all super-admin grants for this plugin
    db.query(ServerPluginAccess).filter(
        ServerPluginAccess.plugin_id == normalized
    ).delete(synchronize_session=False)

    db.commit()
    invalidate_enabled_plugins_cache()

    return {
        "plugin_id": normalized,
        "message": f"Plugin '{normalized}' uninstalled. A server restart is required.",
        "restart_required": True,
    }

# ---------------------------------------------------------------------------
# Super-admin plugin access management
# ---------------------------------------------------------------------------

@router.get("/admin/access")
async def list_all_plugin_access(
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    List all plugin access grants across all tenants.
    Super admin only.
    """
    if not _is_superuser(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin only")

    grants = db.query(ServerPluginAccess).all()
    return {
        "grants": [
            {
                "id": g.id,
                "plugin_id": g.plugin_id,
                "tenant_id": g.tenant_id,
                "tenant_name": g.tenant.name if g.tenant else None,
                "granted_by_id": g.granted_by_id,
                "granted_at": g.granted_at,
            }
            for g in grants
        ]
    }


@router.get("/admin/tenants/{tenant_id}/access")
async def get_tenant_plugin_access(
    tenant_id: int,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    List plugins granted to a specific tenant.
    Super admin only.
    """
    if not _is_superuser(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin only")

    grants = db.query(ServerPluginAccess).filter(
        ServerPluginAccess.tenant_id == tenant_id
    ).all()
    return {"tenant_id": tenant_id, "allowed_plugins": [g.plugin_id for g in grants]}


@router.post("/admin/tenants/{tenant_id}/access", status_code=status.HTTP_201_CREATED)
async def grant_plugin_access(
    tenant_id: int,
    payload: dict,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Grant a plugin to a tenant so tenant admins can enable it.
    Super admin only.

    Payload: {"plugin_id": "investments"}
    """
    if not _is_superuser(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin only")

    plugin_id = _validate_plugin_id(str(payload.get("plugin_id", "")))

    tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    existing = db.query(ServerPluginAccess).filter(
        ServerPluginAccess.plugin_id == plugin_id,
        ServerPluginAccess.tenant_id == tenant_id,
    ).first()
    if existing:
        return {"message": "Already granted", "plugin_id": plugin_id, "tenant_id": tenant_id}

    grant = ServerPluginAccess(
        plugin_id=plugin_id,
        tenant_id=tenant_id,
        granted_by_id=current_user.id,
    )
    db.add(grant)
    db.commit()
    db.refresh(grant)

    return {
        "message": f"Plugin '{plugin_id}' granted to tenant {tenant_id}",
        "plugin_id": plugin_id,
        "tenant_id": tenant_id,
        "granted_at": grant.granted_at,
    }


@router.delete("/admin/tenants/{tenant_id}/access/{plugin_id}", status_code=status.HTTP_200_OK)
async def revoke_plugin_access(
    tenant_id: int,
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    Revoke a plugin grant from a tenant.
    Also disables the plugin for that tenant if currently enabled.
    Super admin only.
    """
    if not _is_superuser(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin only")

    normalized = _normalize_plugin_id(plugin_id)

    grant = db.query(ServerPluginAccess).filter(
        ServerPluginAccess.plugin_id == normalized,
        ServerPluginAccess.tenant_id == tenant_id,
    ).first()
    if not grant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No grant found for plugin '{normalized}' and tenant {tenant_id}",
        )

    db.delete(grant)

    # Also disable the plugin for the tenant if enabled
    settings = db.query(TenantPluginSettings).filter(
        TenantPluginSettings.tenant_id == tenant_id
    ).first()
    if settings and normalized in (settings.enabled_plugins or []):
        settings.enabled_plugins = [p for p in settings.enabled_plugins if p != normalized]
        settings.updated_at = datetime.now(timezone.utc)

    db.commit()
    invalidate_enabled_plugins_cache(tenant_id)
    return {"message": f"Plugin '{normalized}' revoked from tenant {tenant_id}"}


@router.get("/admin/plugins/{plugin_id}/tenants")
async def get_plugin_tenant_access(
    plugin_id: str,
    db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user),
):
    """
    List tenants that have been granted access to a plugin.
    Super admin only.
    """
    if not _is_superuser(current_user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin only")

    normalized = _normalize_plugin_id(plugin_id)
    grants = db.query(ServerPluginAccess).filter(
        ServerPluginAccess.plugin_id == normalized
    ).all()
    return {
        "plugin_id": normalized,
        "tenants": [
            {"tenant_id": g.tenant_id, "tenant_name": g.tenant.name if g.tenant else None}
            for g in grants
        ],
    }


# --- Plugin Payment & Paywall Helper Functions ---

def get_tenant_payment_settings(tenant_id: int):
    try:
        session_factory = tenant_db_manager.get_tenant_session(tenant_id)
        db = session_factory()
        try:
            setting = db.query(TenantSettings).filter(TenantSettings.key == "payment_settings").first()
            if not setting or not setting.value:
                return None

            settings_val = setting.value
            stripe_cfg = settings_val.get("stripe", {})
            if not stripe_cfg.get("enabled"):
                return None

            return stripe_cfg
        finally:
            db.close()
    except Exception as e:
        logger.error(f"Error fetching tenant payment settings for {tenant_id}: {e}")
        return None

class CheckoutRequest(BaseModel):
    tenant_id: int
    plugin_user_id: int
    access_token: str

class PortalRequest(BaseModel):
    tenant_id: int
    plugin_user_id: int
    access_token: str
    return_url: Optional[str] = None

class IncrementUsageRequest(BaseModel):
    tenant_id: int
    plugin_user_id: int
    access_token: str
    # Positive and small: the counter only goes up, and one call cannot jump it
    # past a plan's limit (or, as a negative number, undo earlier use).
    amount: int = Field(default=1, ge=1, le=100)

# --- Plugin Payment & Paywall Endpoints ---

@router.post("/{plugin_id}/public-paywall/checkout")
async def plugin_paywall_checkout(
    plugin_id: str,
    payload: CheckoutRequest,
    request: Request,
    db: Session = Depends(get_master_db)
):
    token_claims = _validate_plugin_user_token(payload.access_token, payload.tenant_id, payload.plugin_user_id)
    # Normalize plugin ID to match config keys (e.g. "statement_tools" -> "statement-tools")
    plugin_id = _normalize_plugin_id(plugin_id)

    plugin_user = db.query(PluginUser).filter(
        PluginUser.id == payload.plugin_user_id,
        PluginUser.tenant_id == payload.tenant_id,
        PluginUser.plugin_id == plugin_id
    ).first()

    if not plugin_user:
        logger.error(f"Plugin user not found: id={payload.plugin_user_id}, tenant={payload.tenant_id}, plugin={plugin_id}")
        raise HTTPException(status_code=404, detail="Plugin user not found")
    _ensure_token_current(token_claims, plugin_user)

    # Get Stripe credentials for the tenant from their own DB
    stripe_cfg = get_tenant_payment_settings(payload.tenant_id)
    if not stripe_cfg or not stripe_cfg.get("secretKey"):
        logger.error(f"Payments not configured for tenant {payload.tenant_id}")
        raise HTTPException(status_code=400, detail="Payments are not configured by the organization")

    # Get the price_id from the plugin config
    plugin_settings = db.query(TenantPluginSettings).filter(TenantPluginSettings.tenant_id == payload.tenant_id).first()
    if not plugin_settings or plugin_id not in plugin_settings.enabled_plugins:
        logger.error(f"Plugin {plugin_id} not enabled for tenant {payload.tenant_id}")
        raise HTTPException(status_code=403, detail="Plugin not available")

    cfg = plugin_settings.plugin_config or {}
    p_cfg = cfg.get(plugin_id, {})
    pa = p_cfg.get("public_access", {})

    if not pa.get("enabled"):
        logger.error(f"Public access not enabled for plugin {plugin_id} (tenant {payload.tenant_id})")
        raise HTTPException(status_code=403, detail="Plugin not public")

    stripe_price_id = pa.get("stripe_price_id")
    if not stripe_price_id:
        logger.error(f"Stripe price ID missing for plugin {plugin_id} (tenant {payload.tenant_id})")
        raise HTTPException(status_code=400, detail="A price has not been set for this plugin")

    stripe.api_key = stripe_cfg.get("secretKey")

    # Create or retrieve customer
    customer_id = plugin_user.stripe_customer_id
    if not customer_id:
        try:
            customer = stripe.Customer.create(
                email=plugin_user.email,
                metadata={"tenant_id": payload.tenant_id, "plugin_id": plugin_id, "plugin_user_id": plugin_user.id}
            )
            customer_id = customer.id
            plugin_user.stripe_customer_id = customer_id
            db.commit()
        except stripe.StripeError as e:
            logger.error(f"Stripe error creating customer: {e}")
            raise HTTPException(status_code=500, detail="Error communicating with Stripe")

    success_url = f"{request.base_url}p/{plugin_id}?t={payload.tenant_id}&payment=success"
    cancel_url = f"{request.base_url}p/{plugin_id}?t={payload.tenant_id}&payment=cancel"

    try:
        session = stripe.checkout.Session.create(
            customer=customer_id,
            payment_method_types=['card'],
            line_items=[{
                'price': stripe_price_id,
                'quantity': 1,
            }],
            mode='subscription', 
            success_url=success_url,
            cancel_url=cancel_url,
        )
        return {"checkout_url": session.url}
    except stripe.StripeError as e:
        logger.error(f"Stripe error creating checkout session: {e}")
        raise HTTPException(status_code=500, detail="Error communicating with Stripe")

@router.post("/{plugin_id}/public-paywall/portal")
async def create_plugin_payment_portal(
    plugin_id: str,
    payload: PortalRequest,
    request: Request,
    db: Session = Depends(get_master_db)
):
    """
    Create a Stripe Customer Portal session for a plugin user to manage their payment methods.
    Only allows users who already have a Stripe customer ID (i.e., have attempted checkout before).
    Requires a valid plugin access token to verify the caller owns the plugin_user_id.
    """
    token_claims = _validate_plugin_user_token(payload.access_token, payload.tenant_id, payload.plugin_user_id)

    plugin_id = _normalize_plugin_id(plugin_id)

    plugin_user = db.query(PluginUser).filter(
        PluginUser.id == payload.plugin_user_id,
        PluginUser.tenant_id == payload.tenant_id,
        PluginUser.plugin_id == plugin_id
    ).first()

    if not plugin_user:
        raise HTTPException(status_code=404, detail="Plugin user not found")
    _ensure_token_current(token_claims, plugin_user)

    if not plugin_user.stripe_customer_id:
        raise HTTPException(
            status_code=400,
            detail="No active payment record found. Please subscribe to the plugin first."
        )

    stripe_cfg = get_tenant_payment_settings(payload.tenant_id)
    if not stripe_cfg or not stripe_cfg.get("secretKey"):
        raise HTTPException(status_code=400, detail="Payments are not configured by the organization")

    stripe.api_key = stripe_cfg["secretKey"]

    # Prefer an explicit return_url from the caller (the plugin page itself knows its own URL).
    # Fall back to the plugin's public_page ui_entry from the manifest; avoid the /p/ iframe
    # route because it does not reliably forward query parameters.
    if payload.return_url:
        return_url = payload.return_url
    else:
        manifest = next(
            (m for m in plugin_loader.get_registry() if m.get("name") == plugin_id or m.get("id") == plugin_id),
            {}
        )
        ui_entry = (manifest.get("public_page") or {}).get("ui_entry")
        if ui_entry:
            return_url = f"{ui_entry}?t={payload.tenant_id}"
        else:
            return_url = f"{request.base_url}plugins/{plugin_id}/public/?t={payload.tenant_id}"

    try:
        session = stripe.billing_portal.Session.create(
            customer=plugin_user.stripe_customer_id,
            return_url=return_url,
        )
        return {"portal_url": session.url}
    except stripe.StripeError as e:
        logger.error(f"Stripe error creating portal session: {e}")
        raise HTTPException(status_code=500, detail="Error communicating with Stripe")

@router.post("/{plugin_id}/public-paywall/status")
async def plugin_paywall_status(
    plugin_id: str,
    payload: CheckoutRequest,
    db: Session = Depends(get_master_db)
):
    token_claims = _validate_plugin_user_token(payload.access_token, payload.tenant_id, payload.plugin_user_id)
    # Normalize plugin ID
    plugin_id = _normalize_plugin_id(plugin_id)

    plugin_user = db.query(PluginUser).filter(
        PluginUser.id == payload.plugin_user_id,
        PluginUser.tenant_id == payload.tenant_id,
        PluginUser.plugin_id == plugin_id
    ).first()

    is_paid = False
    usage_count = 0
    free_clicks = 0

    if not plugin_user:
        logger.warning(f"Paywall status check: Plugin user not found for id={payload.plugin_user_id}, tenant={payload.tenant_id}, plugin={plugin_id}. Returning default trial state.")
    else:
        _ensure_token_current(token_claims, plugin_user)
        usage_count = plugin_user.usage_count or 0
        # Get Stripe credentials for the tenant
        stripe_cfg = get_tenant_payment_settings(payload.tenant_id)
        if stripe_cfg and stripe_cfg.get("secretKey") and plugin_user.stripe_customer_id:
            stripe.api_key = stripe_cfg["secretKey"]
            try:
                subscriptions = stripe.Subscription.list(
                    customer=plugin_user.stripe_customer_id,
                    status="active"
                )
                if subscriptions.data:
                    is_paid = True
            except Exception as e:
                logger.error(f"Error checking Stripe subscription: {e}")

    # Also check free click limit
    settings_record = db.query(TenantPluginSettings).filter(TenantPluginSettings.tenant_id == payload.tenant_id).first()
    pa_cfg = _get_public_access_config(settings_record.plugin_config if settings_record else None, plugin_id)

    free_clicks = pa_cfg.get("free_clicks", 0)

    return {
        "plugin_id": plugin_id,
        "is_paid": is_paid,
        "usage_count": usage_count,
        "free_clicks": free_clicks,
        "trial_limit_reached": not is_paid and free_clicks > 0 and usage_count >= free_clicks
    }

@router.post("/{plugin_id}/public-paywall/increment-usage")
async def increment_plugin_usage(
    plugin_id: str,
    payload: IncrementUsageRequest,
    db: Session = Depends(get_master_db),
):
    """
    Increment the usage count for a plugin user.
    """
    token_claims = _validate_plugin_user_token(payload.access_token, payload.tenant_id, payload.plugin_user_id)
    plugin_id = _normalize_plugin_id(plugin_id)

    plugin_user = db.query(PluginUser).filter(
        PluginUser.id == payload.plugin_user_id,
        PluginUser.tenant_id == payload.tenant_id,
        PluginUser.plugin_id == plugin_id
    ).first()

    if not plugin_user:
        raise HTTPException(status_code=404, detail="Plugin user not found")
    _ensure_token_current(token_claims, plugin_user)

    # Initialize usage_count if it's None
    if plugin_user.usage_count is None:
        plugin_user.usage_count = 0

    plugin_user.usage_count += payload.amount
    db.commit()

    return {"usage_count": plugin_user.usage_count}
