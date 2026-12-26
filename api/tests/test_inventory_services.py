"""Inventory and stock services, against a real database."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.exceptions.inventory_exceptions import (
    CategoryNotFoundException, DuplicateSKUException, ItemNotFoundException,
)
from core.models.models_per_tenant import Expense, InventoryItem
from core.schemas.inventory import (
    InventoryCategoryCreate, InventoryItemCreate, InventoryItemUpdate, InventorySearchFilters,
    StockMovementCreate,
)
from core.services.inventory_service import InventoryService
from core.services.stock_movement_service import StockMovementService


@pytest.fixture
def service(db_session):
    return InventoryService(db_session)


@pytest.fixture
def movements(db_session):
    return StockMovementService(db_session)


@pytest.fixture
def untracked(service):
    return service.create_item(InventoryItemCreate(name="Advice", unit_price=50, item_type="service"), user_id=1)


# ── items ────────────────────────────────────────────────────────────────────

def test_a_category_name_is_used_once(service):
    created = service.create_category(InventoryCategoryCreate(name="Tools"))
    assert (created.name, created.is_active) == ("Tools", True)
    with pytest.raises(ValueError, match="already exists"):
        service.create_category(InventoryCategoryCreate(name="Tools"))


def test_a_new_item_needs_a_free_sku_and_a_real_category(service, sample_inventory_item):
    with pytest.raises(ValueError, match="SKU already exists"):
        service.create_item(InventoryItemCreate(name="Copy", sku="TEST-001", unit_price=1), user_id=1)
    with pytest.raises(ValueError, match="Invalid category"):
        service.create_item(InventoryItemCreate(name="Lost", category_id=999, unit_price=1), user_id=1)


def test_an_unknown_item_is_none(service):
    assert service.get_item(999) is None


def test_an_update_changes_only_what_was_sent(service, sample_inventory_item):
    updated = service.update_item(sample_inventory_item.id, InventoryItemUpdate(name="Renamed"), user_id=1)
    assert (updated.name, updated.sku, updated.unit_price) == ("Renamed", "TEST-001", 29.99)


def test_refused_updates(service, sample_inventory_item, untracked):
    with pytest.raises(ItemNotFoundException):
        service.update_item(999, InventoryItemUpdate(name="No"), user_id=1)
    with pytest.raises(DuplicateSKUException):
        service.update_item(untracked.id, InventoryItemUpdate(sku="TEST-001"), user_id=1)
    with pytest.raises(CategoryNotFoundException):
        service.update_item(untracked.id, InventoryItemUpdate(category_id=999), user_id=1)


@pytest.mark.asyncio
async def test_an_item_bought_on_an_expense_cannot_be_deleted(
        service, db_session, sample_inventory_item, untracked, sample_user):
    db_session.add(Expense(
        amount=10, currency="USD", expense_date=datetime.now(timezone.utc), category="Stock",
        status="recorded", user_id=sample_user.id, is_inventory_purchase=True,
        inventory_items=[{"item_id": sample_inventory_item.id, "quantity": 1, "unit_cost": 10}]))
    db_session.commit()

    with pytest.raises(ValueError, match="used in invoices or expenses"):
        await service.delete_item(sample_inventory_item.id, user_id=sample_user.id, tenant_id=1)
    assert await service.delete_item(untracked.id, user_id=sample_user.id, tenant_id=1) is True
    assert service.get_item(untracked.id) is None


def test_filters_narrow_the_list(service, sample_inventory_item, untracked):
    def names(**filters):
        return [i.name for i in service.get_items(InventorySearchFilters(**filters))]
    assert names(query="test") == ["Test Item"]
    assert names(item_type="service") == ["Advice"]
    assert names(category_id=sample_inventory_item.category_id) == ["Test Item"]
    assert names(track_stock=True) == ["Test Item"]


def test_only_tracked_items_can_run_out(service, sample_inventory_item, untracked):
    assert service.validate_stock_availability(sample_inventory_item.id, 100) is True
    assert service.validate_stock_availability(sample_inventory_item.id, 101) is False
    assert service.validate_stock_availability(untracked.id, 1000) is True


def test_low_stock_and_totals(service, db_session, sample_inventory_item, untracked):
    assert service.get_low_stock_items() == []
    sample_inventory_item.current_stock = 10  # at the minimum
    db_session.add(InventoryItem(name="Retired", unit_price=1, is_active=False))
    db_session.commit()

    assert [i.name for i in service.get_low_stock_items()] == ["Test Item"]
    analytics = service.get_inventory_analytics()
    assert (analytics.total_items, analytics.active_items, analytics.low_stock_items) == (3, 2, 1)
    assert analytics.total_value == pytest.approx(299.9)


# ── stock movements ──────────────────────────────────────────────────────────

def move(item, user, quantity, **overrides):
    return StockMovementCreate(**{**dict(
        item_id=item.id, movement_type="sale" if quantity < 0 else "purchase",
        quantity=quantity, user_id=user.id), **overrides})


def test_a_movement_changes_the_stock(movements, sample_inventory_item, sample_user):
    recorded = movements.record_movement(move(sample_inventory_item, sample_user, -5))
    assert (recorded.quantity, sample_inventory_item.current_stock) == (-5, 95)


def test_refused_movements_change_nothing(movements, sample_inventory_item, untracked, sample_user):
    with pytest.raises(ValueError, match="Insufficient stock"):
        movements.record_movement(move(sample_inventory_item, sample_user, -101))
    with pytest.raises(ValueError, match="does not track stock"):
        movements.record_movement(move(untracked, sample_user, 10))
    assert (sample_inventory_item.current_stock, untracked.current_stock) == (100, 0)
    assert movements.get_movement_history(sample_inventory_item.id) == []


def test_a_manual_adjustment_keeps_its_reason(movements, sample_inventory_item, sample_user):
    recorded = movements.record_manual_adjustment(sample_inventory_item.id, 25, "Stock count", sample_user.id)
    assert (recorded.movement_type, recorded.reference_type, recorded.notes, recorded.user_id) == (
        "adjustment", "manual", "Stock count", sample_user.id)
    assert sample_inventory_item.current_stock == 125


def test_history_reference_summary_and_audit_trail(movements, sample_inventory_item, sample_user):
    start = datetime.now(timezone.utc) - timedelta(hours=2)
    movements.record_movement(move(sample_inventory_item, sample_user, 50, movement_date=start))
    movements.record_movement(move(sample_inventory_item, sample_user, -10, reference_type="invoice",
                                   reference_id=123, movement_date=start + timedelta(hours=1)))
    item_id = sample_inventory_item.id

    assert len(movements.get_movement_history(item_id)) == 2
    assert len(movements.get_movement_history(item_id, limit=1)) == 1
    assert [m.quantity for m in movements.get_movements_by_reference("invoice", 123)] == [-10]
    assert [(e["movement_type"], e["running_total"]) for e in movements.get_audit_trail(item_id)] == [
        ("purchase", 50), ("sale", 40)]

    [summary] = movements.get_stock_summary()
    assert (summary["item_name"], summary["current_stock"], summary["total_movement"],
            summary["movement_count"]) == ("Test Item", 140, 40, 2)


def test_checking_a_stock_operation(movements, sample_inventory_item, untracked):
    enough = movements.validate_stock_operation(sample_inventory_item.id, 25, "sale")
    assert (enough["valid"], enough["available"]) == (True, 100)
    short = movements.validate_stock_operation(sample_inventory_item.id, 150, "sale")
    assert (short["valid"], short["available"]) == (False, 100)
    assert "Insufficient stock" in short["reason"]
    assert movements.validate_stock_operation(untracked.id, 100, "sale")["available"] == float("inf")
    assert movements.validate_stock_operation(999, 1, "sale")["valid"] is False
