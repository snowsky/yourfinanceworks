"""Give time entries and expenses back when the invoice they were billed on goes away.

An invoice made from a project marks each time entry (and expense) it billed as
invoiced.  When that invoice is deleted or cancelled nothing used to undo it, so the work
stayed "billed" for good and could never be invoiced again.

This listens for invoices that are deleted or cancelled in any session (the invoice
screens, the API, MCP) and releases what they billed.  It lives in the plugin so core
code does not need to know the plugin exists, and it does nothing in an organization
whose database has no time-tracking tables.

An invoice that is later restored is not billed again automatically: its work stays
available to invoice, and the person restoring it decides.
"""
import logging
from typing import Iterable, List

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from core.models.models_per_tenant import Expense, Invoice, InvoiceItem

from .cost_models import ProjectInvoiceSource
from .models import TimeEntry

logger = logging.getLogger(__name__)

# Statuses that mean "this invoice no longer bills anything".
_VOID_STATUSES = {"cancelled", "canceled", "void", "voided"}


def _became_void(invoice: Invoice) -> bool:
    state = inspect(invoice)
    deleted = state.attrs.is_deleted.history
    status = state.attrs.status.history
    if deleted.has_changes() and invoice.is_deleted:
        return True
    return status.has_changes() and str(invoice.status or "").lower() in _VOID_STATUSES


def _tables_exist(session: Session) -> bool:
    try:
        return inspect(session.connection()).has_table("time_entries")
    except Exception:  # an unreachable database fails the flush on its own
        return False


def release_invoices(session: Session, invoice_ids: Iterable[int]) -> int:
    """Mark everything billed on these invoices as unbilled again.  Returns how many time
    entries were released."""
    ids: List[int] = [i for i in invoice_ids if i is not None]
    if not ids:
        return 0
    with session.no_autoflush:
        item_ids = [row[0] for row in session.query(InvoiceItem.id).filter(InvoiceItem.invoice_id.in_(ids))]
        sources = (
            session.query(ProjectInvoiceSource)
            .filter(ProjectInvoiceSource.invoice_item_id.in_(item_ids))
            .all()
            if item_ids else []
        )

        entries = session.query(TimeEntry).filter(TimeEntry.invoice_id.in_(ids)).all()
        for entry in entries:
            entry.invoiced = False
            entry.invoice_id = None
            entry.invoice_number = None
            if entry.status == "invoiced":
                entry.status = "logged"

        # Found through the invoice, not through a source row: removing a line in the invoice
        # editor deletes its source row but leaves the expense pointing at the invoice.
        # Only expenses that belong to a project are touched (those are the ones billed here).
        expenses = (
            session.query(Expense)
            .filter(Expense.invoice_id.in_(ids), Expense.project_id.isnot(None))
            .all()
        )
        for expense in expenses:
            expense.invoiced = False
            expense.invoice_id = None

        # A source row ties an entry to one invoice line for good; without removing it the
        # entry could never be put on another invoice.
        for source in sources:
            session.delete(source)
    if entries or expenses:
        logger.info("Released %d time entries and %d expenses from invoices %s", len(entries), len(expenses), ids)
    return len(entries)


@event.listens_for(Session, "before_flush")
def _release_when_invoice_goes_away(session: Session, flush_context, instances) -> None:
    ids = [
        obj.id for obj in list(session.dirty)
        if isinstance(obj, Invoice) and obj.id is not None and _became_void(obj)
    ]
    ids += [obj.id for obj in list(session.deleted) if isinstance(obj, Invoice) and obj.id is not None]
    if ids and _tables_exist(session):
        release_invoices(session, ids)
