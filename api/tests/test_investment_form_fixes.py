"""What the investment create and edit forms rely on.

The route functions run for real against an in-memory database.
"""
import asyncio
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import plugins.investments.router as inv
from core.models.models_per_tenant import Base
from plugins.investments.exceptions import ValidationError
from plugins.investments.models import (
    FileAttachment, InvestmentHolding, InvestmentPortfolio, InvestmentTransaction,
)
from plugins.investments.schemas import HoldingCreate, HoldingUpdate, PortfolioCreate, PortfolioUpdate, PriceUpdate
from plugins.investments.services.portfolio_import_service import PortfolioImportService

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


@pytest.fixture
def euro(db):
    data = PortfolioCreate(name="Euro", portfolio_type="taxable", currency="EUR")
    return run(inv.create_portfolio(data, USER, db)).portfolio.id


def new_holding(**changes):
    return HoldingCreate(**{
        "security_symbol": "SAP.DE", "security_type": "stock", "asset_class": "stocks",
        "quantity": "10", "cost_basis": "1000", "purchase_date": date(2026, 1, 5), **changes,
    })


def add(db, portfolio_id, **changes):
    return run(inv.create_holding(new_holding(**changes), portfolio_id, USER, db))


def edit(db, holding_id, **changes):
    return run(inv.update_holding(HoldingUpdate(**changes), holding_id, USER, db))


def test_a_position_takes_the_portfolio_currency(db, euro):
    assert add(db, euro).currency == "EUR"
    assert add(db, euro, currency="USD").currency == "USD"


def test_the_portfolio_currency_can_change_while_it_is_empty(db, euro):
    out = run(inv.update_portfolio(PortfolioUpdate(currency="GBP"), euro, USER, db))
    assert out.currency == "GBP"


def test_the_portfolio_currency_is_fixed_once_it_has_positions(db, euro):
    add(db, euro)
    with pytest.raises(ValidationError, match="base currency"):
        run(inv.update_portfolio(PortfolioUpdate(name="Renamed", currency="GBP"), euro, USER, db))
    # The form sends the unchanged currency along with a new name
    out = run(inv.update_portfolio(PortfolioUpdate(name="Renamed", currency="EUR"), euro, USER, db))
    assert (out.name, out.currency) == ("Renamed", "EUR")


def test_symbol_date_and_currency_can_be_corrected(db, euro):
    holding = add(db, euro, currency="USD")
    run(inv.update_holding_price(PriceUpdate(current_price="120"), holding.id, USER, db))
    out = edit(db, holding.id, security_symbol=" SAP ", purchase_date=date(2025, 3, 1), currency="EUR")
    assert (out.security_symbol, out.purchase_date, out.currency) == ("SAP", date(2025, 3, 1), "EUR")
    # A price for another symbol or currency is not a price for this one
    assert out.current_price is None and out.price_updated_at is None


def test_an_ordinary_edit_keeps_the_price(db, euro):
    holding = add(db, euro)
    run(inv.update_holding_price(PriceUpdate(current_price="120"), holding.id, USER, db))
    out = edit(db, holding.id, security_symbol="SAP.DE", currency="EUR", quantity="11")
    assert (out.current_price, out.quantity) == (Decimal("120"), Decimal("11"))


def test_a_correction_cannot_create_a_duplicate(db, euro):
    add(db, euro)
    other = add(db, euro, security_symbol="BMW.DE")
    with pytest.raises(ValidationError, match="already exists"):
        edit(db, other.id, security_symbol="SAP.DE")


def test_small_prices_are_kept(db, euro):
    holding = add(db, euro)
    out = run(inv.update_holding_price(PriceUpdate(current_price="0.0045"), holding.id, USER, db))
    assert out.current_price == Decimal("0.0045")
    assert out.current_value == Decimal("0.045")


def test_purchase_dates_allow_for_users_ahead_of_the_server():
    assert new_holding(purchase_date=date.today() + timedelta(days=1))
    with pytest.raises(PydanticValidationError):
        new_holding(purchase_date=date.today() + timedelta(days=2))
    with pytest.raises(PydanticValidationError):
        HoldingUpdate(purchase_date=date.today() + timedelta(days=2))


def test_a_blank_symbol_is_refused():
    with pytest.raises(PydanticValidationError):
        new_holding(security_symbol="   ")
    with pytest.raises(PydanticValidationError):
        HoldingUpdate(security_symbol="   ")


def test_a_position_can_be_added_by_a_user_ahead_of_the_server(db, euro):
    tomorrow = date.today() + timedelta(days=1)
    assert add(db, euro, purchase_date=tomorrow).purchase_date == tomorrow


def test_a_new_symbol_drops_the_statement_price_of_the_old_one(db, euro):
    holding = add(db, euro)
    row = db.get(InvestmentHolding, holding.id)
    row.imported_price, row.imported_price_date = Decimal("500"), date(2026, 1, 31)
    db.commit()
    # A corrected currency label does not change what the statement said
    assert edit(db, holding.id, currency="USD").imported_price == Decimal("500")
    out = edit(db, holding.id, security_symbol="BMW.DE")
    assert out.imported_price is None and out.imported_price_date is None
    assert out.current_value == out.cost_basis


def test_statement_prices_keep_their_decimals():
    positions = {}
    line = {"security_symbol": "abc", "quantity": "10", "cost_basis": "1", "market_price": "0.0045"}
    PortfolioImportService._merge_position(PortfolioImportService.__new__(PortfolioImportService), positions, line, "EUR")
    assert positions[("ABC", "EUR")]["market_price"] == Decimal("0.0045")


def test_the_page_is_told_when_the_currency_is_locked(db, euro):
    def locked():
        return run(inv.get_portfolio(euro, USER, db)).currency_locked
    assert locked() is False
    holding = add(db, euro)
    assert locked() is True
    # Sold positions still carry amounts in this currency
    db.get(InvestmentHolding, holding.id).is_closed = True
    db.commit()
    assert locked() is True
