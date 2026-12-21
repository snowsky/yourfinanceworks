"""
Shared auth dependencies and response types for the Tools API.
Reuses auth from developer_api to avoid duplication.
"""
from typing import Any, Generic, Optional, TypeVar

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from commercial.developer_api.router import (
    _check_domain_access,
    get_api_auth_context,
    get_tenant_db,
)
from core.models.database import get_master_db
from core.utils.rbac import require_component_permission
from core.services.external_api_auth_service import AuthContext, Permission

__all__ = [
    "audit_tool_write",
    "get_api_auth_context",
    "get_tenant_db",
    "get_master_db",
    "_check_domain_access",
    "AuthContext",
    "Permission",
    "ToolResponse",
    "require_write",
]

T = TypeVar("T")


class ToolResponse(BaseModel, Generic[T]):
    """Consistent response envelope for all Tools API endpoints."""

    success: bool
    data: Optional[Any] = None
    error: Optional[str] = None
    count: Optional[int] = None
    message: Optional[str] = None

    class Config:
        arbitrary_types_allowed = True


def require_write(auth_context: AuthContext, db: Session, component: str) -> None:
    """Raise 403 if the API key does not have write permission (or is a sandbox key)."""
    if auth_context.is_sandbox:
        raise HTTPException(status_code=403, detail="Sandbox API keys cannot make changes through the tools API")
    if Permission.WRITE not in auth_context.permissions and not auth_context.is_admin:
        raise HTTPException(status_code=403, detail="Write permission required")
    if auth_context.user is not None:
        require_component_permission(db, auth_context.user, component, "user", "write via tools API")


def audit_tool_write(
    db: Session,
    auth_context: AuthContext,
    action: str,
    resource_type: str,
    resource_id,
    resource_name: Optional[str] = None,
    details: Optional[dict] = None,
) -> None:
    """Record a tools-API write in the tenant audit log (best effort)."""
    import logging

    from core.utils.audit import log_audit_event

    try:
        log_audit_event(
            db=db,
            user_id=int(auth_context.user_id) if auth_context.user_id else 0,
            user_email=auth_context.email or f"api_key:{auth_context.api_key_id}",
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            resource_name=resource_name,
            details={"via": "tools_api", "api_key_id": auth_context.api_key_id, **(details or {})},
            status="success",
        )
    except Exception as exc:  # never fail a completed write because the audit row failed
        logging.getLogger(__name__).warning("Tools API audit log failed: %s", exc)
