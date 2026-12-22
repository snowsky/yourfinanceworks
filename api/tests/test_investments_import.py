"""Importing a statement: it replaces positions, does not repeat transactions,
does not guess values, and a gain that is unknown is reported as unknown.
"""
import asyncio
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from plugins.investments.calculators.tax_data_exporter import TaxDataExporter
from plugins.investments.models import InvestmentHolding, InvestmentTransaction, TransactionType
from plugins.investments.services.llm_extraction_service import LLMExtractionService
from plugins.investments.services.portfolio_import_service import PortfolioImportService
from tests.test_investments_integrity import db, make_holding, make_portfolio  # noqa: F401


def line(symbol="ACME", quantity="10", cost="1000", price="120", **extra):
    return {"security_symbol": symbol, "security_type": "stock", "asset_class": "stocks",
            "quantity": quantity, "cost_basis": cost, "market_price": price, **extra}


def tx(kind="BUY", day="2026-02-01", quantity="1", price="100", amount="100", symbol="ACME", **extra):
    return {"transaction_type": kind, "transaction_date": day, "quantity": quantity, "price": price,
            "amount": amount, "security_symbol": symbol, **extra}


def load(db, pid, holdings=(), transactions=()):
    service = PortfolioImportService(db)
    result = asyncio.run(service.create_holdings_from_extracted_data(
        pid, [dict(h) for h in holdings], [dict(t) for t in transactions], 1, 1))
    db.expire_all()
    return result


def holdings(db):
    return [(h.security_symbol, h.quantity, h.cost_basis, h.imported_price)
            for h in db.query(InvestmentHolding).order_by(InvestmentHolding.id)]


def test_importing_the_same_statement_twice_changes_nothing(db):
    pid = make_portfolio(db)
    statement, history = [line()], [tx(), tx("DIVIDEND", quantity=None, price=None, amount="5")]
    load(db, pid, statement, history)
    second = load(db, pid, statement, history)
    assert holdings(db) == [("ACME", 10, 1000, 120)]
    assert db.query(InvestmentTransaction).count() == 2
    assert second["total_failed"] == 0 and second["transactions_created"] == 0


def test_a_newer_statement_replaces_the_position(db):
    pid = make_portfolio(db)
    make_holding(db, pid)                                  # 10 shares for 1000
    load(db, pid, [line(quantity="4", cost="480", price="130")])
    assert holdings(db) == [("ACME", 4, 480, 130)]


def test_lots_on_one_statement_are_added_up(db):
    pid = make_portfolio(db)
    load(db, pid, [line(quantity="3", cost="300"), line(symbol="acme", quantity="7", cost="800")])
    assert holdings(db) == [("ACME", 10, 1100, 120)]


def test_the_same_dividend_from_two_securities_is_two_dividends(db):
    pid = make_portfolio(db)
    def dividend(symbol):
        return tx("DIVIDEND", quantity=None, price=None, amount="5", symbol=symbol)

    load(db, pid, [], [dividend("AAA")])
    load(db, pid, [], [dividend("BBB")])
    load(db, pid, [], [dividend("AAA"), dividend("BBB")])
    assert sorted(t.notes for t in db.query(InvestmentTransaction)) == ["AAA", "BBB"]


def test_a_dividend_imported_before_securities_were_kept_is_not_repeated(db):
    pid = make_portfolio(db)
    db.add(InvestmentTransaction(portfolio_id=pid, transaction_type=TransactionType.DIVIDEND,
                                 transaction_date=date(2026, 2, 1), total_amount=Decimal("5")))
    db.commit()
    load(db, pid, [], [tx("DIVIDEND", quantity=None, price=None, amount="5")])
    assert db.query(InvestmentTransaction).count() == 1


def test_one_unreadable_lot_leaves_the_holding_as_it_was(db):
    pid = make_portfolio(db)
    make_holding(db, pid)                                  # 10 shares for 1000
    result = load(db, pid, [line(quantity="3", cost="300"), line(quantity="abc", cost="700")])
    assert holdings(db) == [("ACME", 10, 1000, None)]
    assert result["holdings_failed"] == 2


def test_identical_trades_in_one_file_are_both_kept(db):
    pid = make_portfolio(db)
    load(db, pid, [line()], [tx(), tx()])
    load(db, pid, [line()], [tx(), tx(), tx()])
    assert db.query(InvestmentTransaction).count() == 3


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", "abc"])
def test_unreadable_figures_are_refused(db, bad):
    pid = make_portfolio(db)
    result = load(db, pid, [line(quantity=bad), line(symbol="OK")], [tx(amount=bad, symbol="OK")])
    assert [h[0] for h in holdings(db)] == ["OK"]
    assert db.query(InvestmentTransaction).count() == 0
    assert result["total_failed"] == 2


def test_a_transaction_without_a_date_is_not_filed_as_today(db):
    pid = make_portfolio(db)
    result = load(db, pid, [line()], [tx(day=None)])
    assert db.query(InvestmentTransaction).count() == 0 and result["transactions_failed"] == 1


def test_an_imported_sale_is_reported_as_having_no_known_gain(db):
    pid = make_portfolio(db)
    load(db, pid, [line()], [tx("SELL")])
    sales = db.query(InvestmentTransaction).all()
    exporter = TaxDataExporter()
    assert exporter.count_sales_without_gain(sales) == 1
    assert ",unknown," in exporter._export_csv(sales, 2026)


def test_latin1_csv_is_read(tmp_path):
    path = tmp_path / "statement.csv"
    path.write_bytes("Symbol,Name\nNESN,Nestlé\n".encode("latin-1"))
    service = LLMExtractionService.__new__(LLMExtractionService)
    seen = []

    async def capture(content, *args, **kwargs):
        seen.append(content)
        return {"holdings": [], "transactions": []}

    service._extract_with_llm = capture
    asyncio.run(service.extract_portfolio_data_from_csv(str(path)))
    assert "Nestlé" in seen[0]


@pytest.mark.parametrize("metadata", [{"finish_reason": "length"}, {"stop_reason": "max_tokens"}])
def test_a_cut_off_answer_says_the_file_is_too_large(metadata):
    service = LLMExtractionService.__new__(LLMExtractionService)
    service.llm = SimpleNamespace(invoke=lambda prompt: SimpleNamespace(
        content='{"holdings": [', response_metadata=metadata))
    with pytest.raises(ValueError, match="too large"):
        asyncio.run(service._extract_with_llm("x", "csv", custom_prompt="p"))
