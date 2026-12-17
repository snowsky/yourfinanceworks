from pydantic import BaseModel, Field, ConfigDict
from typing import Optional
from datetime import date, datetime

class PaymentBase(BaseModel):
    amount: float = Field(..., description="Payment amount")
    currency: Optional[str] = Field(None, description="Currency code; defaults to the invoice's currency and must match it")
    payment_date: date = Field(default_factory=date.today, description="Date of payment")
    payment_method: str = Field(..., description="Payment method (e.g., Credit Card, Bank Transfer)")
    reference_number: Optional[str] = Field(None, description="Payment reference number")
    notes: Optional[str] = Field(None, description="Additional notes about the payment")
    invoice_id: int = Field(..., description="ID of the associated invoice")

class PaymentCreate(PaymentBase):
    # Validated on input only, so existing rows still serialize in responses.
    amount: float = Field(..., gt=0, description="Payment amount")

class PaymentUpdate(BaseModel):
    amount: Optional[float] = Field(None, gt=0, description="Payment amount")
    currency: Optional[str] = Field(None, description="Currency code for the payment")
    payment_date: Optional[date] = Field(None, description="Date of payment")
    payment_method: Optional[str] = Field(None, description="Payment method")
    reference_number: Optional[str] = Field(None, description="Payment reference number")
    notes: Optional[str] = Field(None, description="Additional notes about the payment")
    invoice_id: Optional[int] = Field(None, description="Must equal the current invoice; payments can't be moved")

class Payment(PaymentBase):
    id: int
    created_at: datetime
    updated_at: datetime
    status: str = Field(default="completed", description="Payment status")
    user_id: Optional[int] = None
    user_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class PaymentWithInvoice(Payment):
    invoice_number: str = Field(..., description="Invoice number")
    client_name: str = Field(..., description="Client name")

    model_config = ConfigDict(from_attributes=True)