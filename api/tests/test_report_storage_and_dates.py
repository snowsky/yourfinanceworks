"""Report files stay in the organization's own folder; open-ended date ranges work."""
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.services import report_history_service as rhs
from core.services.report_history_service import ReportHistoryError, ReportHistoryService
from core.services.report_service import _summary_date_range
from core.utils.column_encryptor import TENANT_DIALECT_ATTR


def _db_for_tenant(tenant_id):
    db = MagicMock()
    dialect = SimpleNamespace(**{TENANT_DIALECT_ATTR: tenant_id})
    db.get_bind.return_value = SimpleNamespace(dialect=dialect)
    return db


def test_each_organization_gets_its_own_report_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORT_STORAGE_ROOT", str(tmp_path))
    a = ReportHistoryService(_db_for_tenant(1))
    b = ReportHistoryService(_db_for_tenant(2))
    assert a.storage_path == os.path.join(str(tmp_path), "tenant_1")
    assert b.storage_path == os.path.join(str(tmp_path), "tenant_2")


def test_orphan_cleanup_never_touches_another_organizations_files(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORT_STORAGE_ROOT", str(tmp_path))
    other = tmp_path / "tenant_2"
    other.mkdir()
    (other / "report_5_20261218_120000.csv").write_text("other org")

    db = _db_for_tenant(1)
    db.query.return_value.filter.return_value.all.return_value = []
    service = ReportHistoryService(db)
    (tmp_path / "tenant_1" / "report_9_20261218_120000.csv").write_text("orphan")

    stats = service.cleanup_orphaned_files()
    assert stats["files_deleted"] == 1
    assert (other / "report_5_20261218_120000.csv").exists()


def test_storage_without_an_organization_is_refused(monkeypatch):
    db = _db_for_tenant(None)
    monkeypatch.setattr(rhs, "get_tenant_context", lambda: None)
    with pytest.raises(ReportHistoryError):
        ReportHistoryService(db)


def test_summary_date_range_keeps_only_given_ends():
    assert _summary_date_range(SimpleNamespace(date_from="a", date_to=None)) == {"start_date": "a"}
    assert _summary_date_range(SimpleNamespace(date_from=None, date_to="b")) == {"end_date": "b"}
    assert _summary_date_range(SimpleNamespace(date_from=None, date_to=None)) is None
