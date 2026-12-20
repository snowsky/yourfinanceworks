"""Approval preferences can't be set to something that would silence approvals."""
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from core.routers import notifications as router


def _call(preferences):
    row = SimpleNamespace(
        id=1, email="user@example.com",
        approval_notification_frequency="immediate",
        approval_reminder_frequency="daily",
        approval_notification_channels=["email"],
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = row  # the user and their settings row
    router.log_audit_event = MagicMock()
    result = asyncio.run(
        router.update_approval_notification_preferences(preferences, db=db, current_user=SimpleNamespace(id=1))
    )
    return row, result


def test_a_daily_digest_is_refused_because_nothing_sends_it():
    with pytest.raises(HTTPException) as err:
        _call({"approval_notification_frequency": "daily_digest"})
    assert err.value.status_code == 400
    assert "not available yet" in err.value.detail


def test_an_in_app_only_channel_is_refused_because_nothing_delivers_it():
    with pytest.raises(HTTPException) as err:
        _call({"approval_notification_channels": ["in_app"]})
    assert err.value.status_code == 400
    assert "Email must stay enabled" in err.value.detail


def test_immediate_delivery_by_email_is_accepted():
    row, result = _call({
        "approval_notification_frequency": "immediate",
        "approval_notification_channels": ["email"],
    })
    assert row.approval_notification_frequency == "immediate"
    assert row.approval_notification_channels == ["email"]
    assert "updated" in result["message"]


def test_email_plus_in_app_is_accepted_because_email_still_delivers():
    row, _ = _call({"approval_notification_channels": ["email", "in_app"]})
    assert row.approval_notification_channels == ["email", "in_app"]


def test_unknown_values_still_get_their_own_error():
    with pytest.raises(HTTPException) as err:
        _call({"approval_notification_frequency": "hourly"})
    assert "Invalid approval_notification_frequency" in err.value.detail
    with pytest.raises(HTTPException) as err:
        _call({"approval_notification_channels": []})
    assert "non-empty list" in err.value.detail


def test_the_supported_values_are_exactly_what_is_delivered_today():
    assert router.SUPPORTED_APPROVAL_FREQUENCIES == ["immediate"]
    assert router.REQUIRED_APPROVAL_CHANNEL == "email"
