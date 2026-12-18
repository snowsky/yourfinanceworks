from fastapi import Depends, HTTPException, status, Request
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from typing import Optional
import logging

from core.models.database import get_master_db, set_tenant_context
from core.models.models import MasterUser
from core.routers.auth import security as jwt_security, get_current_user
from core.services.external_api_auth_service import ExternalAPIAuthService

logger = logging.getLogger(__name__)
external_auth_service = ExternalAPIAuthService()

async def get_current_sync_auth(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(jwt_security),
    db: Session = Depends(get_master_db)
) -> MasterUser:
    """
    Dependency that supports both JWT (Bearer) and Static API Key (Bearer) for sync.
    If the token looks like a JWT, it validates it normally via get_current_user.
    If it looks like an API key (e.g. starts with ak_), it validates via API client.
    """
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials

    # 1. Try treating as JWT first by delegating to get_current_user
    try:
        user = get_current_user(request=request, credentials=credentials, db=db)
        if user and user.tenant_id:
            set_tenant_context(user.tenant_id)
        return user
    except HTTPException as e:
        # If it failed but it looks like an API key, we try the fallback
        if not token.startswith("ak_"):
            raise e

    # 2. Try treating as Static API Key
    if token.startswith("ak_"):
        from core.utils.client_ip import get_client_ip

        client_ip = get_client_ip(request)
        auth_context = await external_auth_service.authenticate_api_key(db, token, client_ip)

        if auth_context and auth_context.is_authenticated:
            # auth_context.user is the key owner scoped to the key's tenant (tenant_id and
            # per-tenant membership role), already checked for active membership/tenant.
            # Use it so role checks and the tenant DB refer to the same tenant.
            user = auth_context.user
            if user is not None and user.is_active and user.tenant_id:
                set_tenant_context(user.tenant_id)
                return user

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired token. Please log in again or check your API key.",
        headers={"WWW-Authenticate": "Bearer"},
    )
