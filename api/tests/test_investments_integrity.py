"""Investments: buys and sells are one write, holdings close and reopen correctly,
history cannot be erased, and every figure uses the same valuation rule.
"""
import asyncio
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import plugins.investments.router as inv
from core.models.models_per_tenant import Base
from plugins.investments.calculators.dates import months_before
from plugins.investments.calculators.performance_calculator import PerformanceCalculator
from plugins.investments.exceptions import ConflictError, InvestmentError, ValidationError
from plugins.investments.models import (
    FileAttachment, InvestmentHolding, InvestmentPortfolio, InvestmentTransaction, TransactionType,
)
from plugins.investments.repositories.holdings_repository import HoldingsRepository
from plugins.investments.repositories.portfolio_repository import PortfolioRepository
from plugins.investments.schemas import HoldingCreate, PortfolioCreate

USER = SimpleNamespace(id=1, email="m", role="user", is_superuser=False, tenant_id=1)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[
        InvestmentPortfolio.__table__, InvestmentHolding.__table__,
        InvestmentTransaction.__table__, FileAttachment.__table__,
    ])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def make_portfolio(db, name="Main"):
    return run(inv.create_portfolio(PortfolioCreate(name=name, portfolio_type="taxable"), USER, db)).portfolio.id


def make_holding(db, pid, symbol="ACME", quantity="10", cost="1000"):
    return run(inv.create_holding(
        portfolio_id=pid, current_user=USER, db=db,
        holding=HoldingCreate(security_symbol=symbol, security_type="stock", asset_class="stocks",
                              quantity=Decimal(quantity), cost_basis=Decimal(cost), purchase_date=date(2026, 1, 5)),
    ))


def trade(db, pid, hid, kind, quantity, price, day=date(2026, 2, 1)):
    total = str(Decimal(quantity) * Decimal(price))
    return run(inv.create_transaction(
        transaction={"transaction_type": kind, "holding_id": hid, "quantity": quantity,
                     "price_per_share": price, "total_amount": total, "fees": "0", "transaction_date": day},
        portfolio_id=pid, current_user=USER, db=db))


def row(db, hid):
    db.expire_all()
    return db.get(InvestmentHolding, hid)


# --- one write -------------------------------------------------------------

