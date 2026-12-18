"""
Approval Service

This service handles the core approval workflow management for expenses.
It manages expense submission, approval decisions, delegation, and audit trails.
"""

import json
import logging
from typing import List, Optional, Dict, Any, Tuple
from datetime import datetime, timezone
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import and_, or_, desc, func

from core.models.models_per_tenant import (
    Expense, ExpenseApproval, ApprovalRule, User, ApprovalDelegate
)
from core.schemas.approval import (
    ApprovalStatus, ExpenseApprovalCreate, ExpenseApprovalDecision,
    ApprovalDelegateCreate, PendingApprovalSummary, ApprovalHistoryItem,
    ExpenseApprovalHistory, ApprovalMetrics, InvoiceApprovalHistory
)
from commercial.workflows.approvals.services.approval_rule_engine import ApprovalRuleEngine
from core.services.notification_service import NotificationService
from core.utils.rbac import can_approve_expenses
from commercial.workflows.approvals.services.approval_permission_service import ApprovalPermissionService
from commercial.workflows.approvals.services.approval_validation_service import ApprovalValidationService
from commercial.workflows.approvals.services.approval_notification_retry_service import ApprovalNotificationRetryService
from core.exceptions.approval_exceptions import (
    ValidationError, ApprovalServiceError, InsufficientApprovalPermissions,
    ExpenseAlreadyApproved, ExpenseAlreadyRejected, NoApprovalRuleFound,
    ApprovalLevelMismatch, InvalidApprovalState, ExpenseNotFoundException,
    ApprovalNotFoundException, NotificationDeliveryError, ApprovalWorkflowError,
    ApprovalConcurrencyError, ApprovalTimeoutError
)

logger = logging.getLogger(__name__)


# Invoices that haven't been sent or paid; only these can enter approval.
INVOICE_SUBMITTABLE_STATUSES = ("draft", "rejected")



def _display_name(user) -> str:
    return f"{user.first_name or ''} {user.last_name or ''}".strip() or user.email

