from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from typing import Optional, List
from datetime import datetime, date
from enum import Enum


class ApprovalStatus(str, Enum):
    """Approval status enumeration"""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    CANCELLED = "cancelled"  # withdrawn, or superseded by another decision


class ApprovalRuleCreate(BaseModel):
    """Schema for creating approval rules"""
    name: str = Field(..., description="Name of the approval rule")
    description: Optional[str] = Field(None, description="Description of the rule")
    amount_threshold: float = Field(..., description="Amount threshold for triggering approval")
    currency: str = Field("USD", description="Currency for the threshold")
    is_active: bool = Field(True, description="Whether the rule is active")


class ApprovalRuleUpdate(BaseModel):
    """Schema for updating approval rules"""
    name: Optional[str] = None
    description: Optional[str] = None
    amount_threshold: Optional[float] = None
    currency: Optional[str] = None
    is_active: Optional[bool] = None


class ApprovalRule(BaseModel):
    """Schema for approval rule responses"""
    id: int
    name: str
    description: Optional[str] = None
    amount_threshold: float
    currency: str
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)



class ExpenseApprovalBase(BaseModel):
    """Base schema for expense approvals"""
    expense_id: int = Field(..., description="ID of the expense being approved")
    approver_id: int = Field(..., description="ID of the approver")
    approval_rule_id: Optional[int] = Field(None, description="ID of the approval rule that triggered this")
    status: ApprovalStatus = Field(ApprovalStatus.PENDING, description="Approval status")
    rejection_reason: Optional[str] = Field(None, description="Reason for rejection")
    notes: Optional[str] = Field(None, description="Additional notes from approver")
    approval_level: int = Field(1, ge=1, description="Approval level")
    is_current_level: bool = Field(True, description="Whether this is the current approval level")


class ExpenseApprovalCreate(BaseModel):
    """Schema for creating expense approvals (submission)"""
    expense_id: int = Field(..., description="ID of the expense to submit for approval")
    approver_id: int = Field(..., description="Specific approver ID to assign this approval to")
    notes: Optional[str] = Field(None, description="Optional notes for the submission")


class ExpenseApprovalDecision(BaseModel):
    """Schema for approval decisions"""
    status: ApprovalStatus = Field(..., description="Approval decision")
    rejection_reason: Optional[str] = Field(None, description="Required if status is rejected")
    notes: Optional[str] = Field(None, description="Optional notes from approver")

    @field_validator('rejection_reason')
    @classmethod
    def validate_rejection_reason(cls, v, info):
        if info.data.get('status') == ApprovalStatus.REJECTED and not v:
            raise ValueError('rejection_reason is required when rejecting an expense')
        return v


class ExpenseApproval(ExpenseApprovalBase):
    """Schema for expense approval responses"""
    id: int
    submitted_at: datetime
    decided_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    # User attribution fields for approval/rejection
    approved_by_user_id: Optional[int] = None
    approved_by_username: Optional[str] = None
    rejected_by_user_id: Optional[int] = None
    rejected_by_username: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class ApprovalDelegateBase(BaseModel):
    """Base schema for approval delegates"""
    approver_id: int = Field(..., description="ID of the approver")
    delegate_id: int = Field(..., description="ID of the delegate")
    start_date: datetime = Field(..., description="Start date of delegation")
    end_date: datetime = Field(..., description="End date of delegation")
    is_active: bool = Field(True, description="Whether the delegation is active")

    @field_validator('end_date')
    @classmethod
    def validate_end_date(cls, v, info):
        if info.data.get('start_date') and v <= info.data['start_date']:
            raise ValueError('end_date must be after start_date')
        return v

    @field_validator('delegate_id')
    @classmethod
    def validate_delegate_id(cls, v, info):
        if info.data.get('approver_id') == v:
            raise ValueError('delegate_id cannot be the same as approver_id')
        return v


class ApprovalDelegateCreate(ApprovalDelegateBase):
    """Schema for creating approval delegates"""
    pass


class ApprovalDelegateUpdate(BaseModel):
    """Schema for updating approval delegates"""
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    is_active: Optional[bool] = None


class DelegationPerson(BaseModel):
    """Who is on either side of a delegation"""
    id: int
    name: str
    email: str

    @model_validator(mode="before")
    @classmethod
    def from_user(cls, value):
        if isinstance(value, dict):
            return value
        name = f"{value.first_name or ''} {value.last_name or ''}".strip()
        return {"id": value.id, "name": name or value.email, "email": value.email}


class ApprovalDelegate(ApprovalDelegateBase):
    """Schema for approval delegate responses"""
    id: int
    approver: Optional[DelegationPerson] = None
    delegate: Optional[DelegationPerson] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PendingApprovalSummary(BaseModel):
    """Summary of pending approvals for dashboard"""
    total_pending: int = Field(..., description="Total number of pending approvals")
    total_amount: float = Field(..., description="Total amount of pending expenses")
    currency: str = Field(..., description="Currency for the total amount")
    oldest_submission: Optional[datetime] = Field(None, description="Date of oldest pending submission")
    by_category: List[dict] = Field(default_factory=list, description="Breakdown by expense category and currency")
    totals_by_currency: List[dict] = Field(
        default_factory=list, description="Pending count and amount per currency; amounts are never mixed"
    )


