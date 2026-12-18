"""Export destinations never use platform credentials or pick server folders."""
import asyncio
from types import SimpleNamespace

import pytest

from core.services.export_destination_service import ExportDestinationService
from core.services.export_service import ExportService


def _dest_service():
    svc = ExportDestinationService.__new__(ExportDestinationService)
    svc.tenant_id = 3
    return svc


@pytest.mark.parametrize("kind", ["s3", "azure", "gcs", "google_drive"])
def test_cloud_destination_without_credentials_never_uses_platform_env(monkeypatch, kind):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "platform-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "platform-secret")
    monkeypatch.setenv("AWS_S3_BUCKET", "platform-bucket")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "platform-conn")
    monkeypatch.setenv("AZURE_STORAGE_CONTAINER", "platform-container")
    monkeypatch.setenv("GCS_BUCKET_NAME", "platform-gcs")
    with pytest.raises(ValueError, match="No credentials"):
        _dest_service()._get_fallback_credentials(kind)


def test_local_destination_needs_no_credentials():
    assert _dest_service()._get_fallback_credentials("local") == {"type": "local"}


def _save(tmp_path, monkeypatch, filename, config):
    monkeypatch.setenv("EXPORT_LOCAL_ROOT", str(tmp_path / "root"))
    svc = ExportService.__new__(ExportService)
    dest = SimpleNamespace(config=config)
    return asyncio.run(svc.upload_to_local(b"a,b\n", dest, filename, 7))


def test_local_export_ignores_configured_path(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    url = _save(tmp_path, monkeypatch, "job1/out.csv", {"path": str(elsewhere)})
    expected = (tmp_path / "root" / "tenant_7" / "job1" / "out.csv").resolve()
    assert url == f"file://{expected}"
    assert expected.read_bytes() == b"a,b\n"
    assert not elsewhere.exists()


@pytest.mark.parametrize("bad", ["../escape.csv", "job/../../escape.csv", "/abs/escape.csv"])
def test_local_export_refuses_paths_outside_tenant_folder(tmp_path, monkeypatch, bad):
    with pytest.raises(Exception):
        _save(tmp_path, monkeypatch, bad, {})
    assert not (tmp_path / "root" / "escape.csv").exists()
    assert not (tmp_path / "escape.csv").exists()