class ApprovalService:
    """
    Core service for managing expense approval workflows.

    This service handles:
    - Expense submission for approval
    - Approval and rejection decisions
    - Multi-level approval workflows
    - Approval delegation
    - Audit trail maintenance
    - Status transitions
    """

    def __init__(self, db: Session, notification_service: Optional[NotificationService] = None):
        self.db = db
        self.rule_engine = ApprovalRuleEngine(db)
        self.notification_service = notification_service
        self.permission_service = ApprovalPermissionService(db)
        self.validation_service = ApprovalValidationService(db)
        self.retry_service = ApprovalNotificationRetryService(db, notification_service) if notification_service else None

    def submit_for_approval(
        self,
        expense_id: int,
        submitter_id: int,
        approver_id: int,
        notes: Optional[str] = None
    ) -> List[ExpenseApproval]:
        """
        Submit an expense for approval.

        Args:
            expense_id: ID of the expense to submit
            submitter_id: ID of the user submitting the expense
            notes: Optional notes for the submission
            approver_id: Specific approver ID to assign this approval to

        Returns:
            List of created ExpenseApproval records

        Raises:
            ExpenseAlreadyApproved: If expense is already approved
            ValidationError: If expense data is invalid or approver is invalid
            InsufficientApprovalPermissions: If user cannot submit for approval
            ApprovalWorkflowError: If workflow encounters an error
        """
        try:
            # Comprehensive validation using validation service
            expense, submitter = self.validation_service.validate_approval_submission(
                expense_id, submitter_id, notes
            )

            # Check for concurrent modifications
            self._check_expense_concurrency(expense)

            # Check if expense is already in approval workflow
            existing_approvals = self.db.query(ExpenseApproval).filter(
                ExpenseApproval.expense_id == expense_id
            ).all()

            if existing_approvals:
                # Check if any are still pending
                pending_approvals = [a for a in existing_approvals if a.status == ApprovalStatus.PENDING]
                if pending_approvals:
                    raise InvalidApprovalState(
                        approval_id=pending_approvals[0].id,
                        current_state="pending",
                        operation="submit for approval",
                        details={"message": "Expense is already in approval workflow"}
                    )

                # Check if already fully approved
                if expense.status == "approved":
                    raise ExpenseAlreadyApproved(
                        expense_id=expense_id,
                        current_status=expense.status
                    )

            # Direct approver selection is mandatory
            self._validate_assigned_approver(approver_id, submitter_id, expense.user_id, "expense")

            # Check if expense should be auto-approved (skip for direct assignments)
            if self.rule_engine.should_auto_approve(expense):
                return self._auto_approve_expense(expense, submitter_id, notes)

            # Create a single approval record for the specified approver
            created_approvals = []
            now = datetime.now(timezone.utc)

            approval = ExpenseApproval(
                expense_id=expense_id,
                approver_id=approver_id,
                approval_rule_id=None,  # No rule for direct assignment
                status=ApprovalStatus.PENDING,
                notes=notes,
                submitted_at=now,
                approval_level=1,
                is_current_level=True
            )

            self.db.add(approval)
            created_approvals.append(approval)

            # Update expense status
            expense.status = "pending_approval"

            # Commit changes
            self.db.commit()

            # Refresh objects to get IDs
            for approval in created_approvals:
                self.db.refresh(approval)

            # Send notifications for first level approvers with retry logic
            first_level_approvals = [a for a in created_approvals if a.approval_level == 1]
            for approval in first_level_approvals:
                self._send_approval_notification_with_retry(approval, "expense_submitted_for_approval")

            return created_approvals

        except Exception as e:
            # Rollback any changes if something goes wrong
            self.db.rollback()

            if isinstance(e, (ValidationError, ExpenseAlreadyApproved, InvalidApprovalState, NoApprovalRuleFound)):
                raise
            else:
                raise ApprovalWorkflowError(
                    workflow_step="submit_for_approval",
                    expense_id=expense_id,
                    reason=str(e)
                )

    def approve_expense(
        self, 
        approval_id: int, 
        approver_id: int, 
        notes: Optional[str] = None
    ) -> ExpenseApproval:
        """
        Approve an expense at a specific approval level.

        Args:
            approval_id: ID of the approval record
            approver_id: ID of the user making the approval
            notes: Optional notes for the approval

        Returns:
            Updated ExpenseApproval record

        Raises:
            InsufficientApprovalPermissions: If user cannot approve this expense
            InvalidApprovalState: If approval is not in pending state
        """
        # Get the approval record. Lock the row for the duration of the
        # transaction so two concurrent approve/reject calls for the same
        # approval cannot both pass the PENDING check and double-decide.
        approval = self.db.query(ExpenseApproval).filter(
            ExpenseApproval.id == approval_id
        ).with_for_update().first()

        if not approval:
            raise ValidationError(f"Approval {approval_id} not found")

        # Verify approver permissions
        if not self._can_user_approve(approver_id, approval):
            raise InsufficientApprovalPermissions(
                user_id=approver_id, required_permission="approve_expense", expense_id=approval.expense_id, approval_level=approval.approval_level
            )

        # Segregation of duties: the expense owner may not decide on their own
        # expense, even if designated as approver or reached via delegation.
        if approval.expense and approval.expense.user_id == approver_id:
            raise InsufficientApprovalPermissions(
                user_id=approver_id, required_permission="approve_expense", expense_id=approval.expense_id, approval_level=approval.approval_level
            )

        # Check approval state
        if approval.status != ApprovalStatus.PENDING:
            raise InvalidApprovalState(
                approval_id=approval.id,
                current_state=approval.status if isinstance(approval.status, str) else approval.status.value,
                operation="approve",
                valid_states=["pending"]
            )

        # Check if this is the current approval level
        if not approval.is_current_level:
            raise ApprovalLevelMismatch(
                approval_id=approval.id,
                current_level=approval.approval_level,
                expected_level=1  # Expected to be current level
            )

        # Update approval record
        now = datetime.now(timezone.utc)
        approval.status = ApprovalStatus.APPROVED
        approval.decided_at = now
        approval.approved_by_user_id = approver_id  # Capture who approved
        approval.notes = notes
        approval.is_current_level = False

        # Flush changes to database so get_next_approval_level can see them
        self.db.flush()

        # Get the expense
        expense = approval.expense

        # Another level is needed only if approval rows for it exist. Submission
        # creates a single directly-assigned approval, so asking the rule engine
        # here could name a level nobody was ever assigned to, leaving the
        # expense pending forever.
        next_level = (
            self.db.query(func.min(ExpenseApproval.approval_level))
            .filter(
                ExpenseApproval.expense_id == expense.id,
                ExpenseApproval.status == ApprovalStatus.PENDING,
                ExpenseApproval.approval_level > approval.approval_level,
            )
            .scalar()
        )

        if next_level is None:
            # All approvals complete - mark expense as approved
            expense.status = "approved"
            self._send_approval_notification(approval, "expense_fully_approved")
        else:
            # Activate next level approvals
            self._activate_next_approval_level(expense, next_level)
            self._send_approval_notification(approval, "expense_level_approved")

        # Commit changes
        self.db.commit()
        self.db.refresh(approval)

        return approval

    def reject_expense(
        self, 
        approval_id: int, 
        approver_id: int, 
        rejection_reason: str, 
        notes: Optional[str] = None
    ) -> ExpenseApproval:
        """
        Reject an expense at a specific approval level.

        Args:
            approval_id: ID of the approval record
            approver_id: ID of the user making the rejection
            rejection_reason: Reason for rejection (required)
            notes: Optional additional notes

        Returns:
            Updated ExpenseApproval record

        Raises:
            InsufficientApprovalPermissions: If user cannot approve this expense
            InvalidApprovalState: If approval is not in pending state
            ValidationError: If rejection_reason is empty
        """
        if not rejection_reason or not rejection_reason.strip():
            raise ValidationError("Rejection reason is required")

        # Get the approval record. Lock the row for the duration of the
        # transaction so two concurrent approve/reject calls for the same
        # approval cannot both pass the PENDING check and double-decide.
        approval = self.db.query(ExpenseApproval).filter(
            ExpenseApproval.id == approval_id
        ).with_for_update().first()

        if not approval:
            raise ValidationError(f"Approval {approval_id} not found")

        # Verify approver permissions
        if not self._can_user_approve(approver_id, approval):
            raise InsufficientApprovalPermissions(
                user_id=approver_id, required_permission="approve_expense", expense_id=approval.expense_id, approval_level=approval.approval_level
            )

        # Segregation of duties: the expense owner may not decide on their own
        # expense, even if designated as approver or reached via delegation.
        if approval.expense and approval.expense.user_id == approver_id:
            raise InsufficientApprovalPermissions(
                user_id=approver_id, required_permission="approve_expense", expense_id=approval.expense_id, approval_level=approval.approval_level
            )

        # Check approval state
        if approval.status != ApprovalStatus.PENDING:
            raise InvalidApprovalState(
                approval_id=approval.id,
                current_state=approval.status if isinstance(approval.status, str) else approval.status.value,
                operation="reject",
                valid_states=["pending"]
            )

        # Update approval record
        now = datetime.now(timezone.utc)
        approval.status = ApprovalStatus.REJECTED
        approval.decided_at = now
        approval.rejected_by_user_id = approver_id  # Capture who rejected
        approval.rejection_reason = rejection_reason.strip()
        approval.notes = notes
        approval.is_current_level = False

        # Update expense status
        expense = approval.expense
        expense.status = "rejected"

        # Cancel all other pending approvals for this expense
        self._cancel_pending_approvals(expense.id, approval_id)

        # Commit changes
        self.db.commit()
        self.db.refresh(approval)

        # Send notification
        self._send_approval_notification(approval, "expense_rejected")

        return approval

    def get_pending_approvals(
        self,
        approver_id: int,
        limit: Optional[int] = None,
        offset: Optional[int] = None
    ) -> List[ExpenseApproval]:
        """
        Pending, current-level approvals assigned to ``approver_id`` in the
        active organization. Approve/reject act on the active organization's
        database by approval ID, so listing other organizations' approvals
        would wire those actions to the wrong records.
        """
        query = (
            self.db.query(ExpenseApproval)
            .options(
                joinedload(ExpenseApproval.expense),
                joinedload(ExpenseApproval.approved_by),
                joinedload(ExpenseApproval.rejected_by),
            )
            .filter(
                ExpenseApproval.approver_id == approver_id,
                ExpenseApproval.status == ApprovalStatus.PENDING,
                ExpenseApproval.is_current_level == True,  # noqa: E712
            )
            .order_by(ExpenseApproval.submitted_at)
        )
        if offset:
            query = query.offset(offset)
        if limit:
            query = query.limit(limit)
        return query.all()

    def get_pending_approvals_summary(self, approver_id: int) -> PendingApprovalSummary:
        """Dashboard summary of pending approvals. Amounts are only added up
        within one currency: ``total_amount``/``currency`` is the currency with
        the most pending items, and ``totals_by_currency`` lists every one."""
        pending_approvals = [a for a in self.get_pending_approvals(approver_id) if a.expense is not None]

        if not pending_approvals:
            return PendingApprovalSummary(
                total_pending=0,
                total_amount=0.0,
                currency="USD",
                oldest_submission=None,
                by_category=[],
                totals_by_currency=[],
            )

        by_currency: Dict[str, Dict[str, Any]] = {}
        category_counts: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for approval in pending_approvals:
            expense = approval.expense
            currency = expense.currency or "USD"
            amount = float(expense.amount or 0)
            bucket = by_currency.setdefault(currency, {"currency": currency, "count": 0, "amount": 0.0})
            bucket["count"] += 1
            bucket["amount"] += amount
            category = expense.category or "General"
            cat = category_counts.setdefault(
                (category, currency), {"category": category, "currency": currency, "count": 0, "amount": 0.0}
            )
            cat["count"] += 1
            cat["amount"] += amount

        totals = sorted(by_currency.values(), key=lambda b: (-b["count"], b["currency"]))
        main = totals[0]

        return PendingApprovalSummary(
            total_pending=len(pending_approvals),
            total_amount=main["amount"],
            currency=main["currency"],
            oldest_submission=min(a.submitted_at for a in pending_approvals),
            by_category=list(category_counts.values()),
            totals_by_currency=totals,
        )

    def get_approval_history(self, expense_id: int) -> ExpenseApprovalHistory:
        """
        Get complete approval history for an expense.

        Args:
            expense_id: ID of the expense

        Returns:
            ExpenseApprovalHistory with complete audit trail
        """
        expense = self.db.query(Expense).filter(Expense.id == expense_id).first()
        if not expense:
            raise ValidationError(f"Expense {expense_id} not found")

        # Get all approvals for this expense
        approvals = self.db.query(ExpenseApproval).options(
            joinedload(ExpenseApproval.approved_by),
            joinedload(ExpenseApproval.rejected_by)
        ).filter(
            ExpenseApproval.expense_id == expense_id
        ).order_by(
            ExpenseApproval.approval_level.asc(),
            ExpenseApproval.submitted_at.asc()
        ).all()

        # Convert to history items
        history_items = []
        for approval in approvals:
            approver = approval.approver
            # Who actually decided: a delegate may act for the assigned approver.
            decider = approval.approved_by or approval.rejected_by
            history_items.append(ApprovalHistoryItem(
                id=approval.id,
                approver_id=approver.id,
                approver_name=_display_name(approver),
                approver_email=approver.email,
                decided_by_user_id=decider.id if decider else None,
                decided_by_name=_display_name(decider) if decider else None,
                status=ApprovalStatus(approval.status),
                approval_level=approval.approval_level,
                submitted_at=approval.submitted_at,
                decided_at=approval.decided_at,
                rejection_reason=approval.rejection_reason,
                notes=approval.notes
            ))

        return ExpenseApprovalHistory(
            expense_id=expense_id,
            current_status=expense.status,
            approval_history=history_items
        )

    def create_delegation(
        self, 
        approver_id: int, 
        delegate_data: ApprovalDelegateCreate
    ) -> ApprovalDelegate:
        """
        Create an approval delegation.

        Args:
            approver_id: ID of the approver creating the delegation
            delegate_data: Delegation configuration

        Returns:
            Created ApprovalDelegate record

        Raises:
            ValidationError: If delegation data is invalid
        """
        # Validate users exist
        approver = self.db.query(User).filter(User.id == approver_id).first()
        if not approver:
            raise ValidationError(f"Approver {approver_id} not found")

        delegate = self.db.query(User).filter(User.id == delegate_data.delegate_id).first()
        if not delegate:
            raise ValidationError(f"Delegate {delegate_data.delegate_id} not found")

        # Check for overlapping delegations
        existing_delegation = self.db.query(ApprovalDelegate).filter(
            and_(
                ApprovalDelegate.approver_id == approver_id,
                ApprovalDelegate.is_active == True,
                or_(
                    and_(
                        ApprovalDelegate.start_date <= delegate_data.end_date,
                        ApprovalDelegate.end_date >= delegate_data.start_date
                    )
                )
            )
        ).first()

        if existing_delegation:
            raise ValidationError(
                f"Overlapping delegation exists from {existing_delegation.start_date} to {existing_delegation.end_date}"
            )

        # Create delegation
        delegation = ApprovalDelegate(
            approver_id=approver_id,
            delegate_id=delegate_data.delegate_id,
            start_date=delegate_data.start_date,
            end_date=delegate_data.end_date,
            is_active=delegate_data.is_active
        )

        self.db.add(delegation)
        self.db.commit()
        self.db.refresh(delegation)

        return delegation

    def get_active_delegations(self, approver_id: int) -> List[ApprovalDelegate]:
        """
        Get active delegations for an approver.

        Args:
            approver_id: ID of the approver

        Returns:
            List of active ApprovalDelegate records
        """
        now = datetime.now(timezone.utc)

        return self.db.query(ApprovalDelegate).filter(
            and_(
                ApprovalDelegate.approver_id == approver_id,
                ApprovalDelegate.is_active == True,
                ApprovalDelegate.start_date <= now,
                ApprovalDelegate.end_date >= now
            )
        ).all()

    def deactivate_delegation(self, delegation_id: int, approver_id: int) -> ApprovalDelegate:
        """
        Deactivate an approval delegation.

        Args:
            delegation_id: ID of the delegation to deactivate
            approver_id: ID of the approver (for permission check)

        Returns:
            Updated ApprovalDelegate record

        Raises:
            ValidationError: If delegation not found or permission denied
        """
        delegation = self.db.query(ApprovalDelegate).filter(
            and_(
                ApprovalDelegate.id == delegation_id,
                ApprovalDelegate.approver_id == approver_id
            )
        ).first()

        if not delegation:
            raise ValidationError(f"Delegation {delegation_id} not found or access denied")

        delegation.is_active = False
        self.db.commit()
        self.db.refresh(delegation)

        return delegation

    def get_approval_metrics(
        self, 
        approver_id: Optional[int] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None
    ) -> ApprovalMetrics:
        """
        Get approval workflow metrics.

        Args:
            approver_id: Optional filter by specific approver
            start_date: Optional start date filter
            end_date: Optional end date filter

        Returns:
            ApprovalMetrics with aggregated statistics
        """
        query = self.db.query(ExpenseApproval)

        if approver_id:
            query = query.filter(ExpenseApproval.approver_id == approver_id)

        if start_date:
            query = query.filter(ExpenseApproval.submitted_at >= start_date)

        if end_date:
            query = query.filter(ExpenseApproval.submitted_at <= end_date)

        approvals = query.all()

        if not approvals:
            return ApprovalMetrics(
                total_approvals=0,
                approved_count=0,
                rejected_count=0,
                pending_count=0,
                average_approval_time_hours=None,
                approval_rate=0.0
            )

        # Calculate metrics
        total_approvals = len(approvals)
        approved_count = len([a for a in approvals if a.status == ApprovalStatus.APPROVED])
        rejected_count = len([a for a in approvals if a.status == ApprovalStatus.REJECTED])
        pending_count = len([a for a in approvals if a.status == ApprovalStatus.PENDING])

        # Calculate average approval time for decided approvals
        decided_approvals = [a for a in approvals if a.decided_at is not None]
        if decided_approvals:
            total_hours = sum(
                (a.decided_at - a.submitted_at).total_seconds() / 3600
                for a in decided_approvals
            )
            average_approval_time_hours = total_hours / len(decided_approvals)
        else:
            average_approval_time_hours = None

        # Calculate approval rate (approved / (approved + rejected))
        decided_count = approved_count + rejected_count
        approval_rate = (approved_count / decided_count * 100) if decided_count > 0 else 0.0

        return ApprovalMetrics(
            total_approvals=total_approvals,
            approved_count=approved_count,
            rejected_count=rejected_count,
            pending_count=pending_count,
            average_approval_time_hours=average_approval_time_hours,
            approval_rate=approval_rate
        )

    def resubmit_expense(
        self,
        expense_id: int,
        submitter_id: int,
        approver_id: int,
        notes: Optional[str] = None
    ) -> List[ExpenseApproval]:
        """
        Resubmit a rejected expense for approval.

        Args:
            expense_id: ID of the expense to resubmit
            submitter_id: ID of the user resubmitting
            approver_id: ID of the approver to route the resubmission to
            notes: Optional notes for resubmission

        Returns:
            List of created ExpenseApproval records

        Raises:
            InvalidApprovalState: If expense is not in rejected state
        """
        expense = self.db.query(Expense).filter(Expense.id == expense_id).first()
        if not expense:
            raise ValidationError(f"Expense {expense_id} not found")

        if expense.status != "rejected":
            raise InvalidApprovalState(
                approval_id=expense_id,  # Using expense_id as identifier
                current_state=expense.status,
                operation="resubmit",
                valid_states=["rejected"]
            )

        # Mark expense as resubmitted
        expense.status = "resubmitted"
        self.db.commit()

        # Submit for approval again
        return self.submit_for_approval(expense_id, submitter_id, approver_id, notes)

    # Invoice Approval Methods

    def submit_invoice_for_approval(
        self,
        invoice_id: int,
        submitter_id: int,
        approver_id: int,
        notes: Optional[str] = None
    ) -> List['InvoiceApproval']:
        """
        Submit an invoice for approval.

        Args:
            invoice_id: ID of the invoice to submit
            submitter_id: ID of the user submitting the invoice
            approver_id: Specific approver ID to assign this approval to
            notes: Optional notes for the submission

        Returns:
            List of created InvoiceApproval records

        Raises:
            ValidationError: If invoice data is invalid or approver is invalid
            InvalidApprovalState: If invoice is already in approval workflow
        """
        try:
            from core.models.models_per_tenant import Invoice, InvoiceApproval

            # Get and validate invoice
            invoice = self.db.query(Invoice).filter(Invoice.id == invoice_id).first()
            if not invoice:
                raise ValidationError(f"Invoice {invoice_id} not found")

            # Check if invoice is already in approval workflow
            existing_approvals = self.db.query(InvoiceApproval).filter(
                InvoiceApproval.invoice_id == invoice_id
            ).all()

            if existing_approvals:
                pending_approvals = [a for a in existing_approvals if a.status == ApprovalStatus.PENDING]
                if pending_approvals:
                    raise InvalidApprovalState(
                        approval_id=pending_approvals[0].id,
                        current_state="pending",
                        operation="submit for approval",
                        details={"message": "Invoice is already in approval workflow"}
                    )

            # Only invoices that haven't gone out can be submitted; submitting a
            # sent/paid invoice would overwrite its status and, on unsubmit,
            # turn it back into an editable draft.
            if invoice.status not in INVOICE_SUBMITTABLE_STATUSES:
                raise ValidationError(
                    f"Only draft or rejected invoices can be submitted for approval (status: {invoice.status})"
                )

            self._validate_assigned_approver(
                approver_id, submitter_id, getattr(invoice, "created_by_user_id", None), "invoice"
            )

            # Create approval record
            created_approvals = []
            now = datetime.now(timezone.utc)

            approval = InvoiceApproval(
                invoice_id=invoice_id,
                approver_id=approver_id,
                approval_rule_id=None,
                status=ApprovalStatus.PENDING,
                notes=notes,
                submitted_at=now,
                approval_level=1,
                is_current_level=True
            )

            self.db.add(approval)
            created_approvals.append(approval)

            # Update invoice status
            invoice.status = "pending_approval"

            # Commit changes
            self.db.commit()

            # Refresh objects to get IDs
            for approval in created_approvals:
                self.db.refresh(approval)

            # Send notifications
            for approval in created_approvals:
                self._send_invoice_approval_notification(approval, "invoice_submitted_for_approval")

            return created_approvals

        except Exception as e:
            self.db.rollback()

            if isinstance(e, (ValidationError, InvalidApprovalState)):
                raise
            else:
                raise ApprovalWorkflowError(
                    workflow_step="submit_invoice_for_approval",
                    expense_id=invoice_id,
                    reason=str(e)
                )

    def approve_invoice(
        self, 
        approval_id: int, 
        approver_id: int, 
        notes: Optional[str] = None
    ) -> 'InvoiceApproval':
        """
        Approve an invoice at a specific approval level.

        Args:
            approval_id: ID of the approval record
            approver_id: ID of the user making the approval
            notes: Optional notes for the approval

        Returns:
            Updated InvoiceApproval record
        """
        from core.models.models_per_tenant import InvoiceApproval, Invoice

        # Lock the row so concurrent approve/reject can't both pass the
        # PENDING check (same as the expense path).
        approval = self.db.query(InvoiceApproval).filter(
            InvoiceApproval.id == approval_id
        ).with_for_update().first()

        if not approval:
            raise ValidationError(f"Approval {approval_id} not found")

        # Verify approver permissions (assignee or delegate; not the creator)
        if not self._can_user_decide_invoice(approver_id, approval):
            raise InsufficientApprovalPermissions(
                user_id=approver_id, required_permission="approve_invoice", expense_id=approval.invoice_id, approval_level=approval.approval_level
            )
        if not approval.is_current_level and approval.status == ApprovalStatus.PENDING:
            raise ApprovalLevelMismatch(
                approval_id=approval.id,
                current_level=approval.approval_level,
                expected_level=1,
            )

        # Check approval state
        if approval.status != ApprovalStatus.PENDING:
            raise InvalidApprovalState(
                approval_id=approval.id,
                current_state=approval.status if isinstance(approval.status, str) else approval.status.value,
                operation="approve",
                valid_states=["pending"]
            )

        # Update approval record
        now = datetime.now(timezone.utc)
        approval.status = ApprovalStatus.APPROVED
        approval.decided_at = now
        approval.approved_by_user_id = approver_id  # Capture who approved
        approval.notes = notes
        approval.is_current_level = False

        # Update invoice status
        invoice = approval.invoice
        invoice.status = "approved"

        # Commit changes
        self.db.commit()
        self.db.refresh(approval)

        # Send notification
        self._send_invoice_approval_notification(approval, "invoice_fully_approved")

        return approval

    def reject_invoice(
        self, 
        approval_id: int, 
        approver_id: int, 
        rejection_reason: str, 
        notes: Optional[str] = None
    ) -> 'InvoiceApproval':
        """
        Reject an invoice at a specific approval level.

        Args:
            approval_id: ID of the approval record
            approver_id: ID of the user making the rejection
            rejection_reason: Reason for rejection (required)
            notes: Optional additional notes

        Returns:
            Updated InvoiceApproval record
        """
        from core.models.models_per_tenant import InvoiceApproval, Invoice

        if not rejection_reason or not rejection_reason.strip():
            raise ValidationError("Rejection reason is required")

        # Lock the row so concurrent approve/reject can't both pass the
        # PENDING check (same as the expense path).
        approval = self.db.query(InvoiceApproval).filter(
            InvoiceApproval.id == approval_id
        ).with_for_update().first()

        if not approval:
            raise ValidationError(f"Approval {approval_id} not found")

        # Verify approver permissions (assignee or delegate; not the creator)
        if not self._can_user_decide_invoice(approver_id, approval):
            raise InsufficientApprovalPermissions(
                user_id=approver_id, required_permission="approve_invoice", expense_id=approval.invoice_id, approval_level=approval.approval_level
            )
        if not approval.is_current_level and approval.status == ApprovalStatus.PENDING:
            raise ApprovalLevelMismatch(
                approval_id=approval.id,
                current_level=approval.approval_level,
                expected_level=1,
            )

        # Check approval state
        if approval.status != ApprovalStatus.PENDING:
            raise InvalidApprovalState(
                approval_id=approval.id,
                current_state=approval.status if isinstance(approval.status, str) else approval.status.value,
                operation="reject",
                valid_states=["pending"]
            )

        # Update approval record
        now = datetime.now(timezone.utc)
        approval.status = ApprovalStatus.REJECTED
        approval.decided_at = now
        approval.rejected_by_user_id = approver_id  # Capture who rejected
        approval.rejection_reason = rejection_reason.strip()
        approval.notes = notes
        approval.is_current_level = False

        # Update invoice status
        invoice = approval.invoice
        invoice.status = "rejected"

        # Commit changes
        self.db.commit()
        self.db.refresh(approval)

        # Send notification
        self._send_invoice_approval_notification(approval, "invoice_rejected")

        return approval

    def get_pending_invoice_approvals(
        self, 
        approver_id: int, 
        limit: Optional[int] = None,
        offset: Optional[int] = None
    ) -> List['InvoiceApproval']:
        """
        Get pending invoice approvals for a specific approver.

        Args:
            approver_id: ID of the approver
            limit: Optional limit for pagination
            offset: Optional offset for pagination

        Returns:
            List of pending InvoiceApproval records
        """
        from core.models.models_per_tenant import InvoiceApproval

        query = self.db.query(InvoiceApproval).options(
            joinedload(InvoiceApproval.approved_by),
            joinedload(InvoiceApproval.rejected_by)
        ).filter(
            and_(
                InvoiceApproval.approver_id == approver_id,
                InvoiceApproval.status == ApprovalStatus.PENDING,
                InvoiceApproval.is_current_level == True
            )
        ).order_by(InvoiceApproval.submitted_at.asc())

        if offset:
            query = query.offset(offset)
        if limit:
            query = query.limit(limit)

        return query.all()

    def get_invoice_approval_history(self, invoice_id: int) -> 'InvoiceApprovalHistory':
        """
        Get complete approval history for an invoice.

        Args:
            invoice_id: ID of the invoice

        Returns:
            InvoiceApprovalHistory with complete audit trail
        """
        from core.models.models_per_tenant import Invoice, InvoiceApproval
        from core.schemas.approval import InvoiceApprovalHistory

        invoice = self.db.query(Invoice).filter(Invoice.id == invoice_id).first()
        if not invoice:
            raise ValidationError(f"Invoice {invoice_id} not found")

        # Get all approvals for this invoice
        approvals = self.db.query(InvoiceApproval).options(
            joinedload(InvoiceApproval.approved_by),
            joinedload(InvoiceApproval.rejected_by)
        ).filter(
            InvoiceApproval.invoice_id == invoice_id
        ).order_by(
            InvoiceApproval.approval_level.asc(),
            InvoiceApproval.submitted_at.asc()
        ).all()

        # Convert to history items
        history_items = []
        for approval in approvals:
            approver = approval.approver
            # Who actually decided: a delegate may act for the assigned approver.
            decider = approval.approved_by or approval.rejected_by
            history_items.append(ApprovalHistoryItem(
                id=approval.id,
                approver_id=approver.id,
                approver_name=_display_name(approver),
                approver_email=approver.email,
                decided_by_user_id=decider.id if decider else None,
                decided_by_name=_display_name(decider) if decider else None,
                status=ApprovalStatus(approval.status),
                approval_level=approval.approval_level,
                submitted_at=approval.submitted_at,
                decided_at=approval.decided_at,
                rejection_reason=approval.rejection_reason,
                notes=approval.notes
            ))

        return InvoiceApprovalHistory(
            invoice_id=invoice_id,
            current_status=invoice.status,
            approval_history=history_items
        )

    # Private helper methods

    def _check_expense_concurrency(self, expense: Expense) -> None:
        """Check for concurrent modifications to expense."""
        # Refresh expense from database to check for concurrent changes
        self.db.refresh(expense)

        # Check if expense was modified by another process
        if expense.status in ["approved", "pending_approval"]:
            raise ApprovalConcurrencyError(
                expense_id=expense.id,
                operation="submit_for_approval"
            )

    def _validate_expense_for_approval(self, expense: Expense) -> None:
        """Validate that expense has all required fields for approval."""
        # This method is now handled by ApprovalValidationService
        # Keeping for backward compatibility
        try:
            self.validation_service.validate_expense_for_approval(expense.id)
        except Exception as e:
            if hasattr(e, 'user_message'):
                raise ValidationError(str(e.user_message))
            else:
                raise ValidationError(str(e))

    def _can_user_decide_invoice(self, user_id: int, approval) -> bool:
        """Assigned approver or their active delegate, with an approver role,
        and never the invoice's creator (segregation of duties)."""
        user = self.db.query(User).filter(User.id == user_id).first()
        if not user or not can_approve_expenses(user):
            return False
        invoice = approval.invoice
        if invoice is not None and getattr(invoice, "created_by_user_id", None) == user_id:
            return False
        if approval.approver_id == user_id:
            return True
        return self.permission_service.resolve_effective_approver(approval.approver_id) == user_id

    def _validate_assigned_approver(self, approver_id: int, submitter_id: int, owner_id: Optional[int], kind: str) -> None:
        """An assigned approver must exist, be active, be able to approve, and be
        neither the submitter nor the owner of the record (who could never
        decide it, leaving it stuck)."""
        if not approver_id:
            raise ValidationError(f"You must specify an approver for this {kind}")
        approver = self.db.query(User).filter(User.id == approver_id).first()
        if not approver:
            raise ValidationError(f"Approver with ID {approver_id} not found")
        if approver_id == submitter_id:
            raise ValidationError(f"You cannot submit an {kind} for approval to yourself")
        if owner_id is not None and approver_id == owner_id:
            raise ValidationError(f"The owner of this {kind} cannot approve it")
        if not getattr(approver, "is_active", True):
            raise ValidationError("The selected approver is not an active user")
        if (getattr(approver, "role", None) or "").lower() == "viewer":
            raise ValidationError("Viewers cannot approve; choose another approver")

    def _can_user_approve(self, user_id: int, approval: ExpenseApproval) -> bool:
        """Check if user can approve the given approval record."""
        # Get the user
        user = self.db.query(User).filter(User.id == user_id).first()
        if not user:
            return False

        if approval.approval_rule_id is None:
            # Directly assigned at submission: the submitter picked this person,
            # so only the basic role check applies. Rule limits only govern
            # rule-generated approvals (otherwise a plain user with no rule
            # could never decide what was assigned to them).
            if not can_approve_expenses(user):
                return False
        else:
            try:
                self.permission_service.validate_approval_permission(user, approval.expense, approval.approval_level)
            except Exception:
                return False

        # Direct approver
        if approval.approver_id == user_id:
            return True

        # Check delegation using permission service
        effective_approver = self.permission_service.resolve_effective_approver(approval.approver_id)
        return effective_approver == user_id

    def _auto_approve_expense(
        self, 
        expense: Expense, 
        submitter_id: int, 
        notes: Optional[str]
    ) -> List[ExpenseApproval]:
        """Auto-approve an expense that meets auto-approval criteria."""
        # Get the rule that allows auto-approval
        matching_rules = self.rule_engine.evaluate_expense(expense)
        auto_approve_rule = None

        for rule in matching_rules:
            if (rule.auto_approve_below is not None and 
                expense.amount <= rule.auto_approve_below):
                auto_approve_rule = rule
                break

        if not auto_approve_rule:
            raise NoApprovalRuleFound("No auto-approval rule found")

        # Create and immediately approve the approval record
        now = datetime.now(timezone.utc)
        approval = ExpenseApproval(
            expense_id=expense.id,
            approver_id=auto_approve_rule.approver_id,
            approval_rule_id=auto_approve_rule.id,
            status=ApprovalStatus.APPROVED,
            notes=f"Auto-approved: {notes}" if notes else "Auto-approved",
            submitted_at=now,
            decided_at=now,
            approval_level=auto_approve_rule.approval_level,
            is_current_level=False
        )

        self.db.add(approval)

        # Update expense status
        expense.status = "approved"

        self.db.commit()
        self.db.refresh(approval)

        # Send notification
        self._send_approval_notification(approval, "expense_auto_approved")

        return [approval]

    def _activate_next_approval_level(self, expense: Expense, next_level: int) -> None:
        """Activate approvals for the next level."""
        # Set current level approvals to not current
        self.db.query(ExpenseApproval).filter(
            and_(
                ExpenseApproval.expense_id == expense.id,
                ExpenseApproval.is_current_level == True
            )
        ).update({"is_current_level": False})

        # Activate next level approvals
        next_level_approvals = self.db.query(ExpenseApproval).filter(
            and_(
                ExpenseApproval.expense_id == expense.id,
                ExpenseApproval.approval_level == next_level,
                ExpenseApproval.status == ApprovalStatus.PENDING
            )
        ).all()

        for approval in next_level_approvals:
            approval.is_current_level = True
            # Send notification to next level approvers
            self._send_approval_notification(approval, "expense_submitted_for_approval")

    def _cancel_pending_approvals(self, expense_id: int, exclude_approval_id: int) -> None:
        """Cancel all pending approvals except the specified one."""
        self.db.query(ExpenseApproval).filter(
            and_(
                ExpenseApproval.expense_id == expense_id,
                ExpenseApproval.id != exclude_approval_id,
                ExpenseApproval.status == ApprovalStatus.PENDING
            )
        ).update({
            "status": "cancelled",
            "is_current_level": False,
            "decided_at": datetime.now(timezone.utc)
        })

    def unsubmit_expense_approval(self, expense_id: int, submitter_id: int, is_admin: bool = False) -> bool:
        """
        Unsubmit an expense approval request.
        Only allowed for expenses in 'pending_approval' status, by the expense's
        owner/creator or an admin.
        """
        try:
            expense = self.db.query(Expense).filter(Expense.id == expense_id).first()
            if not expense:
                raise ValidationError(f"Expense {expense_id} not found")
            if not is_admin and submitter_id not in (expense.user_id, expense.created_by_user_id):
                raise InsufficientApprovalPermissions(
                    user_id=submitter_id, required_permission="unsubmit_expense", expense_id=expense_id
                )

            if expense.status != "pending_approval":
                raise InvalidApprovalState(
                    approval_id=expense_id,
                    current_state=expense.status,
                    operation="unsubmit",
                    valid_states=["pending_approval"]
                )

            # Cancel all pending approvals
            pending_approvals = self.db.query(ExpenseApproval).filter(
                ExpenseApproval.expense_id == expense_id,
                ExpenseApproval.status == ApprovalStatus.PENDING
            ).all()

            for approval in pending_approvals:
                approval.status = "cancelled"
                approval.is_current_level = False
                approval.decided_at = datetime.now(timezone.utc)
                approval.notes = "Unsubmitted by requester"

            # Revert expense status
            expense.status = "recorded"

            # Cleanup communications (reminders/notifications)
            self._cleanup_approval_communications(expense_id, "expense")

            self.db.commit()
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(f"Error unsubmitting expense approval: {str(e)}")
            raise

    def unsubmit_invoice_approval(self, invoice_id: int, submitter_id: int, is_admin: bool = False) -> bool:
        """
        Unsubmit an invoice approval request.
        Only allowed for invoices in 'pending_approval' status, by the invoice's
        creator or an admin.
        """
        try:
            from core.models.models_per_tenant import Invoice, InvoiceApproval
            invoice = self.db.query(Invoice).filter(Invoice.id == invoice_id).first()
            if not invoice:
                raise ValidationError(f"Invoice {invoice_id} not found")
            if not is_admin and submitter_id != getattr(invoice, "created_by_user_id", None):
                raise InsufficientApprovalPermissions(
                    user_id=submitter_id, required_permission="unsubmit_invoice", expense_id=invoice_id
                )

            if invoice.status != "pending_approval":
                raise InvalidApprovalState(
                    approval_id=invoice_id,
                    current_state=invoice.status,
                    operation="unsubmit",
                    valid_states=["pending_approval"]
                )

            # Cancel all pending approvals
            pending_approvals = self.db.query(InvoiceApproval).filter(
                InvoiceApproval.invoice_id == invoice_id,
                InvoiceApproval.status == ApprovalStatus.PENDING
            ).all()

            for approval in pending_approvals:
                approval.status = "cancelled"
                approval.is_current_level = False
                approval.decided_at = datetime.now(timezone.utc)
                approval.notes = "Unsubmitted by requester"

            # Revert invoice status
            invoice.status = "draft"

            # Cleanup communications (reminders/notifications)
            self._cleanup_approval_communications(invoice_id, "invoice")

            self.db.commit()
            return True

        except Exception as e:
            self.db.rollback()
            logger.error(f"Error unsubmitting invoice approval: {str(e)}")
            raise

    def _cleanup_approval_communications(self, resource_id: int, resource_type: str) -> None:
        """Helper to cancel reminders and notifications when an approval is unsubmitted."""
        from core.models.models_per_tenant import Reminder, ReminderNotification, ReminderStatus
        from sqlalchemy import text, cast, String

        # 1. Cancel Reminders
        tag_pattern = f"{resource_type}-{resource_id}"

        # Use cast to String for simple JSON array membership check in SQLAlchemy/PostgreSQL
        # Matching '"tag"' within the JSON string representation
        self.db.query(Reminder).filter(
            cast(Reminder.tags, String).contains(f'"{tag_pattern}"'),
            Reminder.status == ReminderStatus.PENDING
        ).update({
            "status": ReminderStatus.CANCELLED
        }, synchronize_session=False)

        # 2. Delete/Mark read pending notifications
        notification_type = f"{resource_type}_approval"
        subject_pattern = f"#{resource_id}"

        self.db.query(ReminderNotification).filter(
            ReminderNotification.notification_type == notification_type,
            ReminderNotification.subject.contains(subject_pattern),
            ReminderNotification.is_read == False
        ).update({
            "is_read": True
        }, synchronize_session=False)

    def _send_approval_notification_with_retry(self, approval: ExpenseApproval, event_type: str) -> None:
        """Send notification for approval events with retry logic."""
        if not self.notification_service:
            return

        try:
            expense = approval.expense
            approver = approval.approver

            # Determine recipient based on event type
            if event_type in ["expense_submitted_for_approval"]:
                recipient_id = approver.id
                resource_name = f"Expense #{expense.id} - {expense.category}"
            else:
                # For approval/rejection notifications, notify expense submitter
                # Note: this logic depends on how your app determines the submitter
                # For now we use expense.user_id
                recipient_id = expense.user_id
                resource_name = f"Expense #{expense.id} - {expense.category}"

            if not recipient_id:
                return

            details = {
                "expense_id": expense.id,
                "amount": f"{expense.currency} {expense.amount:.2f}",
                "vendor": expense.vendor or "Unknown",
                "category": expense.category,
                "approver": f"{approver.first_name or ''} {approver.last_name or ''}".strip() or approver.email,
                "approval_level": approval.approval_level,
                "notes": approval.notes or "No notes provided"
            }

            if approval.rejection_reason:
                details["rejection_reason"] = approval.rejection_reason

            # Attempt to send notification
            try:
                self.notification_service.send_operation_notification(
                    event_type=event_type,
                    user_id=recipient_id,
                    resource_type="expense_approval",
                    resource_id=str(approval.id),
                    resource_name=resource_name,
                    details=details
                )
            except Exception as notify_error:
                logger.error(f"Failed to send operation notification: {str(notify_error)}")
                # Log detailed operation failure for retry service if available
                if self.retry_service:
                    self.retry_service.schedule_notification_retry(
                        notification_type=event_type,
                        recipient_id=recipient_id,
                        approval_id=approval.id,
                        payload=details,
                        error_message="Initial notification delivery failed"
                    )

        except Exception as e:
            logger.error(f"Error sending approval notification: {str(e)}")

            # Schedule retry if retry service is available
            if self.retry_service:
                try:
                    self.retry_service.schedule_notification_retry(
                        notification_type=event_type,
                        recipient_id=recipient_id,
                        approval_id=approval.id,
                        payload=details,
                        error_message=str(e)
                    )
                except Exception as retry_error:
                    logger.error(f"Failed to schedule notification retry: {str(retry_error)}")

    def _send_approval_notification(self, approval: ExpenseApproval, event_type: str) -> None:
        """Send notification for approval events (legacy method)."""
        # Delegate to the new retry-enabled method
        self._send_approval_notification_with_retry(approval, event_type)

    def _send_invoice_approval_notification(self, approval: 'InvoiceApproval', event_type: str) -> None:
        """Send notification for invoice approval events."""
        if not self.notification_service:
            return

        try:
            invoice = approval.invoice
            approver = approval.approver

            # Determine recipient based on event type
            if event_type in ["invoice_submitted_for_approval"]:
                recipient_id = approver.id
                resource_name = f"Invoice #{invoice.id} - {invoice.number}"
            else:
                # For approval/rejection notifications, notify invoice creator
                # For now, we'll notify the approver
                recipient_id = approver.id
                resource_name = f"Invoice #{invoice.id} - {invoice.number}"

            if not recipient_id:
                return

            details = {
                "invoice_id": invoice.id,
                "invoice_number": invoice.number,
                "amount": f"{invoice.currency} {invoice.amount:.2f}",
                "due_date": invoice.due_date.strftime("%Y-%m-%d") if invoice.due_date else "N/A",
                "approver": f"{approver.first_name or ''} {approver.last_name or ''}".strip() or approver.email,
                "approval_level": approval.approval_level,
                "notes": approval.notes or "No notes provided"
            }

            if approval.rejection_reason:
                details["rejection_reason"] = approval.rejection_reason

            # Attempt to send notification
            self.notification_service.send_operation_notification(
                event_type=event_type,
                user_id=recipient_id,
                resource_type="invoice_approval",
                resource_id=str(approval.id),
                resource_name=resource_name,
                details=details
            )

        except Exception as e:
            logger.error(f"Error sending invoice approval notification: {str(e)}")
