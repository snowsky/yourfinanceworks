"""The super admin user list can be limited to super users."""
import asyncio

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.models.models import MasterUser, Tenant, user_tenant_association
from core.routers.super_admin.users import get_users


def _session():
    engine = create_engine("sqlite://")
    for table in (Tenant.__table__, MasterUser.__table__, user_tenant_association):
        table.create(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([Tenant(id=1, name="One"), Tenant(id=2, name="Two")])
    for uid, tenant_id, is_super in ((1, 1, True), (2, 1, False), (3, 2, False), (4, 2, True)):
        db.add(MasterUser(id=uid, email=f"u{uid}@example.com", hashed_password="x",
                          tenant_id=tenant_id, is_superuser=is_super))
    db.flush()
    # Users 3 and 4 are also members of organization 1
    for uid in (3, 4):
        db.execute(user_tenant_association.insert().values(
            user_id=uid, tenant_id=1, role="user", is_active=True))
    db.commit()
    return db


def _ids(**kwargs):
    args = {"skip": 0, "limit": 100, "tenant_id": None, **kwargs}
    return sorted(u["id"] for u in asyncio.run(get_users(master_db=_session(), current_user=None, **args)))


def test_all_users_by_default():
    assert _ids() == [1, 2, 3, 4]


def test_super_users_only():
    assert _ids(superusers_only=True) == [1, 4]


def test_page_limit_applies_after_the_filter():
    assert _ids(superusers_only=True, skip=1, limit=1) == [4]


def test_super_users_only_within_an_organization_includes_members():
    assert _ids(tenant_id=1) == [1, 2, 3, 4]
    assert _ids(tenant_id=1, superusers_only=True) == [1, 4]
