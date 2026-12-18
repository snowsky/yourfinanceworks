"""Stored file paths stay inside the owning tenant's storage.

Paths are read from the tenant DB and given to local-disk and cloud readers and
deleters. Import features fill rows from user files, so a path must not escape
(``../../app/.env``, absolute paths) or point at another tenant (``tenant_7/...``).
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import Session, declarative_base

from core.utils.stored_paths import confine_imported_paths, tenant_scoped_path


# ------------------------------------------------------------------ tenant_scoped_path

@pytest.mark.parametrize("value", [
    "tenant_3/expenses/5_1_receipt.jpg",
    "attachments/tenant_3/statements/a.pdf",
])
def test_paths_inside_the_tenant_are_kept(value):
    assert tenant_scoped_path(value, 3) == value


@pytest.mark.parametrize("value", [
    "../../../app/.env",
    "tenant_3/../../app/.env",
    "/etc/passwd",
    "/app/attachments/tenant_3/a.pdf",
    "tenant_7/expenses/1_1_x.pdf",
    "attachments/tenant_7/a.pdf",
    "tenant_33/a.pdf",
    "tenant_3//a.pdf",
    "tenant_3\\..\\x",
    "s3://bucket/tenant_3/a.pdf",
    "merged_statements/m.txt",
    "tenant_3/a\x00.pdf",
])
def test_paths_outside_the_tenant_are_dropped(value):
    assert tenant_scoped_path(value, 3) is None


def test_empty_values_pass_through():
    assert tenant_scoped_path(None, 3) is None
    assert tenant_scoped_path("", 3) == ""


# ------------------------------------------------------------------ import sessions

_Base = declarative_base()


class _Row(_Base):
    __tablename__ = "rows"
    id = Column(Integer, primary_key=True)
    file_path = Column(String)
    local_cache_path = Column(String)
    note = Column(String)


class _Attachment(_Base):
    __tablename__ = "attachments"
    id = Column(Integer, primary_key=True)
    file_path = Column(String, nullable=False)
    stored_filename = Column(String, nullable=False)
    filename = Column(String)


def test_import_session_confines_every_new_row():
    engine = create_engine("sqlite://")
    _Base.metadata.create_all(engine)
    with Session(engine) as session:
        confine_imported_paths(session, 3)
        session.add_all([
            _Row(id=1, file_path="../../../app/.env", local_cache_path="/app/.env", note="../keep"),
            _Row(id=2, file_path="tenant_3/expenses/ok.pdf"),
            _Row(id=3, file_path="tenant_7/expenses/other.pdf"),
        ])
        session.flush()  # import code flushes mid-way, then commits
        session.add(_Row(id=4, file_path="/etc/passwd"))
        session.commit()
        rows = {r.id: r for r in session.query(_Row)}
    assert rows[1].file_path is None and rows[1].local_cache_path is None
    assert rows[1].note == "../keep"  # only path columns are touched
    assert rows[2].file_path == "tenant_3/expenses/ok.pdf"
    assert rows[3].file_path is None
    assert rows[4].file_path is None


# ------------------------------------------------------------------ local provider

def _local_provider(base):
    from commercial.cloud_storage.providers.local_storage_provider import LocalStorageProvider
    from core.interfaces.storage_provider import StorageConfig, StorageProvider

    return LocalStorageProvider(StorageConfig(provider=StorageProvider.LOCAL, config={"base_path": str(base)}))


def test_local_provider_refuses_keys_outside_its_directory(tmp_path):
    base = tmp_path / "attachments"
    secret = tmp_path / ".env"
    secret.write_text("SECRET_KEY=x")
    (base / "tenant_3").mkdir(parents=True)
    (base / "tenant_3" / "a.txt").write_text("ok")
    provider = _local_provider(base)

    ok = asyncio.run(provider.download_file("tenant_3/a.txt"))
    assert ok.success and ok.file_content == b"ok"
    for key in ("../.env", str(secret), "tenant_3/../../.env"):
        result = asyncio.run(provider.download_file(key))
        assert not result.success and not result.file_content
        assert asyncio.run(provider.delete_file(key)) is False
        assert asyncio.run(provider.file_exists(key)) is False
    assert secret.exists()


def test_local_provider_refuses_symlink_escape(tmp_path):
    base = tmp_path / "attachments"
    (base / "tenant_3").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s")
    (base / "tenant_3" / "link").symlink_to(outside, target_is_directory=True)
    provider = _local_provider(base)
    result = asyncio.run(provider.download_file("tenant_3/link/secret.txt"))
    assert not result.success


# ------------------------------------------------------------------ cloud service

def test_cloud_service_keys_must_be_in_the_callers_tenant(monkeypatch):
    from commercial.cloud_storage.service import CloudStorageService
    from core.models import database

    monkeypatch.setattr(database, "get_tenant_context", lambda: 3)
    check = CloudStorageService._key_in_tenant
    assert check("tenant_3/expenses/a.pdf", "3")
    assert not check("tenant_7/expenses/a.pdf", "3")
    assert not check("tenant_3/../tenant_7/a.pdf", "3")
    assert not check("/tenant_3/a.pdf", "3")
    assert not check("../../app/.env", "3")
    # a caller can't name another tenant than the request's
    assert not check("tenant_7/expenses/a.pdf", "7")


def test_cloud_service_retrieve_and_delete_refuse_foreign_keys(monkeypatch):
    from commercial.cloud_storage.service import CloudStorageService
    from core.models import database

    monkeypatch.setattr(database, "get_tenant_context", lambda: 3)
    service = CloudStorageService.__new__(CloudStorageService)  # no providers needed: refused first

    result = asyncio.run(service.retrieve_file("../../../app/.env", "3", user_id=1, generate_url=False))
    assert not result.success
    assert asyncio.run(service.delete_file("tenant_7/expenses/a.pdf", "3", user_id=1)) is False
    assert asyncio.run(service.file_exists("tenant_7/expenses/a.pdf", "3", user_id=1)) == (False, None)
    assert asyncio.run(service.delete_folder("", "3")) is False
    assert asyncio.run(service.delete_folder("tenant_7/", "3")) is False


def test_refused_required_paths_get_a_missing_placeholder_and_names_stay_plain():
    from core.utils.stored_paths import missing_file_path

    engine = create_engine("sqlite://")
    _Base.metadata.create_all(engine)
    with Session(engine) as session:
        confine_imported_paths(session, 3)
        session.add(_Attachment(id=1, file_path="merged_statements/m.txt",
                                stored_filename="../../../app/.env", filename="a/b/receipt.pdf"))
        session.add(_Attachment(id=2, file_path="tenant_3/expenses/ok.pdf", stored_filename="ok.pdf",
                                filename="..\\..\\x.pdf"))
        session.commit()  # NOT NULL columns must not make the import fail
        rows = {r.id: r for r in session.query(_Attachment)}
    assert rows[1].file_path == missing_file_path(3)
    assert rows[1].stored_filename == ".env" and rows[1].filename == "receipt.pdf"
    assert rows[2].file_path == "tenant_3/expenses/ok.pdf" and rows[2].stored_filename == "ok.pdf"
    assert rows[2].filename == "x.pdf"


def test_folder_delete_with_a_named_bucket_still_needs_the_tenant_prefix(monkeypatch):
    from commercial.cloud_storage.service import CloudStorageService
    from core.models import database

    monkeypatch.setattr(database, "get_tenant_context", lambda: 3)
    service = CloudStorageService.__new__(CloudStorageService)
    # providers ignore bucket_name and act on the shared bucket
    assert asyncio.run(service.delete_folder("tenant_7/", "3", bucket_name="mine")) is False
    assert asyncio.run(service.delete_folder("exported/job/", "3", bucket_name="mine")) is False
