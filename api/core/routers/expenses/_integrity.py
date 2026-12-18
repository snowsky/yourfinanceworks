"""Expense integrity helpers: approval-only statuses, shared files and stock sync."""

import logging

from sqlalchemy.orm import Session

from core.constants.expense_status import ExpenseStatus
from core.models.models_per_tenant import Expense

logger = logging.getLogger(__name__)


def file_path_shared(db: Session, file_path: str, exclude_expense_ids=()) -> bool:
    """True when an attachment row (or a receipt_path) outside ``exclude_expense_ids``
    still references ``file_path``. Merged copies share files with their sources."""
    from core.models.models_per_tenant import ExpenseAttachment

    att_q = db.query(ExpenseAttachment.id).filter(ExpenseAttachment.file_path == file_path)
    rcpt_q = db.query(Expense.id).filter(Expense.receipt_path == file_path)
    if exclude_expense_ids:
        att_q = att_q.filter(~ExpenseAttachment.expense_id.in_(list(exclude_expense_ids)))
        rcpt_q = rcpt_q.filter(~Expense.id.in_(list(exclude_expense_ids)))
    return att_q.first() is not None or rcpt_q.first() is not None


# Statuses a client may write directly. Approval-workflow statuses
# (pending_approval/approved/rejected/resubmitted) are only set by the approval
# endpoints, which create the matching approval records.
CLIENT_WRITABLE_STATUSES = frozenset(ExpenseStatus.get_non_approval_statuses())

# Analysis states a new expense may start in (e.g. "queued" when a receipt is
# about to be uploaded). Completed states come only from the OCR pipeline.
CLIENT_INITIAL_ANALYSIS_STATUSES = frozenset({"not_started", "pending", "queued"})


def require_client_writable_status(status_value) -> None:
    from fastapi import HTTPException

    if status_value is not None and status_value not in CLIENT_WRITABLE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Status '{status_value}' is set by the approval workflow. "
                "Submit the expense for approval instead."
            ),
        )


def initial_analysis_status(requested) -> str:
    return requested if requested in CLIENT_INITIAL_ANALYSIS_STATUSES else "not_started"


def sync_expense_stock(db: Session, expense: Expense, user_id: int, strict: bool = False) -> None:
    """Align stock movements with the expense (see
    InventoryIntegrationService.sync_expense_inventory). Call after commit.

    Best-effort by default (failures are logged); with ``strict`` the failure is
    re-raised so the caller can undo the expense change.
    """
    if not (expense.is_inventory_purchase or expense.is_inventory_consumption):
        return
    try:
        from core.services.inventory_integration_service import InventoryIntegrationService

        InventoryIntegrationService(db).sync_expense_inventory(expense, user_id)
    except Exception as exc:
        logger.error(f"Failed to sync stock for expense {expense.id}: {exc}")
        if strict:
            raise
