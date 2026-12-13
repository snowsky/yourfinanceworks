"""Backfill legacy payments whose currency is the column default ('USD').

Payment.currency used to default to 'USD' when callers omitted it, so payments
on non-USD invoices were stored as USD. Balance code now only subtracts a
payment from an invoice of the same currency, so those rows leave invoices
looking unpaid.

Only USD-vs-other mismatches are rewritten. A non-USD payment on an invoice in
a different currency was most likely entered deliberately and is only reported.

Dry run by default. Pass --apply to write.

    python -m scripts.backfill_payment_currency            # report only
    python -m scripts.backfill_payment_currency --apply
"""

import argparse
import logging

from sqlalchemy.orm import Session

from core.models.database import get_master_db
from core.models.models import Tenant
from core.models.models_per_tenant import Invoice, Payment
from core.services.tenant_database_manager import tenant_db_manager

logger = logging.getLogger(__name__)

LEGACY_DEFAULT = "USD"


def backfill_tenant(db: Session, apply: bool) -> tuple[int, int]:
    """Return (legacy rows fixed or fixable, other mismatches left alone)."""
    rows = (
        db.query(Payment, Invoice.currency)
        .join(Invoice, Invoice.id == Payment.invoice_id)
        .filter(Payment.currency != Invoice.currency)
        .all()
    )
    legacy = [(p, cur) for p, cur in rows if p.currency == LEGACY_DEFAULT]
    if apply:
        for payment, invoice_currency in legacy:
            payment.currency = invoice_currency
        db.commit()
    return len(legacy), len(rows) - len(legacy)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    args = parser.parse_args()

    master = next(get_master_db())
    try:
        tenant_ids = [t.id for t in master.query(Tenant).all()]
    finally:
        master.close()

    verb = "fixed" if args.apply else "would fix"
    for tenant_id in tenant_ids:
        try:
            session = tenant_db_manager.get_tenant_session(tenant_id)()
        except ValueError as exc:
            print(f"tenant {tenant_id}: skipped ({exc})")
            continue
        try:
            fixable, other = backfill_tenant(session, args.apply)
            print(f"tenant {tenant_id}: {verb} {fixable}, left {other} non-USD mismatches")
        finally:
            session.close()


if __name__ == "__main__":
    main()
