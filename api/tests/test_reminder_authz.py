"""Reminder endpoints: viewers are read-only, notification visibility, bulk update rules."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.models.database import set_tenant_context
from core.models.models_per_tenant import (
    RecurrencePattern,
    Reminder,
    ReminderNotification,
    ReminderPriority,
    ReminderStatus,
)
from core.routers import reminders as rr
from core.schemas.reminders import BulkReminderUpdate, ReminderUpdate


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")  # test DB has no tenant keys
    set_tenant_context(1)
    monkeypatch.setattr(rr, "log_audit_event", lambda **k: None)


@pytest.fixture(autouse=True)
def _clean(db_session):
    yield
    db_session.rollback()
    db_session.query(ReminderNotification).delete()
    db_session.query(Reminder).delete()
    db_session.commit()


def actor(user, role):
    return SimpleNamespace(
        id=user.id, email=f"user{user.id}@example.com", role=role, is_superuser=False
    )


@pytest.fixture
def owner(create_test_user):
    return create_test_user(email="owner@example.com")


@pytest.fixture
def member(create_test_user):
    return create_test_user(email="member@example.com", role="user")


def make(db, creator, assignee=None, **kw):
    r = Reminder(
        title=kw.pop("title", "Pay rent"),
        due_date=datetime.now(timezone.utc) + timedelta(days=1),
        recurrence_pattern=RecurrencePattern.NONE,
        priority=kw.pop("priority", ReminderPriority.LOW),
        status=ReminderStatus.PENDING,
        created_by_id=creator.id,
        assigned_to_id=(assignee or creator).id,
        **kw,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


# ── viewers are read-only ───────────────────────────────────────────────────


def test_viewers_cannot_modify_reminders(db_session, owner):
    viewer = actor(owner, "viewer")
    calls = [
        lambda: rr.create_reminder(SimpleNamespace(), db=db_session, current_user=viewer),
        lambda: rr.update_reminder(1, SimpleNamespace(), db=db_session, current_user=viewer),
        lambda: rr.update_reminder_status(1, SimpleNamespace(), db=db_session, current_user=viewer),
        lambda: rr.unsnooze_reminder(1, db=db_session, current_user=viewer),
        lambda: rr.delete_reminder(1, db=db_session, current_user=viewer),
        lambda: rr.bulk_delete_reminders([1], db=db_session, current_user=viewer),
        lambda: rr.bulk_update_reminders(SimpleNamespace(), db=db_session, current_user=viewer),
        lambda: rr.reorder_reminders(SimpleNamespace(), db=db_session, current_user=viewer),
        lambda: rr.toggle_reminder_pin(1, db=db_session, current_user=viewer),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403


# ── notifications of a reminder ─────────────────────────────────────────────


def _notify(db, reminder, user):
    n = ReminderNotification(
        reminder_id=reminder.id,
        user_id=user.id,
        notification_type="due",
        channel="in_app",
        scheduled_for=datetime.now(timezone.utc),
        subject=f"for {user.id}",
        message="m",
    )
    db.add(n)
    db.commit()


def test_member_cannot_read_notifications_of_an_admin_only_reminder(db_session, owner, member):
    secret = make(db_session, owner, owner, tags=["admin"], title="Join request")
    _notify(db_session, secret, owner)
    with pytest.raises(HTTPException) as exc:
        rr.get_reminder_notifications(secret.id, db=db_session, current_user=actor(member, "user"))
    assert exc.value.status_code == 403
    # an admin still can
    got = rr.get_reminder_notifications(secret.id, db=db_session, current_user=actor(owner, "admin"))
    assert len(got) == 1


def test_member_only_sees_their_own_notifications(db_session, owner, member):
    r = make(db_session, owner, member)
    _notify(db_session, r, owner)
    _notify(db_session, r, member)
    got = rr.get_reminder_notifications(r.id, db=db_session, current_user=actor(member, "user"))
    assert [n.user_id for n in got] == [member.id]
    all_rows = rr.get_reminder_notifications(r.id, db=db_session, current_user=actor(owner, "admin"))
    assert len(all_rows) == 2


# ── bulk update ─────────────────────────────────────────────────────────────


def test_bulk_update_rejects_unknown_assignee_without_touching_anything(db_session, owner):
    r = make(db_session, owner, priority=ReminderPriority.LOW)
    with pytest.raises(HTTPException) as exc:
        rr.bulk_update_reminders(
            BulkReminderUpdate(
                reminder_ids=[r.id], priority=ReminderPriority.HIGH, assigned_to_id=999999
            ),
            db=db_session,
            current_user=actor(owner, "admin"),
        )
    assert exc.value.status_code == 404
    db_session.refresh(r)
    assert r.priority == ReminderPriority.LOW


def test_assignee_cannot_edit_fields_in_bulk_but_can_complete(db_session, owner, member):
    r = make(db_session, owner, member, priority=ReminderPriority.LOW)
    user = actor(member, "user")

    res = rr.bulk_update_reminders(
        BulkReminderUpdate(reminder_ids=[r.id], priority=ReminderPriority.HIGH),
        db=db_session, current_user=user,
    )
    assert (res.updated_count, res.failed_count) == (0, 1)
    db_session.refresh(r)
    assert r.priority == ReminderPriority.LOW  # unchanged, like the single PUT

    res = rr.bulk_update_reminders(
        BulkReminderUpdate(reminder_ids=[r.id], status=ReminderStatus.COMPLETED),
        db=db_session, current_user=user,
    )
    assert (res.updated_count, res.failed_count) == (1, 0)
    db_session.refresh(r)
    assert r.status == ReminderStatus.COMPLETED and r.completed_by_id == member.id


def test_clearing_the_assignee_is_a_client_error(db_session, owner):
    r = make(db_session, owner)
    with pytest.raises(HTTPException) as exc:
        rr.update_reminder(
            r.id, ReminderUpdate(assigned_to_id=None), db=db_session,
            current_user=actor(owner, "admin"),
        )
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        rr.bulk_update_reminders(
            BulkReminderUpdate(reminder_ids=[r.id], assigned_to_id=None),
            db=db_session, current_user=actor(owner, "admin"),
        )
    assert exc.value.status_code == 422
