"""
External API authentication service for managing API keys and OAuth tokens.
"""

import asyncio
from types import SimpleNamespace
import hashlib
import hmac
import secrets
import logging
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List, Tuple
from urllib.parse import urlsplit
from sqlalchemy.orm import Session
from passlib.context import CryptContext
import httpx

from core.utils.outbound_url import resolve_public_webhook_target
from core.models.models import MasterUser, Tenant, user_tenant_association
from core.models.api_models import APIClient

logger = logging.getLogger(__name__)


class AuthContext:
    """Authentication context for API requests."""

    def __init__(
        self,
        user_id: Optional[str] = None,
        username: Optional[str] = None,
        email: Optional[str] = None,
        roles: Optional[List[str]] = None,
        permissions: Optional[set] = None,
        api_key_id: Optional[str] = None,
        authentication_method: Optional[str] = None,
        is_authenticated: bool = False,
        is_admin: bool = False,
        tenant_id: Optional[int] = None,
        is_sandbox: bool = False,
        allowed_document_types: Optional[List[str]] = None,
        custom_quotas: Optional[Dict[str, Any]] = None,
        user: Optional[MasterUser] = None,
        client_id: Optional[str] = None,
        api_key_prefix: Optional[str] = None,
        rate_limits: Optional[Dict[str, Optional[int]]] = None,
    ):
        self.user_id = user_id
        self.username = username
        self.email = email
        self.roles = roles or []
        self.permissions = permissions or set()
        self.api_key_id = api_key_id
        self.authentication_method = authentication_method
        self.is_authenticated = is_authenticated
        self.is_admin = is_admin
        self.tenant_id = tenant_id
        self.is_sandbox = is_sandbox
        self.allowed_document_types = allowed_document_types or []
        self.custom_quotas = custom_quotas or {}
        self.user = user
        self.client_id = client_id
        self.api_key_prefix = api_key_prefix or "api"
        self.rate_limits = rate_limits


class Permission:
    """Permission constants."""

    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    ADMIN = "admin"
    USER_MANAGEMENT = "user_management"
    INVOICE_READ = "invoice_read"
    INVOICE_WRITE = "invoice_write"
    EXPENSE_READ = "expense_read"
    EXPENSE_WRITE = "expense_write"
    TRANSACTION_PROCESSING = "transaction_processing"
    DOCUMENT_PROCESSING = "document_processing"


class AuthenticationMethod:
    """Authentication method constants."""

    API_KEY = "api_key"
    OAUTH2 = "oauth2"
    JWT = "jwt"
    INTERNAL_SECRET = "internal_secret"


