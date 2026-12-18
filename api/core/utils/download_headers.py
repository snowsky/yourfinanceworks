"""Headers for serving user-uploaded files.

File names come from uploads, so they can hold quotes, CR/LF or non-Latin-1
characters: put straight into a header they break the response or inject into
it. Content types come from the uploader too, so only a few known-safe types are
ever shown inline; everything else is a download.
"""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple
from urllib.parse import quote

# Types a browser can show inline without running anything in our origin.
INLINE_SAFE_TYPES = frozenset({
    "image/jpeg", "image/png", "image/gif", "image/webp", "application/pdf",
})


def content_disposition(filename: Optional[str], inline: bool = False) -> str:
    """A Content-Disposition value with an ASCII ``filename`` and a UTF-8 ``filename*``."""
    name = (filename or "attachment").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name) or "attachment"
    ascii_name = re.sub(r'[^\x20-\x7e]|["\\]', "_", name)
    disposition = "inline" if inline else "attachment"
    return f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def file_response_headers(
    filename: Optional[str], media_type: Optional[str], inline: bool = False
) -> Tuple[str, Dict[str, str]]:
    """(media type to send, headers) for serving an uploaded file.

    ``inline`` is honoured only for INLINE_SAFE_TYPES; anything else is sent as
    an ``application/octet-stream`` download.
    """
    media_type = (media_type or "").split(";", 1)[0].strip().lower()
    show_inline = inline and media_type in INLINE_SAFE_TYPES
    effective = media_type if show_inline else "application/octet-stream"
    headers = {
        "Content-Disposition": content_disposition(filename, inline=show_inline),
        "X-Content-Type-Options": "nosniff",
    }
    return effective, headers
