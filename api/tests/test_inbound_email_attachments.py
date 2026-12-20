"""Inbound email attachments: names are never used as paths; size/type/count limits."""
from __future__ import annotations

import os
from email.message import EmailMessage
from types import SimpleNamespace

import pytest

from commercial.integrations.email import attachments as att
from commercial.integrations.email.attachments import (
    is_allowed_attachment,
    safe_attachment_name,
    storage_path,
)


@pytest.mark.parametrize(
    "raw",
    [
        "../../../../app/main.py",
        "/etc/passwd",
        "..\\..\\windows\\system32\\evil.pdf",
        "a/b/../../c.pdf",
        "invoice.pdf\x00.exe",
        "",
        None,
        "...",
    ],
)
def test_names_never_contain_a_directory_part(raw):
    name = safe_attachment_name(raw)
    assert "/" not in name and "\\" not in name and "\x00" not in name
    assert not name.startswith(".")
    assert name  # always something usable


def test_normal_names_survive():
    assert safe_attachment_name("Receipt 2026-12 (1).pdf") == "Receipt 2026-12 (1).pdf"
    assert safe_attachment_name("../../receipt.pdf") == "receipt.pdf"


def test_long_names_keep_their_extension():
    name = safe_attachment_name("x" * 500 + ".pdf")
    assert len(name.encode()) <= att.MAX_NAME_BYTES and name.endswith(".pdf")


def test_long_unicode_names_fit_the_filesystem_limit(tmp_path):
    # 82 CJK characters + ".pdf" is 250 UTF-8 bytes: fine alone, too long once prefixed
    name = safe_attachment_name("收" * 82 + ".pdf")
    assert len(name.encode()) <= att.MAX_NAME_BYTES and name.endswith(".pdf")
    path = storage_path(str(tmp_path), name)
    with open(path, "wb") as f:  # the real check: the OS accepts the name
        f.write(b"x")
    assert len(os.path.basename(path).encode()) <= 255


def test_only_document_and_image_types_are_accepted():
    for ok in ("a.PDF", "b.jpg", "c.xlsx", "d.csv"):
        assert is_allowed_attachment(ok)
    for bad in ("a.exe", "b.sh", "c.html", "d.svg", "e.zip", "f.py", "noext", "g.pdf.exe"):
        assert not is_allowed_attachment(bad)


def test_storage_path_stays_inside_and_is_unique(tmp_path):
    folder = str(tmp_path / "expenses" / "1")
    os.makedirs(folder)
    a = storage_path(folder, "receipt.pdf")
    b = storage_path(folder, "receipt.pdf")
    assert a != b  # same name from two emails can't overwrite each other
    for p in (a, b):
        assert os.path.dirname(p) == folder
    # the random prefix already defuses "../x"; a name built to climb out anyway is refused
    assert os.path.realpath(storage_path(folder, "../../x")).startswith(os.path.realpath(folder))
    with pytest.raises(ValueError):
        storage_path(folder, "/../..")


# ── through the service ─────────────────────────────────────────────────────


def _service(tmp_path, monkeypatch):
    from commercial.integrations.email import service as svc

    monkeypatch.setenv("STORAGE_PATH", str(tmp_path))
    saved = []

    class _DB:
        def add(self, obj):
            obj.id = len(saved) + 1
            saved.append(obj)

        def commit(self):
            pass

    s = svc.EmailIngestionService.__new__(svc.EmailIngestionService)
    s.db, s.tenant_id, s.user_id = _DB(), 7, 3
    monkeypatch.setattr(svc, "queue_or_process_attachment", lambda *a, **k: None)
    return svc, s, saved


def _mail(*files):
    msg = EmailMessage()
    msg["From"] = "attacker@example.com"
    msg.set_content("body")
    for name, data, mime in files:
        maintype, subtype = mime.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return msg


def test_hostile_filename_is_written_inside_the_expense_folder(tmp_path, monkeypatch):
    svc, s, saved = _service(tmp_path, monkeypatch)
    msg = _mail(("../../../../tmp/pwned.pdf", b"%PDF-1.4 x", "application/pdf"))
    s._process_attachments(msg, SimpleNamespace(id=42))

    assert len(saved) == 1
    stored = saved[0].file_path
    folder = os.path.join(str(tmp_path), "tenants", "7", "expenses", "42")
    assert os.path.dirname(os.path.realpath(stored)) == os.path.realpath(folder)
    assert saved[0].filename == "pwned.pdf"
    assert saved[0].file_size == len(b"%PDF-1.4 x")  # the record must actually be creatable
    assert not os.path.exists("/tmp/pwned.pdf")


def test_oversized_disallowed_and_excess_attachments_are_skipped(tmp_path, monkeypatch):
    svc, s, saved = _service(tmp_path, monkeypatch)
    monkeypatch.setattr(svc.app_config, "MAX_UPLOAD_SIZE", 100)
    monkeypatch.setattr(svc, "MAX_ATTACHMENTS_PER_EMAIL", 2)
    msg = _mail(
        ("big.pdf", b"x" * 500, "application/pdf"),            # too large
        ("run.exe", b"MZ", "application/octet-stream"),         # type not accepted
        ("one.pdf", b"%PDF a", "application/pdf"),
        ("two.pdf", b"%PDF b", "application/pdf"),
        ("three.pdf", b"%PDF c", "application/pdf"),            # over the count cap
    )
    s._process_attachments(msg, SimpleNamespace(id=1))
    assert sorted(a.filename for a in saved) == ["one.pdf", "two.pdf"]
