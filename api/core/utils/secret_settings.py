"""Masking of secret values stored inside ``settings`` rows.

Some tenant settings hold provider credentials (email provider keys, IMAP
password). They must never be returned to the browser or copied into the audit
log. The UI shows ``MASK`` for a stored secret; sending ``MASK`` (or an empty
value) back on save means "keep the value that is already stored".
"""
from copy import deepcopy
from typing import Any, Dict, Optional

MASK = "********"

# settings key -> {secret field: fields that decide WHERE the secret is sent}.
# A stored secret is only kept while those routing fields are unchanged;
# otherwise saving the mask back could point the old secret at a new server.
SECRET_FIELDS: Dict[str, Dict[str, tuple]] = {
    "email_config": {
        "aws_secret_access_key": ("provider", "aws_region", "aws_access_key_id"),
        "azure_connection_string": ("provider",),
        "mailgun_api_key": ("provider", "mailgun_domain"),
    },
    # Stripe keys are only ever sent to Stripe, so nothing reroutes them.
    "payment_settings": {
        "stripe.secretKey": (),
        "stripe.webhookSecret": (),
    },
    "email_integration_config": {
        "password": ("imap_host", "imap_port", "username", "verify_ssl"),
    },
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
    for path in fields:
        parent, field = _locate(masked, path)
        if field in parent:
            parent[field] = MASK if parent[field] else ""
    return masked


def merge_secret_fields(key: str, new_value: Any, existing_value: Optional[Any]) -> Any:
    """Keep stored secrets when the client sent the mask or nothing."""
    fields = SECRET_FIELDS.get(key)
    if not fields or not isinstance(new_value, dict):
        return new_value
    merged = deepcopy(new_value)
    existing = existing_value if isinstance(existing_value, dict) else {}
    for path, routing in fields.items():
        target, field = _locate(merged, path)
        stored, _ = _locate(existing, path)
        incoming = target.get(field)
        if incoming in (None, "", MASK):
            unchanged = all(
                _norm(merged.get(r)) == _norm(existing.get(r)) for r in routing
            )
            if stored.get(field) and unchanged:
                target[field] = stored[field]
            else:
                # no stored secret, or it would be sent somewhere new: the
                # admin has to type it again
                target.pop(field, None)
    return merged


def _locate(value: Dict[str, Any], path: str):
    """The dict holding ``path`` ("a" or "a.b") and the field name in it."""
    *parents, field = path.split(".")
    for key in parents:
        child = value.get(key)
        value = child if isinstance(child, dict) else {}
    return value, field


def _norm(value: Any) -> str:
    return "" if value is None else str(value).strip().lower()
