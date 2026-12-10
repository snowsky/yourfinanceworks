
import json
import logging
from typing import Dict, Any, Optional, List, Tuple, Union
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session
from sqlalchemy import func

from core.models.models_per_tenant import (
    Invoice, Expense, BankStatement, BankStatementTransaction, 
    Settings
)
from commercial.ai.services.ai_config_service import AIConfigService
from commercial.ai.services.ocr_service import parse_number

logger = logging.getLogger(__name__)

# Entity attribute -> reviewer keys to read, in priority order. The first key
# present in the review output is used; aliases are only fallbacks, so a key the
# review prompt never returns can no longer create a diff on its own.
EXPENSE_REVIEW_FIELDS: Dict[str, Tuple[str, ...]] = {
    # Compare totals, not ``amount``: OCR-created expenses store the total in
    # both columns, but manually entered ones store pre-tax ``amount`` with
    # ``total_amount = amount + tax`` (routers/expenses/crud.py). The total is
    # the only figure both conventions agree on.
    "total_amount": ("total_amount", "amount"),
    "currency": ("currency",),
    "vendor": ("vendor", "vendor_name"),
    "expense_date": ("expense_date", "date"),
    "category": ("category",),
}

INVOICE_REVIEW_FIELDS: Dict[str, Tuple[str, ...]] = {
    "amount": ("total_amount", "amount"),
    "currency": ("currency",),
    "number": ("invoice_number", "number"),
    "due_date": ("due_date",),
}

_AMOUNT_TOLERANCE = 0.005
_AMOUNT_ATTRS = {"amount", "total_amount"}


def _is_empty(value: Any) -> bool:
    return value is None or str(value).strip().lower() in ("", "none", "null")


def _resolve_review_value(reviewer_data: Dict[str, Any], keys: Tuple[str, ...]) -> Tuple[bool, Any, Optional[str]]:
    """Return (found, value, key) for the first non-empty reviewer key."""
    for key in keys:
        if key in reviewer_data and not _is_empty(reviewer_data[key]):
            return True, reviewer_data[key], key
    return False, None, None


def _to_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    # Handles currency symbols, thousands separators, European decimals,
    # parentheses and trailing-minus negatives.
    return parse_number(value)


def _to_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError:
            pass
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _values_match(entity_attr: str, original: Any, reviewed: Any) -> bool:
    if entity_attr.endswith("date"):
        orig_date, rev_date = _to_date(original), _to_date(reviewed)
        if orig_date is not None and rev_date is not None:
            return orig_date == rev_date
    if entity_attr in _AMOUNT_ATTRS:
        orig_num, rev_num = _to_number(original), _to_number(reviewed)
        if orig_num is not None and rev_num is not None:
            return abs(orig_num - rev_num) < _AMOUNT_TOLERANCE
    return str(original).strip().casefold() == str(reviewed).strip().casefold()


def _original_value(entity: Any, entity_attr: str) -> Any:
    value = getattr(entity, entity_attr)
    # Legacy expenses may have no total_amount; their amount is the total.
    if entity_attr == "total_amount" and _is_empty(value):
        return getattr(entity, "amount", None)
    return value


def _compare_fields(entity: Any, reviewer_data: Dict[str, Any], field_map: Dict[str, Tuple[str, ...]]) -> List[Dict[str, Any]]:
    """Compare entity attributes against reviewer output.

    A reviewer null/missing value means "could not confirm", not "the value is
    empty", so it is never reported as a diff (accept_review ignores nulls too).
    """
    diffs = []
    for entity_attr, keys in field_map.items():
        if not hasattr(entity, entity_attr):
            continue
        found, review_value, review_key = _resolve_review_value(reviewer_data, keys)
        if not found:
            continue
        original_value = _original_value(entity, entity_attr)
        if _is_empty(original_value) and _to_number(review_value) == 0:
            continue
        if not _is_empty(original_value) and _values_match(entity_attr, original_value, review_value):
            continue
        diffs.append({
            "field": review_key,
            "entity_attr": entity_attr,
            "original": original_value,
            "reviewed": review_value,
        })
    return diffs

