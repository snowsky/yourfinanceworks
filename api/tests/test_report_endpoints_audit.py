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
