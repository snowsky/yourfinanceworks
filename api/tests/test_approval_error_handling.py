"""
Tests for approval workflow error handling and validation

This test suite covers comprehensive error handling scenarios for the approval workflow,
including validation errors, permission errors, and retry logic.
"""
import pytest
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock

from core.exceptions.approval_exceptions import (
    ApprovalNotFoundException, ExpenseNotFoundException, ExpenseValidationError, ValidationError,
)
from commercial.workflows.approvals.services.approval_validation_service import ApprovalValidationService
from commercial.workflows.approvals.services.approval_notification_retry_service import ApprovalNotificationRetryService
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


class TestApprovalNotificationRetryService:
    """Test approval notification retry service"""
    
    @pytest.fixture
    def mock_notification_service(self):
        return Mock()
    
    @pytest.fixture(autouse=True)
    def _approval(self, pending_approval):
        """Delivery looks the approval up again, so it has to exist."""
        assert pending_approval.id == 1

    @pytest.fixture
    def retry_service(self, db_session, mock_notification_service):
        return ApprovalNotificationRetryService(db_session, mock_notification_service)
    
    def test_schedule_notification_retry(self, retry_service):
        """Test scheduling notification retry"""
        notification_id = retry_service.schedule_notification_retry(
            notification_type="expense_submitted_for_approval",
            recipient_id=1,
            approval_id=1,
            payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
            error_message="SMTP connection failed"
        )
        
        assert notification_id is not None
        assert notification_id in retry_service.retry_records
        
        record = retry_service.retry_records[notification_id]
        assert record.notification_type == "expense_submitted_for_approval"
        assert record.recipient_id == 1
        assert record.approval_id == 1
        assert record.retry_count == 0
        assert record.last_error == "SMTP connection failed"
    
    def test_process_retry_queue_success(self, retry_service, mock_notification_service):
        """Test successful retry processing"""
        # Schedule a retry
        notification_id = retry_service.schedule_notification_retry(
            notification_type="expense_submitted_for_approval",
            recipient_id=1,
            approval_id=1,
            payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
            error_message="Initial failure"
        )
        
        # Set next retry time to now so it's ready for processing
        retry_service.retry_records[notification_id].next_retry_at = datetime.now(timezone.utc)
        
        # Mock successful notification delivery
        mock_notification_service.send_operation_notification.return_value = True
        
        # Process retry queue
        stats = retry_service.process_retry_queue()
        
        assert stats["processed_count"] == 1
        assert stats["success_count"] == 1
        assert stats["failed_count"] == 0
        assert notification_id not in retry_service.retry_records
    
    def test_process_retry_queue_failure_with_retries_remaining(self, retry_service, mock_notification_service):
        """Test retry processing with failure but retries remaining"""
        # Schedule a retry
        notification_id = retry_service.schedule_notification_retry(
            notification_type="expense_submitted_for_approval",
            recipient_id=1,
            approval_id=1,
            payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
            error_message="Initial failure"
        )
        
        # Set next retry time to now
        retry_service.retry_records[notification_id].next_retry_at = datetime.now(timezone.utc)
        
        # Mock failed notification delivery
        mock_notification_service.send_operation_notification.return_value = False
        
        # Process retry queue
        stats = retry_service.process_retry_queue()
        
        assert stats["processed_count"] == 1
        assert stats["success_count"] == 0
        assert stats["failed_count"] == 1
        
        mock_notification_service.send_operation_notification.assert_called_once()

        # Record should still exist with incremented retry count
        assert notification_id in retry_service.retry_records
        record = retry_service.retry_records[notification_id]
        assert record.retry_count == 1
        assert not record.is_dead_letter
    
    def test_process_retry_queue_dead_letter(self, retry_service, mock_notification_service):
        """Test retry processing that results in dead letter"""
        # Schedule a retry with max retries already reached
        notification_id = retry_service.schedule_notification_retry(
            notification_type="expense_submitted_for_approval",
            recipient_id=1,
            approval_id=1,
            payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
            error_message="Initial failure",
            retry_count=4  # One less than max_retries (5)
        )
        
        # Set next retry time to now
        retry_service.retry_records[notification_id].next_retry_at = datetime.now(timezone.utc)
        
        # Mock failed notification delivery
        mock_notification_service.send_operation_notification.return_value = False
        
        # Process retry queue
        stats = retry_service.process_retry_queue()
        
        assert stats["processed_count"] == 1
        assert stats["failed_count"] == 1
        assert stats["dead_letter_count"] == 1
        
        # Record should be marked as dead letter
        record = retry_service.retry_records[notification_id]
        assert record.is_dead_letter
        assert record.retry_count == 5
    
    def test_circuit_breaker_functionality(self, retry_service, mock_notification_service):
        """Test circuit breaker prevents retries after repeated failures"""
        user_id = 1
        
        # Simulate multiple failures to trigger circuit breaker
        for i in range(6):  # More than circuit_breaker_threshold (5)
            retry_service.circuit_breaker_failures[user_id] = i + 1
        
        # Schedule a retry
        notification_id = retry_service.schedule_notification_retry(
            notification_type="expense_submitted_for_approval",
            recipient_id=user_id,
            approval_id=1,
            payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
            error_message="Initial failure"
        )
        
        # Set next retry time to now
        retry_service.retry_records[notification_id].next_retry_at = datetime.now(timezone.utc)
        
        # Process retry queue
        stats = retry_service.process_retry_queue()
        
        # Should be skipped due to circuit breaker
        assert stats["processed_count"] == 1
        assert stats["success_count"] == 0
        assert stats["failed_count"] == 0
        
        # Next retry time should be pushed forward
        record = retry_service.retry_records[notification_id]
        assert record.next_retry_at > datetime.now(timezone.utc) + timedelta(minutes=30)
    
    def test_cancel_notification_retries(self, retry_service):
        """Test cancelling notification retries for an approval"""
        approval_id = 1
        
        # Schedule multiple retries for the same approval
        notification_ids = []
        for i in range(3):
            notification_id = retry_service.schedule_notification_retry(
                notification_type="expense_submitted_for_approval",
                recipient_id=i + 1,
                approval_id=approval_id,
                payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
                error_message="Test failure"
            )
            notification_ids.append(notification_id)
        
        # Cancel retries for the approval
        cancelled_count = retry_service.cancel_notification_retries(approval_id)
        
        assert cancelled_count == 3
        
        # All notifications should be removed
        for notification_id in notification_ids:
            assert notification_id not in retry_service.retry_records
    
    def test_get_retry_statistics(self, retry_service):
        """Test getting retry statistics"""
        # Schedule some retries
        retry_service.schedule_notification_retry(
            notification_type="expense_submitted_for_approval",
            recipient_id=1,
            approval_id=1,
            payload={"expense_id": 1, "amount": "USD 100.00", "category": "office_supplies"},
            error_message="Test failure"
        )
        
        retry_service.schedule_notification_retry(
            notification_type="expense_approved",
            recipient_id=2,
            approval_id=2,
            payload={"expense_id": 2, "amount": "USD 200.00", "category": "travel"},
            error_message="Test failure"
        )
        
        # Mark one as dead letter
        notification_id = list(retry_service.retry_records.keys())[0]
        retry_service.retry_records[notification_id].is_dead_letter = True
        
        stats = retry_service.get_retry_statistics()
        
        assert stats["total_records"] == 2
        assert stats["pending_retries"] == 1
        assert stats["dead_letters"] == 1
        assert "expense_submitted_for_approval" in stats["notification_types"]
        assert "expense_approved" in stats["notification_types"]


class TestApprovalServiceErrorHandling:
    """Test approval service error handling"""

    def test_a_failed_notification_is_queued_for_retry(self, db_session, user, make_expense):
        approver = User(id=2, email="approver@example.com", hashed_password="x", role="user", is_active=True)
        db_session.add(approver)
        db_session.commit()
        notifications = Mock()
        notifications.send_operation_notification.side_effect = Exception("SMTP server unavailable")
        service = ApprovalService(db_session, notifications)

        approvals = service.submit_for_approval(make_expense().id, user.id, approver.id)

        assert [a.status for a in approvals] == [ApprovalStatus.PENDING]
        records = list(service.retry_service.retry_records.values())
        assert [(r.recipient_id, r.approval_id) for r in records] == [(approver.id, approvals[0].id)]
