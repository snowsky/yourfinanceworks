"""Report figures: recycle bin, missing amounts, encrypted filters, exports, journal balance."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.models.models_per_tenant import Expense, Invoice, Payment
from core.schemas.report import ExpenseReportFilters, PaymentReportFilters
from core.services.report_data_aggregator import ReportDataAggregator


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")


@pytest.fixture
def _clean(db_session):
    yield
    db_session.rollback()
    db_session.query(Payment).delete()
    db_session.query(Expense).delete()
    db_session.commit()


def _expense(db, user, **kw):
    now = datetime(2026, 3, 10, tzinfo=timezone.utc)
    data = dict(amount=10.0, currency="USD", expense_date=now, category="Meals", vendor="Acme Coffee",
                status="recorded", user_id=user.id, created_by_user_id=user.id,
                created_at=now, updated_at=now)
    data.update(kw)
    e = Expense(**data)
    db.add(e)
    db.commit()
    return e


def test_expense_report_skips_recycle_bin_and_missing_amounts(db_session, sample_user, _clean):
    _expense(db_session, sample_user, amount=10.0)
    _expense(db_session, sample_user, amount=None)
    _expense(db_session, sample_user, amount=99.0, is_deleted=True)
    result = ReportDataAggregator(db_session).aggregate_expense_categories(ExpenseReportFilters())
    assert result.total_expenses == 2
    assert result.total_amount == 10.0


def test_vendor_and_label_filters_match_decrypted_values(db_session, sample_user, _clean):
    _expense(db_session, sample_user, vendor="Acme Coffee", labels=["travel", "q1"])
    _expense(db_session, sample_user, vendor="Other Shop", label="travel")
    _expense(db_session, sample_user, vendor="Acme Hardware", labels=["office"])
    agg = ReportDataAggregator(db_session)
    by_vendor = agg.aggregate_expense_categories(ExpenseReportFilters(vendor="acme"))
    assert sorted(e["vendor"] for e in by_vendor.expenses) == ["Acme Coffee", "Acme Hardware"]
    by_label = agg.aggregate_expense_categories(ExpenseReportFilters(labels=["travel"]))
    assert sorted(e["vendor"] for e in by_label.expenses) == ["Acme Coffee", "Other Shop"]


def _invoice(db, client, number, **kw):
    now = datetime(2026, 3, 1, tzinfo=timezone.utc)
    inv = Invoice(number=number, amount=100.0, subtotal=100.0, currency="USD", due_date=now,
                  status="sent", client_id=client.id, created_at=now, updated_at=now, **kw)
    db.add(inv)
    db.commit()
    return inv


def test_payments_on_deleted_invoices_are_not_counted(db_session, sample_client, sample_user, _clean):
    now = datetime(2026, 3, 10, tzinfo=timezone.utc)
    live = _invoice(db_session, sample_client, "RPT-LIVE")
    gone = _invoice(db_session, sample_client, "RPT-GONE", is_deleted=True)
    for inv, amount in ((live, 5.0), (gone, 50.0)):
        db_session.add(Payment(invoice_id=inv.id, amount=amount, currency="USD", payment_date=now,
                               payment_method="cash", user_id=sample_user.id,
                               created_at=now, updated_at=now))
    db_session.commit()
    try:
        result = ReportDataAggregator(db_session).aggregate_payment_flows(PaymentReportFilters())
        assert [p["amount"] for p in result.payments] == [5.0]
    finally:
        db_session.query(Payment).delete()
        db_session.query(Invoice).filter(Invoice.number.in_(["RPT-LIVE", "RPT-GONE"])).delete()
        db_session.commit()


# ── exports (no database) ─────────────────────────────────────────────────────


def _report(rows):
    from core.schemas.report import ExportFormat, ReportData, ReportMetadata, ReportSummary, ReportType
    return ReportData(
        report_type=ReportType.EXPENSE,
        summary=ReportSummary(total_records=len(rows)),
        data=rows,
        metadata=ReportMetadata(generated_at=datetime.now(timezone.utc), generated_by=1,
                                export_format=ExportFormat.CSV),
    )


def test_csv_export_neutralizes_formulas():
    from core.services.report_exporter import ReportExportService
    from core.schemas.report import ExportFormat
    csv_text = ReportExportService().export_report(
        _report([{"vendor": "=HYPERLINK(\"x\")", "amount": -4.5}]), ExportFormat.CSV)
    row = next(csv.DictReader(io.StringIO(csv_text)))
    assert row["vendor"].startswith("'=")
    assert row["amount"] == "-4.5"


def test_pdf_export_survives_markup_in_text():
    from core.services.report_exporter import ReportExportService
    from core.schemas.report import ExportFormat
    pdf = ReportExportService().export_report(
        _report([{"vendor": "Smith & <b>Sons", "amount": 1.0}]), ExportFormat.PDF)
    assert bytes(pdf)[:4] == b"%PDF"


@pytest.mark.parametrize("amount,tax,total", [(100.0, 10.0, 110.0), (110.0, 10.0, 110.0), (110.0, 200.0, 110.0)])
def test_expense_journal_entry_balances(amount, tax, total):
    from commercial.accounting_export.service import AccountingExportService
    svc = AccountingExportService(db=None)
    expense = SimpleNamespace(id=1, amount=amount, tax_amount=tax, total_amount=total, tax_rate=None,
                              category="Meals", expense_date=datetime(2026, 3, 1), vendor="V",
                              reference_number="", currency="USD", status="recorded")
    rows = svc._build_expense_entries(expense)
    debit = sum(Decimal(r["debit"] or "0") for r in rows)
    credit = sum(Decimal(r["credit"] or "0") for r in rows)
    assert debit == credit == Decimal(str(total))


def test_pdf_cell_keeps_line_breaks_and_escapes_markup():
    from core.services.report_exporter import PDFExporter
    cell = PDFExporter()._format_table_value("Smith & <b>Sons\nsecond line", "vendor")
    assert cell == "Smith &amp; &lt;b&gt;Sons<br/>second line"
