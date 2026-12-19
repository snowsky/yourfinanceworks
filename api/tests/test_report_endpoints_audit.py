"""Template and report-history endpoints succeed and record an audit entry."""
import asyncio
from types import SimpleNamespace

from commercial.reporting.routers import history


def test_delete_report_file_returns_ok_and_audits(monkeypatch):
    calls = []
    monkeypatch.setattr(history, "require_component_permission", lambda *a, **k: None)
    monkeypatch.setattr(history, "log_audit_event", lambda **kw: calls.append(kw))

    class FakeHistory:
        def __init__(self, db):
            pass

        def delete_report_file(self, report_id, user_id):
            return True

    monkeypatch.setattr(history, "ReportHistoryService", FakeHistory)
    user = SimpleNamespace(id=4, email="a@example.com")
    result = asyncio.run(history.delete_report_file.__wrapped__(report_id=9, db=object(), current_user=user))
    assert result == {"message": "Report file deleted successfully"}
    assert calls and calls[0]["user_email"] == "a@example.com" and calls[0]["details"] == {"report_id": 9}


def test_no_awaited_sync_audit_calls():
    import inspect
    from commercial.reporting.routers import templates
    for mod in (history, templates):
        assert "await log_audit_event" not in inspect.getsource(mod)


def test_download_of_report_still_generating_returns_409(monkeypatch):
    from fastapi import HTTPException
    from core.schemas.report import ReportStatus

    report = SimpleNamespace(id=9, status=ReportStatus.GENERATING, generated_by=4)

    class FakeHistory:
        def __init__(self, db):
            pass

        def get_report_history(self, report_id, user_id):
            return report

    monkeypatch.setattr(history, "ReportHistoryService", FakeHistory)
    monkeypatch.setattr(history, "ReportAuditService", lambda db: SimpleNamespace(log_access_attempt=lambda **k: None))
    monkeypatch.setattr(history, "ReportSecurityService",
                        lambda db: SimpleNamespace(validate_report_access=lambda *a, **k: None))
    monkeypatch.setattr(history, "extract_request_info", lambda req: (None, None))
    user = SimpleNamespace(id=4, email="a@example.com")
    try:
        asyncio.run(history.download_report.__wrapped__(report_id=9, http_request=None, db=object(), current_user=user))
    except HTTPException as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("expected 409")


def test_history_status_filter_does_not_shadow_fastapi_status():
    import inspect
    params = inspect.signature(history.get_report_history.__wrapped__).parameters
    assert "status" not in params and "report_status" in params
    assert history.status.HTTP_500_INTERNAL_SERVER_ERROR == 500


def test_template_columns_are_applied_without_touching_the_cached_result():
    from datetime import datetime
    from commercial.reporting.routers.generate import _apply_column_selection
    from core.schemas.report import ReportData, ReportMetadata, ReportResult, ReportSummary

    data = ReportData(
        report_type="client",
        summary=ReportSummary(total_records=1),
        data=[{"client_name": "A", "email": "a@x", "phone": "1"}],
        metadata=ReportMetadata(generated_at=datetime.now(), generated_by=1, export_format="csv"),
    )
    cached = ReportResult(success=True, data=data)

    out = _apply_column_selection(cached, ["email", "client_name", "missing"])
    assert out.data.data == [{"email": "a@x", "client_name": "A"}]
    assert cached.data.data[0] == {"client_name": "A", "email": "a@x", "phone": "1"}
    assert _apply_column_selection(cached, ["missing"]) is cached
    assert _apply_column_selection(cached, None) is cached


def test_template_filters_with_date_strings_validate():
    from unittest.mock import MagicMock
    import pytest
    from core.schemas.report import ReportType
    from core.services.report_service import ReportService
    from core.services.report_service import ReportValidationError

    service = ReportService(MagicMock())
    validated = service.validate_filters(ReportType.INVOICE, {"date_from": "2026-01-01", "date_to": "2026-06-30"})
    assert validated.date_from.year == 2026
    with pytest.raises(ReportValidationError):
        service.validate_filters(ReportType.INVOICE, {"date_from": "2026-06-30", "date_to": "2026-01-01"})
    with pytest.raises(ReportValidationError):
        service.validate_filters(ReportType.INVOICE, {"date_from": "not-a-date"})


def test_service_validation_error_is_caught_as_the_shared_type():
    from core.exceptions.report_exceptions import ReportValidationError as Shared
    from core.services.report_service import ReportValidationError
    assert issubclass(ReportValidationError, Shared)
