"""Inventory: viewers can't change data, CSV import is validated up front, invoice stock is taken once."""
from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

inv_router = pytest.importorskip("core.routers.inventory")
from core.services.inventory_integration_service import InventoryIntegrationService  # noqa: E402

MUTATING_HANDLERS = [
    "create_category", "update_category", "delete_category", "create_categories_bulk",
    "create_items_bulk", "create_item", "update_item", "delete_item", "adjust_stock",
    "create_stock_movements_bulk", "import_inventory_csv", "update_item_barcode",
    "bulk_update_barcodes",
]


def _user(role):
    return SimpleNamespace(id=7, role=role, is_superuser=False, email="u@example.com", tenant_id=5)


# ------------------------------------------------------------------ roles

@pytest.mark.parametrize("name", MUTATING_HANDLERS)
def test_viewers_cannot_change_inventory(name):
    handler = getattr(inv_router, name)
    kwargs = {p: MagicMock() for p in inspect.signature(handler).parameters}
    kwargs["current_user"] = _user("viewer")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(handler(**kwargs))
    assert exc.value.status_code == 403


def test_the_always_failing_purchase_route_is_gone():
    routes = {(m, r.path) for r in inv_router.router.routes for m in getattr(r, "methods", ())}
    assert ("POST", "/inventory/expenses/purchase") not in routes
    assert ("GET", "/inventory/expenses/purchase-summary") in routes


# ------------------------------------------------------------------ CSV parsing

def _csv(*lines):
    return "\n".join(lines).encode("utf-8")


def test_quoted_fields_with_commas_stay_in_one_column():
    rows = inv_router.parse_inventory_csv(_csv('name,sku,unit_price', '"Widget, large",W-1,9.5'))
    (line, item, category), = rows
    assert line == 2 and item["name"] == "Widget, large" and item["sku"] == "W-1" and item["unit_price"] == 9.5
    assert category is None


def test_utf8_bom_and_defaults():
    rows = inv_router.parse_inventory_csv(b"\xef\xbb\xbf" + _csv("name,category", "Bolt,Hardware"))
    (_, item, category), = rows
    assert item["currency"] == "USD" and item["unit_of_measure"] == "each" and item["track_stock"] is False
    assert category == "Hardware"


@pytest.mark.parametrize("csv_text,fragment", [
    (("name,unit_price", "Bolt,abc"), "Line 2: unit_price must be a number"),
    (("name,current_stock", "Bolt,-3"), "can't be negative"),
    (("name,sku", ",X1"), "name is required"),
    (("sku,unit_price", "X1,5"), "'name' column"),
    (("name,sku", "Bolt"), "Expected 2 columns"),
    (("name,sku",), "at least a header row"),
])
def test_bad_csv_is_a_400_naming_the_problem(csv_text, fragment):
    with pytest.raises(HTTPException) as exc:
        inv_router.parse_inventory_csv(_csv(*csv_text))
    assert exc.value.status_code == 400
    assert fragment in exc.value.detail


def test_the_bad_row_is_reported_before_anything_could_be_created():
    with pytest.raises(HTTPException) as exc:
        inv_router.parse_inventory_csv(_csv("name,unit_price", "Good,1", "Also good,2", "Bad,nope"))
    assert "Line 4" in exc.value.detail


def test_oversized_file_is_a_413(monkeypatch):
    monkeypatch.setattr(inv_router, "MAX_IMPORT_BYTES", 10)
    with pytest.raises(HTTPException) as exc:
        inv_router.parse_inventory_csv(_csv("name", "x" * 50))
    assert exc.value.status_code == 413


def test_too_many_rows_is_refused(monkeypatch):
    monkeypatch.setattr(inv_router, "MAX_IMPORT_ROWS", 2)
    with pytest.raises(HTTPException) as exc:
        inv_router.parse_inventory_csv(_csv("name", "a", "b", "c"))
    assert exc.value.status_code == 400 and "more than 2 rows" in exc.value.detail


def test_non_utf8_file_is_refused():
    with pytest.raises(HTTPException) as exc:
        inv_router.parse_inventory_csv(b"name\n\xff\xfe")
    assert exc.value.status_code == 400


# ------------------------------------------------------------------ invoice stock deduction

class _Q:
    def __init__(self, db):
        self.db = db

    def options(self, *a):
        return self

    def filter(self, *a, **k):
        return self

    def group_by(self, *a):
        return self

    def all(self):
        return self.db.results.pop(0)


