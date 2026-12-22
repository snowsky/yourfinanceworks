"""Only admins change rates and currencies; conversion uses the latest rate on or
before the day; the public-rates plugin does not present USD figures as another currency's.
"""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import core.routers.currency as currency
import plugins.currency_rates.router as plugin
from core.models.models_per_tenant import Base, CurrencyRate, SupportedCurrency
from core.services.currency_service import CurrencyService


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[CurrencyRate.__table__, SupportedCurrency.__table__])
    session = sessionmaker(bind=engine)()
    for code in ("USD", "EUR"):
        session.add(SupportedCurrency(code=code, name=code, symbol=code))
    session.commit()
    yield session
    session.close()


def add_rate(db, rate, when, source="USD", target="EUR"):
    db.add(CurrencyRate(from_currency=source, to_currency=target, rate=rate, effective_date=when))
    db.commit()


WRITES = ["create_or_update_exchange_rate", "update_exchange_rate", "delete_exchange_rate",
          "create_custom_currency", "update_custom_currency", "delete_custom_currency"]


@pytest.mark.parametrize("name", WRITES)
@pytest.mark.parametrize("role", ["user", "viewer"])
def test_only_admins_change_rates_and_currencies(name, role):
    handler = getattr(currency, name)
    arguments = {p: None for p in handler.__code__.co_varnames[:handler.__code__.co_argcount]}
    arguments["current_user"] = SimpleNamespace(role=role, is_superuser=False)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(handler(**arguments))
    assert refused.value.status_code == 403


def test_the_latest_rate_of_the_day_or_before_is_used(db):
    add_rate(db, 0.8, datetime(2026, 3, 1, 9))
    add_rate(db, 0.9, datetime(2026, 3, 5, 15))
    add_rate(db, 0.7, datetime(2026, 3, 6, 0, 1))
    service = CurrencyService(db)
    assert service.get_exchange_rate("USD", "EUR", date(2026, 3, 5)) == 0.9
    assert service.get_exchange_rate("USD", "EUR", date(2026, 3, 3)) == 0.8
    assert service.get_exchange_rate("USD", "EUR", date(2026, 2, 1)) is None
    assert service.get_exchange_rate("EUR", "USD", date(2026, 3, 3)) == 1.25


def test_converting_today_works_with_a_rate_from_earlier(db):
    add_rate(db, 0.5, datetime(2026, 1, 1))
    result = asyncio.run(currency.convert_currency(
        amount=10, from_currency="usd", to_currency="eur", conversion_date=None, db=db,
        current_user=SimpleNamespace(role="viewer")))
    assert (result.converted_amount, result.exchange_rate) == (5, 0.5)


def fetch_fails(monkeypatch):
    calls = []

    async def failing(base):
        calls.append(base)
        return None

    monkeypatch.setattr(plugin, "_fetch_live_rates", failing)
    monkeypatch.setattr(plugin, "_cache", {})
    return calls


def test_an_unknown_base_is_not_answered_with_dollar_rates(monkeypatch):
    fetch_fails(monkeypatch)
    with pytest.raises(HTTPException) as unavailable:
        asyncio.run(plugin.get_currency_rates(base="ZZZ", currencies=None))
    assert unavailable.value.status_code == 503
    assert plugin._cache == {}


def test_an_outage_is_not_retried_on_every_request(monkeypatch):
    calls = fetch_fails(monkeypatch)
    for _ in range(3):
        result = asyncio.run(plugin.get_currency_rates(base="eur", currencies="USD"))
    assert result["source"] == "fallback" and calls == ["EUR"]
