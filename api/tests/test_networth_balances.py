"""Net worth: which balances count, on which side, and in which currency."""

from datetime import date, datetime, timedelta

import pytest

from commercial.networth.models import FinancialLiability, NetWorthSnapshot
from commercial.networth.services import networth_aggregator as networth
from core.models.models_per_tenant import BankStatement, BankStatementTransaction, CurrencyRate


@pytest.fixture(autouse=True)
def usd_organization(monkeypatch):
    monkeypatch.setattr(networth, "base_currency", lambda: "USD")


def _statement(db_session, bank, balance, card_type="debit", status="processed", days_ago=1):
    statement = BankStatement(
        tenant_id=1, original_filename="s.pdf", stored_filename="s.pdf", file_path="/tmp/s.pdf",
        status=status, bank_name=bank, card_type=card_type,
    )
    db_session.add(statement)
    db_session.commit()
    db_session.add(BankStatementTransaction(
        statement_id=statement.id, date=date.today() - timedelta(days=days_ago),
        description="Row", amount=1.0, transaction_type="credit", balance=balance,
    ))
    db_session.commit()


def test_card_balance_is_owed_and_merged_originals_are_ignored(db_session):
    _statement(db_session, "Acme", 1000.0)
    _statement(db_session, "Acme", 300.0, card_type="credit")
    _statement(db_session, "Old Upload", 999.0, status="merged")

    summary = networth.capture_snapshot(db_session).summary

    assert (summary.total_assets, summary.total_liabilities, summary.net_worth) == (1000.0, 300.0, 700.0)


def test_totals_convert_and_report_missing_rates(db_session):
    db_session.add(CurrencyRate(from_currency="EUR", to_currency="USD", rate=2.0,
                                effective_date=datetime.now() - timedelta(days=1)))
    for name, amount, currency in (("Euro", 100.0, "EUR"), ("Yen", 5000.0, "JPY")):
        db_session.add(FinancialLiability(name=name, kind="loan", balance=amount, currency=currency))
    db_session.commit()

    summary = networth.capture_snapshot(db_session).summary

    assert summary.total_liabilities == 200.0
    assert summary.unconverted_currencies == ["JPY"]
    assert summary.currency == "USD"


def test_history_has_one_point_per_month(db_session):
    for snap, amount in ((date(2027, 1, 5), 1.0), (date(2027, 1, 20), 2.0), (date(2027, 2, 3), 3.0)):
        db_session.add(NetWorthSnapshot(snapshot_date=snap, account_kind="bank", label="A",
                                        balance=amount, currency="USD"))
    db_session.commit()

    points = networth.history_by_month(db_session, months=12)

    assert [(p.snapshot_date, p.net_worth) for p in points] == [(date(2027, 1, 20), 2.0), (date(2027, 2, 3), 3.0)]


def test_overpaid_card_adds_to_net_worth(db_session):
    _statement(db_session, "Acme", -100.0, card_type="credit")

    summary = networth.capture_snapshot(db_session).summary

    assert (summary.total_liabilities, summary.net_worth) == (-100.0, 100.0)


def test_history_marks_months_with_a_missing_rate(db_session):
    db_session.add(NetWorthSnapshot(snapshot_date=date(2027, 1, 20), account_kind="liability",
                                    label="Yen", balance=5000.0, currency="JPY"))
    db_session.commit()

    assert [p.incomplete for p in networth.history_by_month(db_session)] == [True]
