"""Shared helpers used across expense sub-routers."""

import logging
from datetime import datetime, timedelta, timezone
from typing import List as TypingList, Literal, Optional

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.constants.expense_status import ExpenseStatus
from core.models.models import MasterUser
from core.models.models_per_tenant import Expense
from core.schemas.expense import ExpenseCreate

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
uvicorn_logger = logging.getLogger("uvicorn.error")


def _apply_creator_fallback(expenses: list, master_db: Session) -> None:
    """
    Populate _creator_display_name on expenses whose created_by_username is None
    (tenant DB decryption failed) by falling back to the master DB where user
    names are stored as plain text.
    """
    needs = [ex for ex in expenses if ex.created_by_username is None and ex.created_by_user_id]
    if not needs:
        return
    user_ids = list({ex.created_by_user_id for ex in needs})
    from core.models.models import MasterUser as MU
    master_users = {
        mu.id: mu
        for mu in master_db.query(MU).filter(MU.id.in_(user_ids)).all()
    }
    for ex in needs:
        mu = master_users.get(ex.created_by_user_id)
        if mu:
            if mu.first_name and mu.last_name:
                ex.__dict__['_creator_display_name'] = f"{mu.first_name} {mu.last_name}"
            elif mu.first_name:
                ex.__dict__['_creator_display_name'] = mu.first_name
            elif mu.email:
                ex.__dict__['_creator_display_name'] = mu.email


MOBILE_EXPENSE_APP_HEADER = "X-Mobile-Expense-App-ID"


def is_mobile_expense_request(request) -> bool:
    """True when the request originates from the mobile expense app.

    Mobile-app users are scoped to only the expenses they created; this header
    signals that scope so single-item endpoints can enforce the same restriction
    the listing endpoint already applies.
    """
    return bool(request is not None and request.headers.get(MOBILE_EXPENSE_APP_HEADER))


def mobile_scope_filter(user_id: int):
    """SQLAlchemy predicate for the mobile per-user ownership scope."""
    return sa.or_(
        Expense.created_by_user_id == user_id,
        sa.and_(Expense.created_by_user_id.is_(None), Expense.user_id == user_id),
    )


def user_owns_expense(expense: Expense, user_id: int) -> bool:
    """Python-side equivalent of ``mobile_scope_filter`` for a loaded expense."""
    return expense.created_by_user_id == user_id or (
        expense.created_by_user_id is None and expense.user_id == user_id
    )


def validate_status_transition(current_status: str, new_status: str) -> bool:
    """Validate if a status transition is allowed"""
    try:
        current = ExpenseStatus(current_status)
        new = ExpenseStatus(new_status)
        return current.can_transition_to(new)
    except ValueError:
        return False


def check_expense_modification_allowed(expense: Expense) -> None:
    """Check if an expense can be modified based on its current status"""
    from fastapi import HTTPException
    if expense.status in [ExpenseStatus.PENDING_APPROVAL.value, ExpenseStatus.APPROVED.value]:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot modify expense with status '{expense.status}'. Expense is in approval workflow."
        )


def _normalize_vendor(vendor: Optional[str]) -> str:
    """Normalize a vendor name for duplicate comparison (trim + lowercase)."""
    return (vendor or "").strip().lower()


def _find_potential_expense_duplicates(
    db: Session,
    amount: float,
    expense_date,
    vendor: Optional[str] = None,
    date_window_days: int = 3,
    exclude_id: Optional[int] = None,
) -> list:
    """SQL-filter expenses by amount + date window, then match vendor in Python.

    Vendor comparison must be done in Python because the vendor column uses
    EncryptedColumn and cannot be filtered/indexed in SQL. Candidates must share
    the same normalized vendor as the input expense to be considered duplicates;
    matching on amount + date alone produces false positives across unrelated
    vendors.
    """
    if not _is_expense_duplicate_detection_eligible_by_values(
        amount=amount,
        imported_from_attachment=False,
        analysis_status="done",
    ):
        return []

    window_start = expense_date - timedelta(days=date_window_days)
    window_end = expense_date + timedelta(days=date_window_days)
    candidates = (
        db.query(Expense)
        .filter(
            Expense.is_deleted == False,
            Expense.amount.isnot(None),
            sa.func.round(sa.cast(Expense.amount, sa.Numeric), 2) == round(float(amount), 2),
            Expense.expense_date >= window_start,
            Expense.expense_date <= window_end,
        )
        .all()
    )
    if exclude_id is not None:
        candidates = [e for e in candidates if e.id != exclude_id]
    candidates = [e for e in candidates if _is_expense_duplicate_detection_eligible(e)]
    target_vendor = _normalize_vendor(vendor)
    candidates = [e for e in candidates if _normalize_vendor(e.vendor) == target_vendor]
    return [
        {
            "id": e.id,
            "amount": e.amount,
            "expense_date": str(e.expense_date),
            "vendor": e.vendor,
            "category": e.category,
        }
        for e in candidates
    ]


INCOMPLETE_OCR_STATUSES = {"pending", "queued", "processing", "failed", "cancelled"}


def _is_expense_duplicate_detection_eligible(expense: Expense) -> bool:
    return _is_expense_duplicate_detection_eligible_by_values(
        amount=getattr(expense, "amount", None),
        imported_from_attachment=bool(getattr(expense, "imported_from_attachment", False)),
        analysis_status=getattr(expense, "analysis_status", None),
    )


def _is_expense_duplicate_detection_eligible_by_values(
    amount,
    imported_from_attachment: bool,
    analysis_status: Optional[str],
) -> bool:
    try:
        amount_value = round(float(amount), 2)
    except (TypeError, ValueError):
        return False

    status = (analysis_status or "").strip().lower()
    if imported_from_attachment and status in INCOMPLETE_OCR_STATUSES:
        return False

    return amount_value != 0


class BulkLabelsRequest(BaseModel):
    expense_ids: TypingList[int]
    operation: Literal['add', 'remove']
    label: str


class BulkExpenseCreateRequest(BaseModel):
    expenses: TypingList[ExpenseCreate]


class BulkDeleteRequest(BaseModel):
    expense_ids: TypingList[int]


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


def sync_expense_stock(db: Session, expense: Expense, user_id: int) -> None:
    """Best-effort: align stock movements with the expense (see
    InventoryIntegrationService.sync_expense_inventory). Call after commit."""
    if not (expense.is_inventory_purchase or expense.is_inventory_consumption):
        return
    try:
        from core.services.inventory_integration_service import InventoryIntegrationService

        InventoryIntegrationService(db).sync_expense_inventory(expense, user_id)
    except Exception as exc:  # stock sync must not undo the expense change
        logging.getLogger(__name__).error(f"Failed to sync stock for expense {expense.id}: {exc}")
