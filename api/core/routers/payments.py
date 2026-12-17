from core.utils.rbac import require_component_permission
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import Column, Integer, String, Float, DateTime, ForeignKey, func, or_
from sqlalchemy.ext.declarative import declarative_base
from typing import List, Dict, Any
import logging
import traceback
from datetime import datetime, date, timezone
from collections import defaultdict

from core.models.database import get_db
from core.models.models_per_tenant import Invoice, Client, User, Payment, Settings
import stripe
from core.models.models import MasterUser
from core.schemas.payment import PaymentCreate, PaymentUpdate, Payment as PaymentSchema, PaymentWithInvoice
from core.routers.auth import get_current_user
from core.services.tenant_database_manager import tenant_db_manager
from core.services.currency_service import CurrencyService
from core.utils.audit import log_audit_event
from core.utils.payment_status import resolve_invoice_status
from core.constants.error_codes import FAILED_TO_CREATE_PAYMENT, FAILED_TO_FETCH_PAYMENTS
from core.utils.timezone import get_tenant_timezone_aware_datetime

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def _prepare_payment_chart_data(payments: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Prepare payment data for charts"""
    try:
        # Group payments by date for timeline chart
        payments_by_date = defaultdict(float)
        payments_by_method = defaultdict(float)
        
        for payment in payments:
            # Date grouping
            if payment.get('payment_date'):
                try:
                    payment_date = payment['payment_date']
                    if isinstance(payment_date, str):
                        payment_date = datetime.fromisoformat(payment_date).strftime('%Y-%m-%d')
                    else:
                        payment_date = payment_date.strftime('%Y-%m-%d')
                    payments_by_date[payment_date] += float(payment.get('amount', 0))
                except Exception as e:
                    logger.warning(f"Error processing payment date: {e}")
                    continue
            
            # Payment method grouping
            method = payment.get('payment_method', 'unknown')
            payments_by_method[method] += float(payment.get('amount', 0))
        
        # Prepare chart datasets
        timeline_data = [
            {'date': date, 'amount': amount} 
            for date, amount in sorted(payments_by_date.items())
        ]
        
        method_data = [
            {'method': method, 'amount': amount} 
            for method, amount in payments_by_method.items()
        ]
        
        # Calculate summary stats
        total_amount = sum(float(p.get('amount', 0)) for p in payments)
        avg_amount = total_amount / len(payments) if payments else 0
        
        return {
            'timeline': timeline_data,
            'by_method': method_data,
            'summary': {
                'total_amount': total_amount,
                'total_payments': len(payments),
                'average_amount': avg_amount,
                'date_range': {
                    'earliest': min(payments_by_date.keys()) if payments_by_date else None,
                    'latest': max(payments_by_date.keys()) if payments_by_date else None
                }
            }
        }
        
    except Exception as e:
        logger.error(f"Error preparing chart data: {e}")
        return {
            'timeline': [],
            'by_method': [],
            'summary': {
                'total_amount': 0,
                'total_payments': 0,
                'average_amount': 0,
                'date_range': {
                    'earliest': None,
                    'latest': None
                }
            }
        }


def sync_invoice_status(db: Session, invoice_id: int):
    """Update invoice status based on total payments"""
    try:
        from sqlalchemy import func
        from core.models.models_per_tenant import Payment

        invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not invoice:
            logger.warning(f"Could not find invoice {invoice_id} to sync status")
            return

        # Calculate total paid directly from DB to avoid relationship caching issues
        total_paid = db.query(func.sum(Payment.amount)).filter(Payment.invoice_id == invoice_id).scalar() or 0

        # Determine status. The pure transition logic lives in
        # core.utils.payment_status so it can be unit-tested without a DB session.
        old_status = invoice.status
        invoice.status, invoice.pre_payment_status = resolve_invoice_status(
            current_status=invoice.status,
            pre_payment_status=invoice.pre_payment_status,
            total_paid=total_paid,
            amount=invoice.amount,
        )

        db.commit()
        # Expire to ensure next access sees the updated status
        db.expire(invoice)

        if old_status != invoice.status:
            logger.info(f"Updated status for invoice {invoice_id}: {old_status} -> {invoice.status} (total_paid=${total_paid:.2f})")
            # On the transition into "paid", thank the client (best-effort, gated
            # by invoice_settings.thank_you_email; never fails the payment).
            if invoice.status == "paid" and old_status != "paid":
                try:
                    from core.services.thank_you_email import send_invoice_paid_thank_you
                    send_invoice_paid_thank_you(db, invoice)
                except Exception as e:
                    logger.warning(f"Thank-you email trigger failed for invoice {invoice_id}: {e}")
        else:
            logger.debug(f"Status for invoice {invoice_id} remains {invoice.status} (total_paid=${total_paid:.2f})")
    except Exception as e:
        logger.error(f"Error syncing invoice status: {e}")
        db.rollback()


router = APIRouter(prefix="/payments", tags=["payments"])

@router.get("/")
async def read_payments(
    skip: int = 0,
    limit: int = 100,
    payment_method: str | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    # Manually set tenant context and get tenant database
    try:
        # Get payments with invoice and client information using ORM
        payments_with_context_query = db.query(
            Payment,
            Invoice.number.label('invoice_number'),
            Client.name.label('client_name')
        ).join(
            Invoice, Payment.invoice_id == Invoice.id
        ).join(
            Client, Invoice.client_id == Client.id
        )

        if payment_method:
            payments_with_context_query = payments_with_context_query.filter(
                Payment.payment_method == payment_method
            )

        if search and search.strip():
            search_text = search.strip()
            term = search_text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            pattern = f"%{term}%"
            # Client names are encrypted at rest, so SQL LIKE cannot match them.
            matching_client_ids = [
                client_id for client_id, name in db.query(Client.id, Client.name).yield_per(500)
                if name and search_text.casefold() in name.casefold()
            ]
            payments_with_context_query = payments_with_context_query.filter(or_(
                Invoice.number.ilike(pattern, escape='\\'),
                Client.id.in_(matching_client_ids),
            ))

        total_count = payments_with_context_query.count()
        totals = payments_with_context_query.with_entities(
            Payment.currency, func.sum(Payment.amount)
        ).group_by(Payment.currency).all()

        payments = payments_with_context_query.order_by(
            Payment.payment_date.desc(),
            Payment.id.desc()
        ).offset(skip).limit(limit).all()

        # Convert to response format
        result = []
        for payment, invoice_number, client_name in payments:
            # Use "Unknown User" since we're not tracking user_id in the database
            user_name = "Unknown User"
            
            payment_dict = {
                "id": payment.id,
                "amount": float(payment.amount),
                "currency": payment.currency,
                "payment_date": payment.payment_date.date() if payment.payment_date else None,
                "payment_method": payment.payment_method,
                "reference_number": payment.reference_number,
                "notes": payment.notes,
                "invoice_id": payment.invoice_id,
                "invoice_number": invoice_number,
                "client_name": client_name,
                "created_at": payment.created_at,
                "updated_at": payment.updated_at,
                "status": "completed",
                "user_name": user_name
            }
            result.append(payment_dict)

        # Prepare chart data
        chart_data = _prepare_payment_chart_data(result)
        
        return {
            "success": True,
            "data": result,
            "count": total_count,
            "totals_by_currency": [{"currency": currency, "amount": float(amount or 0)} for currency, amount in totals],
            "chart_data": chart_data
        }
    except Exception as e:
        logger.error(f"Error in read_payments: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=FAILED_TO_FETCH_PAYMENTS
        )

@router.get("/stripe/history")
async def get_stripe_history(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    # Charges include customer names and receipt links: not for viewers.
    require_component_permission(db, current_user, "invoices", "user", "view Stripe history")
    try:
        # Get stripe settings
        payment_settings = db.query(Settings).filter(Settings.key == "payment_settings").first()
        if not payment_settings or not payment_settings.value:
            return {"success": True, "data": []}
            
        settings_val = payment_settings.value
        if not settings_val.get("stripe", {}).get("enabled") or not settings_val.get("stripe", {}).get("secretKey"):
            return {"success": True, "data": []}
            
        # Pass the tenant's key per call; the module-level stripe.api_key is
        # shared by every tenant in this process.
        charges = stripe.Charge.list(limit=limit, api_key=settings_val["stripe"]["secretKey"])
        
        result = []
        for charge in charges.data:
            result.append({
                "id": charge.id,
                "amount": charge.amount / 100.0, # Stripe amounts are in cents
                "currency": charge.currency.upper(),
                "payment_date": datetime.fromtimestamp(charge.created, tz=timezone.utc).isoformat(),
                "payment_method": "stripe",
                "status": charge.status,
                "description": charge.description or "Stripe Charge",
                "receipt_url": charge.receipt_url,
                "client_name": charge.billing_details.name if charge.billing_details else None
            })
            
        return {
            "success": True,
            "data": result
        }
    except Exception as e:
        logger.error(f"Error fetching stripe history: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail="Failed to fetch Stripe history")

@router.get("/{payment_id}", response_model=PaymentWithInvoice)
async def read_payment(
    payment_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    # Manually set tenant context and get tenant database
    try:
        # Get payment with invoice and client information
        payment_tuple = db.query(
            Payment,
            Invoice.number.label('invoice_number'),
            Client.name.label('client_name')
        ).join(
            Invoice, Payment.invoice_id == Invoice.id
        ).join(
            Client, Invoice.client_id == Client.id
        ).filter(
            Payment.id == payment_id
        ).first()

        if payment_tuple is None:
            raise HTTPException(
                status_code=404,
                detail="Payment not found"
            )

        payment, invoice_number, client_name = payment_tuple
        
        # Use "Unknown User" since we're not tracking user_id in the database
        user_name = "Unknown User"
        
        payment_dict = {
            "id": payment.id,
            "amount": float(payment.amount),
            "currency": payment.currency,
            "payment_date": payment.payment_date.date() if payment.payment_date else None,
            "payment_method": payment.payment_method,
            "reference_number": payment.reference_number,
            "notes": payment.notes,
            "invoice_id": payment.invoice_id,
            "invoice_number": invoice_number,
            "client_name": client_name,
            "created_at": payment.created_at,
            "updated_at": payment.updated_at,
            "status": "completed",
            "user_name": user_name
        }
        return payment_dict
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error in read_payment: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch payment: {str(e)}"
        )

@router.post("/", response_model=PaymentSchema)
async def create_payment(
    payment: PaymentCreate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    # Manually set tenant context and get tenant database
    require_component_permission(db, current_user, "invoices", "user", "create payment")
    try:
        # Get the invoice to determine currency
        invoice = db.query(Invoice).filter(
            Invoice.id == payment.invoice_id
        ).first()
        
        if not invoice:
            raise HTTPException(
                status_code=404,
                detail="Invoice not found"
            )
        
        # Initialize currency service
        currency_service = CurrencyService(db)
        
        # Determine payment currency
        payment_currency = payment.currency
        if not payment_currency or payment_currency == "USD":
            # Use invoice currency by default
            payment_currency = invoice.currency
        
        # Validate currency
        if not currency_service.validate_currency_code(payment_currency):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid currency code: {payment_currency}"
            )
        
        # Convert payment_date to datetime if it's a date
        payment_date = payment.payment_date
        if isinstance(payment_date, date):
            payment_date = datetime.combine(payment_date, datetime.min.time(), tzinfo=timezone.utc)
        
        # Create payment using ORM
        db_payment = Payment(
            amount=float(payment.amount),
            currency=payment_currency,
            payment_date=payment_date,
            payment_method=payment.payment_method,
            reference_number=payment.reference_number,
            notes=payment.notes,
            invoice_id=payment.invoice_id,
            user_id=current_user.id,
            created_at=get_tenant_timezone_aware_datetime(db),
            updated_at=get_tenant_timezone_aware_datetime(db),
        )
        db.add(db_payment)
        db.commit()
        db.refresh(db_payment)
        
        # Sync invoice status
        sync_invoice_status(db, db_payment.invoice_id)

        # Log audit event
        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="CREATE",
            resource_type="payment",
            resource_id=str(db_payment.id),
            resource_name=f"Payment for Invoice #{invoice.number}",
            details=payment.model_dump(),
            status="success"
        )
        
        return db_payment
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="CREATE",
            resource_type="payment",
            resource_id=None,
            resource_name=None,
            details=payment.model_dump(),
            status="error",
            error_message=str(e)
        )
        raise HTTPException(
            status_code=500,
            detail=FAILED_TO_CREATE_PAYMENT
        )

@router.put("/{payment_id}", response_model=PaymentSchema)
async def update_payment(
    payment_id: int,
    payment: PaymentUpdate,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    # Manually set tenant context and get tenant database
    require_component_permission(db, current_user, "invoices", "user", "update payment")
    try:
        db_payment = db.query(Payment).filter(
            Payment.id == payment_id
        ).first()
        if db_payment is None:
            raise HTTPException(
                status_code=404,
                detail="Payment not found"
            )
        
        # Initialize currency service for validation
        currency_service = CurrencyService(db)
        
        # Update payment fields
        for field, value in payment.model_dump(exclude_unset=True).items():
            if field == 'amount':
                value = float(value)
            elif field == 'payment_date' and isinstance(value, date):
                value = datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
            elif field == 'currency':
                # Validate currency code
                if not currency_service.validate_currency_code(value):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Invalid currency code: {value}"
                    )
            setattr(db_payment, field, value)
        
        db_payment.updated_at = get_tenant_timezone_aware_datetime(db)
        db.commit()
        db.refresh(db_payment)

        # Sync invoice status
        sync_invoice_status(db, db_payment.invoice_id)

        # Audit log for payment update
        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="UPDATE",
            resource_type="payment",
            resource_id=str(payment_id),
            resource_name=f"Payment for Invoice #{db_payment.invoice_id}",
            details=payment.model_dump(exclude_unset=True),
            status="success"
        )
        return db_payment
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error in update_payment: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Failed to update payment: {str(e)}"
        )

@router.delete("/{payment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_payment(
    payment_id: int,
    db: Session = Depends(get_db),
    current_user: MasterUser = Depends(get_current_user)
):
    # Manually set tenant context and get tenant database
    require_component_permission(db, current_user, "invoices", "admin", "delete payment")
    try:
        db_payment = db.query(Payment).filter(
            Payment.id == payment_id
        ).first()
        if db_payment is None:
            raise HTTPException(
                status_code=404,
                detail="Payment not found"
            )
        
        invoice_id = db_payment.invoice_id
        db.delete(db_payment)
        db.commit()

        # Sync invoice status
        sync_invoice_status(db, invoice_id)

        # Audit log for payment delete
        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="DELETE",
            resource_type="payment",
            resource_id=str(payment_id),
            resource_name=f"Payment for Invoice #{db_payment.invoice_id}",
            details={"message": "Payment deleted"},
            status="success"
        )
        return None
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error in delete_payment: {str(e)}")
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete payment: {str(e)}"
        )
    finally:
        db.close() 
