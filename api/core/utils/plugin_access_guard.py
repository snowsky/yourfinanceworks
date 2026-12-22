"""
Dependency helpers for cross-plugin access enforcement.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from core.models.database import get_master_db, get_tenant_context
from core.models.models import MasterUser
from core.routers.auth import get_current_user
from core.services.plugin_access_control_service import PluginAccessControlService
from core.utils.plugin_context import set_current_plugin_id
from plugins.loader import plugin_loader


def _normalize_plugin_id(plugin_id: str) -> str:
    return plugin_id.strip().lower().replace("_", "-")


# ---------------------------------------------------------------------------
# Per-organization "is this plugin enabled?" gate
# ---------------------------------------------------------------------------
#
# A plugin can only be enabled for an organization that a super admin granted
# it to, and revoking a grant also disables it, so "enabled" is the one thing
# the server has to check.  Without this gate, any signed-in member of any
# organization could call a plugin's API directly whether or not it was ever
# enabled for them (enabling only changed what the UI showed).
#
# The enabled list is cached for a few seconds per organization.  Enable,
# disable, grant revocation and uninstall clear this process's cache; other API
# replicas pick the change up within the TTL.

_ENABLED_CACHE_TTL_SECONDS = 10.0
_enabled_cache: dict[int, tuple[float, frozenset[str]]] = {}
_enabled_cache_lock = threading.Lock()


def invalidate_enabled_plugins_cache(tenant_id: Optional[int] = None) -> None:
    """Forget cached enabled-plugin lists (one organization, or all)."""
    with _enabled_cache_lock:
        if tenant_id is None:
            _enabled_cache.clear()
        else:
            _enabled_cache.pop(tenant_id, None)


def _enabled_plugins_for_tenant(tenant_id: int) -> frozenset[str]:
    now = time.monotonic()
    with _enabled_cache_lock:
        hit = _enabled_cache.get(tenant_id)
    if hit is not None and now - hit[0] < _ENABLED_CACHE_TTL_SECONDS:
        return hit[1]

    from core.models.database import SessionLocal
    from core.models.models import TenantPluginSettings

    db = SessionLocal()
    try:
        row = (
            db.query(TenantPluginSettings.enabled_plugins)
            .filter(TenantPluginSettings.tenant_id == tenant_id)
            .first()
        )
    finally:
        db.close()

    enabled = frozenset(
        _normalize_plugin_id(p) for p in ((row[0] if row else None) or []) if isinstance(p, str)
    )
    with _enabled_cache_lock:
        _enabled_cache[tenant_id] = (now, enabled)
    return enabled


def is_plugin_enabled_for_tenant(tenant_id: int, plugin_id: str) -> bool:
    return _normalize_plugin_id(plugin_id) in _enabled_plugins_for_tenant(tenant_id)


def require_plugin_enabled(plugin_id: str):
    """
    Refuse the request unless the caller's organization has this plugin enabled.

    The organization comes from the tenant context the middleware set from the
    verified login token.  A request with no organization at all is left to the
    route's own authentication (every plugin route requires a signed-in user,
    so it is refused there).
    """
    normalized = _normalize_plugin_id(plugin_id)

    def _dependency() -> None:
        tenant_id = get_tenant_context()
        if tenant_id is None:
            return
        if is_plugin_enabled_for_tenant(tenant_id, normalized):
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            # A plain string: the web client's 403 handler calls string methods
            # on ``detail``.
            detail=f"The '{normalized}' plugin is not enabled for your organization.",
        )

    return _dependency


def _access_type_from_method(method: str) -> str:
    return "read" if method.upper() in {"GET", "HEAD", "OPTIONS"} else "write"


def require_plugin_access(target_plugin_id: str):
    """
    Require per-user approval when one plugin calls another plugin's API.

    Enforcement is activated only when the request includes `X-Plugin-Caller`.
    Direct user requests without this header are unaffected.
    """
    normalized_target = _normalize_plugin_id(target_plugin_id)

    async def _dependency(
        request: Request,
        master_db: Session = Depends(get_master_db),
        current_user: MasterUser = Depends(get_current_user),
    ) -> None:
        source_header = request.headers.get("X-Plugin-Caller")
        if not source_header:
            return

        source_plugin = _normalize_plugin_id(source_header)
        if source_plugin == normalized_target:
            return

        valid_plugins = plugin_loader.get_valid_plugin_ids()
        if source_plugin not in valid_plugins:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "INVALID_PLUGIN_CALLER",
                    "message": f"Unknown plugin caller '{source_plugin}'",
                },
            )

        if normalized_target not in valid_plugins:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error_code": "PLUGIN_GUARD_CONFIGURATION_ERROR",
                    "message": f"Target plugin '{normalized_target}' is not registered",
                },
            )

        access_service = PluginAccessControlService(master_db)
        decision = access_service.check_or_request_access(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            source_plugin=source_plugin,
            target_plugin=normalized_target,
            access_type=_access_type_from_method(request.method),
            reason=f"{request.method} {request.url.path}",
            requested_path=request.url.path,
        )

        if decision.granted:
            # Set the persistent context for database isolation
            set_current_plugin_id(source_plugin)
            return

        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={
                "error_code": "PLUGIN_ACCESS_APPROVAL_REQUIRED",
                "message": (
                    f"Plugin '{source_plugin}' needs your approval to access "
                    f"'{normalized_target}' plugin data."
                ),
                "request": decision.request,
            },
        )

    return _dependency
