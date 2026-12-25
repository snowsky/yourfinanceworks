"""
Expense approval workflow endpoints.

Covers: approvers list, submit, pending, approve, reject, history, unsubmit.
"""

from .pending_filters import filter_pending_expenses

from datetime import datetime, timedelta, timezone
from typing import List, Optional

import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, text
from sqlalchemy.orm import Session

from core.models.database import get_db
from core.models.models import MasterUser
from core.routers.auth import get_current_user
from core.routers.expenses._shared import expense_scope, require_expenses_in_scope
from core.schemas.approval import (
    ApprovalMetrics,
    ExpenseApproval,
    ExpenseApprovalCreate,
    ExpenseApprovalDecision,
    ExpenseApprovalHistory,
    PendingApprovalSummary,
)
from core.exceptions.approval_exceptions import (
    ApprovalConcurrencyError,
    ApprovalServiceError,
    ApprovalWorkflowError,
    ExpenseAlreadyApproved,
    ExpenseValidationError,
    ApprovalLevelMismatch,
    InsufficientApprovalPermissions,
    InvalidApprovalState,
    NoApprovalRuleFound,
    ValidationError,
)
from core.utils.audit import log_audit_event
from core.utils.rbac import (
    is_admin,
    require_approval_permission,
    require_approval_submission,
    require_non_viewer,
)
from commercial.workflows.approvals.routers._shared import get_approval_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["approvals"])


