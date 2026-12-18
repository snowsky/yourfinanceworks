"""
Authentication middleware for external API integration (API keys and sidecar trust).
"""

import logging
from types import SimpleNamespace

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from core.models.database import get_master_db, set_tenant_context
from core.services.external_api_auth_service import ExternalAPIAuthService
from core.utils.client_ip import get_client_ip

logger = logging.getLogger(__name__)

# Paths that require an API key or the sidecar internal secret.
API_KEY_REQUIRED_PREFIXES = (
    "/api/v1/external-transactions/",
    "/api/v1/external/",
    "/api/v1/tools/",
)

# Endpoints that enforce the per-key rate limit themselves (avoid double counting).
SELF_RATE_LIMITED_PREFIXES = (
    "/api/v1/external-transactions/batch-processing",
    "/api/v1/external/statements/process",
)


class ExternalAPIAuthMiddleware(BaseHTTPMiddleware):
    """Authentication middleware for external API endpoints."""

    def __init__(self, app):
        super().__init__(app)
        self.auth_service = ExternalAPIAuthService()

    async def dispatch(self, request: Request, call_next) -> Response:
        """Process external API authentication and authorization."""

        # Allow OPTIONS requests (CORS preflight) to pass through without authentication
        if request.method == "OPTIONS":
            return await call_next(request)

        # Skip authentication for certain paths
        if self._should_skip_auth(request.url.path):
            return await call_next(request)

        # Only apply to external API endpoints
        if not self._is_external_api_endpoint(request.url.path):
            return await call_next(request)

        # Get database session
        db_gen = get_master_db()
        db = next(db_gen)

        try:
            # For API client endpoints, require API key authentication
            if request.url.path.startswith(API_KEY_REQUIRED_PREFIXES):
                # Try internal secret for sidecar trust
                internal_secret = request.headers.get("X-Internal-Secret")
                if internal_secret:
                    # Extract identifying headers forwarded by sidecar
                    tenant_id_str = (
                        request.headers.get("X-Plugin-Tenant-Id") or
                        request.headers.get("X-Public-Tenant-Id") or
                        request.headers.get("X-Tenant-Id")
                    )
                    user_email = request.headers.get("X-Plugin-User-Email") or request.headers.get("X-User-Email")
                    plugin_id = request.headers.get("X-Plugin-Id")

                    try:
                        tenant_id = int(tenant_id_str) if tenant_id_str else None
                    except ValueError:
                        tenant_id = None

                    auth_context = await self.auth_service.authenticate_internal_secret(
                        db, internal_secret, tenant_id, user_email, plugin_id
                    )

                    if auth_context and auth_context.is_authenticated:
                        request.state.auth = auth_context
                        if auth_context.tenant_id:
                            set_tenant_context(auth_context.tenant_id)
                        return await call_next(request)

                # Try API key from X-API-Key header or Authorization: Bearer <key>
                api_key = request.headers.get("X-API-Key")
                if not api_key:
                    auth_header = request.headers.get("Authorization", "")
                    if auth_header.startswith("Bearer "):
                        api_key = auth_header[7:]
                if api_key:
                    client_ip = get_client_ip(request)
                    auth_context = await self.auth_service.authenticate_api_key(db, api_key, client_ip)

                    if auth_context and auth_context.is_authenticated:
                        limited = await self._enforce_rate_limit(request, auth_context, db)
                        if limited is not None:
                            return limited
                        # Set auth context on request
                        request.state.auth = auth_context
                        # Set tenant context so get_db() works in route handlers
                        if auth_context.tenant_id:
                            set_tenant_context(auth_context.tenant_id)
                        return await call_next(request)
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Invalid API key"}
                    )

                # If no API key or secret provided for API client endpoints, return unauthorized
                return JSONResponse(
                    status_code=401,
                    content={"detail": "API key or Internal Secret required"}
                )

            # For UI endpoints, let them pass through (they use JWT auth from other middleware)
            request.state.auth = None
            return await call_next(request)

        except Exception as e:
            logger.error(f"External API authentication error: {e}")
            return JSONResponse(
                status_code=500,
                content={"detail": "Internal authentication error"}
            )

        finally:
            db.close()

    async def _enforce_rate_limit(self, request: Request, auth_context, db):
        """Return a 429 response when the API key is over its per-minute/hour/day limit."""
        if request.url.path.startswith(SELF_RATE_LIMITED_PREFIXES):
            return None
        limits = getattr(auth_context, "rate_limits", None)
        if not auth_context.client_id or not limits:
            return None
        client = SimpleNamespace(
            client_id=auth_context.client_id,
            rate_limit_per_minute=limits.get("per_minute"),
            rate_limit_per_hour=limits.get("per_hour"),
            rate_limit_per_day=limits.get("per_day"),
            custom_quotas=auth_context.custom_quotas or None,
        )
        allowed, message, retry_after = await self.auth_service.check_rate_limits(db, client)
        if allowed:
            return None
        headers = {"Retry-After": str(retry_after)} if retry_after else {}
        return JSONResponse(
            status_code=429,
            content={"detail": message or "Rate limit exceeded"},
            headers=headers,
        )

    def _should_skip_auth(self, path: str) -> bool:
        """Check if authentication should be skipped for this path."""
        skip_paths = [
            "/",
            "/health",
            "/docs",
            "/redoc",
            "/openapi.json",
            "/favicon.ico",
            "/api/v1/auth/login",
            "/api/v1/auth/register",
            "/api/v1/auth/device/start",
            "/api/v1/auth/device/verify",
            "/api/v1/auth/device/token",
        ]

        # Skip JWT-authenticated API management endpoints
        skip_prefixes = [
            "/api/v1/external-auth/api-keys",  # API key management (uses JWT auth)
            "/api/v1/external-auth/oauth/clients",  # OAuth client management
            "/api/v1/external-auth/admin",  # Admin endpoints
            "/api/v1/external-auth/permissions",  # Permission management
            "/api/v1/external-transactions/ui"  # UI endpoints for external transactions
        ]

        if any(path == skip_path for skip_path in skip_paths):
            return True
        if any(path.startswith(prefix) for prefix in skip_prefixes):
            return True
        return False

    def _is_external_api_endpoint(self, path: str) -> bool:
        """Check if this is an external API endpoint that requires special auth."""
        api_client_paths = [
            "/api/v1/external-transactions/transactions",
            "/api/v1/external-transactions/batch-processing",  # Batch processing uses API keys
            "/api/v1/external-auth",
            "/api/v1/external/",  # Developer API endpoints
            "/api/v1/tools/",     # Tools API endpoints (agent-consumable read+write)
            "/api/v1/statements/",  # External bank statement API
        ]
        return any(path.startswith(api_path) for api_path in api_client_paths)
