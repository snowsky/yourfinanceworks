"""Tenant policy: require invoice approval before an invoice can be sent.

Stored in the ``invoice_settings`` blob:
- ``require_approval_before_send`` (bool, default off)
- ``approval_threshold_amount`` (number >= 0, default 0 = all invoices)

The policy is inert unless the commercial ``approvals`` feature is enabled — a
require-approval rule is meaningless if approvals can't be performed. The amount
threshold is compared directly against ``invoice.amount`` in the invoice's own
currency (no FX normalisation — see the spec's multi-currency caveat).
"""

from typing import Any, Dict

from sqlalchemy.orm import Session

from core.models.models_per_tenant import Settings
from core.utils.feature_gate import feature_enabled
from core.utils.payment_status import PAYMENT_LOCKED_STATUSES

# Statuses meaning the invoice has not yet cleared approval.
_UNAPPROVED_STATUSES = frozenset({"draft", "pending_approval", "rejected"})


def _invoice_settings(db: Session) -> Dict[str, Any]:
    record = db.query(Settings).filter(Settings.key == "invoice_settings").first()
    return record.value if record and record.value else {}


def invoice_requires_approval(db: Session, invoice) -> bool:
    """True when this invoice must be approved before it can be sent."""
    if not feature_enabled("approvals", db):
        return False
    cfg = _invoice_settings(db)
    if not cfg.get("require_approval_before_send"):
        return False
    try:
        threshold = float(cfg.get("approval_threshold_amount") or 0)
    except (TypeError, ValueError):
        threshold = 0.0
    if threshold <= 0:
        return True
    return float(invoice.amount) >= threshold


def send_blocked_by_approval(db: Session, invoice) -> bool:
    """True when sending must be refused: approval required but not yet granted."""
    return (
        invoice_requires_approval(db, invoice)
        and invoice.status in _UNAPPROVED_STATUSES
    )


def validate_approval_threshold(invoice_settings: Dict[str, Any]) -> None:
    """Raise ValueError if ``approval_threshold_amount`` is present and not a
    non-negative number. Mirrors validate_invoice_branding's contract so the
    settings router can convert it to a 400."""
    if "approval_threshold_amount" not in invoice_settings:
        return
    value = invoice_settings["approval_threshold_amount"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("approval_threshold_amount must be a number")
    if value < 0:
        raise ValueError("approval_threshold_amount must be zero or positive")


# Statuses only the approval workflow may set (submit/approve/reject).
APPROVAL_ONLY_STATUSES = frozenset({"pending_approval", "approved", "rejected"})


def client_status_change_error(db: Session, invoice, old_status, new_status) -> "str | None":
    """Why a client-requested status change is refused, or None if allowed.

    - approval statuses come only from the approval workflow;
    - an invoice in approval can only leave it by being decided or withdrawn;
    - while approval is required and not granted, it can't be moved to a
      sent/paid-style status (that would bypass the send guard).
    """
    if new_status is None or new_status == old_status:
        return None
    if new_status in APPROVAL_ONLY_STATUSES:
        return "Approval statuses are set by the approval workflow, not by editing the invoice"
    if old_status == "pending_approval":
        return "This invoice is awaiting approval; withdraw it from approval before changing its status"
    if (
        old_status in _UNAPPROVED_STATUSES
        and new_status not in _UNAPPROVED_STATUSES
        and new_status != "cancelled"
        and invoice_requires_approval(db, invoice)
    ):
        return "This invoice requires approval before it can be marked as " + new_status
    return None


def client_initial_status_error(db: Session, invoice, status) -> "str | None":
    """Why a create/restore status is refused, or None. ``invoice`` only needs
    an ``amount`` for the policy threshold."""
    return client_status_change_error(db, invoice, "draft", status)


def payment_block_reason(db: Session, invoice, status=None) -> "str | None":
    """Why a new or larger payment is refused, or None. A payment moves an
    invoice to (partially) paid, so it must not get ahead of approval.
    ``status`` overrides the invoice's own, for a save that changes it."""
    status = status or invoice.status
    if status in PAYMENT_LOCKED_STATUSES:
        return f"Payments can't be recorded on an invoice with status '{status}'."
    if status in _UNAPPROVED_STATUSES and invoice_requires_approval(db, invoice):
        return "This invoice requires approval before a payment can be recorded"
    return None
