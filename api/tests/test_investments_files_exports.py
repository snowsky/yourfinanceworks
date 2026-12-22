"""Investment files are deleted with their records, exports are safe to open,
outbound calls do not leak keys or apply wrong prices, and failures are not hidden.
"""
import asyncio
import csv
import io
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import plugins.investments.router as inv
from plugins.investments.calculators.csv_safety import safe_row
from plugins.investments.calculators.portfolio_data_exporter import PortfolioDataExporter
from plugins.investments.models import FileAttachment, FileType, InvestmentPortfolio
from plugins.investments.services import kafka_task_publisher as publisher_module
from plugins.investments.services.community_sentiment_service import CommunitySentimentService
from plugins.investments.services.file_storage_service import FileStorageService
from plugins.investments.services.market_data_service import MarketDataService
from tests.test_investments_integrity import db, make_holding, make_portfolio, row  # noqa: F401

ADMIN = SimpleNamespace(id=1, email="a", role="admin", is_superuser=False, tenant_id=1)


@pytest.fixture
def removed(monkeypatch):
    names = []

    async def delete_file(self, filename, tenant_id, user_id):
        names.append(filename)
        return True

    monkeypatch.setattr(FileStorageService, "delete_file", delete_file)
    return names


def attach(db, portfolio_id, name):
    record = FileAttachment(portfolio_id=portfolio_id, tenant_id=1, original_filename=name,
                            stored_filename=name, file_size=1, file_type=FileType.CSV,
                            local_path="/nowhere/" + name, file_hash=name, created_by=1)
    db.add(record)
    db.commit()
    return record.id


def archive(db, portfolio_id):
    db.get(InvestmentPortfolio, portfolio_id).is_archived = True
    db.commit()


def test_deleting_a_file_deletes_the_stored_copy(db, removed):
    record = attach(db, make_portfolio(db), "a.csv")
    asyncio.run(inv.delete_portfolio_file(attachment_id=record, current_user=ADMIN, db=db))
    assert removed == ["a.csv"]
    assert db.query(FileAttachment).count() == 0


def test_permanently_deleting_a_portfolio_removes_its_files(db, removed):
    gone, kept = make_portfolio(db, "Gone"), make_portfolio(db, "Kept")
    attach(db, gone, "gone.csv")
    attach(db, kept, "kept.csv")
    archive(db, gone)
    asyncio.run(inv.permanent_delete_portfolio(portfolio_id=gone, current_user=ADMIN, db=db))
    assert removed == ["gone.csv"]


def test_emptying_the_recycle_bin_removes_only_archived_files(db, removed):
    gone, kept = make_portfolio(db, "Gone"), make_portfolio(db, "Kept")
    attach(db, gone, "gone.csv")
    attach(db, kept, "kept.csv")
    archive(db, gone)
    assert asyncio.run(inv.empty_recycle_bin(current_user=ADMIN, db=db)) == 1
    assert removed == ["gone.csv"]


@pytest.mark.parametrize("value, expected", [
    ("=HYPERLINK(1)", "'=HYPERLINK(1)"), ("+cmd|x", "'+cmd|x"), ("@SUM(A1)", "'@SUM(A1)"),
    ("-12.50", "-12.50"), ("ACME", "ACME"), (-3, -3),
])
def test_formula_like_text_is_quoted_and_numbers_are_not(value, expected):
    assert safe_row([value]) == [expected]


def test_the_combined_export_keeps_commas_inside_their_field(db):
    pid = make_portfolio(db)
    holding = row(db, make_holding(db, pid).id)
    holding.security_name = "=Acme, Inc."
    db.commit()
    output = PortfolioDataExporter().export_portfolio_data(
        db.get(InvestmentPortfolio, pid), [holding], [], format="csv")
    cells = [cell for line in csv.reader(io.StringIO(output)) for cell in line]
    assert "'=Acme, Inc." in cells


class _Session:
    def __init__(self, payload=None, error=None):
        self.payload, self.error = payload, error

    def get(self, *args, **kwargs):
        if self.error:
            raise self.error
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    status = 200

    async def json(self):
        return self.payload


@pytest.mark.parametrize("held, quoted, price, expected", [
    ("USD", "USD", 10, Decimal("10")),
    ("USD", "CAD", 10, None),
    ("GBP", "GBp", 250, Decimal("2.5")),
])
def test_a_price_is_only_applied_in_the_holding_currency(monkeypatch, held, quoted, price, expected):
    import aiohttp
    payload = {"chart": {"result": [{"meta": {"currency": quoted, "regularMarketPrice": price}}]}}
    monkeypatch.setattr(aiohttp, "ClientSession", lambda *a, **k: _Session(payload))
    service = MarketDataService(MagicMock())
    assert asyncio.run(service.fetch_price_yahoo_finance("ACME", held)) == expected


def test_a_search_failure_does_not_repeat_the_api_key():
    service = CommunitySentimentService()
    search = next(p for p in service.providers if hasattr(p, "api_key"))
    search.api_key = "k"
    failing = _Session(error=RuntimeError("GET https://example.test/?api_key=k failed"))
    result = asyncio.run(search.fetch(failing, symbol="ACME", security_name="Acme",
                                      lookback_days=7, limit=5))
    assert "api_key" not in result.warning


@pytest.mark.parametrize("delivery, expected", [([None], True), (["broker down"], False), ([], False)])
def test_publishing_reports_whether_the_task_was_delivered(delivery, expected):
    class Producer:
        def produce(self, topic, key, value, callback):
            self.callback = callback

        def flush(self, timeout=None):
            for err in delivery:
                self.callback(err, SimpleNamespace(topic=lambda: "t", partition=lambda: 0, offset=lambda: 0))

    publisher = publisher_module.KafkaTaskPublisher()
    publisher.producer = Producer()
    assert publisher.publish_task(1, 1, 1) is expected
