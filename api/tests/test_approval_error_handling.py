"""
Tests for approval workflow error handling and validation

This test suite covers comprehensive error handling scenarios for the approval workflow,
including validation errors, permission errors and notification failures.
"""
import pytest
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock

from core.exceptions.approval_exceptions import (
    ApprovalNotFoundException, ExpenseNotFoundException, ExpenseValidationError, ValidationError,
)
from commercial.workflows.approvals.services.approval_validation_service import ApprovalValidationService
from commercial.workflows.approvals.services.approval_service import ApprovalService
from core.models.models_per_tenant import Expense, User, ExpenseApproval
from core.schemas.approval import ApprovalStatus


@pytest.fixture
def user(db_session):
    row = User(id=1, email="test@example.com", hashed_password="x", role="user", is_active=True)
    db_session.add(row)
    db_session.commit()
    return row


@pytest.fixture
def make_expense(db_session, user):
    def make(**overrides):
        data = dict(id=1, amount=100.0, currency="USD", category="office_supplies",
                    expense_date=datetime.now(timezone.utc), status="draft", user_id=user.id)
        data.update(overrides)
        row = Expense(**data)
        db_session.add(row)
        db_session.commit()
        return row
    return make


@pytest.fixture
def pending_approval(db_session, user, make_expense):
    row = ExpenseApproval(
        id=1, expense_id=make_expense().id, approver_id=user.id, status=ApprovalStatus.PENDING,
        approval_level=1, is_current_level=True, submitted_at=datetime.now(timezone.utc),
    )
    db_session.add(row)
    db_session.commit()
    return row


class TestApprovalValidationService:
    """Test approval validation service error handling"""

    @pytest.fixture
    def validation_service(self, db_session):
        return ApprovalValidationService(db_session)

    @pytest.mark.parametrize("fields,missing,message", [
        ({"amount": None}, "amount", "Amount must be greater than 0"),
        ({"amount": -50.0}, "amount", "Amount must be greater than 0"),
        ({"category": ""}, "category", "Category is required"),
        ({"category": "travel", "vendor": ""}, "vendor", "Vendor is required for travel expenses"),
        ({"currency": "INVALID"}, None, "Invalid currency code: INVALID"),
        ({"expense_date": datetime.now(timezone.utc) + timedelta(days=2)}, None,
         "Expense date cannot be in the future"),
    ])
    def test_an_invalid_expense_names_the_problem(self, validation_service, make_expense, fields, missing, message):
        make_expense(**fields)

        with pytest.raises(ExpenseValidationError) as exc_info:
            validation_service.validate_expense_for_approval(1)

        error = exc_info.value
        assert error.error_code == "EXPENSE_VALIDATION_ERROR"
        assert error.details["missing_fields"] == ([missing] if missing else [])
        assert error.details["validation_errors"] == [message]

    def test_every_problem_is_reported_at_once(self, validation_service, make_expense):
        make_expense(amount=None, category="")

        with pytest.raises(ExpenseValidationError) as exc_info:
            validation_service.validate_expense_for_approval(1)

        assert exc_info.value.details["missing_fields"] == ["amount", "category"]

    def test_validate_approval_submission_expense_not_found(self, validation_service):
        with pytest.raises(ExpenseNotFoundException) as exc_info:
            validation_service.validate_approval_submission(999, 1)

        assert exc_info.value.error_code == "EXPENSE_NOT_FOUND"
        assert exc_info.value.details["expense_id"] == 999

    def test_validate_approval_submission_submitter_not_found(self, validation_service, make_expense):
        with pytest.raises(ValidationError) as exc_info:
            validation_service.validate_approval_submission(make_expense().id, 999)

        assert exc_info.value.details["field"] == "submitter_id"
        assert "not found" in exc_info.value.details["reason"]

    @pytest.mark.parametrize("status,field,reason", [
        ("invalid_status", "decision_status", "must be 'approved' or 'rejected'"),
        ("rejected", "rejection_reason", "required when rejecting"),
    ])
    def test_an_invalid_decision_names_the_problem(self, validation_service, pending_approval, status, field, reason):
        with pytest.raises(ValidationError) as exc_info:
            validation_service.validate_approval_decision(1, 1, status, rejection_reason="")

        assert exc_info.value.details["field"] == field
        assert reason in exc_info.value.details["reason"]

    def test_a_decision_on_an_unknown_approval_is_refused(self, validation_service):
        with pytest.raises(ApprovalNotFoundException):
            validation_service.validate_approval_decision(999, 1, "approved")


class TestApprovalServiceErrorHandling:
    """Test approval service error handling"""

    def test_a_failed_notification_does_not_undo_the_submission(self, db_session, user, make_expense):
        approver = User(id=2, email="approver@example.com", hashed_password="x", role="user", is_active=True)
        db_session.add(approver)
        db_session.commit()
        notifications = Mock()
        notifications.send_operation_notification.side_effect = Exception("SMTP server unavailable")
        service = ApprovalService(db_session, notifications)

        approvals = service.submit_for_approval(make_expense().id, user.id, approver.id)

        assert [a.status for a in approvals] == [ApprovalStatus.PENDING]
        notifications.send_operation_notification.assert_called_once()
