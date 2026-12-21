"""Where the MCP server may read files from when a tool uploads something.

A model can be talked into passing any path (a note in a client record, a line in an
imported statement). Without a boundary, "upload this receipt" can read ~/.ssh/id_rsa
or a .env file and send it to the API, where another tool can read it back. Uploads
are therefore limited to one folder that the person running the server chose.
"""
import os
from typing import Iterable, Optional

from .config import config

DOCUMENTS = (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic")
PDF = (".pdf",)
CSV = (".csv",)
ATTACHMENTS = DOCUMENTS + (".csv", ".txt", ".xlsx", ".docx")


class UploadNotAllowed(ValueError):
    """The file may not be uploaded; the message says why and is safe to show."""


def _upload_root() -> str:
    base = config.UPLOAD_DIR
    if not base:
        raise UploadNotAllowed(
            "File uploads are turned off. Set MCP_UPLOAD_DIR to the folder uploads may be read from."
        )
    root = os.path.realpath(os.path.expanduser(base))
    if root == os.sep or root == os.path.realpath(os.path.expanduser("~")):
        raise UploadNotAllowed(
            "MCP_UPLOAD_DIR is too broad (the filesystem root or your home folder). "
            "Point it at a folder that only holds files meant for upload."
        )
    if not os.path.isdir(root):
        raise UploadNotAllowed("MCP_UPLOAD_DIR does not exist or is not a folder.")
    return root


def resolve_upload_path(file_path: str, extensions: Optional[Iterable[str]] = None) -> str:
    """Return the real path of a file that is inside the upload folder, or raise UploadNotAllowed."""
    root = _upload_root()
    path = os.path.realpath(os.path.expanduser(str(file_path)))  # resolves symlinks and ..
    try:
        inside = os.path.commonpath([root, path]) == root
    except ValueError:  # different drives
        inside = False
    if not inside:
        raise UploadNotAllowed("That file is outside the upload folder (MCP_UPLOAD_DIR).")
    if not os.path.isfile(path):
        raise UploadNotAllowed("File not found in the upload folder.")
    if extensions is not None:
        allowed = tuple(e.lower() for e in extensions)
        if os.path.splitext(path)[1].lower() not in allowed:
            raise UploadNotAllowed(f"Only these file types can be uploaded here: {', '.join(allowed)}.")
    if os.path.getsize(path) > config.MAX_UPLOAD_BYTES:
        raise UploadNotAllowed(f"File is larger than {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    return path
