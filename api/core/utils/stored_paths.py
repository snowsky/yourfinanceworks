"""Keep stored file paths inside the tenant that owns them.

File paths and storage keys are read back from the tenant database and handed to
local-disk and cloud-storage readers and deleters. Rows normally get these values
from our own upload code, but import features (sync packages, SQLite restore)
copy rows from user-supplied files. A path there must not point outside the
importing tenant's storage, e.g. ``../../app/.env`` or ``tenant_7/...``.
"""

from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import event
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Columns (on any tenant model) that hold a storage path or object key.
PATH_COLUMNS = frozenset({
    "file_path",
    "attachment_path",
    "receipt_path",
    "thumbnail_path",
    "file_key",
    "export_file_key",
    "local_cache_path",
})


def tenant_scoped_path(value: Optional[str], tenant_id: int) -> Optional[str]:
    """Return ``value`` if it is a plain relative path inside ``tenant_id``'s storage, else None.

    Accepted: ``tenant_<id>/...`` (object keys) and ``attachments/tenant_<id>/...``
    (local files). Rejected: absolute paths, ``..``/``.``/empty segments,
    backslashes, NUL bytes, URLs, and anything under another prefix.
    """
    if value is None or value == "":
        return value
    if not isinstance(value, str) or "\x00" in value or "\\" in value or "://" in value:
        return None
    if value.startswith("/"):
        return None
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    prefixes = (f"tenant_{int(tenant_id)}/", f"attachments/tenant_{int(tenant_id)}/")
    return value if value.startswith(prefixes) else None


# Columns holding a bare file name that code joins onto a tenant directory.
FILENAME_COLUMNS = frozenset({"stored_filename", "filename"})


def missing_file_path(tenant_id: int) -> str:
    """A path inside the tenant that never exists: for NOT NULL columns whose
    imported value was refused (the row imports; its file reads as missing)."""
    return f"tenant_{int(tenant_id)}/missing/import-path-removed"


def safe_filename(value: Optional[str]) -> Optional[str]:
    """``value`` reduced to one plain path segment (no directories, ``..`` or NUL)."""
    if not value or not isinstance(value, str):
        return value
    name = value.replace("\\", "/").replace("\x00", "").rsplit("/", 1)[-1]
    return name if name not in ("", ".", "..") else "file"


def _nullable(obj: object, column: str) -> bool:
    table = getattr(obj, "__table__", None)
    col = table.columns.get(column) if table is not None else None
    return True if col is None else bool(col.nullable)


def confine_row_paths(obj: object, tenant_id: int) -> None:
    """Keep ``obj``'s path columns inside the tenant's storage and its file names plain."""
    for column in PATH_COLUMNS:
        if not hasattr(obj, column):
            continue
        value = getattr(obj, column)
        if not value:
            continue
        safe = tenant_scoped_path(value, tenant_id)
        if safe != value:
            logger.warning(
                "Dropped imported %s.%s outside tenant %s storage", type(obj).__name__, column, tenant_id
            )
            setattr(obj, column, safe if _nullable(obj, column) else missing_file_path(tenant_id))
    for column in FILENAME_COLUMNS:
        if hasattr(obj, column):
            value = getattr(obj, column)
            safe = safe_filename(value)
            if safe != value:
                setattr(obj, column, safe)


def confine_imported_paths(session: Session, tenant_id: int) -> None:
    """Confine path columns of every row this (short-lived import) session writes."""

    def _before_flush(sess, _flush_context, _instances):
        for obj in list(sess.new) + list(sess.dirty):
            confine_row_paths(obj, tenant_id)

    event.listen(session, "before_flush", _before_flush)
