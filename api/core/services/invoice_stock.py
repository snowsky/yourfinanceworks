"""Keep stock in step with invoices.

A paid or completed invoice has taken its inventory lines out of stock; any other
invoice (or a deleted one) has not. This runs whenever a session commits a change
that can affect that, so it covers the invoice screens, payments, the APIs and the
recycle bin alike. It records only the difference from what is already recorded,
in the same transaction as the change.
"""

import logging

from sqlalchemy import event, func, inspect
from sqlalchemy.orm import Session

from core.models.database import current_actor_email
from core.models.models_per_tenant import InventoryItem, Invoice, InvoiceItem, StockMovement, User

logger = logging.getLogger(__name__)

SOLD_STATUSES = {"paid", "completed"}
_PENDING = "invoice_stock_pending"


def _changed(obj, *names) -> bool:
    attrs = inspect(obj).attrs
    return any(attrs[name].history.has_changes() for name in names)


def _has_stock_tables(session: Session) -> bool:
    # Databases without inventory (partial test schemas) have nothing to keep in step
    inspector = inspect(session.connection())
    return all(inspector.has_table(name) for name in ("invoice_items", "stock_movements", "inventory_items"))


@event.listens_for(Session, "after_flush")
def _note_affected_invoices(session: Session, flush_context) -> None:
    ids = set()
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        if isinstance(obj, Invoice):
            if obj in session.new or _changed(obj, "status", "is_deleted"):
                ids.add(obj.id)
        elif isinstance(obj, InvoiceItem):
            if obj in session.new or obj in session.deleted or _changed(obj, "quantity", "inventory_item_id"):
                ids.add(obj.invoice_id)
    ids.discard(None)
    if ids:
        session.info.setdefault(_PENDING, set()).update(ids)


@event.listens_for(Session, "before_commit")
def _sync_before_commit(session: Session) -> None:
    session.flush()
    pending = session.info.pop(_PENDING, set())
    if pending and _has_stock_tables(session):
        for invoice_id in sorted(pending):
            sync_invoice_stock(session, invoice_id)


@event.listens_for(Session, "after_rollback")
def _forget_after_rollback(session: Session) -> None:
    session.info.pop(_PENDING, None)


def _acting_user_id(session: Session):
    """The signed-in user, when the change comes from a request."""
    email = current_actor_email.get()
    if not email:
        return None
    return session.query(User.id).filter(User.email == email).scalar()


def sync_invoice_stock(session: Session, invoice_id: int) -> None:
    """Record the stock movements that make stock match the invoice as it is now."""
    lines_query = (
        session.query(InvoiceItem.inventory_item_id, InvoiceItem.quantity)
        .filter(InvoiceItem.invoice_id == invoice_id, InvoiceItem.inventory_item_id.isnot(None))
    )
    recorded_rows = (
        session.query(StockMovement.item_id, func.sum(StockMovement.quantity))
        .filter(StockMovement.reference_type == "invoice", StockMovement.reference_id == invoice_id)
    )
    if not lines_query.first() and not recorded_rows.group_by(StockMovement.item_id).first():
        return

    # Two changes to one invoice at once must not both take the stock.
    # Re-read under the lock: this session may hold a status from before
    # another transaction committed. (Its own changes are already flushed.)
    invoice = (
        session.query(Invoice)
        .filter(Invoice.id == invoice_id)
        .with_for_update(key_share=True)  # FOR NO KEY UPDATE: rows referencing this one don't block it
        .populate_existing()
        .first()
    )
    if invoice is None:
        return
    lines = lines_query.all()
    desired = {}
    if not invoice.is_deleted and invoice.status in SOLD_STATUSES:
        for item_id, quantity in lines:
            desired[item_id] = desired.get(item_id, 0.0) - float(quantity or 0)
    recorded = {item_id: float(total or 0) for item_id, total in recorded_rows.group_by(StockMovement.item_id).all()}

    user_id = _acting_user_id(session) or invoice.created_by_user_id or session.query(func.min(User.id)).scalar()
    for item_id in sorted(set(desired) | set(recorded)):
        delta = round(desired.get(item_id, 0.0) - recorded.get(item_id, 0.0), 6)
        if delta == 0 or user_id is None:
            continue
        item = (
            session.query(InventoryItem)
            .filter(InventoryItem.id == item_id)
            .with_for_update(key_share=True)  # FOR NO KEY UPDATE: rows referencing this one don't block it
            .populate_existing()
            .first()
        )
        if item is None:
            continue
        if delta < 0 and item.current_stock + delta < 0:
            # A shortage doesn't block the payment; the stock stays as counted.
            logger.warning("Insufficient stock for item %s on invoice %s", item_id, invoice_id)
            continue
        item.current_stock += delta
        session.add(StockMovement(
            item_id=item_id,
            movement_type="sale" if delta < 0 else "adjustment",
            quantity=delta,
            reference_type="invoice",
            reference_id=invoice_id,
            notes=f"{'Sale from' if delta < 0 else 'Stock returned from'} invoice #{invoice.number}",
            user_id=user_id,
        ))
    session.flush()
