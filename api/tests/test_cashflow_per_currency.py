"""Cash flow never adds different currencies together."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from core.models.models_per_tenant import (
    BankStatement,
    BankStatementTransaction,
    Base,
    Client,
    Expense,
    Invoice,
    Payment,
    Settings,
)
from core.services.cashflow_service import CashFlowService


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        client = Client(name="C", email="c@test.com")
        session.add(client)
        session.commit()
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        due = datetime.combine(date.today() + timedelta(days=5), datetime.min.time())
        for number, currency, amount in (("U", "USD", 1000.0), ("E", "EUR", 400.0)):
            paid = Invoice(number=f"{number}-paid", amount=amount, subtotal=amount, currency=currency,
                           due_date=due, status="paid", client_id=client.id)
            owed = Invoice(number=f"{number}-owed", amount=amount * 2, subtotal=amount * 2,
                           currency=currency, due_date=due, status="sent", client_id=client.id)
            session.add_all([paid, owed])
            session.commit()
            # Payment.currency keeps its default: the invoice says what was paid.
            session.add(Payment(invoice_id=paid.id, amount=amount, payment_date=yesterday,
                                payment_method="cash"))
            session.add(Expense(amount=amount / 10, currency=currency, expense_date=yesterday,
                                category="operations", status="recorded"))
        session.commit()
        yield session


def test_each_currency_has_its_own_balance_and_forecast(db):
    usd = CashFlowService(db).get_forecast("30d")
    eur = CashFlowService(db, currency="eur").get_forecast("30d")

    assert (usd.currency, eur.currency) == ("USD", "EUR")
    assert usd.currencies == eur.currencies == ["USD", "EUR"]
    assert (usd.current_balance, eur.current_balance) == (900.0, 360.0)
    invoices = lambda f: [e.amount for e in f.inflow_entries if e.category == "invoice"]
    assert (invoices(usd), invoices(eur)) == ([2000.0], [800.0])


def test_runway_averages_stay_in_their_currency(db):
    usd = CashFlowService(db).get_runway()
    eur = CashFlowService(db, currency="EUR").get_runway()

    assert (usd.currency, eur.currency) == ("USD", "EUR")
    assert usd.average_daily_income == pytest.approx(1000.0 / 90)
    assert eur.average_daily_burn == pytest.approx(40.0 / 90)


def test_thresholds_apply_only_to_their_own_currency(db):
    # The default safety threshold, 10,000, is in USD.
    usd = CashFlowService(db).get_alerts()
    eur = CashFlowService(db, currency="EUR").get_alerts()

    assert usd.has_alerts and "USD" in usd.alerts[0] and "$" not in "".join(usd.alerts)
    assert (eur.currency, eur.alerts) == ("EUR", [])


def test_statement_rows_count_in_the_default_currency_only(db):
    statement = BankStatement(tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf",
                              file_path="/tmp/s.pdf", status="processed")
    db.add(statement)
    db.commit()
    db.add(BankStatementTransaction(statement_id=statement.id, date=date.today() - timedelta(days=2),
                                    description="Row", amount=90.0, transaction_type="debit"))
    db.commit()

    assert CashFlowService(db).get_runway().average_daily_burn == pytest.approx((100.0 + 90.0) / 90)
    assert CashFlowService(db, currency="EUR").get_runway().average_daily_burn == pytest.approx(40.0 / 90)


def test_the_default_currency_follows_the_settings(db):
    db.add(Settings(key="cashflow_thresholds", value={"currency": "eur"}))
    db.commit()

    forecast = CashFlowService(db).get_forecast("30d")

    assert (forecast.currency, forecast.current_balance) == ("EUR", 360.0)
    assert forecast.currencies == ["EUR", "USD"]


def test_assistant_replies_name_the_currency():
    from commercial.ai.routers.intents.cashflow import format_runway_response

    text = format_runway_response({"currency": "EUR", "current_balance": 360.0, "is_sustainable": True})

    assert "360.00 EUR" in text and "$" not in text


@pytest.mark.parametrize("bank_amount, counted", [(80.0, 0.0), (90.0, 90.0)])
def test_a_statement_row_for_a_foreign_record(db, bank_amount, counted):
    """Same number: the row is that record. Different: the bank converted it."""
    statement = BankStatement(tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf",
                              file_path="/tmp/s.pdf", status="processed")
    expense = Expense(amount=80.0, currency="EUR", category="operations", status="recorded",
                      expense_date=datetime.now(timezone.utc) - timedelta(days=2))
    db.add_all([statement, expense])
    db.commit()
    db.add(BankStatementTransaction(statement_id=statement.id, date=date.today() - timedelta(days=2),
                                    description="Row", amount=bank_amount, transaction_type="debit",
                                    expense_id=expense.id))
    db.commit()

    assert CashFlowService(db).get_runway().average_daily_burn == pytest.approx((100.0 + counted) / 90)


def test_without_a_threshold_only_a_negative_balance_is_reported(db):
    negative = CashFlowService(db, currency="EUR").get_alerts(current_balance=-50.0)

    assert negative.alerts == ["🔴 CRITICAL: Current balance (-50.00 EUR) is negative"]

    db.add(Expense(amount=500.0, currency="EUR", category="operations", status="recorded",
                   expense_date=datetime.now(timezone.utc) + timedelta(days=3)))
    db.commit()
    later = CashFlowService(db, currency="EUR").get_alerts(current_balance=1.0).alerts

    assert len(later) == 1 and "go negative" in later[0] and "threshold" not in later[0]


def test_a_negative_balance_is_never_sustainable(db):
    runway = CashFlowService(db).get_runway(current_balance=-1.0)

    assert (runway.is_sustainable, runway.runway_days) == (False, 0)


def test_a_warning_level_works_without_a_safety_threshold(db):
    db.add(Settings(key="cashflow_thresholds", value={"safety_threshold": 0, "warning_threshold": 25000}))
    db.commit()

    low = CashFlowService(db).get_alerts(current_balance=1000.0)

    assert low.alerts[0] == "🟡 WARNING: Current balance (1,000.00 USD) is below the warning level (25,000.00 USD)"
    assert "is negative" in CashFlowService(db).get_alerts(current_balance=-5.0).alerts[0]
