"""Tenant database safety: no drop on create, engine-cache locking, get_db error path,
and super-admin user sync across tenant databases."""
import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import core.models.database as database
import core.routers.super_admin.users as su
import core.services.tenant_database_manager as tdm
from core.models.models import MasterUser, Tenant, user_tenant_association


# ---------------------------------------------------------------------------
# TenantDatabaseManager
# ---------------------------------------------------------------------------

def _bare_manager(master_engine=None):
    m = tdm.TenantDatabaseManager.__new__(tdm.TenantDatabaseManager)
    m.tenant_engines = {}
    m.tenant_sessions = {}
    m._engine_lock = threading.RLock()
    m.master_engine = master_engine
    m.master_session = None
    return m


def _master_engine(db_exists: bool):
    statements = []
    conn = MagicMock()

    def execute(stmt, params=None):
        statements.append(str(stmt))
        result = MagicMock()
        result.fetchone.return_value = (1,) if db_exists and "pg_database" in str(stmt) else None
        return result

    conn.execute.side_effect = execute
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = conn
    return engine, statements


def test_create_refuses_existing_database_and_never_drops():
    engine, statements = _master_engine(db_exists=True)
    m = _bare_manager(engine)
    m._init_tenant_schema = MagicMock()
    m.terminate_db_connections = MagicMock()

    assert m.create_tenant_database(5, "Org") is False
    assert not any("DROP" in s for s in statements)
    assert not any("CREATE DATABASE" in s for s in statements)
    m.terminate_db_connections.assert_not_called()
    m._init_tenant_schema.assert_not_called()


def test_create_makes_new_database_when_missing():
    engine, statements = _master_engine(db_exists=False)
    m = _bare_manager(engine)
    m._init_tenant_schema = MagicMock()

    assert m.create_tenant_database(5, "Org") is True
    assert any("CREATE DATABASE tenant_5" in s for s in statements)
    assert not any("DROP" in s for s in statements)
    m._init_tenant_schema.assert_called_once_with(5)


def test_concurrent_first_access_builds_one_engine(monkeypatch):
    m = _bare_manager()
    monkeypatch.setattr(m, "get_tenant_database_url", lambda tid: f"postgresql://x/tenant_{tid}")

    def slow_exists(_tid):
        time.sleep(0.02)
        return True

    monkeypatch.setattr(m, "tenant_database_exists", slow_exists)
    created = []

    def fake_create_engine(url, **_kw):
        engine = MagicMock(name=f"engine{len(created)}")
        created.append(engine)
        return engine

    monkeypatch.setattr(tdm, "create_engine", fake_create_engine)
    monkeypatch.setattr(tdm.event, "listen", lambda *a, **k: None)

    results = []
    threads = [
        threading.Thread(target=lambda: results.append(m.get_tenant_session(3)))
        for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(created) == 1
    assert len(results) == 8 and len({id(r) for r in results}) == 1


def test_forget_engine_disposes_and_allows_rebuild(monkeypatch):
    m = _bare_manager()
    monkeypatch.setattr(m, "tenant_database_exists", lambda _tid: True)
    monkeypatch.setattr(m, "get_tenant_database_url", lambda tid: "postgresql://x/t")
    monkeypatch.setattr(tdm, "create_engine", lambda url, **kw: MagicMock())
    monkeypatch.setattr(tdm.event, "listen", lambda *a, **k: None)

    first = m.get_tenant_engine(1)
    m._forget_tenant_engine(1)
    first.dispose.assert_called_once()
    assert "tenant_1" not in m.tenant_engines and "tenant_1" not in m.tenant_sessions
    assert m.get_tenant_engine(1) is not first


def test_missing_tenant_database_raises_without_caching(monkeypatch):
    m = _bare_manager()
    monkeypatch.setattr(m, "tenant_database_exists", lambda _tid: False)
    with pytest.raises(ValueError):
        m.get_tenant_session(9)
    assert m.tenant_engines == {} and m.tenant_sessions == {}


# ---------------------------------------------------------------------------
# get_db
# ---------------------------------------------------------------------------

def test_get_db_reraises_endpoint_db_errors_without_creating_database(monkeypatch):
    session = MagicMock()
    manager = MagicMock()
    manager.get_tenant_session.return_value = lambda: session
    monkeypatch.setattr(tdm, "tenant_db_manager", manager)
    token = database.current_tenant_id.set(4)
    try:
        gen = database.get_db()
        assert next(gen) is session
        err = OperationalError("SELECT 1", {}, Exception("deadlock detected"))
        with pytest.raises(OperationalError):
            gen.throw(err)
    finally:
        database.current_tenant_id.reset(token)
    session.rollback.assert_called()
    session.close.assert_called()
    manager.create_tenant_database.assert_not_called()
    manager.recreate_tenant_database.assert_not_called()


def test_get_db_missing_database_is_not_auto_created(monkeypatch):
    manager = MagicMock()
    manager.get_tenant_session.side_effect = ValueError("Tenant database does not exist")
    monkeypatch.setattr(tdm, "tenant_db_manager", manager)
    token = database.current_tenant_id.set(4)
    try:
        with pytest.raises(ValueError):
            next(database.get_db())
    finally:
        database.current_tenant_id.reset(token)
    manager.create_tenant_database.assert_not_called()


# ---------------------------------------------------------------------------
# Super-admin user sync
# ---------------------------------------------------------------------------

class FakeTenantDBs:
    """In-memory stand-in for tenant databases: {tenant_id: {user_id: row}}."""

    def __init__(self, rows, failing=()):
        self.rows = rows
        self.failing = set(failing)
        self.commits = []

    def get_tenant_session(self, tenant_id):
        if tenant_id in self.failing:
            raise RuntimeError(f"tenant {tenant_id} unreachable")
        dbs = self

        class _Query:
            def __init__(self):
                self.uid = None

            def filter(self, cond):
                self.uid = cond.right.value
                return self

            def first(self):
                return dbs.rows.get(tenant_id, {}).get(self.uid)

        class _Session:
            def query(self, _model):
                return _Query()

            def commit(self):
                dbs.commits.append(tenant_id)

            def rollback(self):
                pass

            def close(self):
                pass

        return _Session


@pytest.fixture
def master():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in (Tenant.__table__, MasterUser.__table__, user_tenant_association):
        table.create(engine)
    db = sessionmaker(bind=engine)()
    for tid in (1, 2, 3):
        db.add(Tenant(id=tid, name=f"Org{tid}", is_active=True, is_enabled=True))
    db.add(MasterUser(
        id=10, email="u@example.com", hashed_password="x", tenant_id=1,
        role="user", is_active=True,
    ))
    db.commit()
    created = datetime(2025, 1, 1, tzinfo=timezone.utc)
    db.execute(user_tenant_association.insert().values(
        user_id=10, tenant_id=1, role="user", is_active=True, created_at=created))
    db.execute(user_tenant_association.insert().values(
        user_id=10, tenant_id=2, role="viewer", is_active=False, created_at=created))
    db.commit()
    yield db
    db.close()


def _memberships(db):
    rows = db.execute(user_tenant_association.select()).fetchall()
    return {r.tenant_id: r for r in rows}


def _row(active=True, role="user"):
    return SimpleNamespace(role=role, is_active=active, is_superuser=False,
                           hashed_password="old", must_reset_password=False, updated_at=None)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_update_user_diffs_memberships(master, monkeypatch):
    t1, t2, t3 = _row(), _row(active=False, role="viewer"), _row(active=False)
    fake = FakeTenantDBs({1: {10: t1}, 2: {10: t2}, 3: {10: t3}})
    monkeypatch.setattr(su, "tenant_db_manager", fake)
    removed = []
    monkeypatch.setattr(
        "core.utils.user_sync.remove_user_from_tenant_database",
        lambda uid, tid: removed.append((uid, tid)),
    )
    before = _memberships(master)

    result = _run(su.update_user(
        10,
        {"tenant_ids": [2, 3], "tenant_roles": {"2": "admin", "3": "user"}},
        master_db=master,
        current_user=SimpleNamespace(id=1),
    ))

    after = _memberships(master)
    assert set(after) == {2, 3}
    assert after[2].role == "admin"
    assert after[2].is_active is False  # kept membership keeps its state
    assert after[2].created_at == before[2].created_at
    assert removed == [(10, 1)]
    assert t2.role == "admin" and t2.is_active is False  # not force-reactivated
    assert t3.is_active is True  # newly added membership reactivates the tenant row
    assert "tenant_sync_failures" not in result


@pytest.mark.parametrize("payload", [
    {"role": "owner"},
    {"tenant_ids": [1], "tenant_roles": {"1": "superadmin"}},
])
def test_update_user_rejects_invalid_roles(master, monkeypatch, payload):
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({}))
    with pytest.raises(HTTPException) as exc:
        _run(su.update_user(10, payload, master_db=master, current_user=SimpleNamespace(id=1)))
    assert exc.value.status_code == 400
    assert _memberships(master)[1].role == "user"


