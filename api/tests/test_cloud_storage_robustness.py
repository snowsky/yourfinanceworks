"""Storage plumbing: the operation log keeps out of the request's transaction,
and upload validation stays cheap."""
from __future__ import annotations

import asyncio
import math

import pytest
from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import Session, declarative_base


# ------------------------------------------------------------------ operation log

def test_logging_a_storage_operation_doesnt_commit_the_callers_work(tmp_path):
    from commercial.cloud_storage.providers.logging_service import StorageLoggingService
    from core.models.models_per_tenant import StorageOperationLog

    Other = declarative_base()

    class Pending(Other):
        __tablename__ = "pending_rows"
        id = Column(Integer, primary_key=True)
        name = Column(String)

    engine = create_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    StorageOperationLog.__table__.create(engine)
    Other.metadata.create_all(engine)

    with Session(engine) as request_db:
        request_db.add(Pending(id=1, name="half-done request work"))
        ok = asyncio.run(StorageLoggingService(request_db).log_operation(
            operation_type="upload", file_key="tenant_1/a.pdf", provider="local", success=True, user_id=1,
            tenant_id="1",
        ))
        assert ok
        request_db.rollback()  # the request fails afterwards

    with Session(engine) as check:
        assert check.query(StorageOperationLog).count() == 1  # the log entry was kept
        assert check.query(Pending).count() == 0  # the request's work was not committed by the logger


# ------------------------------------------------------------------ validation cost

def test_oversized_uploads_are_refused_before_any_scanning(monkeypatch):
    from core.services.file_security_service import FileSecurityService

    svc = FileSecurityService()
    svc.max_file_size = 10

    async def boom(*_a, **_k):
        raise AssertionError("scanned a file that was already refused")

    monkeypatch.setattr(svc, "_validate_mime_type", boom)
    monkeypatch.setattr(svc, "_analyze_file_content", boom)
    monkeypatch.setattr(svc, "_perform_security_scan", boom)
    result = asyncio.run(svc.validate_file(b"x" * 11, "a.pdf", "documents"))
    assert not result.is_valid
    assert any("exceeds" in e for e in result.errors)


def test_entropy_is_real_shannon_entropy():
    from core.services.file_security_service import FileSecurityService

    svc = FileSecurityService()
    assert svc._calculate_entropy(b"") == 0.0
    assert svc._calculate_entropy(b"aaaa") == 0.0
    assert math.isclose(svc._calculate_entropy(bytes(range(256)) * 4), 8.0)
    assert math.isclose(svc._calculate_entropy(b"ab" * 50), 1.0)


# ------------------------------------------------------------------ capped reads

class _Upload:
    def __init__(self, data):
        self.data, self.asked = data, None

    async def read(self, size=-1):
        self.asked = size
        return self.data if size < 0 else self.data[:size]


def test_uploads_are_read_only_up_to_the_limit():
    from fastapi import HTTPException
    from core.utils.upload_limits import read_upload_limited

    big = _Upload(b"x" * 1000)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(read_upload_limited(big, 100, "too large"))
    assert exc.value.status_code == 400
    assert big.asked == 101  # never asked for the whole body
    assert asyncio.run(read_upload_limited(_Upload(b"ok"), 100, "too large")) == b"ok"
