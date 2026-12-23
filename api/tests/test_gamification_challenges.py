"""Payment points and starter challenges."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.models.gamification import PointHistory, UserChallenge, UserGamificationProfile
from core.models.models_per_tenant import Base, Client, Invoice, SupportedCurrency, User
from core.routers.payments import create_payment
from core.schemas.payment import PaymentCreate
from core.services.challenge_manager import ChallengeManager
from core.services.financial_event_processor import FinancialEventProcessor


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(id=1, email="u@example.com", hashed_password="x"))
        session.add(UserGamificationProfile(user_id=1, module_enabled=True))
        session.commit()
        yield session


def run(coroutine):
    return asyncio.run(coroutine)


def pay(db, invoice_id):
    return run(FinancialEventProcessor(db).process_payment_recorded(1, invoice_id, {"amount": 10}))


def add_expense(db, expense_id):
    return run(FinancialEventProcessor(db).process_expense_added(1, expense_id, {"amount": 10}))


def join(db, challenge_key):
    manager = ChallengeManager(db)
    available = {c.challenge_id: c for c in run(manager.get_available_challenges(1))}
    run(manager.opt_into_challenge(1, available[challenge_key].id))
    return db.query(UserChallenge).filter_by(challenge_id=available[challenge_key].id).one()


def age(db, challenge, days):
    """Pretend everything so far happened `days` earlier."""
    shift = timedelta(days=days)
    challenge.started_at = challenge.started_at - shift
    for row in db.query(PointHistory):
        row.created_at = row.created_at - shift
    db.commit()


def test_opening_the_list_installs_the_starter_challenges_once(db):
    for _ in range(2):
        listed = run(ChallengeManager(db).get_available_challenges(1))

    assert sorted(c.challenge_id for c in listed) == [
        "financial_organizer", "invoice_master", "payment_collector", "weekly_expense_tracker",
    ]


def test_a_payment_earns_points_once_per_invoice(db):
    assert pay(db, 7).points_awarded > 0
    assert pay(db, 7) is None
    assert pay(db, 8).points_awarded > 0
    assert db.query(PointHistory).filter_by(action_type="payment_recorded").count() == 2


def test_ten_payments_complete_the_payment_challenge(db):
    challenge = join(db, "payment_collector")

    for invoice_id in range(10):
        pay(db, invoice_id)
    db.refresh(challenge)

    assert (challenge.progress, challenge.is_completed) == (100.0, True)


def test_several_expenses_on_one_day_count_as_one_day(db):
    challenge = join(db, "weekly_expense_tracker")

    for expense_id in range(3):
        add_expense(db, expense_id)
    db.refresh(challenge)

    assert round(challenge.progress, 2) == round(100 / 7, 2)


def test_an_expense_every_day_for_a_week_completes_it(db):
    challenge = join(db, "weekly_expense_tracker")

    for day in range(7):
        if day:
            age(db, challenge, 1)
        add_expense(db, day)
    db.refresh(challenge)

    assert (challenge.progress, challenge.is_completed) == (100.0, True)


def test_an_unfinished_challenge_starts_over_after_its_duration(db):
    challenge = join(db, "weekly_expense_tracker")
    add_expense(db, 1)
    age(db, challenge, 8)

    add_expense(db, 2)
    db.refresh(challenge)

    assert round(challenge.progress, 2) == round(100 / 7, 2)


def test_recording_a_payment_in_the_app_awards_points(db):
    due = datetime.now(timezone.utc) + timedelta(days=5)
    db.add(SupportedCurrency(code="USD", name="US Dollar", symbol="$", is_active=True))
    db.add(Client(id=1, name="C", email="c@example.com"))
    db.add(Invoice(id=1, number="A-1", amount=100.0, subtotal=100.0, currency="USD",
                   due_date=due, status="sent", client_id=1))
    db.commit()
    user = db.query(User).one()
    user.role = "admin"
    payment = PaymentCreate(invoice_id=1, amount=40.0, currency="USD",
                            payment_date=datetime.now(timezone.utc).date(), payment_method="cash")

    saved = run(create_payment(payment, db=db, current_user=user))

    assert saved.amount == 40.0
    assert db.query(PointHistory).filter_by(action_type="payment_recorded").count() == 1


def test_an_unrelated_action_does_not_restart_an_expired_challenge(db):
    challenge = join(db, "weekly_expense_tracker")
    age(db, challenge, 8)
    old_start = challenge.started_at

    pay(db, 1)
    db.refresh(challenge)

    assert challenge.started_at == old_start