@router.get("/approvers", response_model=List[dict])
async def get_available_approvers(
    current_user: MasterUser = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get list of available approvers (non-viewer active users) for expense submissions."""
    try:
        require_non_viewer(current_user)

        from core.models.models_per_tenant import User

        approvers = (
            db.query(User)
            .filter(
                and_(
                    User.id != current_user.id,
                    User.role != "viewer",
                    User.is_active == True,
                )
            )
            .order_by(User.first_name, User.last_name)
            .all()
        )

        approver_list = [
            {
                "id": user.id,
                "name": f"{user.first_name} {user.last_name}".strip(),
                "email": user.email,
            }
            for user in approvers
        ]

        logger.info("Retrieved %d available approvers for user %s", len(approver_list), current_user.id)
        return approver_list

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error retrieving available approvers for user %s: %s", current_user.id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/expenses/{expense_id}/submit-approval", response_model=List[ExpenseApproval])
async def submit_expense_for_approval(
    expense_id: int,
    submission_data: ExpenseApprovalCreate,
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
    db: Session = Depends(get_db),
    scope_user_id: Optional[int] = Depends(expense_scope),
):
    """Submit an expense for approval."""
    require_expenses_in_scope(db, [expense_id], scope_user_id)
    try:
        require_approval_submission(current_user, "submit expenses for approval")

        if submission_data.expense_id != expense_id:
            raise HTTPException(
                status_code=400,
                detail="Expense ID in URL does not match expense ID in request body",
            )

        approvals = approval_service.submit_for_approval(
            expense_id=expense_id,
            submitter_id=current_user.id,
            notes=submission_data.notes,
            approver_id=submission_data.approver_id,
        )

        from core.models.models_per_tenant import (
            Expense,
            RecurrencePattern,
            Reminder,
            ReminderNotification,
            ReminderPriority,
            ReminderStatus,
        )

        now = datetime.now(timezone.utc)
        expense = db.query(Expense).filter(Expense.id == expense_id).first()

        for approval in approvals:
            # An auto-approved expense has nothing left to decide.
            if approval.approver_id and approval.status == "pending":
                db.add(
                    ReminderNotification(
                        reminder_id=None,
                        user_id=approval.approver_id,
                        notification_type="expense_approval",
                        channel="in_app",
                        scheduled_for=now,
                        subject=f"Expense Approval Request #{expense_id}",
                        message=(
                            f"New expense approval request from {current_user.email}: "
                            f"${expense.amount if expense else 'N/A'} - "
                            f"{expense.vendor if expense and expense.vendor else 'Unknown Vendor'}"
                        ),
                        is_sent=True,
                        sent_at=now,
                    )
                )

                priority = ReminderPriority.MEDIUM
                if expense and expense.amount:
                    if expense.amount >= 5000:
                        priority = ReminderPriority.URGENT
                    elif expense.amount >= 1000:
                        priority = ReminderPriority.HIGH

                db.add(
                    Reminder(
                        title=f"Approve Expense: ${expense.amount if expense else 'N/A'} - {expense.vendor if expense and expense.vendor else 'Unknown Vendor'}",
                        description=(
                            f"Expense approval request from {current_user.email}\n\n"
                            f"Amount: ${expense.amount if expense else 'N/A'}\n"
                            f"Category: {expense.category if expense and expense.category else 'N/A'}\n"
                            f"Date: {expense.expense_date if expense and expense.expense_date else 'N/A'}\n\n"
                            f"Notes: {submission_data.notes or 'No notes provided'}"
                        ),
                        due_date=now + timedelta(days=3),
                        priority=priority,
                        status=ReminderStatus.PENDING,
                        recurrence_pattern=RecurrencePattern.NONE,
                        assigned_to_id=approval.approver_id,
                        created_by_id=current_user.id,
                        tags=["approval", "expense", f"expense-{expense_id}"],
                        extra_metadata={
                            "expense_id": expense_id,
                            "approval_id": approval.id,
                            "approval_level": approval.approval_level,
                            "submitter_id": current_user.id,
                            "submitter_email": current_user.email,
                        },
                    )
                )

        db.commit()

        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="expense_submitted_for_approval",
            resource_type="expense",
            resource_id=str(expense_id),
            details={"expense_id": expense_id, "approval_count": len(approvals), "notes": submission_data.notes},
        )

        logger.info("User %s submitted expense %s for approval", current_user.id, expense_id)
        return approvals

    except ExpenseValidationError as e:
        logger.warning("Expense validation error submitting expense %s: %s", expense_id, e)
        raise HTTPException(
            status_code=400,
            detail={
                "error": e.to_dict(),
                "missing_fields": e.details.get("missing_fields", []),
                "validation_errors": e.details.get("validation_errors", []),
            },
        )
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=e.to_dict())
    except ExpenseAlreadyApproved as e:
        raise HTTPException(status_code=400, detail=e.to_dict())
    except InvalidApprovalState as e:
        raise HTTPException(status_code=400, detail=e.to_dict())
    except NoApprovalRuleFound as e:
        raise HTTPException(status_code=422, detail=e.to_dict())
    except ApprovalConcurrencyError as e:
        raise HTTPException(status_code=409, detail=e.to_dict())
    except ApprovalWorkflowError as e:
        error_message = e.details.get("reason", e.user_message) if hasattr(e, "details") else str(e)
        raise HTTPException(status_code=422, detail=error_message)
    except ApprovalServiceError as e:
        raise HTTPException(status_code=500, detail=e.to_dict())
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error submitting expense %s: %s", expense_id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/pending")
async def get_pending_approvals(
    limit: Optional[int] = Query(None, ge=1, le=100),
    offset: Optional[int] = Query(None, ge=0),
    search: Optional[str] = None,
    category: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    sort_by: str = "submitted_at",
    sort_order: str = "desc",
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
    db: Session = Depends(get_db),
):
    """Pending expense approvals the current user can decide, their own or as a stand-in."""
    try:
        require_non_viewer(current_user)

        from core.models.database import get_tenant_context
        from commercial.workflows.approvals.services.approval_service import _display_name

        tenant_id = get_tenant_context()
        pending_approvals = approval_service.get_pending_approvals(approver_id=current_user.id)

        enriched_approvals = []
        for approval in pending_approvals:
            expense = approval.expense
            enriched_approvals.append({
                "id": approval.id,
                "expense_id": approval.expense_id,
                "approver_id": approval.approver_id,
                "on_behalf_of": (
                    _display_name(approval.approver) if approval.approver_id != current_user.id else None
                ),
                "approval_rule_id": approval.approval_rule_id,
                "status": approval.status,
                "rejection_reason": approval.rejection_reason,
                "notes": approval.notes,
                "submitted_at": approval.submitted_at.isoformat(),
                "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
                "approval_level": approval.approval_level,
                "is_current_level": approval.is_current_level,
                "tenant_id": tenant_id,
                "expense": {
                    "id": expense.id,
                    "amount": float(expense.amount or 0),
                    "currency": expense.currency,
                    "expense_date": expense.expense_date,
                    "category": expense.category or "General",
                    "vendor": expense.vendor,
                    "status": expense.status,
                    "notes": expense.notes,
                } if expense else None,
            })

        try:
            enriched_approvals, total = filter_pending_expenses(
                enriched_approvals, search, category, min_amount, max_amount,
                sort_by, sort_order, offset, limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        logger.info(
            "Retrieved %d pending approvals (total: %d) for user %s",
            len(enriched_approvals), total, current_user.id,
        )
        return {"approvals": enriched_approvals, "total": total}

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error retrieving pending approvals for user %s: %s", current_user.id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/pending/summary", response_model=PendingApprovalSummary)
async def get_pending_approvals_summary(
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
):
    """Get summary of pending approvals for dashboard display."""
    try:
        require_non_viewer(current_user)
        summary = approval_service.get_pending_approvals_summary(current_user.id)
        logger.info("Retrieved approval summary for user %s: %d pending", current_user.id, summary.total_pending)
        return summary
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error retrieving approval summary for user %s: %s", current_user.id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/{approval_id}/approve", response_model=ExpenseApproval)
async def approve_expense(
    approval_id: int,
    decision_data: ExpenseApprovalDecision,
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
    db: Session = Depends(get_db),
):
    """Approve an expense."""
    try:
        require_approval_permission(current_user, "approve expenses")

        if decision_data.status.value != "approved":
            raise HTTPException(
                status_code=400,
                detail="Use the approve endpoint only for approvals. Use reject endpoint for rejections.",
            )

        approval = approval_service.approve_expense(
            approval_id=approval_id,
            approver_id=current_user.id,
            notes=decision_data.notes,
        )

        from sqlalchemy.orm import joinedload
        from core.models.models_per_tenant import ExpenseApproval as ExpenseApprovalModel, Expense, Reminder, ReminderNotification, ReminderStatus

        db.refresh(approval)
        approval = (
            db.query(ExpenseApprovalModel)
            .options(joinedload(ExpenseApprovalModel.approved_by), joinedload(ExpenseApprovalModel.rejected_by))
            .filter(ExpenseApprovalModel.id == approval_id)
            .first()
        )

        try:
            notif = db.query(ReminderNotification).filter(
                ReminderNotification.user_id == approval.approver_id,
                ReminderNotification.notification_type == "expense_approval",
                ReminderNotification.is_read == False,
                ReminderNotification.subject.contains(f"#{approval.expense_id}"),
            ).first()
            if notif:
                notif.is_read = True
                db.add(notif)
        except Exception as e:
            logger.warning("Failed to mark notification as read for expense %s: %s", approval.expense_id, e)

        now = datetime.now(timezone.utc)
        expense = db.query(Expense).filter(Expense.id == approval.expense_id).first()

        if expense and expense.user_id:
            db.add(ReminderNotification(
                reminder_id=None,
                user_id=expense.user_id,
                notification_type="expense_approved",
                channel="in_app",
                scheduled_for=now,
                subject=f"Expense Approved #{approval.expense_id}",
                message=f"Your expense of ${expense.amount} has been approved by {current_user.email}",
                is_sent=True,
                sent_at=now,
            ))

        reminder = db.query(Reminder).filter(
            Reminder.assigned_to_id == approval.approver_id,
            Reminder.status == ReminderStatus.PENDING,
            text("extra_metadata::jsonb @> :metadata"),
        ).params(metadata=f'{{"approval_id": {approval_id}}}').first()
        if reminder:
            reminder.status = ReminderStatus.COMPLETED
            reminder.completed_at = now
            reminder.completed_by_id = current_user.id
            db.add(reminder)

        db.commit()

        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="expense_approved",
            resource_type="expense_approval",
            resource_id=str(approval_id),
            details={
                "expense_id": approval.expense_id,
                "approval_level": approval.approval_level,
                "notes": decision_data.notes,
                "amount": expense.amount if expense else None,
                "currency": expense.currency if expense else None,
                "vendor": expense.vendor if expense else None,
                "category": expense.category if expense else None,
                "date": expense.expense_date.isoformat() if expense and expense.expense_date else None,
            },
        )

        logger.info("User %s approved expense approval %s", current_user.id, approval_id)

        from core.services.attribution_service import AttributionService
        return {
            "id": approval.id,
            "expense_id": approval.expense_id,
            "approver_id": approval.approver_id,
            "approval_rule_id": approval.approval_rule_id,
            "status": approval.status,
            "rejection_reason": approval.rejection_reason,
            "notes": approval.notes,
            "submitted_at": approval.submitted_at,
            "decided_at": approval.decided_at,
            "approval_level": approval.approval_level,
            "is_current_level": approval.is_current_level,
            "created_at": approval.created_at,
            "updated_at": approval.updated_at,
            "approved_by_user_id": approval.approved_by_user_id,
            "approved_by_username": AttributionService.get_display_name(approval.approved_by) if approval.approved_by else None,
            "rejected_by_user_id": approval.rejected_by_user_id,
            "rejected_by_username": AttributionService.get_display_name(approval.rejected_by) if approval.rejected_by else None,
        }

    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except InsufficientApprovalPermissions as e:
        raise HTTPException(status_code=403, detail=str(e))
    except (InvalidApprovalState, ApprovalLevelMismatch) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ApprovalServiceError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error approving %s: %s", approval_id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/{approval_id}/reject", response_model=ExpenseApproval)
async def reject_expense(
    approval_id: int,
    decision_data: ExpenseApprovalDecision,
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
    db: Session = Depends(get_db),
):
    """Reject an expense."""
    try:
        require_non_viewer(current_user)

        if decision_data.status.value != "rejected":
            raise HTTPException(
                status_code=400,
                detail="Use the reject endpoint only for rejections. Use approve endpoint for approvals.",
            )

        if not decision_data.rejection_reason or not decision_data.rejection_reason.strip():
            raise HTTPException(status_code=400, detail="Rejection reason is required when rejecting an expense")

        approval = approval_service.reject_expense(
            approval_id=approval_id,
            approver_id=current_user.id,
            rejection_reason=decision_data.rejection_reason,
            notes=decision_data.notes,
        )

        from sqlalchemy.orm import joinedload
        from core.models.models_per_tenant import ExpenseApproval as ExpenseApprovalModel, Expense, Reminder, ReminderNotification, ReminderStatus

        db.refresh(approval)
        approval = (
            db.query(ExpenseApprovalModel)
            .options(joinedload(ExpenseApprovalModel.approved_by), joinedload(ExpenseApprovalModel.rejected_by))
            .filter(ExpenseApprovalModel.id == approval_id)
            .first()
        )

        try:
            notif = db.query(ReminderNotification).filter(
                ReminderNotification.user_id == approval.approver_id,
                ReminderNotification.notification_type == "expense_approval",
                ReminderNotification.is_read == False,
                ReminderNotification.subject.contains(f"#{approval.expense_id}"),
            ).first()
            if notif:
                notif.is_read = True
                db.add(notif)
        except Exception as e:
            logger.warning("Failed to mark notification as read for expense %s: %s", approval.expense_id, e)

        now = datetime.now(timezone.utc)
        expense = db.query(Expense).filter(Expense.id == approval.expense_id).first()

        if expense and expense.user_id:
            db.add(ReminderNotification(
                reminder_id=None,
                user_id=expense.user_id,
                notification_type="expense_rejected",
                channel="in_app",
                scheduled_for=now,
                subject=f"Expense Rejected #{approval.expense_id}",
                message=f"Your expense of ${expense.amount} was rejected by {current_user.email}. Reason: {decision_data.rejection_reason}",
                is_sent=True,
                sent_at=now,
            ))

        reminder = db.query(Reminder).filter(
            Reminder.assigned_to_id == approval.approver_id,
            Reminder.status == ReminderStatus.PENDING,
            text("extra_metadata::jsonb @> :metadata"),
        ).params(metadata=f'{{"approval_id": {approval_id}}}').first()
        if reminder:
            reminder.status = ReminderStatus.CANCELLED
            db.add(reminder)

        db.commit()

        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="expense_rejected",
            resource_type="expense_approval",
            resource_id=str(approval_id),
            details={
                "expense_id": approval.expense_id,
                "approval_level": approval.approval_level,
                "rejection_reason": decision_data.rejection_reason,
                "notes": decision_data.notes,
            },
        )

        logger.info("User %s rejected expense approval %s", current_user.id, approval_id)

        from core.services.attribution_service import AttributionService
        return {
            "id": approval.id,
            "expense_id": approval.expense_id,
            "approver_id": approval.approver_id,
            "approval_rule_id": approval.approval_rule_id,
            "status": approval.status,
            "rejection_reason": approval.rejection_reason,
            "notes": approval.notes,
            "submitted_at": approval.submitted_at,
            "decided_at": approval.decided_at,
            "approval_level": approval.approval_level,
            "is_current_level": approval.is_current_level,
            "created_at": approval.created_at,
            "updated_at": approval.updated_at,
            "approved_by_user_id": approval.approved_by_user_id,
            "approved_by_username": AttributionService.get_display_name(approval.approved_by) if approval.approved_by else None,
            "rejected_by_user_id": approval.rejected_by_user_id,
            "rejected_by_username": AttributionService.get_display_name(approval.rejected_by) if approval.rejected_by else None,
        }

    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except InsufficientApprovalPermissions as e:
        raise HTTPException(status_code=403, detail=str(e))
    except (InvalidApprovalState, ApprovalLevelMismatch) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ApprovalServiceError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error rejecting %s: %s", approval_id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/history/{expense_id}", response_model=ExpenseApprovalHistory)
async def get_approval_history(
    expense_id: int,
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
    db: Session = Depends(get_db),
    scope_user_id: Optional[int] = Depends(expense_scope),
):
    """Get complete approval history for an expense."""
    require_expenses_in_scope(db, [expense_id], scope_user_id)
    try:
        require_non_viewer(current_user)
        history = approval_service.get_approval_history(expense_id)
        logger.info("Retrieved approval history for expense %s by user %s", expense_id, current_user.id)
        return history
    except ValidationError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error retrieving approval history for expense %s: %s", expense_id, e)
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/expenses/{expense_id}/unsubmit", response_model=dict)
async def unsubmit_expense_approval(
    expense_id: int,
    current_user: MasterUser = Depends(get_current_user),
    approval_service=Depends(get_approval_service),
    db: Session = Depends(get_db),
):
    """Unsubmit an expense approval request, reverting status and cancelling pending approvals."""
    try:
        require_non_viewer(current_user)

        success = approval_service.unsubmit_expense_approval(
            expense_id=expense_id,
            submitter_id=current_user.id,
            is_admin=is_admin(current_user) or bool(getattr(current_user, "is_superuser", False)),
        )

        log_audit_event(
            db=db,
            user_id=current_user.id,
            user_email=current_user.email,
            action="expense_approval_unsubmitted",
            resource_type="expense",
            resource_id=str(expense_id),
            details={"expense_id": expense_id},
        )

        logger.info("User %s unsubmitted expense %s", current_user.id, expense_id)
        return {"message": "Expense approval request unsubmitted successfully", "success": success}

    except InvalidApprovalState as e:
        raise HTTPException(status_code=400, detail=str(e))
    except InsufficientApprovalPermissions:
        raise HTTPException(status_code=403, detail="Only the expense's owner or an admin can withdraw it from approval")
    except ValidationError:
        raise HTTPException(status_code=404, detail="Expense not found")
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error unsubmitting expense %s: %s", expense_id, e)
        raise HTTPException(status_code=500, detail="Internal server error")
