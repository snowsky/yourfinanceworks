"""Subscription prices, currency and cancel reminders."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from commercial.subscriptions.models import DetectedSubscription
from commercial.subscriptions.services import subscription_detector as detector
from commercial.subscriptions.services.subscription_notifications import send_due_cancel_reminders
from core.models.models_per_tenant import ReminderNotification


@pytest.fixture(autouse=True)
def euro_organization(monkeypatch):
    monkeypatch.setattr(detector, "organization_currency", lambda: "EUR")


def _charges(*amounts):
    return [
        SimpleNamespace(id=n, amount=-amount, date=date(2027, 1, 1) + timedelta(days=30 * n), category=None)
        for n, amount in enumerate(amounts)
    ]


def _subscription(*amounts):
    added = []
    detector._create_subscription(
        SimpleNamespace(add=added.append), merchant_key="Stream", label="Stream",
        amount=sum(amounts) / len(amounts), cadence_days=30, sample=_charges(*amounts),
        last_date=date(2027, 3, 1),
    )
    return added[0]


def _rescan(sub, *amounts):
    return detector._update_subscription(
        sub, label="Stream", amount=sum(amounts) / len(amounts), cadence_days=30,
        sample=_charges(*amounts), last_date=date(2027, 4, 1),
    )


def test_new_subscription_shows_the_current_price_in_the_organization_currency():
    sub = _subscription(10.0, 10.0, 12.0)
    assert (sub.amount, sub.last_amount, sub.currency) == (12.0, 12.0, "EUR")


def test_one_higher_charge_after_many_is_a_price_change():
    sub = _subscription(*[10.0] * 11)
    _, changed, old = _rescan(sub, *[10.0] * 11, 12.0)
    assert (changed, old, sub.last_amount, sub.amount) == (True, 10.0, 10.0, 12.0)


def test_small_steps_add_up_to_a_change():
    sub = _subscription(10.0, 10.0)
    assert _rescan(sub, 10.0, 10.3)[1] is False
    assert (sub.last_amount, sub.amount) == (10.0, 10.0)
    assert _rescan(sub, 10.0, 10.3, 10.6)[1] is True


def test_a_reported_change_stays_visible_on_the_next_scan():
    sub = _subscription(10.0, 10.0)
    _rescan(sub, 10.0, 12.0)
    _rescan(sub, 10.0, 12.0, 12.0)
    assert (sub.last_amount, sub.amount) == (10.0, 12.0)


def test_due_cancel_reminder_is_sent_to_admins_once(db_session, create_test_user):
    create_test_user(email="boss@test.com")
    create_test_user(email="viewer@test.com", role="viewer")
    today = date.today()
    for key, remind in (("Due", today), ("Later", today + timedelta(days=5))):
        db_session.add(DetectedSubscription(
            merchant_key=key, label=key, amount=5.0, currency="EUR", cadence_days=30,
            first_seen_date=today, last_seen_date=today, cancel_reminder_at=remind))
    db_session.commit()

    assert send_due_cancel_reminders(db_session) == 1
    assert send_due_cancel_reminders(db_session) == 0

    subjects = [n.subject for n in db_session.query(ReminderNotification).all()]
    assert subjects == ["Reminder to cancel: Due"]
    db_session.query(ReminderNotification).delete()
    db_session.query(DetectedSubscription).delete()
    db_session.commit()


def test_a_change_just_over_the_threshold_survives_a_rescan():
    sub = _subscription(10.0, 10.0)
    assert _rescan(sub, 10.0, 10.51)[1] is True
    _rescan(sub, 10.0, 10.51)
    assert (sub.last_amount, sub.amount) == (10.0, 10.51)
