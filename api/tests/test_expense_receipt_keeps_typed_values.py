"""Reading a receipt never replaces what the user typed, and stored receipts can be found."""
import asyncio
from types import SimpleNamespace

import pytest

from core.routers.expenses._integrity import typed_expense_fields
from core.schemas.expense import ExpenseCreate
from core.utils.file_validation import stored_file_path

MONEY = {"amount", "total_amount", "tax_rate", "tax_amount", "currency"}


def _typed(**values):
    result = typed_expense_fields(ExpenseCreate(**{"category": "General", **values}))
    return set(result["typed_fields"]) if result else set()


def test_declared_fields_are_kept_only_when_filled():
    assert _typed(amount=0, vendor="", currency="EUR", typed_fields=["vendor", "currency", "amount", "status"]) == {"currency"}
    assert _typed(amount=88, typed_fields=["amount"]) == MONEY
    assert _typed(amount=0, typed_fields=[]) == set()


def test_undeclared_fields_come_from_the_values():
    assert _typed(amount=5, vendor="V", category="Meals") == MONEY | {"vendor", "category"}
    assert _typed(amount=5) == MONEY  # the default category may still be read
    # an import sends placeholders only: everything may be read
    assert _typed(amount=0, notes="Imported from file: a.pdf") == set()


class _FakeDB:
    def __init__(self, expense):
        self.expense = expense

    def query(self, *_):
        return self

    filter = order_by = query

    def first(self):
        return self.expense

    def all(self):
        return []

    def commit(self):
        pass

    refresh = rollback = lambda self, *_: None


def _expense(typed, **values):
    base = dict(
        id=1, status="recorded", manual_override=False, currency="USD", expense_date="2026-12-01", category="Meals",
        vendor="Typed Co", tax_rate=None, tax_amount=None, amount=88.0, total_amount=88.0, payment_method=None,
        reference_number=None, notes=None, receipt_timestamp=None, receipt_time_extracted=False,
        analysis_result={"typed_fields": sorted(typed)} if typed else None, analysis_status="queued", analysis_error=None,
    )
    return SimpleNamespace(**{**base, **values})


@pytest.fixture
def ocr(monkeypatch):
    from commercial.ai.services.ocr_service import expense_extraction as ex
    monkeypatch.setattr(ex, "get_tenant_timezone_aware_datetime", lambda db: None)
    return ex


READ = {"amount": 11, "total_amount": 12.5, "tax_amount": 1.5, "vendor": "Read Co", "category": "Travel",
        "currency": "EUR", "payment_method": "Card"}


def test_reading_fills_only_what_was_left_empty(ocr):
    expense = _expense(MONEY | {"vendor"})
    asyncio.run(ocr.apply_ocr_extraction_to_expense(_FakeDB(expense), expense, dict(READ)))
    assert (expense.amount, expense.total_amount, expense.tax_amount, expense.currency) == (88.0, 88.0, None, "USD")
    assert expense.vendor == "Typed Co"
    assert (expense.category, expense.payment_method) == ("Travel", "Card")
    assert expense.analysis_status == "done"
    # a second receipt must find the list too
    assert set(expense.analysis_result["typed_fields"]) == MONEY | {"vendor"}


def test_reading_fills_everything_when_nothing_was_typed(ocr):
    expense = _expense(set(), amount=0.0, total_amount=0.0)
    asyncio.run(ocr.apply_ocr_extraction_to_expense(_FakeDB(expense), expense, dict(READ)))
    assert (expense.amount, expense.vendor, expense.currency) == (12.5, "Read Co", "EUR")


def test_failed_reading_leaves_the_expense_alone(ocr, monkeypatch, tmp_path):
    async def failed(*_, **__):
        return {"error": "timeout"}

    class Broken:
        def __init__(self, *_, **__):
            raise RuntimeError("no provider")

    from commercial.ai.services import unified_ocr_service
    monkeypatch.setattr(unified_ocr_service, "UnifiedOCRService", Broken)
    monkeypatch.setattr(ocr, "_run_ocr", failed)
    monkeypatch.setattr(ocr, "track_ocr_usage", lambda **_: None)
    receipt = tmp_path / "r.png"
    receipt.write_bytes(b"x")

    expense = _expense(MONEY)
    config = {"provider_name": "x", "model_name": "y", "ocr_enabled": True}
    asyncio.run(ocr.process_attachment_inline(_FakeDB(expense), 1, None, str(receipt), 1, ai_config=config))
    assert expense.analysis_status == "failed"
    assert (expense.amount, expense.total_amount, expense.currency) == (88.0, 88.0, "USD")
    assert set(expense.analysis_result["typed_fields"]) == MONEY


def test_stored_file_path(tmp_path, monkeypatch):
    from config import config
    monkeypatch.setattr(config, "UPLOAD_PATH", str(tmp_path))
    (tmp_path / "tenant_1").mkdir()
    receipt = tmp_path / "tenant_1" / "r.png"
    receipt.write_bytes(b"x")
    assert stored_file_path("tenant_1/r.png") == str(receipt.resolve())
    assert stored_file_path(str(receipt)) == str(receipt.resolve())
    for bad in ("tenant_1/none.png", "../../etc/hosts_missing"):
        with pytest.raises(ValueError):
            stored_file_path(bad)


@pytest.mark.parametrize("cloud", ["true", "false"])
def test_deleting_a_stored_receipt_without_cloud_storage(tmp_path, monkeypatch, cloud):
    from config import config
    from core.utils.file_deletion import delete_file_from_storage
    monkeypatch.setattr(config, "UPLOAD_PATH", str(tmp_path))
    monkeypatch.setenv("CLOUD_STORAGE_ENABLED", cloud)
    receipt = tmp_path / "r.png"
    receipt.write_bytes(b"x")
    asyncio.run(delete_file_from_storage("r.png", 1, 1, None))
    assert receipt.exists() is (cloud == "true")
