"""Serving uploaded files: safe headers, the right file, and inventory local lookup."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.utils.download_headers import content_disposition, file_response_headers


# ------------------------------------------------------------------ headers

def _latin1_ok(value: str) -> bool:
    try:
        value.encode("latin-1")
        return True
    except UnicodeEncodeError:
        return False


@pytest.mark.parametrize("name", [
    'evil"; filename="x.html',
    "line\r\nSet-Cookie: a=b",
    "报告 März.pdf",
    "..\\..\\x.pdf",
    None,
    "",
])
def test_content_disposition_is_a_single_safe_header_value(name):
    value = content_disposition(name)
    assert "\r" not in value and "\n" not in value
    assert _latin1_ok(value)  # Starlette encodes headers as latin-1
    plain = value.split('filename="', 1)[1].split('"', 1)[0]
    assert '"' not in plain and "/" not in plain and "\\" not in plain
    assert value.startswith("attachment;")


def test_content_disposition_keeps_unicode_names_in_filename_star():
    value = content_disposition("报告.pdf", inline=True)
    assert value.startswith("inline;")
    assert "filename*=UTF-8''%E6%8A%A5%E5%91%8A.pdf" in value


@pytest.mark.parametrize("declared", ["text/html", "image/svg+xml", "application/xhtml+xml", None, "TEXT/HTML; charset=utf-8"])
def test_unsafe_types_are_never_inline(declared):
    media_type, headers = file_response_headers("a.html", declared, inline=True)
    assert media_type == "application/octet-stream"
    assert headers["Content-Disposition"].startswith("attachment;")
    assert headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("declared", ["application/pdf", "image/png", "IMAGE/JPEG"])
def test_safe_types_stay_inline(declared):
    media_type, headers = file_response_headers("a", declared, inline=True)
    assert media_type == declared.lower()
    assert headers["Content-Disposition"].startswith("inline;")


# ------------------------------------------------------------------ inventory local lookup

def _service():
    from core.services.attachment_service import AttachmentService

    return AttachmentService.__new__(AttachmentService)


def _attachment(**kw):
    base = dict(id=1, file_path="", stored_filename="", attachment_type="image")
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
def upload_root(tmp_path, monkeypatch):
    from config import config

    root = tmp_path / "attachments"
    (root / "tenant_3" / "inventory" / "images").mkdir(parents=True)
    (root / "tenant_3" / "inventory" / "images" / "pic.jpg").write_bytes(b"img")
    (root / "tenant_4" / "inventory" / "images").mkdir(parents=True)
    (root / "tenant_4" / "inventory" / "images" / "other.jpg").write_bytes(b"other")
    (tmp_path / ".env").write_text("SECRET")
    monkeypatch.setattr(config, "UPLOAD_PATH", str(root))
    monkeypatch.chdir(tmp_path)
    return root


def test_inventory_files_are_found_where_uploads_put_them(upload_root):
    svc = _service()
    # the stored form: <UPLOAD_PATH>/tenant_N/inventory/images/<name>, relative to the API's cwd
    stored = _attachment(file_path="attachments/tenant_3/inventory/images/pic.jpg", stored_filename="pic.jpg")
    assert asyncio.run(svc._retrieve_local_file_content(stored, "3")) == b"img"
    # only the stored name is known
    by_name = _attachment(file_path="gone", stored_filename="pic.jpg")
    assert asyncio.run(svc._retrieve_local_file_content(by_name, "3")) == b"img"


@pytest.mark.parametrize("file_path,stored", [
    ("attachments/tenant_4/inventory/images/other.jpg", ""),
    ("../.env", ""),
    ("/etc/passwd", ""),
    ("", "../../tenant_4/inventory/images/other.jpg"),
])
def test_inventory_lookup_stays_in_the_tenant(upload_root, file_path, stored):
    svc = _service()
    att = _attachment(file_path=file_path, stored_filename=stored)
    assert asyncio.run(svc._retrieve_local_file_content(att, "3")) is None


def test_local_inventory_paths_are_not_treated_as_cloud_keys():
    svc = _service()
    assert svc._is_cloud_storage_path("attachments/tenant_3/inventory/images/pic.jpg") is False
    assert svc._is_cloud_storage_path("tenant_3/inventory/images/pic.jpg") is True


# ------------------------------------------------------------------ invoice endpoints

class _Upload:
    def __init__(self, name, data, ctype):
        self.filename, self._data, self.content_type = name, data, ctype

    async def read(self, size=-1):
        return self._data if size < 0 else self._data[:size]


def _user(role="admin"):
    return SimpleNamespace(id=1, role=role, tenant_id=3, is_superuser=False)


def _invoice_db(invoice, attachments=()):
    from unittest.mock import MagicMock
    from core.models.models_per_tenant import Invoice, InvoiceAttachment

    db = MagicMock()
    added = []
    db.add.side_effect = added.append

    def query(model):
        q = MagicMock()
        q.filter.return_value = q
        q.order_by.return_value = q
        if model is Invoice:
            q.first.return_value = invoice
        elif model is InvoiceAttachment:
            rows = list(attachments) + [a for a in added if isinstance(a, InvoiceAttachment)]
            q.all.return_value = rows
            q.first.return_value = None  # the requested id doesn't exist
        return q

    db.query.side_effect = query
    return db, added


@pytest.fixture
def local_only(tmp_path, monkeypatch):
    import sys
    from core.models import database

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "commercial.cloud_storage.service", None)  # no cloud: local path
    monkeypatch.setattr(database, "get_tenant_context", lambda: 3)
    return tmp_path


PDF = b"%PDF-1.4\n%x\n"


def test_each_legacy_upload_keeps_earlier_files(local_only):
    from core.routers.invoices.attachments import upload_invoice_attachment

    invoice = SimpleNamespace(id=9, attachment_path=None, attachment_filename=None, updated_at=None)
    db, _ = _invoice_db(invoice)
    first = asyncio.run(upload_invoice_attachment(9, _Upload("bill.pdf", PDF, "application/pdf"), db, _user()))
    second = asyncio.run(upload_invoice_attachment(9, _Upload("bill.pdf", PDF + b"2", "application/pdf"), db, _user()))

    assert first["attachment_path"] != second["attachment_path"]  # same name, distinct files
    assert (local_only / first["attachment_path"]).read_bytes() == PDF  # not removed or overwritten
    assert (local_only / second["attachment_path"]).read_bytes() == PDF + b"2"


def test_viewers_cannot_use_the_legacy_upload(local_only):
    from fastapi import HTTPException
    from core.routers.invoices.attachments import upload_invoice_attachment

    invoice = SimpleNamespace(id=9, attachment_path=None, attachment_filename=None, updated_at=None)
    db, added = _invoice_db(invoice)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(upload_invoice_attachment(9, _Upload("bill.pdf", PDF, "application/pdf"), db, _user("viewer")))
    assert exc.value.status_code == 403
    assert not added


@pytest.mark.parametrize("endpoint", ["download_invoice_attachment", "preview_invoice_attachment"])
def test_a_missing_requested_attachment_is_404_not_another_file(local_only, endpoint):
    from fastapi import HTTPException
    from core.routers.invoices import attachments as mod

    old = local_only / "attachments" / "tenant_3" / "invoices" / "old.pdf"
    old.parent.mkdir(parents=True)
    old.write_bytes(PDF)  # another file exists: it must not be served instead
    invoice = SimpleNamespace(id=9, attachment_path="attachments/tenant_3/invoices/old.pdf",
                              attachment_filename="old.pdf")
    db, _ = _invoice_db(invoice)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(getattr(mod, endpoint)(9, 12345, db, _user()))
    assert exc.value.status_code == 404


# ------------------------------------------------------------------ inventory upload types

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect/></svg>'


@pytest.mark.parametrize("name,data", [
    ("logo.svg", SVG),
    ("logo.svgz", SVG),
    ("page.html", b"<html><script>alert(1)</script></html>"),
    ("disguised.png", SVG),  # SVG content under an image name (content sniffing)
])
def test_inventory_uploads_refuse_active_web_content(name, data):
    from core.services import file_security_service as fss
    from core.services.file_security_service import FileSecurityService

    if name == "disguised.png" and not getattr(fss, "HAS_MAGIC", False):
        pytest.skip("content sniffing needs python-magic (present in the API image)")

    result = asyncio.run(FileSecurityService().validate_file(data, name, "images"))
    assert not result.is_valid


def test_inventory_uploads_still_take_ordinary_images():
    from core.services.file_security_service import FileSecurityService

    result = asyncio.run(FileSecurityService().validate_file(PNG, "photo.png", "images"))
    assert result.is_valid, result.errors