class ApprovalHistoryItem(BaseModel):
    """Individual approval history item"""
    id: int
    approver_id: int = Field(..., description="ID of the approver")
    approver_name: str = Field(..., description="Name of the approver")
    approver_email: str = Field(..., description="Email of the approver")
    decided_by_user_id: Optional[int] = Field(None, description="Who approved or rejected (may be a delegate)")
    decided_by_name: Optional[str] = None
    status: ApprovalStatus
    approval_level: int
    submitted_at: datetime
    decided_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None
    notes: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class ExpenseApprovalHistory(BaseModel):
    """Complete approval history for an expense"""
    expense_id: int
    current_status: str = Field(..., description="Current expense status")
    approval_history: List[ApprovalHistoryItem] = Field(default_factory=list)
    
    model_config = ConfigDict(from_attributes=True)


class ApprovalMetrics(BaseModel):
    """Approval workflow metrics"""
    total_approvals: int
    approved_count: int
    rejected_count: int
    pending_count: int
    average_approval_time_hours: Optional[float] = None
    approval_rate: float = Field(..., description="Percentage of approvals vs rejections")
    
    model_config = ConfigDict(from_attributes=True)


# Invoice Approval Schemas
class InvoiceApprovalBase(BaseModel):
    """Base schema for invoice approvals"""
    invoice_id: int = Field(..., description="ID of the invoice being approved")
    approver_id: int = Field(..., description="ID of the approver")
    approval_rule_id: Optional[int] = Field(None, description="ID of the approval rule that triggered this")
    status: ApprovalStatus = Field(ApprovalStatus.PENDING, description="Approval status")
    rejection_reason: Optional[str] = Field(None, description="Reason for rejection")
    notes: Optional[str] = Field(None, description="Additional notes from approver")
    approval_level: int = Field(1, ge=1, description="Approval level")
    is_current_level: bool = Field(True, description="Whether this is the current approval level")


class InvoiceApprovalCreate(BaseModel):
    """Schema for creating invoice approvals (submission)"""
    invoice_id: int = Field(..., description="ID of the invoice to submit for approval")
    approver_id: int = Field(..., description="Specific approver ID to assign this approval to")
    notes: Optional[str] = Field(None, description="Optional notes for the submission")


class InvoiceApprovalDecision(BaseModel):
    """Schema for invoice approval decisions"""
    status: ApprovalStatus = Field(..., description="Approval decision")
    rejection_reason: Optional[str] = Field(None, description="Required if status is rejected")
    notes: Optional[str] = Field(None, description="Optional notes from approver")

    @field_validator('rejection_reason')
    @classmethod
    def validate_rejection_reason(cls, v, info):
        if info.data.get('status') == ApprovalStatus.REJECTED and not v:
            raise ValueError('rejection_reason is required when rejecting an invoice')
        return v


class InvoiceApproval(InvoiceApprovalBase):
    """Schema for invoice approval responses"""
    id: int
    submitted_at: datetime
    decided_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    # User attribution fields for approval/rejection
    approved_by_user_id: Optional[int] = None
    approved_by_username: Optional[str] = None
    rejected_by_user_id: Optional[int] = None
    rejected_by_username: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class InvoiceApprovalHistory(BaseModel):
    """Complete approval history for an invoice"""
    invoice_id: int
    current_status: str = Field(..., description="Current invoice status")
    approval_history: List[ApprovalHistoryItem] = Field(default_factory=list)
    
    model_config = ConfigDict(from_attributes=True)


# Extended expense schemas with approval information
class ExpenseWithApprovalStatus(BaseModel):
    """Expense with approval status information"""
    id: int
    amount: float
    currency: str
    expense_date: date
    category: str
    vendor: Optional[str] = None
    status: str
    current_approval_status: Optional[ApprovalStatus] = None
    current_approver_name: Optional[str] = None
    submitted_for_approval_at: Optional[datetime] = None
    approval_level: Optional[int] = None
    
    model_config = ConfigDict(from_attributes=True)


# Extended invoice schemas with approval information
class InvoiceWithApprovalStatus(BaseModel):
    """Invoice with approval status information"""
    id: int
    number: str
    amount: float
    currency: str
    due_date: datetime
    status: str
    current_approval_status: Optional[ApprovalStatus] = None
    current_approver_name: Optional[str] = None
    submitted_for_approval_at: Optional[datetime] = None
    approval_level: Optional[int] = None
    
    model_config = ConfigDict(from_attributes=True)


class PendingInvoiceApprovalDetail(BaseModel):
    """Detailed pending invoice approval with invoice and client information"""
    id: int
    invoice_id: int
    invoice_number: str
    client_name: str
    amount: float
    currency: str
    status: ApprovalStatus
    submitted_at: datetime
    approver_id: int
    on_behalf_of: Optional[str] = Field(None, description="The assigned approver, when the viewer is their stand-in")
    approval_level: int
    
    model_config = ConfigDict(from_attributes=True)