class _FakeDB:
    def __init__(self, invoice_items, already):
        self.results = [invoice_items, already]

    def query(self, *a):
        return _Q(self)


def _line(item_id, qty):
    inventory_item = SimpleNamespace(id=item_id, name=f"item-{item_id}", track_stock=True)
    return SimpleNamespace(id=item_id * 10, quantity=qty, inventory_item=inventory_item)


def _deduct(invoice_items, already):
    service = InventoryIntegrationService.__new__(InventoryIntegrationService)
    service.db = _FakeDB(invoice_items, already)
    recorded = []
    service.stock_service = SimpleNamespace(record_movement=lambda m: recorded.append(m) or m)
    invoice = SimpleNamespace(id=1, number="INV-1", status="paid")
    service.process_invoice_stock_movements(invoice, user_id=7)
    return recorded


def test_first_payment_deducts_the_quantity():
    moves = _deduct([_line(1, 5)], already=[])
    assert [(m.item_id, m.quantity) for m in moves] == [(1, -5.0)]


def test_paying_again_does_not_deduct_twice():
    assert _deduct([_line(1, 5)], already=[(1, -5.0)]) == []


def test_paying_again_after_a_reversal_deducts_again():
    # -5 sale and +5 reversal net to zero, so the stock is back and must be taken again
    moves = _deduct([_line(1, 5)], already=[(1, 0.0)])
    assert [(m.item_id, m.quantity) for m in moves] == [(1, -5.0)]


def test_two_lines_for_the_same_item_make_one_movement():
    moves = _deduct([_line(1, 2), _line(1, 3)], already=[])
    assert [(m.item_id, m.quantity) for m in moves] == [(1, -5.0)]


def test_only_the_missing_part_is_deducted():
    moves = _deduct([_line(1, 5)], already=[(1, -2.0)])
    assert [(m.item_id, m.quantity) for m in moves] == [(1, -3.0)]


def test_a_reduced_invoice_does_not_restock_by_itself():
    assert _deduct([_line(1, 2)], already=[(1, -5.0)]) == []


# ------------------------------------------------------------------ purchase summary

class _ExpQ:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *a, **k):
        return self

    def order_by(self, *a):
        return self

    def all(self):
        return list(self.rows)


class _ExpDB:
    def __init__(self, rows):
        self.rows = rows

    def query(self, *a):
        return _ExpQ(self.rows)


def _purchase(id, vendor, currency, items):
    from datetime import datetime, timezone
    return SimpleNamespace(id=id, vendor=vendor, currency=currency, reference_number=f"R{id}",
                           expense_date=datetime(2026, 12, 1, tzinfo=timezone.utc), inventory_items=items)


def _summary(rows, **kw):
    return asyncio.run(inv_router.get_inventory_purchase_summary(
        db=_ExpDB(rows), current_user=_user("user"), **kw))


def test_purchase_summary_works_and_totals_one_currency():
    rows = [_purchase(1, "Acme", "USD", [{"quantity": 2, "unit_cost": 5}]),
            _purchase(2, "Bolt Co", "USD", [{"quantity": 1, "unit_cost": 10}, {"quantity": 3, "unit_cost": 1}])]
    out = _summary(rows)
    assert out["total_expenses"] == 2 and out["total_items_purchased"] == 3
    assert out["currency"] == "USD" and out["total_purchase_value"] == 23.0


def test_purchase_summary_keeps_currencies_apart():
    rows = [_purchase(1, "A", "USD", [{"quantity": 1, "unit_cost": 5}]),
            _purchase(2, "B", "EUR", [{"quantity": 1, "unit_cost": 7}])]
    out = _summary(rows)
    assert out["currency"] is None and out["total_purchase_value"] is None
    assert out["totals_by_currency"] == {"USD": 5.0, "EUR": 7.0}


def test_purchase_summary_vendor_filter_runs_on_loaded_values():
    rows = [_purchase(1, "Acme Tools", "USD", []), _purchase(2, "Bolt Co", "USD", [])]
    assert [p["expense_id"] for p in _summary(rows, vendor="acme")["purchases"]] == [1]


def test_purchase_summary_empty_and_bad_date():
    assert _summary([])["total_purchase_value"] == 0.0
    with pytest.raises(HTTPException) as exc:
        _summary([], start_date="not-a-date")
    assert exc.value.status_code == 400
