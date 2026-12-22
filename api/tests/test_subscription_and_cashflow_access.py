"""Write access to cash flow, net worth and subscriptions; subscription detection wiring."""

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from commercial.networth import router as networth
from commercial.subscriptions import router as subscriptions
from commercial.subscriptions.services import subscription_detector as detector
from core.routers import cashflow

VIEWER = SimpleNamespace(id=1, role="viewer", is_superuser=False)
# POST routes that only compute something
READ_ONLY_POSTS = {"calculate_scenario", "run_scenario"}


def _write_routes():
    for module in (cashflow, networth, subscriptions):
        for route in module.router.routes:
            if route.methods - {"GET", "HEAD"} and not route.path.endswith("/scenario"):
                yield pytest.param(route.endpoint, id=f"{module.__name__}:{route.endpoint.__name__}")


def test_there_are_write_routes_to_check():
    assert len(list(_write_routes())) == 9


@pytest.mark.parametrize("endpoint", list(_write_routes()))
def test_viewer_cannot_write(endpoint):
    handler = inspect.unwrap(endpoint)
    kwargs = {name: MagicMock() for name in inspect.signature(handler).parameters}
    kwargs["current_user"] = VIEWER
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(handler(**kwargs))
    assert excinfo.value.status_code == 403


def test_auto_scan_is_importable_where_it_is_called():
    from commercial.subscriptions.services import scan_after_statement_import

    assert scan_after_statement_import is detector.scan_after_statement_import


@pytest.mark.parametrize("licensed", [True, False])
def test_auto_scan_runs_only_when_licensed(monkeypatch, licensed):
    scan = MagicMock(return_value=detector.ScanResult())
    monkeypatch.setattr(detector, "scan_tenant", scan)
    monkeypatch.setattr(detector.FeatureConfigService, "is_enabled", lambda *a, **k: licensed)
    detector.scan_after_statement_import(MagicMock(), user_id=1)
    assert scan.called is licensed


def _charge(description, category=None):
    return SimpleNamespace(description=description, category=category, amount=-10.0, transaction_type="debit")


@pytest.mark.parametrize("description", ["CURRENT TV", "Parent app monthly", "Taxi Pass"])
def test_words_containing_an_excluded_keyword_are_kept(description):
    assert not detector._is_excluded([_charge(description)])


@pytest.mark.parametrize("description", ["Office rent", "Property taxes", "Car rental", "Wire transfer"])
def test_excluded_words_still_excluded(description):
    assert detector._is_excluded([_charge(description)])


def test_failed_auto_scan_leaves_the_callers_session_usable(monkeypatch):
    monkeypatch.setattr(detector, "scan_tenant", MagicMock(side_effect=RuntimeError("duplicate key")))
    monkeypatch.setattr(detector.FeatureConfigService, "is_enabled", lambda *a, **k: True)
    db = MagicMock()
    detector.scan_after_statement_import(db, user_id=1)
    db.rollback.assert_called_once()
