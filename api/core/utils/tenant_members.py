"""Resolve a user id to a row in the active tenant's ``users`` table.

Tenant databases keep their own copy of each member's user row (foreign keys
such as ``reminders.assigned_to_id`` point at it). A member may not have a row
yet, so callers that accept a user id from a request need to create one on
demand — but only for users who actually belong to the active tenant.
"""
from typing import Optional

from sqlalchemy.orm import Session

from core.models.database import get_master_db, get_tenant_context
from core.models.models import MasterUser, user_tenant_association
from core.models.models_per_tenant import User as TenantUser


class NotATenantMember(LookupError):
    """The user id does not belong to an active member of the active tenant."""


def _membership_role(master_db: Session, user: MasterUser, tenant_id: int) -> Optional[str]:
    """The user's role in *tenant_id*, or None if they are not an active member."""
    row = master_db.execute(
        user_tenant_association.select().where(
            user_tenant_association.c.user_id == user.id,
            user_tenant_association.c.tenant_id == tenant_id,
        )
    ).first()
    if row is not None:
        return row.role if row.is_active else None
    if user.tenant_id == tenant_id:
        return user.role
    return None


def ensure_tenant_member_user(
    db: Session, user_id: int, tenant_id: Optional[int] = None
) -> TenantUser:
    """Return the tenant ``users`` row for *user_id*, creating it for active members.

    Raises NotATenantMember when the id is unknown, inactive, or belongs to a
    user who is not a member of the tenant — so a request can never pull in
    a user from another organization.
    """
    tenant_user = db.query(TenantUser).filter(TenantUser.id == user_id).first()
    if tenant_user is not None:
        if not tenant_user.is_active:
            raise NotATenantMember(user_id)
        return tenant_user

    tenant_id = tenant_id if tenant_id is not None else get_tenant_context()
    if tenant_id is None:
        raise NotATenantMember(user_id)

    master_gen = get_master_db()
    master_db = next(master_gen)
    try:
        master_user = (
            master_db.query(MasterUser)
            .filter(MasterUser.id == user_id, MasterUser.is_active.is_(True))
            .first()
        )
        if master_user is None:
            raise NotATenantMember(user_id)
        role = _membership_role(master_db, master_user, tenant_id)
        if role is None:
            raise NotATenantMember(user_id)

        tenant_user = TenantUser(
            id=master_user.id,
            email=master_user.email,
            first_name=master_user.first_name,
            last_name=master_user.last_name,
            # Same as core.utils.user_sync: members' tenant rows mirror the master hash.
            hashed_password=master_user.hashed_password,
            role=role,
            is_active=True,
        )
        db.add(tenant_user)
        db.flush()
        return tenant_user
    finally:
        master_gen.close()