@pytest.mark.parametrize("kind", ["buy", "sell"])
def test_a_trade_whose_holding_update_fails_leaves_no_transaction(db, monkeypatch, kind):
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id

    def fail(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(HoldingsRepository, "adjust_quantity", fail)
    with pytest.raises(InvestmentError):
        trade(db, pid, hid, kind, "5", "100")
    assert db.query(InvestmentTransaction).count() == 0
    assert row(db, hid).quantity == Decimal("10")


# --- closing and reopening -------------------------------------------------

def test_selling_everything_closes_the_holding_and_buying_again_reopens_it(db):
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id
    trade(db, pid, hid, "sell", "10", "150")
    sold = row(db, hid)
    assert (sold.is_closed, sold.quantity, sold.cost_basis) == (True, 0, 0)
    shown = run(inv.get_holding(holding_id=hid, current_user=USER, db=db))   # still readable
    assert shown.quantity == 0

    trade(db, pid, hid, "buy", "2", "200", date(2026, 3, 1))
    again = row(db, hid)
    assert (again.is_closed, again.quantity, again.cost_basis) == (False, 2, 400)


def test_a_holding_closed_with_the_old_placeholder_values_starts_from_nothing(db):
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id
    holding = row(db, hid)
    holding.quantity, holding.cost_basis, holding.is_closed = Decimal("0.00000001"), Decimal("0.01"), True
    db.commit()
    trade(db, pid, hid, "buy", "2", "200")
    again = row(db, hid)
    assert (again.quantity, again.cost_basis, again.is_closed) == (2, 400, False)


def test_more_than_is_held_cannot_be_sold(db):
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id
    with pytest.raises(ValidationError):
        trade(db, pid, hid, "sell", "11", "100")
    assert db.query(InvestmentTransaction).count() == 0


# --- history ---------------------------------------------------------------

def test_a_holding_with_transactions_cannot_be_deleted(db):
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id
    trade(db, pid, hid, "sell", "1", "150")
    with pytest.raises(ConflictError):
        run(inv.delete_holding(holding_id=hid, current_user=USER, db=db))
    assert db.query(InvestmentTransaction).count() == 1


def test_a_holding_without_transactions_can_still_be_deleted(db):
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id
    run(inv.delete_holding(holding_id=hid, current_user=USER, db=db))
    assert row(db, hid) is None


# --- valuation -------------------------------------------------------------

def holding(quantity, cost, price=None, imported=None, closed=False):
    return InvestmentHolding(quantity=Decimal(quantity), cost_basis=Decimal(cost), is_closed=closed,
                             current_price=Decimal(price) if price else None,
                             imported_price=Decimal(imported) if imported else None)


def tx(kind, total, quantity=None, price=None, gain=None):
    return InvestmentTransaction(transaction_type=kind, total_amount=Decimal(total), fees=Decimal("0"),
                                 quantity=Decimal(quantity) if quantity else None,
                                 price_per_share=Decimal(price) if price else None,
                                 realized_gain=Decimal(gain) if gain is not None else None)


def test_value_is_the_live_price_then_the_imported_price_then_cost():
    assert holding("10", "1000", price="150", imported="120").current_value == 1500
    assert holding("10", "1000", imported="120").current_value == 1200
    assert holding("10", "1000").current_value == 1000
    calc = PerformanceCalculator()
    held = [holding("10", "1000", imported="120")]
    assert (calc.calculate_total_value(held), calc.calculate_unrealized_gains(held),
            calc.calculate_total_cost(held)) == (1200, 200, 1000)


def test_total_return_counts_the_cost_of_holdings_that_have_no_buy_records():
    # an imported holding (no transactions) next to one that has a BUY on record
    holdings = [holding("100", "10000", price="110"), holding("10", "1000", price="120")]
    transactions = [tx(TransactionType.BUY, "1000", "10", "100")]
    result = PerformanceCalculator().calculate_total_return(holdings, transactions)
    assert round(result, 2) == Decimal("10.91")          # (1000 + 200) / 11000


def test_total_return_includes_sold_shares_and_dividends():
    holdings = [holding("5", "500", price="100")]
    transactions = [tx(TransactionType.SELL, "750", "5", "150", gain="250"), tx(TransactionType.DIVIDEND, "50")]
    assert PerformanceCalculator().calculate_total_return(holdings, transactions) == 30   # (250 + 50) / 1000


def test_the_portfolio_list_values_an_unpriced_holding_at_cost(db):
    pid = make_portfolio(db)
    make_holding(db, pid)
    results, total = PortfolioRepository(db).get_paginated(tenant_id=1)
    assert total == 1 and Decimal(str(results[0].total_value)) == 1000


def test_searching_portfolios_by_name_matches_and_pages(db):
    for name in ("Retirement", "Retirement Two", "Holiday"):
        make_portfolio(db, name)
    repo = PortfolioRepository(db)
    results, total = repo.get_paginated(tenant_id=1, search="retire", limit=1)
    assert total == 2 and len(results) == 1
    assert repo.get_paginated(tenant_id=1, search="nothing")[1] == 0


@pytest.mark.parametrize("sold", ["5", "10"])
def test_the_combined_return_counts_the_cost_of_sold_shares(db, sold):
    from plugins.investments.services.analytics_service import AnalyticsService
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id                       # 10 shares for 1000
    trade(db, pid, hid, "sell", sold, "150")
    if sold == "5":
        kept = row(db, hid)
        kept.current_price = Decimal("100")
        db.commit()
    service = AnalyticsService(db)
    alone = service.calculate_portfolio_performance(1, pid).total_return_percentage
    result = service.get_aggregated_analytics_by_type(1)
    combined = result["total_return_percentage"]
    assert combined == pytest.approx(float(alone))
    assert result["by_currency"]["USD"]["total_return_percentage"] == pytest.approx(float(alone))
    assert combined == pytest.approx(25.0 if sold == "5" else 50.0)


def test_allocation_uses_the_same_value_as_the_totals(db):
    from plugins.investments.services.analytics_service import AnalyticsService
    pid = make_portfolio(db)
    hid = make_holding(db, pid).id
    holding_row = row(db, hid)
    holding_row.imported_price = Decimal("120")
    db.commit()
    result = AnalyticsService(db).get_aggregated_analytics_by_type(1)
    assert result["total_value"] == 1200
    assert result["asset_allocation"]["stocks"] == {"value": 1200.0, "percentage": 100.0, "holdings_count": 1}


# --- dates -----------------------------------------------------------------

@pytest.mark.parametrize("day, months, expected", [
    (date(2026, 1, 15), 1, date(2025, 12, 15)),
    (date(2026, 2, 10), 12, date(2025, 2, 10)),
    (date(2026, 3, 31), 1, date(2026, 2, 28)),
    (date(2028, 2, 29), 12, date(2027, 2, 28)),
    (date(2026, 1, 31), 24, date(2024, 1, 31)),
    (date(2026, 5, 31), 3, date(2026, 2, 28)),
])
def test_months_before_never_builds_an_impossible_date(day, months, expected):
    assert months_before(day, months) == expected


@pytest.mark.parametrize("name, kwargs", [
    ("calculate_dividend_yield_by_holding", {"period_months": 14}),
    ("get_dividend_frequency_analysis", {"lookback_months": 26}),
])
def test_dividend_reports_work_for_periods_that_cross_a_year(db, name, kwargs):
    from plugins.investments.services.analytics_service import AnalyticsService
    pid = make_portfolio(db)
    make_holding(db, pid)
    assert getattr(AnalyticsService(db), name)(tenant_id=1, portfolio_id=pid, **kwargs) is not None
