"""Reminder scheduler: no re-spawn of completed recurring reminders, one
notification per kind per day, failed sends back off, recurrence math, and an
idempotent completion endpoint."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.models.models_per_tenant import (
    RecurrencePattern,
    Reminder,
    ReminderNotification,
    ReminderPriority,
    ReminderStatus,
)
from core.models.database import set_tenant_context
from core.routers import reminders as reminders_router
from core.schemas.reminders import BulkReminderUpdate, ReminderStatusUpdate
from core.services.reminder_scheduler import ReminderScheduler
from core.utils.recurrence import calculate_next_due_date


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    # The test database has no tenant key material; store encrypted columns
    # (User.email) in plain text.
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    set_tenant_context(1)


@pytest.fixture(autouse=True)
def _clean_reminders(db_session):
    # conftest's teardown deletes users before reminders (FK violation), so
    # remove our rows first; this fixture is torn down before db_session.
    yield
    db_session.rollback()
    db_session.query(ReminderNotification).delete()
    db_session.query(Reminder).delete()
    db_session.commit()


@pytest.fixture
def test_user(create_test_user):
    return create_test_user(email="scheduler-user@example.com")


def dt(y, m, d, h=9):
    return datetime(y, m, d, h, 0, tzinfo=timezone.utc)


# ── recurrence arithmetic (pure) ────────────────────────────────────────────


def test_recurrence_is_calendar_aware():
    P = RecurrencePattern
    assert calculate_next_due_date(dt(2026, 1, 31), P.MONTHLY, 1) == dt(2026, 2, 28)
    assert calculate_next_due_date(dt(2028, 1, 31), P.MONTHLY, 1) == dt(2028, 2, 29)
    # December used to ignore the interval and always land in January
    assert calculate_next_due_date(dt(2026, 12, 15), P.MONTHLY, 3) == dt(2027, 3, 15)
    # more than 12 months used to raise and fall back to +30*n days
    assert calculate_next_due_date(dt(2026, 3, 10), P.MONTHLY, 14) == dt(2027, 5, 10)
    assert calculate_next_due_date(dt(2028, 2, 29), P.YEARLY, 1) == dt(2029, 2, 28)
    assert calculate_next_due_date(dt(2026, 6, 1), P.YEARLY, 2) == dt(2028, 6, 1)
    assert calculate_next_due_date(dt(2026, 6, 1), P.WEEKLY, 2) == dt(2026, 6, 15)
    assert calculate_next_due_date(dt(2026, 6, 1), P.DAILY, 0) == dt(2026, 6, 2)  # 0 -> 1
    assert calculate_next_due_date(dt(2026, 6, 1), P.NONE, 1) is None


def test_scheduler_and_router_share_one_implementation():
    assert reminders_router.calculate_next_due_date is calculate_next_due_date


# ── scheduler behaviour ─────────────────────────────────────────────────────


class _FakeNotifier:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def send_operation_notification(self, **kwargs):
        self.calls.append(kwargs["event_type"])
        return self.ok


def _scheduler(db, ok=True):
    sched = ReminderScheduler(db)
    sched.notification_service = _FakeNotifier(ok)
    return sched


def _reminder(db, user, **kw):
    defaults = dict(
        title="Pay rent",
        due_date=datetime.now(timezone.utc) - timedelta(days=1),
        recurrence_pattern=RecurrencePattern.NONE,
        priority=ReminderPriority.MEDIUM,
        status=ReminderStatus.PENDING,
        created_by_id=user.id,
        assigned_to_id=user.id,
    )
    defaults.update(kw)
    r = Reminder(**defaults)
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def test_completed_recurring_reminder_is_not_respawned_by_the_scheduler(db_session, test_user):
    now = datetime.now(timezone.utc)
    _reminder(
        db_session, test_user,
        status=ReminderStatus.COMPLETED,
        recurrence_pattern=RecurrencePattern.WEEKLY,
        recurrence_interval=1,
        due_date=now - timedelta(days=7),
        next_due_date=now + timedelta(days=1),
    )
    sched = _scheduler(db_session)
    for _ in range(3):
        sched.process_due_reminders()
    assert db_session.query(Reminder).count() == 1


def test_overdue_notification_is_sent_once_per_day(db_session, test_user):
    r = _reminder(db_session, test_user)  # due yesterday -> "overdue"
    sched = _scheduler(db_session)
    for _ in range(4):
        sched.process_due_reminders()
    rows = db_session.query(ReminderNotification).filter_by(reminder_id=r.id).all()
    assert [n.notification_type for n in rows] == ["overdue"]
    assert sched.notification_service.calls == ["reminder_overdue"]


def test_overdue_notification_repeats_the_next_day(db_session, test_user):
    r = _reminder(db_session, test_user)
    sched = _scheduler(db_session)
    sched.process_due_reminders()
    first = db_session.query(ReminderNotification).filter_by(reminder_id=r.id).one()
    first.sent_at = datetime.now(timezone.utc) - timedelta(hours=25)
    db_session.commit()
    sched.process_due_reminders()
    assert db_session.query(ReminderNotification).filter_by(reminder_id=r.id).count() == 2


def test_due_today_and_overdue_are_tracked_separately(db_session, test_user):
    now = datetime.now(timezone.utc)
    due_today = _reminder(db_session, test_user, title="today",
                          due_date=now - timedelta(minutes=1))
    sched = _scheduler(db_session)
    sched.process_due_reminders()
    sched.process_due_reminders()
    kinds = [
        n.notification_type
        for n in db_session.query(ReminderNotification).filter_by(reminder_id=due_today.id)
    ]
    if now.hour == 0 and now.minute == 0:  # due_date fell on yesterday's date
        pytest.skip("midnight edge")
    assert kinds == ["due"]


def test_failed_send_backs_off_instead_of_retrying_every_tick(db_session, test_user):
    r = _reminder(db_session, test_user)
    sched = _scheduler(db_session, ok=False)
    for _ in range(3):
        sched.process_due_reminders()
    assert db_session.query(ReminderNotification).filter_by(reminder_id=r.id).count() == 1
    assert len(sched.notification_service.calls) == 1
    # after the backoff window a retry is allowed
    row = db_session.query(ReminderNotification).filter_by(reminder_id=r.id).one()
    row.last_attempt_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.commit()
    sched.process_due_reminders()
    assert len(sched.notification_service.calls) == 2


def test_failed_sends_are_capped_per_day(db_session, test_user):
    r = _reminder(db_session, test_user)
    sched = _scheduler(db_session, ok=False)
    for _ in range(8):
        sched.process_due_reminders()
        # make the hourly backoff pass between ticks, but stay inside 24h
        db_session.query(ReminderNotification).update(
            {"last_attempt_at": datetime.now(timezone.utc) - timedelta(hours=2)}
        )
        db_session.commit()
    assert db_session.query(ReminderNotification).filter_by(reminder_id=r.id).count() == 3


# ── completing twice ────────────────────────────────────────────────────────


def test_completing_a_recurring_reminder_twice_creates_one_next_instance(
    db_session, test_user, monkeypatch
):
    monkeypatch.setattr(reminders_router, "log_audit_event", lambda **k: None)
    now = datetime.now(timezone.utc)
    r = _reminder(
        db_session, test_user,
        recurrence_pattern=RecurrencePattern.WEEKLY,
        recurrence_interval=1,
        due_date=now,
        next_due_date=now + timedelta(days=7),
    )
    user = SimpleNamespace(id=test_user.id, email="u@example.com", role="user", is_superuser=False)

    def complete(notes):
        return reminders_router.update_reminder_status(
            r.id,
            ReminderStatusUpdate(status=ReminderStatus.COMPLETED, completion_notes=notes),
            db=db_session,
            current_user=user,
        )

    complete("first")
    complete("second")
    complete("third")

    assert db_session.query(Reminder).count() == 2  # original + exactly one next
    db_session.refresh(r)
    assert r.completion_notes == "first"  # not overwritten by the repeats


def test_bulk_completion_of_a_recurring_reminder_creates_its_next_instance(
    db_session, test_user, monkeypatch
):
    monkeypatch.setattr(reminders_router, "log_audit_event", lambda **k: None)
    now = datetime.now(timezone.utc)
    r = _reminder(
        db_session, test_user,
        recurrence_pattern=RecurrencePattern.WEEKLY,
        recurrence_interval=1,
        due_date=now,
        next_due_date=now + timedelta(days=7),
    )
    user = SimpleNamespace(id=test_user.id, email="u@example.com", role="user", is_superuser=False)
    payload = BulkReminderUpdate(reminder_ids=[r.id], status=ReminderStatus.COMPLETED)

    for _ in range(2):  # a repeat must not add a second successor
        reminders_router.bulk_update_reminders(payload, db=db_session, current_user=user)

    rows = db_session.query(Reminder).order_by(Reminder.id).all()
    assert len(rows) == 2
    assert rows[0].status == ReminderStatus.COMPLETED and rows[0].completed_by_id == test_user.id
    assert rows[1].status == ReminderStatus.PENDING
    assert rows[1].due_date == now + timedelta(days=7)


def test_bulk_completion_with_other_changes_gives_the_successor_the_new_values(
    db_session, test_user, monkeypatch
):
    monkeypatch.setattr(reminders_router, "log_audit_event", lambda **k: None)
    now = datetime.now(timezone.utc)
    r = _reminder(
        db_session, test_user,
        priority=ReminderPriority.LOW,
        recurrence_pattern=RecurrencePattern.WEEKLY,
        recurrence_interval=1,
        due_date=now,
        next_due_date=now + timedelta(days=7),
    )
    user = SimpleNamespace(id=test_user.id, email="u@example.com", role="user", is_superuser=False)
    reminders_router.bulk_update_reminders(
        BulkReminderUpdate(
            reminder_ids=[r.id], status=ReminderStatus.COMPLETED, priority=ReminderPriority.HIGH
        ),
        db=db_session,
        current_user=user,
    )
    rows = db_session.query(Reminder).order_by(Reminder.id).all()
    assert [x.priority for x in rows] == [ReminderPriority.HIGH, ReminderPriority.HIGH]
