"""Inventory together with invoices and expenses, against a real database."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.exceptions.inventory_exceptions import InsufficientStockException, ItemNotFoundException
from core.models.models_per_tenant import Expense, InventoryItem, Invoice, InvoiceItem, StockMovement
from core.services.inventory_integration_service import InventoryIntegrationService


@pytest.fixture
def service(db_session):
    return InventoryIntegrationService(db_session)


@pytest.fixture
def item(db_session):
    def _item(name="Product", **overrides):
        row = InventoryItem(**{**dict(name=name, sku=name, unit_price=25, track_stock=True, current_stock=50,
                                      unit_of_measure="each"), **overrides})
        db_session.add(row)
        db_session.commit()
        return row
    return _item


@pytest.fixture
def invoice(db_session, sample_client, sample_user):
    def _invoice(*lines, status="draft"):
        row = Invoice(number="INV-1", amount=1, subtotal=1, currency="USD", status=status,
                      due_date=datetime.now(timezone.utc) + timedelta(days=30),
                      client_id=sample_client.id, created_by_user_id=sample_user.id)
        db_session.add(row)
        db_session.flush()
        for inventory_item, quantity in lines:
            db_session.add(InvoiceItem(
                invoice_id=row.id, inventory_item_id=inventory_item.id if inventory_item else None,
                description="Line", quantity=quantity, price=25, amount=25 * quantity))
        db_session.commit()
        return row
    return _invoice


@pytest.fixture
def purchase(db_session, sample_user):
    def _purchase(*lines, **overrides):
        row = Expense(**{**dict(
            amount=100, currency="USD", expense_date=datetime.now(timezone.utc), category="Stock",
            status="recorded", user_id=sample_user.id, is_inventory_purchase=True,
            inventory_items=[{"item_id": i.id, "quantity": q, "unit_cost": c} for i, q, c in lines]), **overrides})
        db_session.add(row)
        db_session.commit()
        return row
    return _purchase


def stock(db_session, *items):
    db_session.expire_all()
    return [i.current_stock for i in items]


def test_an_invoice_line_is_filled_in_from_inventory(service, item):
    product = item(unit_price=29.99)
    line = service.populate_invoice_item_from_inventory(product.id, 5)
    assert line["inventory_item_id"] == product.id
    assert (line["description"], line["quantity"], line["unit_of_measure"]) == ("Product", 5, "each")
    assert float(line["price"]) == pytest.approx(29.99)
    assert float(line["amount"]) == pytest.approx(149.95)


def test_an_invoice_line_needs_enough_stock_and_a_real_item(service, item):
    with pytest.raises(InsufficientStockException):
        service.populate_invoice_item_from_inventory(item(current_stock=5).id, 10)
    with pytest.raises(ItemNotFoundException):
        service.populate_invoice_item_from_inventory(999, 1)


def test_paying_an_invoice_takes_its_lines_from_stock_once(service, db_session, item, invoice, sample_user):
    first, second = item("A", current_stock=100), item("B", current_stock=50)
    sale = invoice((first, 5), (second, 3), (None, 1))
    assert stock(db_session, first, second) == [100, 50]

    sale.status = "paid"
    db_session.commit()
    assert stock(db_session, first, second) == [95, 47]

    assert service.process_invoice_stock_movements(sale, sample_user.id) == []
    assert stock(db_session, first, second) == [95, 47]


def test_cancelling_a_paid_invoice_returns_the_stock(db_session, item, invoice):
    product = item(current_stock=100)
    sale = invoice((product, 5), status="paid")
    assert stock(db_session, product) == [95]

    sale.status = "cancelled"
    db_session.commit()
    assert stock(db_session, product) == [100]
    movements = db_session.query(StockMovement).order_by(StockMovement.id).all()
    assert [m.quantity for m in movements] == [-5, 5]


def test_an_inventory_purchase_adds_to_stock(service, db_session, item, purchase, sample_user):
    first, second = item("A", current_stock=50), item("B", current_stock=30)
    expense = purchase((first, 25, 15), (second, 10, 20))
    movements = service.process_expense_inventory_purchase(expense, sample_user.id)
    assert [(m.movement_type, m.quantity, float(m.unit_cost)) for m in movements] == [
        ("purchase", 25, 15), ("purchase", 10, 20)]
    assert stock(db_session, first, second) == [75, 40]


def test_a_purchase_that_no_longer_counts_is_taken_back_out(service, db_session, item, purchase, sample_user):
    product = item(current_stock=50)
    expense = purchase((product, 25, 15))
    service.sync_expense_inventory(expense, sample_user.id)
    assert stock(db_session, product) == [75]

    expense.is_inventory_purchase = False
    db_session.commit()
    service.sync_expense_inventory(expense, sample_user.id)
    assert stock(db_session, product) == [50]


def test_invoice_summary_lists_only_inventory_lines(service, item, invoice):
    tracked, untracked = item("A", current_stock=48), item("B", track_stock=False, current_stock=0)
    sale = invoice((tracked, 2), (untracked, 4), (None, 1))
    summary = service.get_invoice_inventory_summary(sale.id)
    assert "error" not in summary
    assert summary["total_inventory_items"] == 2
    assert float(summary["total_inventory_value"]) == pytest.approx(150)
    lines = {line["item_name"]: line for line in summary["inventory_items"]}
    assert (lines["A"]["quantity"], lines["A"]["current_stock"]) == (2, 48)
    assert float(lines["B"]["line_total"]) == pytest.approx(100)
    assert lines["B"]["current_stock"] is None


def test_stock_check_covers_each_inventory_line(service, item):
    plenty, short = item("A", current_stock=20), item("B", current_stock=5)
    results = service.validate_invoice_stock_availability([
        {"inventory_item_id": plenty.id, "quantity": 5},
        {"inventory_item_id": short.id, "quantity": 10},
        {"inventory_item_id": None, "quantity": 1},
    ])
    assert [(r["inventory_item_id"], r["sufficient"], r["current_stock"]) for r in results] == [
        (plenty.id, True, 20), (short.id, False, 5)]