class ExternalAPIAuthService:
    """Service for external API authentication and authorization."""

    def __init__(self):
        self.pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
        # Sidecar trust uses its own shared secret, never the user-JWT signing key.
        from config import config

        self.internal_secret = config.YFW_SECRET_KEY or ""

    def hash_api_key(self, api_key: str) -> str:
        """Hash an API key for secure storage."""
        return hashlib.sha256(api_key.encode()).hexdigest()

    def verify_api_key(self, api_key: str, hashed_key: str) -> bool:
        """Verify an API key against its hash."""
        return self.hash_api_key(api_key) == hashed_key

    def generate_api_key(self) -> str:
        """Generate a secure API key."""
        return f"ak_{secrets.token_urlsafe(32)}"

    def get_api_key_prefix(self, api_key: str) -> str:
        """Get the first 8 characters of API key for identification."""
        return api_key[:8] + "..."

    @staticmethod
    def api_client_usable(api_client: Optional[APIClient], client_ip: str) -> bool:
        """Status, revocation, expiry and IP allow-list checks shared by every API-key path."""
        from core.utils.client_ip import ip_in_allowlist

        if api_client is None:
            return False
        if not api_client.is_active or api_client.revoked_at is not None:
            return False
        if (api_client.status or "active") != "active":
            return False
        expires_at = getattr(api_client, "expires_at", None)
        if expires_at is not None:
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at <= datetime.now(timezone.utc):
                return False
        if not ip_in_allowlist(client_ip, api_client.allowed_ip_addresses):
            return False
        return True

    def _selected_tenant_user(self, db: Session, user: MasterUser, tenant_id: int):
        """Resolve current tenant authority without changing the persisted master user."""
        if not user or not user.is_active or not tenant_id:
            return None
        tenant = db.query(Tenant).filter(Tenant.id == tenant_id).first()
        if not tenant or not tenant.is_active or not tenant.is_enabled or tenant.archived_at:
            return None
        membership = db.query(user_tenant_association).filter(
            user_tenant_association.c.user_id == user.id,
            user_tenant_association.c.tenant_id == tenant_id,
        ).first()
        if membership is not None and not membership.is_active:
            return None
        if tenant_id != user.tenant_id and membership is None:
            return None
        selected = SimpleNamespace(**{
            column.key: getattr(user, column.key)
            for column in MasterUser.__table__.columns
        })
        selected.tenant_id = tenant_id
        selected.role = membership.role if membership is not None else user.role
        return selected

    async def authenticate_api_key(
        self, db: Session, api_key: str, client_ip: str
    ) -> Optional[AuthContext]:
        """Authenticate using API key and return auth context."""

        if not api_key:
            return None

        # Hash the provided API key
        api_key_hash = self.hash_api_key(api_key)

        # Find matching API client
        api_client = (
            db.query(APIClient)
            .filter(APIClient.api_key_hash == api_key_hash, APIClient.is_active == True)
            .first()
        )

        if not self.api_client_usable(api_client, client_ip):
            return None

        # Update usage statistics
        api_client.last_used_at = datetime.now(timezone.utc)
        api_client.total_requests += 1
        db.commit()

        # Get user information
        user = db.query(MasterUser).filter(MasterUser.id == api_client.user_id).first()
        if not user or not user.is_active:
            return None

        user = self._selected_tenant_user(db, user, api_client.tenant_id)
        if user is None:
            return None

        # Create auth context
        permissions = self._get_api_client_permissions(api_client)
        if user.role not in ("admin", "user") and not user.is_superuser:
            permissions &= {Permission.READ, Permission.INVOICE_READ, Permission.EXPENSE_READ}

        return AuthContext(
            user_id=str(user.id),
            username=f"api_client:{api_client.client_name}",
            email=user.email,
            roles=["api_client"],
            permissions=permissions,
            api_key_id=api_client.client_id,
            authentication_method=AuthenticationMethod.API_KEY,
            is_authenticated=True,
            is_admin=user.role == "admin" or user.is_superuser,
            tenant_id=api_client.tenant_id,
            is_sandbox=api_client.is_sandbox,
            allowed_document_types=api_client.allowed_document_types,
            custom_quotas=api_client.custom_quotas,
            user=user,
            client_id=api_client.client_id,
            api_key_prefix=api_client.api_key_prefix,
            rate_limits={
                "per_minute": api_client.rate_limit_per_minute,
                "per_hour": api_client.rate_limit_per_hour,
                "per_day": api_client.rate_limit_per_day,
            },
        )

    async def authenticate_internal_secret(
        self, db: Session, secret_key: str, tenant_id: Optional[int], user_email: Optional[str], plugin_id: Optional[str] = None
    ) -> Optional[AuthContext]:
        """Authenticate using an internal shared secret (sidecar trust)."""
        if not self.internal_secret:
            logger.warning(
                "YFW_SECRET_KEY is not configured — internal-secret authentication is disabled. "
                "Set YFW_SECRET_KEY to enable sidecar plugin trust."
            )
            return None
        if not secret_key or not hmac.compare_digest(secret_key.encode(), self.internal_secret.encode()):
            return None

        # 1. Start with provided context
        logger.debug(
            f"authenticate_internal_secret: plugin_id={plugin_id}, "
            f"tenant_id={tenant_id}, user_email={user_email}"
        )

        user = None
        
        # 2. Try to resolve User immediately if email is provided
        if user_email:
            if user_email == "admin@standalone":
                logger.warning(
                    f"Trusted plugin '{plugin_id}' is identifying as 'admin@standalone'. "
                    "This usually indicates the plugin is in fallback/dev mode."
                )
            
            user = db.query(MasterUser).filter(MasterUser.email == user_email).first()
            if user:
                logger.debug(f"Resolved user {user.id} from email {user_email}")
                # Supplement missing tenant_id from the resolved user
                if not tenant_id:
                    tenant_id = user.tenant_id
                    logger.debug(f"Supplemented missing tenant_id {tenant_id} from user {user.id}")

        # 3. Fallback to Service User Email if still no user/email but we have a tenant_id
        if not user and not user_email and tenant_id and plugin_id:
            from core.models.models import TenantPluginSettings
            settings = db.query(TenantPluginSettings).filter(TenantPluginSettings.tenant_id == tenant_id).first()
            if settings and settings.plugin_config:
                plugin_cfg = settings.plugin_config.get(plugin_id, {})
                fallback_email = plugin_cfg.get("public_access", {}).get("service_user_email")
                if fallback_email:
                    user_email = fallback_email
                    logger.info(f"Using fallback service user email '{user_email}' for plugin '{plugin_id}'")
                    # Try to resolve user again with the fallback email
                    user = db.query(MasterUser).filter(MasterUser.email == user_email).first()
                    if user:
                        logger.debug(f"Resolved service user {user.id} from fallback email {user_email}")

        # 4. If we still have no user:
        #    - If an email *was* supplied but not found, refuse (avoid silent misrouting).
        #    - If no email was supplied (public visitor, no JWT), fall back to the
        #      tenant's first active admin as a service account.  This lets public
        #      visitors upload files without requiring service_user_email config.
        if not user and tenant_id:
            if user_email:
                logger.warning(
                    f"Trusted plugin '{plugin_id}' supplied unresolvable email "
                    f"'{user_email}' for tenant {tenant_id}."
                )
                return None
            # Public visitor fallback — use tenant admin as service account
            admin = db.query(MasterUser).filter(
                MasterUser.tenant_id == tenant_id,
                MasterUser.role.in_(["admin", "superuser"]),
                MasterUser.is_active == True,
            ).first()
            if not admin:
                logger.warning(
                    f"Trusted plugin '{plugin_id}': no active admin found for "
                    f"tenant {tenant_id}, cannot service public visitor request."
                )
                return None
            user = admin
            user_email = admin.email
            logger.info(
                f"Public visitor for plugin '{plugin_id}': using tenant admin "
                f"'{admin.email}' (id={admin.id}) as service account."
            )

        # 5. Determine final tenant context
        resolved_tenant_id = tenant_id or (user.tenant_id if user else None)
        
        if not resolved_tenant_id:
             logger.warning(
                 f"No tenant context found for trusted plugin '{plugin_id}'. "
                 f"User: {user_email or 'None'}, Header Tenant: {tenant_id or 'None'}"
             )

        if user is not None:
            user = self._selected_tenant_user(db, user, resolved_tenant_id)
            if user is None:
                return None

        # Create trusted auth context
        return AuthContext(
            user_id=str(user.id) if user else "system",
            username=f"trusted_plugin:{user_email or 'system'}",
            email=user_email or (user.email if user else ""),
            roles=["trusted_plugin"],
            permissions={Permission.READ, Permission.WRITE, Permission.DOCUMENT_PROCESSING, Permission.TRANSACTION_PROCESSING},
            api_key_id="internal_trust",
            authentication_method=AuthenticationMethod.INTERNAL_SECRET,
            is_authenticated=True,
            is_admin=user.role == "admin" if user else True,
            tenant_id=resolved_tenant_id,
            is_sandbox=False,
            allowed_document_types=["invoice", "expense", "statement"],
            custom_quotas={},
            user=user,
            client_id="internal_trust",
            api_key_prefix="internal",
        )

    def _get_api_client_permissions(self, api_client: APIClient) -> set:
        """Get permissions for an API client based on its configuration."""
        permissions = {Permission.READ, Permission.WRITE}

        # Add specific permissions based on allowed document types
        if "invoice" in api_client.allowed_document_types:
            permissions.add(Permission.INVOICE_READ)
            permissions.add(Permission.INVOICE_WRITE)

        if "expense" in api_client.allowed_document_types:
            permissions.add(Permission.EXPENSE_READ)
            permissions.add(Permission.EXPENSE_WRITE)

        # Add transaction processing permission
        permissions.add(Permission.TRANSACTION_PROCESSING)
        permissions.add(Permission.DOCUMENT_PROCESSING)

        return permissions

    async def check_api_client_permissions(
        self,
        db: Session,
        api_client: APIClient,
        transaction_type: str,
        amount: float,
        currency: str,
    ) -> Tuple[bool, Optional[str]]:
        """Check if API client has permission for the requested operation."""

        # Normalize transaction type to lowercase for case-insensitive comparison
        normalized_type = (
            transaction_type.lower().strip()
            if isinstance(transaction_type, str)
            else transaction_type
        )

        # Check document type permissions (maps to transaction type validation)
        document_to_transaction = {
            "invoice": "invoice",
            "expense": "expense",
            "statement": "statement",
        }

        # Check if the transaction type is allowed based on document types
        allowed = False
        for doc_type in api_client.allowed_document_types:
            required_tx_type = document_to_transaction.get(doc_type)

            if doc_type == "statement":
                # For statements, allow both income and expense
                if normalized_type in ["income", "expense"]:
                    allowed = True
                    break
            elif required_tx_type == normalized_type:
                allowed = True
                break

        if not allowed:
            allowed_doc_types = ", ".join(api_client.allowed_document_types)
            return (
                False,
                f"Document type for transaction type '{transaction_type}' not allowed. Allowed document types: {allowed_doc_types}",
            )

        # Check amount limits
        if (
            api_client.max_transaction_amount
            and amount > api_client.max_transaction_amount
        ):
            return (
                False,
                f"Transaction amount {amount} exceeds maximum allowed {api_client.max_transaction_amount}",
            )

        return True, None

    async def check_rate_limits(
        self,
        db: Session,
        api_client: APIClient,
        current_time: Optional[datetime] = None,
    ) -> Tuple[bool, Optional[str], Optional[int]]:
        """Enforce per-client minute/hour/day rate limits.

        Delegates to the shared :class:`RateLimiterService`, which uses a Redis
        sliding-window (INCR + EXPIRE) when ``REDIS_URL`` is configured and falls back
        to an in-memory window otherwise. Returns ``(allowed, message, retry_after)``.

        Fails open: if the limiter itself errors we allow the request rather than block
        all traffic on an infrastructure hiccup. (Redis unavailability is already handled
        inside the limiter via the in-memory fallback.)
        """
        try:
            from core.services.rate_limiter_service import get_rate_limiter

            return get_rate_limiter().check_rate_limit(
                api_client_id=str(api_client.client_id),
                rate_limit_per_minute=api_client.rate_limit_per_minute,
                rate_limit_per_hour=api_client.rate_limit_per_hour,
                rate_limit_per_day=api_client.rate_limit_per_day,
                custom_quotas=getattr(api_client, "custom_quotas", None),
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning(f"Rate limit check failed, allowing request (fail-open): {exc}")
            return True, None, None

    async def send_webhook_notification(
        self,
        webhook_url: str,
        webhook_secret: Optional[str],
        event_type: str,
        data: Dict[str, Any],
    ) -> bool:
        """Send webhook notification to external system."""

        if not webhook_url:
            return False

        payload = {
            "event_type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }

        import json

        payload_bytes = json.dumps(payload).encode()

        headers = {
            "Content-Type": "application/json",
            "User-Agent": "InvoiceApp-Webhook/1.0",
        }

        # Add signature if webhook secret is provided
        if webhook_secret:
            import hmac

            signature = hmac.new(
                webhook_secret.encode(), payload_bytes, hashlib.sha256
            ).hexdigest()
            headers["X-Webhook-Signature"] = f"sha256={signature}"

        host = urlsplit(webhook_url).hostname or "?"  # logged instead of the URL, which may hold a token

        async def _deliver() -> bool:
            # Customer-supplied URL: public addresses only, redirects not followed
            target = await resolve_public_webhook_target(webhook_url)
            # trust_env=False: a proxy from HTTPS_PROXY/ALL_PROXY would resolve the
            # name itself (defeating the address check) and cannot verify TLS
            # against the original host name for the pinned address
            async with httpx.AsyncClient(
                timeout=30.0, follow_redirects=False, trust_env=False
            ) as client:
                for url, extra_headers, extensions in target.httpx_requests():
                    try:
                        response = await client.post(
                            url,
                            content=payload_bytes,
                            headers={**headers, **extra_headers},
                            extensions=extensions,
                        )
                    except (httpx.ConnectError, httpx.ConnectTimeout):
                        continue  # try the next validated address
                    # Consider 2xx responses as successful
                    if not 200 <= response.status_code < 300:
                        logger.warning(
                            "Webhook delivery failed: event=%s host=%s status=%s",
                            event_type, host, response.status_code,
                        )
                    return 200 <= response.status_code < 300
            logger.warning("Webhook delivery failed: event=%s host=%s reason=unreachable", event_type, host)
            return False

        try:
            # one deadline for name resolution + delivery
            return await asyncio.wait_for(_deliver(), timeout=30.0)
        except Exception as exc:
            logger.warning(
                "Webhook delivery failed: event=%s host=%s reason=%s", event_type, host, type(exc).__name__
            )
            return False
