"""Inventory endpoints, against a real database."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.models.database import get_db
from core.models.models_per_tenant import (
    InventoryItem, Invoice, InvoiceItem, ItemAttachment,
)
from core.routers import inventory, inventory_attachments
from core.routers.auth import get_current_user


@pytest.fixture
def api(db_session, sample_user, monkeypatch):
    # Audit entries are written on a background thread to the tenant's own database
    monkeypatch.setattr(inventory, "log_audit_event", lambda *args, **kwargs: None)

    signed_in = SimpleNamespace(
        id=sample_user.id, email=sample_user.email, role="admin", tenant_id=1, is_superuser=False,
    )
    app = FastAPI()
    app.include_router(inventory.router, prefix="/api/v1")
    app.include_router(inventory_attachments.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: signed_in
    client = TestClient(app)

    def call(method, path, role="admin", **kwargs):
        signed_in.role = role
        return client.request(method, f"/api/v1/inventory{path}", **kwargs)

    return call


@pytest.fixture
def paid_invoice(db_session, sample_client, sample_inventory_item, sample_user):
    """Four of the sample item (29.99 each, cost 15.50) sold on a paid invoice."""
    invoice = Invoice(
        number="INV-1", amount=119.96, subtotal=119.96, currency="USD", status="paid",
        due_date=datetime.now(timezone.utc) + timedelta(days=30),
        client_id=sample_client.id, created_by_user_id=sample_user.id,
    )
    db_session.add(invoice)
    db_session.flush()
    db_session.add(InvoiceItem(
        invoice_id=invoice.id, inventory_item_id=sample_inventory_item.id,
        description="Test Item", quantity=4, price=29.99, amount=119.96,
    ))
    db_session.commit()
    return invoice


# ── categories ───────────────────────────────────────────────────────────────

def test_create_and_list_categories(api):
    created = api("POST", "/categories", json={"name": "Tools", "color": "#FF5733"})
    assert created.status_code == 200, created.text
    assert created.json()["name"] == "Tools"
    assert created.json()["is_active"] is True

    assert [c["name"] for c in api("GET", "/categories").json()] == ["Tools"]


def test_a_duplicate_category_name_is_refused(api, sample_inventory_category):
    response = api("POST", "/categories", json={"name": sample_inventory_category.name})
    assert response.status_code == 400
    assert "already exists" in response.text


def test_a_category_with_items_cannot_be_deleted(api, sample_inventory_item):
    response = api("DELETE", f"/categories/{sample_inventory_item.category_id}")
    assert response.status_code == 400, response.text
    assert len(api("GET", "/categories").json()) == 1


def test_deleting_an_unknown_category_is_not_found(api):
    assert api("DELETE", "/categories/999").status_code == 404


# ── items ────────────────────────────────────────────────────────────────────

def test_create_item(api):
    response = api("POST", "/items", json={
        "name": "Hammer", "sku": "HAM-1", "unit_price": 29.99, "track_stock": True, "current_stock": 100,
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["sku"], body["unit_price"], body["current_stock"]) == ("Hammer", "HAM-1", 29.99, 100)


def test_a_duplicate_sku_is_refused(api, sample_inventory_item):
    response = api("POST", "/items", json={"name": "Copy", "sku": sample_inventory_item.sku, "unit_price": 1})
    assert response.status_code == 400
    assert response.json()["detail"] == "SKU already exists"


def test_items_are_filtered_and_paged(api, db_session, sample_inventory_category):
    for number in range(5):
        db_session.add(InventoryItem(name=f"Widget {number}", unit_price=10, category_id=sample_inventory_category.id))
    db_session.add(InventoryItem(name="Gadget", unit_price=10))
    db_session.commit()

    page = api("GET", "/items", params={
        "query": "widget", "category_id": sample_inventory_category.id, "limit": 2, "skip": 2,
    }).json()
    assert [i["name"] for i in page["items"]] == ["Widget 2", "Widget 3"]
    assert (page["total"], page["page"], page["page_size"], page["has_more"]) == (5, 2, 2, True)

    last = api("GET", "/items", params={"query": "widget", "limit": 2, "skip": 4}).json()
    assert len(last["items"]) == 1
    assert last["has_more"] is False


def test_search_items(api, sample_inventory_item):
    assert api("GET", "/items/search", params={"q": "TEST-001"}).status_code == 200
    assert sample_inventory_item.sku in api("GET", "/items/search", params={"q": "TEST-001"}).text
    assert sample_inventory_item.sku not in api("GET", "/items/search", params={"q": "nothing"}).text


def test_an_unknown_item_is_not_found(api):
    response = api("GET", "/items/999")
    assert response.status_code == 404
    assert response.json()["detail"] == "Item not found"


def test_update_item(api, sample_inventory_item):
    response = api("PUT", f"/items/{sample_inventory_item.id}", json={"name": "Renamed", "unit_price": 39.99})
    assert response.status_code == 200, response.text
    assert (response.json()["name"], response.json()["unit_price"]) == ("Renamed", 39.99)


def test_an_update_cannot_take_another_items_sku(api, db_session, sample_inventory_item):
    other = InventoryItem(name="Other", sku="OTHER-1", unit_price=1)
    db_session.add(other)
    db_session.commit()
    response = api("PUT", f"/items/{other.id}", json={"sku": sample_inventory_item.sku})
    assert response.status_code == 400, response.text
    assert "already exists" in response.text


def test_updating_an_unknown_item_is_not_found(api):
    assert api("PUT", "/items/999", json={"name": "No"}).status_code == 404


def test_a_barcode_for_an_unknown_item_is_not_found(api):
    assert api("POST", "/items/999/barcode", json={"barcode": "123456789012"}).status_code == 404


def test_a_barcode_is_required(api, sample_inventory_item):
    response = api("POST", f"/items/{sample_inventory_item.id}/barcode", json={})
    assert response.status_code == 400
    assert response.json()["detail"] == "Barcode is required"


def test_delete_an_unused_item(api, sample_inventory_item):
    path = f"/items/{sample_inventory_item.id}"
    assert api("DELETE", path).status_code == 200
    assert api("GET", path).status_code == 404


def test_an_item_on_an_invoice_cannot_be_deleted(api, sample_inventory_item, paid_invoice):
    path = f"/items/{sample_inventory_item.id}"
    response = api("DELETE", path)
    assert response.status_code == 400
    assert "used in invoices" in response.json()["detail"]
    assert api("GET", path).status_code == 200


def test_viewers_can_read_but_not_change(api, sample_inventory_item):
    path = f"/items/{sample_inventory_item.id}"
    assert api("GET", path, role="viewer").status_code == 200
    assert api("PUT", path, role="viewer", json={"name": "No"}).status_code == 403
    assert api("DELETE", path, role="viewer").status_code == 403
    assert api("POST", f"{path}/stock/adjust", role="viewer", params={"quantity": 5}).status_code == 403


# ── stock ────────────────────────────────────────────────────────────────────

def test_adjusting_stock_changes_the_level_and_leaves_a_movement(api, sample_inventory_item):
    path = f"/items/{sample_inventory_item.id}"
    response = api("POST", f"{path}/stock/adjust", params={"quantity": -25, "reason": "Stock count"})
    assert response.status_code == 200, response.text
    assert api("GET", path).json()["current_stock"] == 75

    [movement] = api("GET", f"{path}/stock/movements").json()
    assert (movement["movement_type"], movement["quantity"], movement["notes"]) == ("adjustment", -25, "Stock count")


def test_stock_cannot_be_adjusted_below_zero(api, sample_inventory_item):
    path = f"/items/{sample_inventory_item.id}"
    response = api("POST", f"{path}/stock/adjust", params={"quantity": -101})
    assert response.status_code == 400
    assert "Insufficient stock" in response.json()["detail"]
    assert api("GET", path).json()["current_stock"] == 100


# ── reports ──────────────────────────────────────────────────────────────────

def test_analytics(api, sample_inventory_item):
    body = api("GET", "/analytics").json()
    assert (body["total_items"], body["active_items"], body["low_stock_items"]) == (1, 1, 0)
    assert body["total_value"] == pytest.approx(2999)


def test_low_stock_alerts_for_items_that_sell(api, db_session, sample_inventory_item, paid_invoice):
    sample_inventory_item.current_stock = 5
    db_session.commit()
    response = api("GET", "/alerts/low-stock", params={"threshold_days": 30})
    assert response.status_code == 200, response.text
    assert response.json()["threshold_days"] == 30
    assert [(a["item_name"], a["alert_level"]) for a in response.json()["alerts"]] == [("Test Item", "critical")]


def test_profitability_of_a_sold_item(api, paid_invoice):
    response = api("GET", "/reports/profitability")
    assert response.status_code == 200, response.text
    summary = response.json()["summary"]
    assert float(summary["total_revenue"]) == pytest.approx(119.96)
    assert float(summary["total_cost"]) == pytest.approx(62)
    assert float(summary["total_profit"]) == pytest.approx(57.96)


def test_turnover_of_a_sold_item(api, paid_invoice):
    response = api("GET", "/reports/turnover", params={"months": 12})
    assert response.status_code == 200, response.text
    assert response.json()["analysis_period_months"] == 12
    assert float(response.json()["summary"]["total_cogs"]) == pytest.approx(62)


@pytest.mark.parametrize("path", [
    "/reports/value", "/reports/categories", "/reports/sales-velocity", "/reports/stock-movements",
    "/analytics/sales-velocity", "/analytics/forecasting", "/movements/recent",
])
def test_every_report_opens_when_there_are_sales(api, paid_invoice, path):
    response = api("GET", path)
    assert response.status_code == 200, response.text


def test_advanced_analytics_describes_the_sales(api, paid_invoice):
    response = api("GET", "/analytics/advanced")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [(i["name"], i["total_sold"]) for i in body["top_performing_items"]] == [("Test Item", 4)]
    assert body["key_metrics"]["best_performing_category"] == "Test Category"
    assert {i["title"] for i in body["insights"]} == {"Top Performer Dominance", "Category Concentration Risk"}


def test_insights_cope_with_a_week_without_revenue(db_session):
    from core.services.inventory_service import InventoryService
    days = [{"revenue": 0.0}] * 7 + [{"revenue": 10.0}] * 7
    insights = InventoryService(db_session)._generate_inventory_insights(days, [], [])
    assert "Sales Growth" not in {i["title"] for i in insights}


def test_dashboard_counts_recent_sales(api, paid_invoice):
    response = api("GET", "/reports/dashboard")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["analytics"]["total_items"] == 1
    assert body["recent_activity"]["total_sold"] == 4
    assert body["recent_activity"]["invoice_count"] == 1
    assert [i["item_name"] for i in body["top_selling_items"]] == ["Test Item"]


# ── attachments ──────────────────────────────────────────────────────────────

def test_the_primary_image_can_be_fetched(api, db_session, sample_inventory_item, sample_user):
    path = f"/{sample_inventory_item.id}/attachments/primary-image"
    missing = api("GET", path)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "No primary image found for this item"

    image = ItemAttachment(
        item_id=sample_inventory_item.id, filename="front.png", stored_filename="stored.png",
        file_path="/attachments/stored.png", file_size=10, content_type="image/png",
        file_hash="0" * 64, attachment_type="image", is_primary=True, is_active=True,
        uploaded_by=sample_user.id,
    )
    db_session.add(image)
    db_session.commit()
    found = api("GET", path)
    assert found.status_code == 200, found.text
    assert found.json()["id"] == image.id
