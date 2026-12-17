from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List

from core.models.database import get_master_db
from core.models.models import Tenant, MasterUser
from core.schemas.tenant import TenantCreate, TenantUpdate, Tenant as TenantSchema
from core.routers.auth import get_current_user
from core.services.currency_service import CurrencyService
from core.utils.rbac import require_admin
from core.constants.error_codes import ONLY_SUPERUSERS, SUBDOMAIN_EXISTS, INVALID_CURRENCY_CODE, NOT_AUTHORIZED

router = APIRouter(prefix="/tenants", tags=["tenants"])

SUPERUSER_ONLY_TENANT_FIELDS = {"is_active", "subdomain"}
REQUIRED_TENANT_FIELDS = ("name", "default_currency")

@router.get("/check-name-availability")
async def check_organization_name_availability(
    name: str,
    master_db: Session = Depends(get_master_db)
):
    """Check if an organization name is available (public endpoint for signup)"""
    if not name or len(name.strip()) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Organization name must be at least 2 characters long"
        )
    
    # Check if name already exists (case-insensitive)
    existing_tenant = master_db.query(Tenant).filter(
        func.lower(Tenant.name) == func.lower(name.strip())
    ).first()
    
    return {
        "available": existing_tenant is None,
        "name": name.strip()
    }

@router.post("/", response_model=TenantSchema)
async def create_tenant(
    tenant: TenantCreate,
    master_db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Create a new tenant (only superusers can create tenants)"""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ONLY_SUPERUSERS
        )
    
    # Check if subdomain already exists
    if tenant.subdomain:
        existing_tenant = master_db.query(Tenant).filter(Tenant.subdomain == tenant.subdomain).first()
        if existing_tenant:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=SUBDOMAIN_EXISTS
            )
    
    # Validate currency code (using master database)
    currency_service = CurrencyService(master_db)
    if not currency_service.validate_currency_code(tenant.default_currency):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=INVALID_CURRENCY_CODE
        )
    
    db_tenant = Tenant(**tenant.model_dump())
    master_db.add(db_tenant)
    master_db.commit()
    master_db.refresh(db_tenant)
    return db_tenant

@router.get("/", response_model=List[TenantSchema])
async def read_tenants(
    skip: int = 0,
    limit: int = 100,
    master_db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """List all tenants (only superusers can see all tenants, regular users see only enabled tenants)"""
    if current_user.is_superuser:
        tenants = master_db.query(Tenant).offset(skip).limit(limit).all()
    else:
        # Regular users can only see their own tenant if it's enabled
        tenants = master_db.query(Tenant).filter(
            Tenant.id == current_user.tenant_id,
            Tenant.is_enabled == True
        ).offset(skip).limit(limit).all()
    
    return tenants

@router.get("/me", response_model=TenantSchema)
async def read_tenant_me(
    master_db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Get current user's tenant"""
    tenant = master_db.query(Tenant).filter(
        Tenant.id == current_user.tenant_id,
        Tenant.is_enabled == True
    ).first()
    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your organization is currently disabled. Please contact your administrator."
        )
    return tenant

@router.get("/{tenant_id}", response_model=TenantSchema)
async def read_tenant(
    tenant_id: int,
    master_db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Get a specific tenant"""
    # Users can only access their own tenant unless they're superuser
    if not current_user.is_superuser and current_user.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=NOT_AUTHORIZED
        )
    
    # For regular users, also check if tenant is enabled
    if current_user.is_superuser:
        tenant = master_db.query(Tenant).filter(Tenant.id == tenant_id).first()
    else:
        tenant = master_db.query(Tenant).filter(
            Tenant.id == tenant_id,
            Tenant.is_enabled == True
        ).first()
    
    if not tenant:
        if not current_user.is_superuser:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your organization is currently disabled. Please contact your administrator."
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant not found"
            )
    return tenant

@router.put("/{tenant_id}", response_model=TenantSchema)
async def update_tenant(
    tenant_id: int,
    tenant_update: TenantUpdate,
    master_db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Update a tenant (tenant admins may edit their own active tenant; superusers any tenant)."""
    if not current_user.is_superuser:
        # current_user.tenant_id / role are the *active* tenant's values (see get_current_user)
        if current_user.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NOT_AUTHORIZED)
        require_admin(current_user, "update organization settings")

    updates = tenant_update.model_dump(exclude_unset=True)
    # Activation and subdomain (routing identity) are platform-level, not tenant-admin, settings.
    if not current_user.is_superuser and SUPERUSER_ONLY_TENANT_FIELDS & updates.keys():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=ONLY_SUPERUSERS)
    null_required = [f for f in REQUIRED_TENANT_FIELDS if f in updates and updates[f] is None]
    if null_required:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Field(s) cannot be null: {', '.join(null_required)}",
        )

    db_tenant = master_db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not db_tenant:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")

    new_currency = updates.get("default_currency")
    if new_currency:
        if not CurrencyService(master_db).validate_currency_code(new_currency):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_CURRENCY_CODE)

    new_subdomain = updates.get("subdomain")
    if new_subdomain and new_subdomain != db_tenant.subdomain:
        clash = master_db.query(Tenant).filter(
            Tenant.subdomain == new_subdomain, Tenant.id != tenant_id
        ).first()
        if clash:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=SUBDOMAIN_EXISTS)

    new_name = updates.get("name")
    if new_name and new_name != db_tenant.name:
        name_clash = master_db.query(Tenant).filter(
            func.lower(Tenant.name) == func.lower(new_name), Tenant.id != tenant_id
        ).first()
        if name_clash:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An organization with this name already exists",
            )

    for field, value in updates.items():
        setattr(db_tenant, field, value)

    master_db.commit()
    master_db.refresh(db_tenant)
    return db_tenant

@router.delete("/{tenant_id}")
async def delete_tenant(
    tenant_id: int,
    master_db: Session = Depends(get_master_db),
    current_user: MasterUser = Depends(get_current_user)
):
    """Delete a tenant (only superusers can delete tenants)"""
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ONLY_SUPERUSERS
        )
    
    # Users cannot delete their own tenant
    if current_user.tenant_id == tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete your own tenant"
        )
    
    tenant = master_db.query(Tenant).filter(Tenant.id == tenant_id).first()
    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Tenant not found"
        )
    
    master_db.delete(tenant)
    master_db.commit()
    return {"message": "Tenant deleted successfully"}
