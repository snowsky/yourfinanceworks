"""Reports and accounting exports stay inside the caller's organization and role."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import core.models.database as dbm
from core.schemas.report import ExportFormat, ReportType
from core.services.report_cache_service import CacheConfig, CacheStrategy, ReportCacheService


def _key(svc, tenant_id):
    dbm.set_tenant_context(tenant_id)
    try:
        return svc.get_cache_key(ReportType.EXPENSE, {"date_from": "2026-01-01"}, ExportFormat.JSON, user_id=7)
    finally:
        dbm.clear_tenant_context()


def test_cache_key_differs_per_organization():
    svc = ReportCacheService(CacheConfig(strategy=CacheStrategy.MEMORY_ONLY))
    assert _key(svc, 1) != _key(svc, 2)
    assert _key(svc, 1) == _key(svc, 1)


@pytest.fixture
def limited(monkeypatch):
    import core.routers.expenses._shared as shared
    flags = {}
    monkeypatch.setattr(shared, "member_limited_to_own_expenses", lambda db, uid: flags.get(uid, False))
    return flags


def test_limited_member_refused_from_reports(monkeypatch, limited):
    from commercial.reporting.routers import _shared as rshared
    monkeypatch.setattr(rshared, "require_component_permission", lambda *a, **k: None)
    user = SimpleNamespace(id=5, is_superuser=False)
    assert rshared.get_current_non_viewer_user(current_user=user, db=None) is user
    limited[5] = True
    with pytest.raises(HTTPException) as exc:
        rshared.get_current_non_viewer_user(current_user=user, db=None)
    assert exc.value.status_code == 403


def test_accounting_export_refuses_viewers_and_limited_members(monkeypatch, limited):
    from commercial.accounting_export import router as acct
    user = SimpleNamespace(id=5, is_superuser=False)

    def deny(*a, **k):
        raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(acct, "require_component_permission", deny)
    with pytest.raises(HTTPException):
        acct.get_accounting_export_user(db=None, current_user=user)

    monkeypatch.setattr(acct, "require_component_permission", lambda *a, **k: None)
    assert acct.get_accounting_export_user(db=None, current_user=user) is user
    limited[5] = True
    with pytest.raises(HTTPException) as exc:
        acct.get_accounting_export_user(db=None, current_user=user)
    assert exc.value.status_code == 403


def test_accounting_export_routes_use_the_guard():
    from commercial.accounting_export import router as acct
    for route in acct.router.routes:
        deps = [d.call for d in route.dependant.dependencies]
        assert acct.get_accounting_export_user in deps, route.path


def test_performance_endpoints_removed():
    from commercial.reporting.routers import router
    paths = {r.path for r in router.routes}
    assert not any(p.startswith(("/reports/performance", "/reports/tasks", "/reports/optimization")) for p in paths)
    assert "/reports/generate" in paths


def test_limited_member_cannot_read_earlier_reports(monkeypatch, limited):
    from commercial.reporting.routers import _shared as rshared, history
    user = SimpleNamespace(id=5, is_superuser=False)
    assert rshared.get_report_reader_user(current_user=user, db=None) is user
    limited[5] = True
    with pytest.raises(HTTPException):
        rshared.get_report_reader_user(current_user=user, db=None)
    for route in history.router.routes:
        if route.path in ("/history", "/download/{report_id}") and "GET" in route.methods:
            assert rshared.get_report_reader_user in [d.call for d in route.dependant.dependencies]
