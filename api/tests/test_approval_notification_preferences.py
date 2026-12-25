"""Approval notification preferences: reading, saving and the test digest.

What each preference may be set to is covered in test_approval_preferences_guard.py,
and which events they apply to in test_notification_preference_scope.py.
"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.models import EmailNotificationSettings, User
from core.models.database import get_db
from core.routers import notifications
from core.routers.auth import get_current_user
from core.services.notification_service import NotificationService

PREFERENCES = "/notifications/approval-preferences"


@pytest.fixture
def user(db_session):
    row = User(email="user@example.com", hashed_password="x", role="admin", is_active=True)
    db_session.add(row)
    db_session.commit()
    return row


@pytest.fixture
def client(db_session, user, monkeypatch):
    monkeypatch.setattr(notifications, "log_audit_event", Mock())
    app = FastAPI()
    app.include_router(notifications.router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: user
    client = TestClient(app)
    client.sign_in_as = lambda who: app.dependency_overrides.update({get_current_user: lambda: who})
    return client


def test_first_read_creates_the_defaults(client, db_session, user):
    response = client.get(PREFERENCES)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["approval_notification_frequency"] == "immediate"
    assert data["approval_reminder_frequency"] == "daily"
    assert data["approval_notification_channels"] == ["email"]
    assert db_session.query(EmailNotificationSettings).filter_by(user_id=user.id).count() == 1


def test_saved_preferences_are_read_back(client):
    saved = client.put(PREFERENCES, json={
        "approval_reminder_frequency": "weekly",
        "approval_notification_channels": ["email", "in_app"],
        "approval_events": {"expense_rejected": False},
    })
    assert saved.status_code == 200, saved.text

    data = client.get(PREFERENCES).json()

    assert data["approval_reminder_frequency"] == "weekly"
    assert data["approval_notification_channels"] == ["email", "in_app"]
    assert data["approval_events"]["expense_rejected"] is False


@pytest.mark.parametrize("change,reason", [
    ({"approval_reminder_frequency": "hourly"}, "approval_reminder_frequency"),
    ({"approval_notification_channels": ["email", "pigeon"]}, "Invalid channel"),
])
def test_an_unknown_choice_is_refused(client, change, reason):
    response = client.put(PREFERENCES, json=change)

    assert response.status_code == 400
    assert reason in response.json()["detail"]


def test_someone_outside_the_organization_is_not_found(client):
    client.sign_in_as(SimpleNamespace(id=999, email="nobody@example.com", role="admin"))

    assert client.get(PREFERENCES).status_code == 404
    assert client.put(PREFERENCES, json={}).status_code == 404


def test_the_test_digest_needs_email_set_up(client):
    response = client.post("/notifications/send-digest")

    assert response.status_code == 400
    assert "Email service not configured" in response.json()["detail"]


@pytest.mark.parametrize("frequency,sent", [("daily_digest", 1), ("immediate", 0)])
def test_the_digest_goes_only_to_people_who_chose_it(db_session, user, frequency, sent):
    db_session.add(EmailNotificationSettings(
        user_id=user.id, approval_notification_frequency=frequency, approval_notification_channels=["email"],
    ))
    db_session.commit()
    email = Mock()
    email.send_email.return_value = True

    ok = NotificationService(db_session, email).send_approval_daily_digest(user.id, {
        "total_events": 1, "pending_count": 1, "approved_count": 0, "rejected_count": 0,
        "pending_approvals": [{"expense_id": "123", "category": "Travel", "amount": "250.00",
                               "submitted_at": "2026-01-04 10:00"}],
    })

    assert ok is True
    assert email.send_email.call_count == sent
