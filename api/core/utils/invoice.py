from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy.orm import Session
from core.models.models_per_tenant import Invoice
from core.utils.advisory_lock import LockTimeout, lock_until_commit

# One lock name for every place that picks the next invoice number.
_INVOICE_NUMBER_LOCK_NAMESPACE = 7710302

def generate_invoice_number(db: Session) -> str:
    """
    Generate a unique invoice number for the current tenant.
    Format: INV-{YYYYMMDD}-{XXXX} where XXXX is a sequential number

    The next number is "the highest so far, plus one", so two invoices created at the same
    moment would pick the same number and one of them would fail on the unique number.
    The database lock taken here is held until the caller's transaction commits, so the
    second caller waits and then sees the first one's number.  Callers should create and
    commit the invoice soon after asking for a number.
    """
    try:
        lock_until_commit(db, _INVOICE_NUMBER_LOCK_NAMESPACE, "invoice-number")
    except LockTimeout:
        raise HTTPException(status_code=503, detail="Another invoice is being created. Please try again.")

    # Get the current date in YYYYMMDD format (using local time to match user's date)
    from datetime import datetime
    date_prefix = datetime.now().strftime("%Y%m%d")
    
    # Validate date_prefix is numeric only (additional safety)
    if not date_prefix.isdigit() or len(date_prefix) != 8:
        raise ValueError("Invalid date format for invoice number generation")

    # Find the latest invoice number for today
    # No tenant_id filtering needed since we're in the tenant's database
    latest_invoice = db.query(Invoice).filter(
        Invoice.number.like(f"INV-{date_prefix}-%")  # SQLAlchemy parameterized query
    ).order_by(Invoice.number.desc()).first()
    
    if latest_invoice:
        # Extract the sequence number and increment it
        try:
            sequence = int(latest_invoice.number.split("-")[-1])
            new_sequence = sequence + 1
        except (ValueError, IndexError):
            new_sequence = 1
    else:
        new_sequence = 1
    
    # Format the new invoice number (safe - controlled format with validated inputs)
    return f"INV-{date_prefix}-{new_sequence:04d}" 