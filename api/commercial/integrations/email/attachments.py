"""Safe handling of attachment names/sizes taken from inbound email.

The file name is attacker-controlled (any sender can mail the polled mailbox),
so it is never used as a path: only a sanitised base name is kept, the file on
disk gets a random prefix, and the final path is checked to stay inside the
expense's folder.
"""
import os
import re
import uuid
from typing import Optional

# What an expense attachment may be. Anything else (scripts, archives,
# executables, HTML, ...) is skipped.
ALLOWED_EXTENSIONS = frozenset({
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic",
    ".txt", ".csv", ".xls", ".xlsx", ".doc", ".docx", ".odt", ".ods",
})
MAX_ATTACHMENTS_PER_EMAIL = 20
# Filesystems cap a file name at 255 BYTES, and the stored name gets a 13 byte
# random prefix, so bound the name by its UTF-8 length, not its character count.
MAX_NAME_BYTES = 200

_CONTROL_OR_SEPARATOR = re.compile(r"[\x00-\x1f\x7f/\\]")
_UNSAFE = re.compile(r"[^\w.\- ()]+", re.UNICODE)


def safe_attachment_name(raw: Optional[str]) -> str:
    """Return a harmless display/base name ("attachment" if nothing usable is left)."""
    name = (raw or "").replace("\\", "/").split("/")[-1]  # drop any directory part
    name = _CONTROL_OR_SEPARATOR.sub("", name)
    name = _UNSAFE.sub("_", name).strip(" .")  # no leading dots / trailing dots
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        stem, ext = os.path.splitext(name)
        ext = ext if len(ext.encode("utf-8")) <= 20 else ""  # never let a long "extension" eat the name
        room = MAX_NAME_BYTES - len(ext.encode("utf-8"))
        stem = stem.encode("utf-8")[:room].decode("utf-8", errors="ignore")
        name = (stem + ext).strip(" .")
    return name or "attachment"


def is_allowed_attachment(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in ALLOWED_EXTENSIONS


def storage_path(storage_dir: str, safe_name: str) -> str:
    """Unique path for ``safe_name`` inside ``storage_dir`` (never outside it).

    Returned in the same (possibly relative) form as ``storage_dir`` so stored
    paths keep their existing shape; the containment check uses real paths.
    """
    path = os.path.join(storage_dir, f"{uuid.uuid4().hex[:12]}_{safe_name}")
    base = os.path.realpath(storage_dir)
    if os.path.commonpath([base, os.path.realpath(path)]) != base:
        raise ValueError("attachment path escapes its folder")
    return path
