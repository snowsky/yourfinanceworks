"""
Tools API — Client endpoints.
Exposes read+write client operations for agent consumption.
"""
import logging
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.models.database import get_master_db

from .deps import (
    AuthContext,
    ToolResponse,
    _check_domain_access,
    get_api_auth_context,
    get_tenant_db,
    require_write,
)

# Clients are accounts-receivable data: same domain as invoices and payments.
DOMAIN = "invoice"

router = APIRouter(prefix="/api/v1/tools/clients", tags=["tools-clients"])
logger = logging.getLogger(__name__)

# Clients are a core entity — no domain-level gating, just require authentication.


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class CreateClientBody(BaseModel):
    name: str
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    company: Optional[str] = None
    preferred_currency: Optional[str] = None


class UpdateClientBody(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    address: Optional[str] = None
    company: Optional[str] = None
    preferred_currency: Optional[str] = None


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/")
async def list_clients(
    skip: int = 0,
    limit: int = 100,
    tenant_db: Session = Depends(get_tenant_db),
    auth_context: AuthContext = Depends(get_api_auth_context),
    master_db: Session = Depends(get_master_db),
):
    """List all clients. Requires authentication."""
    _check_domain_access(master_db, auth_context, DOMAIN)
    from core.models.models_per_tenant import Client

    clients = (
        tenant_db.query(Client)
        .order_by(Client.name)
        .offset(skip)
        .limit(min(limit, 500))
        .all()
    )
    from core.services.client_balances import client_balances

    balances = client_balances(tenant_db, [c.id for c in clients])
    data = [_serialize_client(c, balances[c.id].fields()) for c in clients]
    return ToolResponse(success=True, data=data, count=len(data))


@router.get("/with-outstanding-balance")
async def list_clients_with_balance(
    tenant_db: Session = Depends(get_tenant_db),
    auth_context: AuthContext = Depends(get_api_auth_context),
    master_db: Session = Depends(get_master_db),
):
    """List clients with outstanding balance > 0. Requires authentication."""
    _check_domain_access(master_db, auth_context, DOMAIN)
    from core.models.models_per_tenant import Client

    from core.services.client_balances import clients_with_outstanding

    data = [_serialize_client(c, fields) for c, fields in clients_with_outstanding(tenant_db)]
    return ToolResponse(success=True, data=data, count=len(data))


@router.get("/{client_id}")
async def get_client(
    client_id: int,
    tenant_db: Session = Depends(get_tenant_db),
    auth_context: AuthContext = Depends(get_api_auth_context),
    master_db: Session = Depends(get_master_db),
):
    """Get a single client by ID. Requires authentication."""
    _check_domain_access(master_db, auth_context, DOMAIN)
    return ToolResponse(success=True, data=_serialize_client(_get_or_404(tenant_db, client_id)))


@router.post("/")
async def create_client(
    body: CreateClientBody,
    tenant_db: Session = Depends(get_tenant_db),
    auth_context: AuthContext = Depends(get_api_auth_context),
    master_db: Session = Depends(get_master_db),
):
    """Create a new client. Requires write permission."""
    _check_domain_access(master_db, auth_context, DOMAIN)
    require_write(auth_context, tenant_db, "customers")

    from core.models.models_per_tenant import Client

    client = Client(
        name=body.name,
        email=body.email,
        phone=body.phone,
        address=body.address,
        company=body.company,
        preferred_currency=body.preferred_currency,
    )
    tenant_db.add(client)
    tenant_db.commit()
    tenant_db.refresh(client)
    logger.info("Tools API: created client id=%s (api_key=%s)", client.id, auth_context.api_key_id)
    return ToolResponse(success=True, data=_serialize_client(client), message="Client created")


@router.patch("/{client_id}")
async def update_client(
    client_id: int,
    body: UpdateClientBody,
    tenant_db: Session = Depends(get_tenant_db),
    auth_context: AuthContext = Depends(get_api_auth_context),
    master_db: Session = Depends(get_master_db),
):
    """Update a client. Requires write permission."""
    _check_domain_access(master_db, auth_context, DOMAIN)
    require_write(auth_context, tenant_db, "customers")

    client = _get_or_404(tenant_db, client_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(client, field, value)
    client.updated_at = datetime.now(timezone.utc)
    tenant_db.commit()
    tenant_db.refresh(client)
    return ToolResponse(success=True, data=_serialize_client(client), message="Client updated")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_or_404(db: Session, client_id: int):
    from core.models.models_per_tenant import Client
    c = db.query(Client).filter(Client.id == client_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Client not found")
    return c


def _serialize_client(c, balance_fields: Optional[dict] = None) -> dict:
    """Balances are computed (core.services.client_balances); the stored
    Client.balance / paid_amount columns are not maintained."""
    if balance_fields is None:
        from sqlalchemy.orm import object_session
        from core.services.client_balances import client_balances

        session = object_session(c)
        balance_fields = (
            client_balances(session, [c.id])[c.id].fields() if session is not None and c.id else {}
        )
    fields = balance_fields
    return {
        "id": c.id,
        "name": c.name,
        "email": c.email,
        "phone": c.phone,
        "address": c.address,
        "company": c.company,
        "balance": fields.get("outstanding_balance", 0.0),
        "paid_amount": fields.get("paid_amount", 0.0),
        "outstanding_by_currency": fields.get("outstanding_by_currency", {}),
        "paid_by_currency": fields.get("paid_by_currency", {}),
        "preferred_currency": c.preferred_currency,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }
