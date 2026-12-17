"""Balances in original currencies, using only the caller's tenant session."""

from dataclasses import dataclass, field

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from core.models.models_per_tenant import Client, Invoice, Payment


# Invoices that have been issued and still have money owed on them. "pending"
# is a legacy status still present in older data; drafts, approvals and
# cancelled/paid invoices are not owed.
OPEN_INVOICE_STATUSES = ("sent", "pending", "overdue", "partially_paid")
OPEN_STATUSES = OPEN_INVOICE_STATUSES  # backwards-compatible name


@dataclass
class ClientBalances:
    paid: dict[str, float] = field(default_factory=dict)
    outstanding: dict[str, float] = field(default_factory=dict)

    def fields(self) -> dict:
        # Keep the original scalar response fields for older consumers.
        return {
            "paid_amount": round(sum(self.paid.values()), 4),
            "outstanding_balance": round(sum(self.outstanding.values()), 4),
            "paid_by_currency": self.paid,
            "outstanding_by_currency": self.outstanding,
        }


def client_balances(db: Session, client_ids: list[int]) -> dict[int, ClientBalances]:
    balances = {client_id: ClientBalances() for client_id in client_ids}
    if not balances:
        return balances

    # Sum principal independently so a second payment cannot duplicate it.
    scope = (Invoice.client_id.in_(client_ids), Invoice.is_deleted.is_(False))
    open_invoice = Invoice.status.in_(OPEN_STATUSES)
    principal = db.query(
        Invoice.client_id, Invoice.currency, func.sum(Invoice.amount)
    ).filter(*scope, open_invoice).group_by(Invoice.client_id, Invoice.currency)

    for client_id, currency, amount in principal:
        balances[client_id].outstanding[currency] = float(amount)

    # A payment in another currency has no recorded exchange rate. Count it
    # as received, but do not subtract its face value from the invoice.
    payments = db.query(
        Invoice.client_id, Payment.currency, func.sum(Payment.amount),
        func.sum(case(
            (open_invoice & (Invoice.currency == Payment.currency), Payment.amount),
            else_=0,
        )),
    ).join(Payment, Invoice.id == Payment.invoice_id).filter(*scope).group_by(
        Invoice.client_id, Payment.currency
    )
    for client_id, currency, paid, applied in payments:
        balance = balances[client_id]
        balance.paid[currency] = float(paid)
        if currency in balance.outstanding:
            balance.outstanding[currency] = round(balance.outstanding[currency] - float(applied), 4)
    return balances


def clients_with_outstanding(db: Session) -> list[tuple[Client, dict]]:
    """Clients that are owed money on, largest outstanding total first.

    Returns ``(client, ClientBalances.fields())`` pairs. Totals across
    currencies are summed for ordering only; callers should show the
    per-currency figures.
    """
    clients = db.query(Client).all()
    balances = client_balances(db, [c.id for c in clients])
    owing = [(c, balances[c.id].fields()) for c in clients]
    owing = [pair for pair in owing if pair[1]["outstanding_balance"] > 0]
    owing.sort(key=lambda pair: pair[1]["outstanding_balance"], reverse=True)
    return owing
