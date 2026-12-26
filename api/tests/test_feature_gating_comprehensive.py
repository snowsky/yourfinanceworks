"""Licences decide which features the API allows."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from core.models.database import SessionLocal
from core.models.models_per_tenant import InstallationInfo
from core.services.feature_config_service import FeatureConfigService
from core.services.license_service import LicenseService
from core.utils.feature_gate import check_feature, check_feature_read_only, require_feature


@pytest.fixture
def service(db_session):
    # Close it before db_session empties the tables, or that waits on this connection
    master_db = SessionLocal()
    yield LicenseService(db_session, master_db=master_db)
    master_db.close()


@pytest.fixture
def activate(service, sign_license):
    def run(days=365, **claims):
        installation_id = service.get_license_status()["installation_id"]
        return service.activate_license(sign_license(days, installation_id=installation_id, **claims))
    return run


@pytest.fixture
def expired_license(service, db_session):
    """A licence that ended yesterday, on an installation whose trial is long over."""
    service.get_license_status()
    now = datetime.now(timezone.utc)
    installation = db_session.query(InstallationInfo).first()
    installation.license_status = "active"
    installation.license_expires_at = now - timedelta(days=1)
    installation.licensed_features = ["ai_invoice"]
    db_session.commit()


@require_feature("ai_invoice")
async def gated(db=None):
    return "allowed"


@pytest.mark.asyncio
async def test_a_licensed_feature_is_allowed_and_others_are_not(activate, service, db_session):
    assert activate(features=["ai_invoice", "batch_processing"])["success"] is True

    assert await gated(db=db_session) == "allowed"
    status = service.get_license_status()
    assert status["is_licensed"] is True
    assert {"ai_invoice", "batch_processing"} <= set(status["enabled_features"])
    assert "approvals" not in status["enabled_features"]

    with pytest.raises(HTTPException) as refused:
        check_feature("approvals", db_session)
    assert refused.value.status_code == 402
    assert "not included in your current license" in refused.value.detail["message"]


@pytest.mark.asyncio
async def test_without_a_licence_the_feature_is_refused(service, db_session):
    with pytest.raises(HTTPException) as refused:
        await gated(db=db_session)
    assert refused.value.status_code == 402
    assert refused.value.detail["error"] == "FEATURE_NOT_LICENSED"
    assert refused.value.detail["feature_id"] == "ai_invoice"


def test_an_expired_licence_can_view_but_not_use(expired_license, service, db_session):
    assert service.get_enabled_features() == ["core"]
    assert service.get_license_status()["license_status"] == "expired"

    with pytest.raises(HTTPException) as refused:
        check_feature("ai_invoice", db_session)
    assert refused.value.status_code == 402
    check_feature_read_only("ai_invoice", db_session)


def test_an_expired_licence_key_cannot_be_activated(activate, service):
    result = activate(days=-1)
    assert result["success"] is False
    assert "expired" in result["error"].lower()
    assert service.has_feature("ai_invoice") is False


@pytest.mark.parametrize("claims, error", [
    ({"installation_id": "another-installation"}, "INSTALLATION_ID_MISMATCH"),
    ({"installation_id": None}, "MISSING_INSTALLATION_ID"),
    ({"customer_email": None}, "MISSING_FIELDS"),
    ({"license_scope": "global"}, "SCOPE_MISMATCH"),
])
def test_a_licence_for_something_else_is_refused(service, sign_license, claims, error):
    result = service.activate_license(sign_license(**claims))
    assert (result["success"], result["error"]) == (False, error)
    assert service.has_feature("ai_invoice") is False


def test_activation_records_when_the_licence_was_checked(activate, db_session):
    activate()
    installation = db_session.query(InstallationInfo).first()
    assert installation.last_validation_result is True
    assert installation.validation_cache_expires_at - installation.last_validation_at == timedelta(hours=1)


@pytest.mark.parametrize("value, enabled", [("true", True), ("false", False)])
def test_an_environment_variable_sets_the_default(monkeypatch, value, enabled):
    monkeypatch.setenv("FEATURE_AI_INVOICE_ENABLED", value)
    assert FeatureConfigService.is_enabled("ai_invoice", check_license=False) is enabled


def test_an_environment_variable_does_not_replace_a_licence(service, db_session, monkeypatch):
    monkeypatch.setenv("FEATURE_AI_INVOICE_ENABLED", "true")
    assert FeatureConfigService.is_enabled("ai_invoice", db_session) is False
