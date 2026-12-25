"""Approval channel/frequency preferences apply to approval events only."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.services.notification_service import APPROVAL_EVENT_TYPES, NotificationService


def _service(**settings):
    defaults = dict(
        approval_notification_channels=["email"],
        approval_notification_frequency="immediate",
        expense_created=True,
        expense_updated=True,
        expense_imported=True,
        expense_submitted_for_approval=True,
        expense_fully_approved=True,
        expense_rejected=True,
        approval_reminder=True,
        invoice_submitted_for_approval=True,
        invoice_fully_approved=True,
        invoice_rejected=True,
        invoice_created=True,
    )
    defaults.update(settings)
    svc = NotificationService(Mock(), Mock())
    svc.get_user_notification_settings = lambda user_id: SimpleNamespace(**defaults)
    return svc


ORDINARY_EXPENSE_EVENTS = ["expense_created", "expense_updated", "expense_imported"]
APPROVAL_EXPENSE_EVENTS = ["expense_submitted_for_approval", "expense_fully_approved", "expense_rejected"]
APPROVAL_INVOICE_EVENTS = ["invoice_submitted_for_approval", "invoice_fully_approved", "invoice_rejected"]


@pytest.mark.parametrize("event", ORDINARY_EXPENSE_EVENTS)
def test_ordinary_expense_emails_ignore_an_in_app_only_approval_channel(event):
    svc = _service(approval_notification_channels=["in_app"])
    assert svc.should_send_notification(1, event, "email") is True


@pytest.mark.parametrize("event", ORDINARY_EXPENSE_EVENTS)
def test_ordinary_expense_emails_ignore_digest_mode(event):
    svc = _service(approval_notification_frequency="daily_digest")
    assert svc.should_send_notification(1, event, "email") is True


@pytest.mark.parametrize("event", APPROVAL_EXPENSE_EVENTS + APPROVAL_INVOICE_EVENTS + ["approval_reminder"])
def test_approval_events_still_follow_the_channel_preference(event):
    svc = _service(approval_notification_channels=["in_app"])
    assert svc.should_send_notification(1, event, "email") is False
    assert svc.should_send_notification(1, event, "in_app") is True


@pytest.mark.parametrize("event", APPROVAL_EXPENSE_EVENTS + APPROVAL_INVOICE_EVENTS)
def test_approval_events_are_held_back_in_digest_mode(event):
    svc = _service(approval_notification_frequency="daily_digest")
    assert svc.should_send_notification(1, event, "email") is False


def test_a_switched_off_toggle_still_wins_for_every_event():
    svc = _service(expense_created=False, expense_fully_approved=False)
    assert svc.should_send_notification(1, "expense_created", "email") is False
    assert svc.should_send_notification(1, "expense_fully_approved", "email") is False


def test_ordinary_invoice_emails_ignore_the_approval_preferences():
    svc = _service(approval_notification_channels=["in_app"], approval_notification_frequency="daily_digest")
    assert svc.should_send_notification(1, "invoice_created", "email") is True


def test_every_approval_event_has_a_settings_column():
    from core.models import EmailNotificationSettings

    columns = set(EmailNotificationSettings.__table__.columns.keys())
    missing = {e for e in APPROVAL_EVENT_TYPES if e not in columns} - {"approval_daily_digest"}
    assert not missing, f"approval events without a settings toggle: {missing}"