class ReviewService:
    def __init__(self, db_session: Session):
        self.db = db_session

    def _get_reviewer_config(self) -> Optional[Dict[str, Any]]:
        """
        Get the AI configuration for the reviewer.
        """
        return AIConfigService.get_ai_config(self.db, component="reviewer", require_ocr=True)

    def compare_and_store_review(self, entity: Union[Invoice, Expense, BankStatement], reviewer_data: Dict[str, Any]) -> None:
        """
        Compare original analysis with reviewer data and update entity status.
        """
        try:
            comparison_result = self._compare_results(entity, reviewer_data)

            entity.review_result = reviewer_data
            entity.reviewed_at = datetime.now(timezone.utc)

            if comparison_result["has_diff"]:
                entity.review_status = "diff_found"
                logger.info(f"Review diff found for {type(entity).__name__} {entity.id}")
            else:
                entity.review_status = "reviewed"
                logger.info(f"Review passed (no diff) for {type(entity).__name__} {entity.id}")

            self.db.commit()

        except Exception as e:
            logger.error(f"Error storing review result for {type(entity).__name__} {entity.id}: {e}")
            entity.review_status = "failed"
            self.db.commit()

    def _compare_results(self, entity: Union[Invoice, Expense, BankStatement], reviewer_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compare the entity's current data with the reviewer's findings.
        Returns a dict describing differences.
        """
        diffs = []
        has_diff = False

        if isinstance(entity, Expense):
            diffs.extend(_compare_fields(entity, reviewer_data, EXPENSE_REVIEW_FIELDS))
            has_diff = bool(diffs)

        elif isinstance(entity, Invoice):
            diffs.extend(_compare_fields(entity, reviewer_data, INVOICE_REVIEW_FIELDS))
            has_diff = bool(diffs)

        elif isinstance(entity, BankStatement):
            # Bank statement review result contains a list of transactions
            existing_txs = entity.transactions
            reviewed_txs = reviewer_data.get("transactions", [])

            # 1. Compare count
            if len(existing_txs) != len(reviewed_txs):
                has_diff = True
                diffs.append({
                    "field": "transaction_count",
                    "original": len(existing_txs),
                    "reviewed": len(reviewed_txs),
                    "is_critical": True
                })

            # 2. Granular comparison if counts match or even if they don't (to show what changed)
            # We compare by index for now, assuming order is relatively stable from OCR
            max_idx = max(len(existing_txs), len(reviewed_txs))
            transaction_diffs = []

            for i in range(max_idx):
                orig_tx = existing_txs[i] if i < len(existing_txs) else None
                rev_tx = reviewed_txs[i] if i < len(reviewed_txs) else None

                tx_diff = {"index": i, "diffs": []}
                tx_has_diff = False

                if not orig_tx or not rev_tx:
                    tx_has_diff = True
                    tx_diff["diffs"].append({
                        "field": "presence",
                        "original": "Present" if orig_tx else "Missing",
                        "reviewed": "Present" if rev_tx else "Missing"
                    })
                else:
                    # Compare date, amount, description
                    for field in ["date", "amount", "description"]:
                        orig_val = getattr(orig_tx, field)
                        rev_val = rev_tx.get(field)

                        # Normalize for comparison
                        if field == "date" and orig_val:
                            orig_norm = orig_val.isoformat() if hasattr(orig_val, 'isoformat') else str(orig_val)
                        elif field == "amount":
                            orig_norm = round(float(orig_val), 2) if orig_val is not None else 0.0
                            rev_norm = round(float(rev_val), 2) if rev_val is not None else 0.0
                            if orig_norm != rev_norm:
                                tx_has_diff = True
                                tx_diff["diffs"].append({"field": field, "original": orig_val, "reviewed": rev_val})
                            continue
                        else:
                            orig_norm = str(orig_val).strip().lower() if orig_val is not None else ""

                        rev_norm = str(rev_val).strip().lower() if rev_val is not None else ""

                        if orig_norm != rev_norm:
                            tx_has_diff = True
                            tx_diff["diffs"].append({"field": field, "original": orig_val, "reviewed": rev_val})

                if tx_has_diff:
                    transaction_diffs.append(tx_diff)
                    has_diff = True

            if transaction_diffs:
                diffs.append({
                    "field": "transactions",
                    "details": transaction_diffs
                })

        return {
            "has_diff": has_diff,
            "diffs": diffs
        }

    def reject_review(self, entity: Union[Invoice, Expense, BankStatement]) -> bool:
        """
        Mark the review as rejected (not accepted) without applying changes.
        """
        try:
            entity.review_status = "rejected"
            self.db.commit()
            return True
        except Exception as e:
            logger.error(f"Error rejecting review for {type(entity).__name__} {entity.id}: {e}")
            return False

    def _apply_expense_review(self, entity: Expense, review_data: Dict[str, Any]) -> None:
        """Apply every field the comparator can flag. Reviewer nulls are ignored."""
        found, total, _ = _resolve_review_value(review_data, EXPENSE_REVIEW_FIELDS["total_amount"])
        new_total = _to_number(total) if found else None
        if new_total is not None:
            old_total = _to_number(entity.total_amount)
            old_amount = _to_number(entity.amount)
            same_convention = old_total is None or old_amount is None or abs(old_total - old_amount) < _AMOUNT_TOLERANCE
            found_tax, tax, _ = _resolve_review_value(review_data, ("tax_amount",))
            if found_tax and _to_number(tax) is not None:
                entity.tax_amount = _to_number(tax)
            entity.total_amount = new_total
            if same_convention:
                # OCR convention: amount holds the total.
                entity.amount = new_total
            else:
                # Manual convention: amount is pre-tax, total = amount + tax.
                entity.amount = new_total - (_to_number(entity.tax_amount) or 0.0)

        found, currency, _ = _resolve_review_value(review_data, EXPENSE_REVIEW_FIELDS["currency"])
        if found:
            entity.currency = str(currency).strip().upper()
        found, vendor, _ = _resolve_review_value(review_data, EXPENSE_REVIEW_FIELDS["vendor"])
        if found:
            entity.vendor = str(vendor).strip()
        found, category, _ = _resolve_review_value(review_data, EXPENSE_REVIEW_FIELDS["category"])
        if found:
            entity.category = str(category).strip()
        found, raw_date, _ = _resolve_review_value(review_data, EXPENSE_REVIEW_FIELDS["expense_date"])
        new_date = _to_date(raw_date) if found else None
        if new_date is not None:
            # Same storage convention as routers/expenses/crud.py: UTC midnight.
            entity.expense_date = datetime.combine(new_date, datetime.min.time()).replace(tzinfo=timezone.utc)

    def _apply_invoice_review(self, entity: Invoice, review_data: Dict[str, Any]) -> None:
        """Apply every field the comparator can flag. Reviewer nulls are ignored."""
        found, amount, _ = _resolve_review_value(review_data, INVOICE_REVIEW_FIELDS["amount"])
        if found and _to_number(amount) is not None:
            entity.amount = _to_number(amount)
        if review_data.get("description") is not None:
            entity.description = review_data["description"]
        found, currency, _ = _resolve_review_value(review_data, INVOICE_REVIEW_FIELDS["currency"])
        if found:
            entity.currency = str(currency).strip().upper()
        found, raw_due, _ = _resolve_review_value(review_data, INVOICE_REVIEW_FIELDS["due_date"])
        new_due = _to_date(raw_due) if found else None
        if new_due is not None:
            entity.due_date = datetime.combine(new_due, datetime.min.time())
        found, number, _ = _resolve_review_value(review_data, INVOICE_REVIEW_FIELDS["number"])
        if found:
            new_number = str(number).strip()
            if new_number != entity.number:
                clash = (
                    self.db.query(Invoice)
                    .filter(Invoice.number == new_number, Invoice.id != entity.id)
                    .first()
                )
                if clash is None:
                    entity.number = new_number
                else:
                    logger.warning(
                        f"Not applying reviewed invoice number for invoice {entity.id}: "
                        f"number already used by invoice {clash.id}"
                    )

    def accept_review(self, entity: Union[Invoice, Expense, BankStatement]) -> bool:
        """
        Overwrite entity data with review results.
        """
        if not entity.review_result:
            return False

        try:
            review_data = entity.review_result
            if isinstance(entity, Expense):
                self._apply_expense_review(entity, review_data)
            elif isinstance(entity, Invoice):
                self._apply_invoice_review(entity, review_data)

            elif isinstance(entity, BankStatement):
                # Replace or update transactions based on review data
                reviewed_txs = review_data.get("transactions", [])
                if not reviewed_txs:
                    logger.warning(f"No transactions found in review_data for BankStatement {entity.id}")
                    return False

                # For statements, it's often cleaner to replace the transactions to ensure consistency
                # especially if the count or order has changed during review.

                # 1. Delete existing transactions
                self.db.query(BankStatementTransaction).filter(
                    BankStatementTransaction.statement_id == entity.id
                ).delete()

                # 2. Add reviewed transactions
                for tx_data in reviewed_txs:
                    # Parse date string if it's a string
                    tx_date = tx_data.get("date")
                    if isinstance(tx_date, str):
                        try:
                            # Standard format from LLM is often YYYY-MM-DD
                            tx_date = datetime.strptime(tx_date, "%Y-%m-%d").date()
                        except ValueError:
                            try:
                                # Fallback to more flexible parsing if needed
                                from dateutil.parser import parse
                                tx_date = parse(tx_date).date()
                            except:
                                tx_date = datetime.now(timezone.utc).date()

                    new_tx = BankStatementTransaction(
                        statement_id=entity.id,
                        date=tx_date,
                        description=tx_data.get("description", "Unknown"),
                        amount=float(tx_data.get("amount", 0.0)),
                        transaction_type=tx_data.get("transaction_type", "debit"),
                        category=tx_data.get("category"),
                        balance=tx_data.get("balance")
                    )
                    self.db.add(new_tx)

            entity.review_status = "reviewed" # Clears diff_found
            self.db.commit()
            return True

        except Exception as e:
            logger.error(f"Error accepting review for {type(entity).__name__} {entity.id}: {e}")
            return False
