"""Forecast, balance and runway figures."""

from datetime import date, datetime, timedelta, timezone

import pytest

from commercial.ai.routers.intents.cashflow import format_runway_response
from core.models.models_per_tenant import (
    BankStatement,
    BankStatementTransaction,
    Client,
    Expense,
    Invoice,
    InvoiceItem,
    Payment,
    TransactionLink,
)
from core.services.cashflow_calculations import predict_recurring_dates
from core.services.cashflow_service import CashFlowService


@pytest.fixture
def client(db_session):
    row = Client(name="Forecast Client", email="forecast@test.com")
    db_session.add(row)
    db_session.commit()
    return row


def _invoice(db_session, client, number, due, **kwargs):
    row = Invoice(
        number=number, amount=kwargs.pop("amount", 100.0), currency="USD",
        due_date=datetime.combine(due, datetime.min.time()), status=kwargs.pop("status", "sent"),
        client_id=client.id, subtotal=100.0, **kwargs,
    )
    db_session.add(row)
    db_session.commit()
    return row


def test_overdue_invoice_is_expected_today(db_session, client):
    _invoice(db_session, client, "OVERDUE", date.today() - timedelta(days=45), status="overdue")
    entries = CashFlowService(db_session).get_forecast("30d").inflow_entries
    assert [(e.date, e.amount) for e in entries if e.category == "invoice"] == [(date.today(), 100.0)]


def test_outstanding_recurring_invoice_still_projects_later_occurrences(db_session, client):
    _invoice(db_session, client, "WEEKLY", date.today() + timedelta(days=1),
             is_recurring=True, recurring_frequency="weekly")
    entries = CashFlowService(db_session).get_forecast("30d").inflow_entries
    assert len([e for e in entries if e.category == "recurring_invoice"]) == 4


def test_cloned_recurring_invoices_are_one_series(db_session, client):
    for n, age in enumerate((60, 30)):
        _invoice(db_session, client, f"CLONE-{n}", date.today() - timedelta(days=age),
                 status="paid", is_recurring=True, recurring_frequency="monthly")
    entries = CashFlowService(db_session).get_forecast("30d").inflow_entries
    projected = [e for e in entries if e.category == "recurring_invoice"]
    assert len(projected) == 1


def test_balance_counts_only_money_that_moved(db_session, client):
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    live = _invoice(db_session, client, "LIVE", date.today(), status="paid")
    gone = _invoice(db_session, client, "GONE", date.today(), status="paid", is_deleted=True)
    for invoice, amount in ((live, 100.0), (gone, 900.0)):
        db_session.add(Payment(invoice_id=invoice.id, amount=amount, currency="USD",
                               payment_date=yesterday, payment_method="cash"))
    for status, amount in (("recorded", 30.0), ("draft", 500.0), ("rejected", 700.0)):
        db_session.add(Expense(amount=amount, currency="USD", expense_date=yesterday,
                               category="operations", status=status))
    db_session.commit()
    assert CashFlowService(db_session).get_current_balance() == 70.0


def test_averages_skip_recorded_rows_and_transfers(db_session):
    statement = BankStatement(tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf",
                              file_path="/tmp/s.pdf", status="processed")
    db_session.add(statement)
    db_session.commit()
    expense = Expense(amount=90.0, currency="USD", expense_date=datetime.now(timezone.utc),
                      category="operations", status="recorded")
    db_session.add(expense)
    db_session.commit()

    def row(amount, **kwargs):
        txn = BankStatementTransaction(
            statement_id=statement.id, date=date.today() - timedelta(days=2),
            description="Row", amount=amount, transaction_type="debit", **kwargs)
        db_session.add(txn)
        db_session.commit()
        return txn

    row(-90.0, expense_id=expense.id)
    moved, received = row(-5000.0), row(-5000.0)
    db_session.add(TransactionLink(transaction_a_id=moved.id, transaction_b_id=received.id,
                                   link_type="transfer"))
    row(-45.0)
    db_session.commit()

    runway = CashFlowService(db_session).get_runway(current_balance=1000.0)
    assert runway.average_daily_burn == pytest.approx((90.0 + 45.0) / 90.0, abs=0.01)


