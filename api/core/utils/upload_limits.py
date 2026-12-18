"""Read request uploads without buffering more than the allowed size."""

from fastapi import HTTPException


async def read_upload_limited(file, max_bytes: int, too_large_detail: str) -> bytes:
    """Read an upload without buffering more than ``max_bytes`` + 1 bytes."""
    contents = await file.read(max_bytes + 1)
    if len(contents) > max_bytes:
        raise HTTPException(status_code=400, detail=too_large_detail)
    return contents
