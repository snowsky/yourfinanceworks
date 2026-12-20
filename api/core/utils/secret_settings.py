"""Masking of secret values stored inside ``settings`` rows.

Some tenant settings hold provider credentials (email provider keys, IMAP
password). They must never be returned to the browser or copied into the audit
log. The UI shows ``MASK`` for a stored secret; sending ``MASK`` (or an empty
value) back on save means "keep the value that is already stored".
"""
from copy import deepcopy
from typing import Any, Dict, Optional

MASK = "********"

# settings key -> fields inside the JSON value that are secrets
SECRET_FIELDS: Dict[str, tuple] = {
    "email_config": (
        "aws_secret_access_key",
        "azure_connection_string",
        "mailgun_api_key",
    ),
    "email_integration_config": ("password",),
}


def is_secret_key(key: str) -> bool:
    return key in SECRET_FIELDS


def mask_setting_value(key: str, value: Any) -> Any:
    """Return a copy of ``value`` with secret fields replaced by ``MASK``
    (or "" when nothing is stored)."""
    fields = SECRET_FIELDS.get(key)
    if not fields or not isinstance(value, dict):
        return value
    masked = deepcopy(value)
    for field in fields:
        if field in masked:
            masked[field] = MASK if masked[field] else ""
    return masked


def merge_secret_fields(key: str, new_value: Any, existing_value: Optional[Any]) -> Any:
    """Keep stored secrets when the client sent the mask or nothing."""
    fields = SECRET_FIELDS.get(key)
    if not fields or not isinstance(new_value, dict):
        return new_value
    merged = dict(new_value)
    existing = existing_value if isinstance(existing_value, dict) else {}
    for field in fields:
        incoming = merged.get(field)
        if incoming in (None, "", MASK):
            if existing.get(field):
                merged[field] = existing[field]
            else:
                merged.pop(field, None)
    return merged
