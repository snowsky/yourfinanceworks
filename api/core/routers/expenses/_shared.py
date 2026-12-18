"""Shared helpers used across expense sub-routers."""

import logging
from datetime import timedelta
from typing import List as TypingList, Literal, Optional

import sqlalchemy as sa
from fastapi import Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.constants.expense_status import ExpenseStatus
from core.models.database import get_db
from core.models.models import MasterUser
from core.models.models_per_tenant import Expense, User as TenantUser
from core.routers.auth import get_current_user
from core.schemas.expense import ExpenseCreate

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


def member_limited_to_own_expenses(db: Session, user_id: int) -> bool:
    """True when this organization restricts the member to their own expenses."""
    return bool(
        db.query(TenantUser.own_expenses_only).filter(TenantUser.id == user_id).scalar()
    )


def require_unrestricted_member(db: Session, user_id: int, action: str = "use this feature") -> None:
    """Refuse members limited to their own expenses.

    Organization-wide data (reports, accounting exports) would show them every
    member's expenses, so these features are not available to them.
    """
    if member_limited_to_own_expenses(db, user_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Your access is limited to your own expenses, so you cannot {action}.",
        )


def expense_scope(
    request: Request,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user),
) -> Optional[int]:
    """Dependency: the user id expense access is limited to, or None for full access.

    The restriction comes from the member's record in the organization, so it
    holds whatever headers the client sends. Requests from the mobile expense
    app are additionally limited to the caller's own expenses.
    """
    if is_mobile_expense_request(request) or member_limited_to_own_expenses(db, current_user.id):
        return current_user.id
    return None


def resolved_scope(scope_user_id) -> Optional[int]:
    # FastAPI always resolves ``expense_scope`` to an int or None; when an endpoint
    # is called directly (tests, internal callers) the parameter still holds the
    # Depends() marker, which means "no restriction".
    return scope_user_id if isinstance(scope_user_id, int) else None


def scope_expense_query(query, scope_user_id: Optional[int]):
    """Limit an Expense query to ``scope_user_id``'s expenses when it is set."""
    scope_user_id = resolved_scope(scope_user_id)
    if scope_user_id is None:
        return query
    return query.filter(mobile_scope_filter(scope_user_id))


def require_expense_in_scope(expense: Optional[Expense], scope_user_id: Optional[int]) -> None:
    """404 when a loaded expense is outside the caller's scope (same as missing)."""
    scope_user_id = resolved_scope(scope_user_id)
    if expense is not None and scope_user_id is not None and not user_owns_expense(expense, scope_user_id):
        raise HTTPException(status_code=404, detail="Expense not found")


def require_expenses_in_scope(db: Session, expense_ids, scope_user_id: Optional[int]) -> None:
    """404 unless every id is an expense the caller may access (batch endpoints)."""
    scope_user_id = resolved_scope(scope_user_id)
    if scope_user_id is None:
        return
    ids = set(expense_ids or [])
    owned = {
        row[0]
        for row in scope_expense_query(db.query(Expense.id), scope_user_id)
        .filter(Expense.id.in_(ids))
        .all()
    }
    if owned != ids:
        raise HTTPException(status_code=404, detail="Expense not found")


def _expense_ref(result: dict) -> Optional[int]:
    """The expense a search hit exposes: an expense, or an expense's attachment."""
    data = result.get("data") or {}
    if result.get("type") == "expenses":
        ref = data.get("id")
    elif result.get("type") == "attachments" and str(data.get("entity_type", "")).lower() in ("expense", "expenses"):
        ref = data.get("entity_id")
    else:
        return None
    try:
        return int(ref)
    except (TypeError, ValueError):
        return -1  # unreadable reference: treat as not the caller's


def filter_search_results_to_scope(db: Session, results: list, scope_user_id: Optional[int]) -> list:
    """Drop search hits for expenses (and their attachments) outside the caller's scope."""
    scope_user_id = resolved_scope(scope_user_id)
    if scope_user_id is None:
        return results
    refs = {ref for ref in (_expense_ref(r) for r in results) if ref is not None}
    owned = set()
    if refs:
        owned = {
            row[0]
            for row in scope_expense_query(db.query(Expense.id), scope_user_id)
            .filter(Expense.id.in_(refs))
            .all()
        }
    return [r for r in results if (ref := _expense_ref(r)) is None or ref in owned]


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


AI_EXPENSE_NOT_LICENSED = {
    "error": "FEATURE_NOT_LICENSED",
    "message": "AI expense processing requires a business license. Please upgrade to access AI-powered expense analysis.",
    "feature_id": "ai_expense",
    "upgrade_required": True,
}


def ai_expense_licensed(db: Session) -> bool:
    """True when the current tenant's license includes the ai_expense feature."""
    from core.models.database import SessionLocal
    from core.services.license_service import LicenseService

    # Managed master session, closed right after the check (see #414).
    master_db = SessionLocal()
    try:
        return bool(LicenseService(db, master_db=master_db).has_feature("ai_expense"))
    finally:
        master_db.close()


def require_ai_expense_feature(db: Session) -> None:
    """402 unless the tenant is licensed for AI expense processing."""
    from fastapi import HTTPException

    if not ai_expense_licensed(db):
        raise HTTPException(status_code=402, detail=AI_EXPENSE_NOT_LICENSED)


from core.utils.upload_limits import read_upload_limited  # noqa: E402,F401  (re-exported)