def test_update_user_rejects_unknown_tenant(master, monkeypatch):
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({}))
    with pytest.raises(HTTPException) as exc:
        _run(su.update_user(10, {"tenant_ids": [1, 99]}, master_db=master,
                            current_user=SimpleNamespace(id=1)))
    assert exc.value.status_code == 400
    assert set(_memberships(master)) == {1, 2}


def test_update_user_reports_tenant_sync_failures(master, monkeypatch):
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({1: {10: _row()}}, failing={2}))
    result = _run(su.update_user(
        10, {"tenant_ids": [1, 2]}, master_db=master, current_user=SimpleNamespace(id=1)))
    assert result["tenant_sync_failures"] == [2]


def test_update_user_reports_failed_removal(master, monkeypatch):
    # The removal helper reports failure by returning False rather than raising.
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({2: {10: _row()}}))
    monkeypatch.setattr("core.utils.user_sync.remove_user_from_tenant_database", lambda uid, tid: False)
    result = _run(su.update_user(10, {"tenant_ids": [2]}, master_db=master, current_user=SimpleNamespace(id=1)))
    assert result["tenant_sync_failures"] == [1]


def test_toggle_disable_covers_all_memberships(master, monkeypatch):
    t1, t2 = _row(), _row()
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({1: {10: t1}, 2: {10: t2}}))
    _run(su.toggle_user_status(10, master_db=master, current_user=SimpleNamespace(id=1)))
    assert t1.is_active is False and t2.is_active is False


def test_toggle_enable_skips_inactive_memberships(master, monkeypatch):
    master.query(MasterUser).filter_by(id=10).update({"is_active": False})
    master.commit()
    t1, t2 = _row(active=False), _row(active=False)
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({1: {10: t1}, 2: {10: t2}}))
    _run(su.toggle_user_status(10, master_db=master, current_user=SimpleNamespace(id=1)))
    assert t1.is_active is True
    assert t2.is_active is False  # membership in tenant 2 is inactive


def test_toggle_reports_failures(master, monkeypatch):
    monkeypatch.setattr(su, "tenant_db_manager", FakeTenantDBs({1: {10: _row()}}, failing={2}))
    result = _run(su.toggle_user_status(10, master_db=master, current_user=SimpleNamespace(id=1)))
    assert result["tenant_sync_failures"] == [2]
