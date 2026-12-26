"""Bank statements in the recycle bin stay out of reports, like deleted invoices and expenses."""

from datetime import date, datetime, timezone

import pytest

from core.models.models_per_tenant import BankStatement, BankStatementTransaction
from core.schemas.report import CashFlowReportFilters, StatementReportFilters
from core.services.report_data_aggregator import ReportDataAggregator


def _statement(db, name, amount, *, deleted):
    statement = BankStatement(
        tenant_id=1,
        original_filename=name,
        stored_filename=name,
        file_path=name,
        status="processed",
        is_deleted=deleted,
        created_at=datetime(2026, 3, 10, tzinfo=timezone.utc),
    )
    db.add(statement)
    db.flush()
    db.add(BankStatementTransaction(
        statement_id=statement.id, date=date(2026, 3, 5), description=name,
        amount=amount, transaction_type="credit",
    ))
    db.commit()
    return statement


@pytest.fixture
def statements(db_session):
    kept = _statement(db_session, "kept.pdf", 100.0, deleted=False)
    binned = _statement(db_session, "binned.pdf", 900.0, deleted=True)
    return kept, binned


@pytest.mark.parametrize("dates", [
    {},
    {"date_from": datetime(2026, 3, 1), "date_to": datetime(2026, 3, 31)},
])
def test_statement_report_skips_the_recycle_bin(db_session, statements, dates):
    result = ReportDataAggregator(db_session).aggregate_statement_transactions(
        StatementReportFilters(**dates)
    )

    assert [t["description"] for t in result.transactions] == ["kept.pdf"]
    assert result.total_credits == 100.0
    assert [s["original_filename"] for s in result.statements] == ["kept.pdf"]


def test_statement_report_skips_a_binned_statement_chosen_by_id(db_session, statements):
    kept, binned = statements

    result = ReportDataAggregator(db_session).aggregate_statement_transactions(
        StatementReportFilters(account_ids=[kept.id, binned.id])
    )

    assert result.total_credits == 100.0


@pytest.mark.parametrize("by_id", [False, True])
def test_cash_flow_report_skips_the_recycle_bin(db_session, statements, by_id):
    filters = CashFlowReportFilters(account_ids=[s.id for s in statements] if by_id else None)

    result = ReportDataAggregator(db_session).aggregate_cash_flow(filters)

    assert result.total_income == 100.0
    assert result.unreconciled_count == 1