def test_month_end_schedule_does_not_drift():
    dates = predict_recurring_dates("monthly", datetime(2027, 1, 31), date(2027, 2, 1), date(2027, 4, 30))
    assert dates == [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]


def test_chat_does_not_call_an_empty_account_net_positive():
    text = format_runway_response({"runway_days": None, "is_sustainable": False, "current_balance": -5})
    assert "net positive" not in text


def test_same_price_services_stay_separate_schedules(db_session, client):
    for n, service in enumerate(("Hosting", "Support")):
        invoice = _invoice(db_session, client, f"SVC-{n}", date.today() - timedelta(days=10 + n),
                           status="paid", is_recurring=True, recurring_frequency="monthly")
        db_session.add(InvoiceItem(invoice_id=invoice.id, description=service,
                                   quantity=1, price=100.0, amount=100.0))
    db_session.commit()
    entries = CashFlowService(db_session).get_forecast("30d").inflow_entries
    assert len([e for e in entries if e.category == "recurring_invoice"]) == 2


def test_linked_rows_without_a_counted_record_still_count(db_session, client):
    statement = BankStatement(tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf",
                              file_path="/tmp/s.pdf", status="processed")
    db_session.add(statement)
    db_session.commit()
    unpaid = _invoice(db_session, client, "NOPAY", date.today())
    draft = Expense(amount=45.0, currency="USD", expense_date=datetime.now(timezone.utc),
                    category="operations", status="draft")
    db_session.add(draft)
    db_session.commit()
    for amount, kind, link in ((90.0, "credit", {"invoice_id": unpaid.id}),
                               (-45.0, "debit", {"expense_id": draft.id})):
        db_session.add(BankStatementTransaction(
            statement_id=statement.id, date=date.today() - timedelta(days=2),
            description="Row", amount=amount, transaction_type=kind, **link))
    db_session.commit()

    runway = CashFlowService(db_session).get_runway(current_balance=1000.0)

    assert runway.average_daily_income == pytest.approx(1.0, abs=0.01)
    assert runway.average_daily_burn == pytest.approx(0.5, abs=0.01)
    # These rows reference the invoice; remove them before the fixture teardown does.
    db_session.query(BankStatementTransaction).delete()
    db_session.commit()


def test_draft_clone_does_not_replace_the_schedule(db_session, client):
    _invoice(db_session, client, "SENT", date.today() - timedelta(days=20),
             status="paid", is_recurring=True, recurring_frequency="monthly")
    _invoice(db_session, client, "DRAFT", date.today() + timedelta(days=31),
             status="draft", is_recurring=True, recurring_frequency="monthly")
    entries = CashFlowService(db_session).get_forecast("30d").inflow_entries
    assert len([e for e in entries if e.category == "recurring_invoice"]) == 1


def test_record_outside_the_window_does_not_hide_the_statement_row(db_session, client):
    statement = BankStatement(tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf",
                              file_path="/tmp/s.pdf", status="processed")
    old = Expense(amount=90.0, currency="USD", category="operations", status="recorded",
                  expense_date=datetime.now(timezone.utc) - timedelta(days=200))
    db_session.add_all([statement, old])
    db_session.commit()
    db_session.add(BankStatementTransaction(
        statement_id=statement.id, date=date.today() - timedelta(days=2), description="Row",
        amount=-90.0, transaction_type="debit", expense_id=old.id))
    db_session.commit()

    runway = CashFlowService(db_session).get_runway(current_balance=1000.0)

    assert runway.average_daily_burn == pytest.approx(1.0, abs=0.01)
    db_session.query(BankStatementTransaction).delete()
    db_session.commit()
