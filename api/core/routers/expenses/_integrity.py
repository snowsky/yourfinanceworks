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


MONEY_FIELDS = ("amount", "total_amount", "tax_rate", "tax_amount", "currency")
TYPED_FIELDS = MONEY_FIELDS + (
    "expense_date", "category", "vendor", "payment_method", "reference_number", "notes",
    "receipt_timestamp", "receipt_time_extracted",
)


def typed_expense_fields(expense) -> dict | None:
    """``analysis_result`` for a new expense: the fields a receipt must not replace.

    Callers that don't say which fields were typed may send defaults (USD, today,
    General), so those only count when an amount came with them, and the date never.
    """
    declared = getattr(expense, "typed_fields", None)
    if declared is not None:
        names = {f for f in declared if f in TYPED_FIELDS}
    elif expense.amount:
        names = {"amount", "vendor", "payment_method", "reference_number", "notes"}
        if expense.category != "General":
            names.add("category")
        if getattr(expense, "receipt_timestamp", None):
            names |= {"receipt_timestamp", "receipt_time_extracted"}
    else:
        return None
    names = {f for f in names if getattr(expense, f, None) not in (None, "")}
    if not expense.amount:
        names.discard("amount")
    if "amount" in names:
        # The amount only means something with its currency, tax and total.
        names |= set(MONEY_FIELDS)
    return {"typed_fields": sorted(names)} if names else None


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


def _same_money(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < 0.005


def settle_expense_totals(expense, update_data: dict) -> None:
    """Keep tax and total in step with the amount in an update (edits ``update_data``).

    Callers often resend the tax and total they loaded, so a value equal to the
    stored one counts as "not changed" and never overrides the recalculation.
    """
    old_amount, old_tax, old_total = expense.amount, expense.tax_amount, expense.total_amount
    amount = update_data.get("amount", old_amount)
    rate = update_data.get("tax_rate", expense.tax_rate)
    tax = update_data.get("tax_amount", old_tax)
    total = update_data.get("total_amount", old_total)
    if amount is None:
        update_data["tax_amount"], update_data["total_amount"] = tax, total
        return

    amount_changed = "amount" in update_data and not _same_money(amount, old_amount)
    rate_changed = "tax_rate" in update_data and rate != expense.tax_rate
    tax_given = "tax_amount" in update_data and tax is not None and not _same_money(tax, old_tax)
    total_given = "total_amount" in update_data and total is not None and not _same_money(total, old_total)
    # Scanned receipts store the full total as the amount, with the tax inside it.
    tax_included = bool(tax) and _same_money(old_amount, old_total)

    if not tax_given and rate is not None and (tax is None or amount_changed or rate_changed):
        base = float(amount) * 100 / (100 + float(rate)) if tax_included else float(amount)
        tax = round(base * float(rate) / 100, 4)
        tax_changed = True
    else:
        tax_changed = tax_given
    if not total_given and (total is None or amount_changed or tax_changed):
        total = float(amount) if tax_included else round(float(amount) + float(tax or 0), 4)

    update_data["tax_amount"], update_data["total_amount"] = tax, total


def require_stock_for_consumption(consumption_items, inventory_service, movements) -> None:
    """Refuse consuming more than is in stock.

    ``movements`` are the stock movements this expense already recorded: that
    stock is its own, so saving the expense again needs only the difference.
    """
    from fastapi import HTTPException

    recorded: dict = {}
    for movement in movements:
        recorded[movement.item_id] = recorded.get(movement.item_id, 0) + float(movement.quantity)
    wanted: dict = {}
    for entry in consumption_items:
        item_id = int(entry["item_id"])
        wanted[item_id] = wanted.get(item_id, 0) + float(entry.get("quantity") or 0)

    for item_id, quantity in wanted.items():
        item = inventory_service.get_item(item_id)
        if not item or not item.track_stock:
            continue
        available = float(item.current_stock) - recorded.get(item_id, 0)
        if quantity > available + 1e-6 and quantity > -recorded.get(item_id, 0) + 1e-6:
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient stock for {item.name}. Available: {available:g}, Requested: {quantity:g}",
            )
