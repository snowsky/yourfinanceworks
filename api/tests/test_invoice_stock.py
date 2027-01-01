"""Stock follows invoices however they change; CSV import works."""

import asyncio
import io
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from core.models.models_per_tenant import (
    Client, InventoryCategory, InventoryItem, Invoice, InvoiceItem, StockMovement,
)


@pytest.fixture
def stock(db_session, create_test_user):
    user = create_test_user(email="stock@test.com")
    client = Client(name="Stock Client", email="stock-client@test.com")
    item = InventoryItem(name="Widget", unit_price=10.0, currency="USD", track_stock=True, current_stock=10.0)
    db_session.add_all([client, item])
    db_session.commit()

    def invoice(quantity=3.0, status="sent"):
        row = Invoice(number=f"STK-{quantity}-{status}", amount=10.0, subtotal=10.0, currency="USD",
                      due_date=datetime.now(timezone.utc), status=status, client_id=client.id,
                      created_by_user_id=user.id)
        row.items = [InvoiceItem(description="Widget", quantity=quantity, price=10.0, amount=10.0,
                                 inventory_item_id=item.id)]
        db_session.add(row)
        db_session.commit()
        return row

    def level():
        db_session.expire_all()
        return db_session.query(InventoryItem.current_stock).filter(InventoryItem.id == item.id).scalar()

    yield SimpleNamespace(user=user, item=item, invoice=invoice, level=level)

    db_session.rollback()
    for model in (StockMovement, InvoiceItem, Invoice, InventoryItem, InventoryCategory):
        db_session.query(model).delete()
    db_session.commit()


def _set(db_session, invoice, **fields):
    for name, value in fields.items():
        setattr(invoice, name, value)
    db_session.commit()


def test_stock_follows_every_status_change_once(db_session, stock):
    invoice = stock.invoice()
    assert stock.level() == 10.0

    _set(db_session, invoice, status="paid")
    assert stock.level() == 7.0
    _set(db_session, invoice, status="paid", notes="touched")
    assert stock.level() == 7.0
    _set(db_session, invoice, status="sent")
    assert stock.level() == 10.0
    _set(db_session, invoice, status="paid")
    _set(db_session, invoice, is_deleted=True)
    assert stock.level() == 10.0
    _set(db_session, invoice, is_deleted=False)
    assert stock.level() == 7.0


def test_invoice_created_paid_takes_stock(stock):
    stock.invoice(status="paid")
    assert stock.level() == 7.0


def test_changing_a_paid_line_moves_the_difference(db_session, stock):
    invoice = stock.invoice(status="paid")
    invoice.items[0].quantity = 5.0
    db_session.commit()
    assert stock.level() == 5.0


def test_shortage_does_not_block_the_payment(db_session, stock):
    invoice = stock.invoice(quantity=50.0)
    _set(db_session, invoice, status="paid")
    assert invoice.status == "paid"
    assert stock.level() == 10.0


def test_csv_import_creates_items(db_session, stock):
    from core.routers.inventory import import_inventory_csv
    from core.services.inventory_service import InventoryService

    content = b"name,sku,category,unit_price\nImported,IMP-1,Parts,4.5\n"

    async def read(_limit):
        return content

    result = asyncio.run(import_inventory_csv(
        file=SimpleNamespace(filename="items.csv", read=read), db=db_session,
        current_user=stock.user, inventory_service=InventoryService(db_session),
    ))

    assert (result["successful_imports"], result["failed_rows"]) == (1, [])


def test_a_stale_session_does_not_undo_another_payment(db_session, stock):
    invoice = stock.invoice()
    editor = Session(bind=db_session.get_bind(), autoflush=False)
    try:
        held = editor.query(Invoice).filter(Invoice.id == invoice.id).one()
        assert held.status == "sent"
        line = held.items[0]

        _set(db_session, invoice, status="paid")  # paid elsewhere
        line.quantity = 4.0
        editor.commit()
    finally:
        editor.close()

    assert stock.level() == 6.0


def test_movement_is_attributed_to_the_signed_in_user(db_session, stock, create_test_user):
    from core.models.database import current_actor_email

    other = create_test_user(email="clerk@test.com")
    invoice = stock.invoice()
    token = current_actor_email.set("clerk@test.com")
    try:
        _set(db_session, invoice, status="paid")
    finally:
        current_actor_email.reset(token)

    assert db_session.query(StockMovement).one().user_id == other.id


# ------------------------------------------------------------------ stock typed into the item form

def _edit(db_session, stock, **fields):
    from core.schemas.inventory import InventoryItemUpdate
    from core.services.inventory_service import InventoryService

    return InventoryService(db_session).update_item(
        stock.item.id, InventoryItemUpdate(**fields), user_id=stock.user.id)


def _quantities(db_session, stock):
    rows = db_session.query(StockMovement).filter(StockMovement.item_id == stock.item.id).order_by(StockMovement.id)
    return [(m.movement_type, m.reference_type, m.quantity) for m in rows]


def test_stock_edited_on_the_item_is_recorded(db_session, stock):
    _edit(db_session, stock, current_stock=14.0, expected_stock=10.0)
    assert stock.level() == 14.0
    assert _quantities(db_session, stock) == [("adjustment", "manual", 4.0)]


def test_other_edits_leave_stock_alone(db_session, stock):
    stock.invoice(status="paid")
    _edit(db_session, stock, name="Renamed")
    assert stock.level() == 7.0
    assert len(_quantities(db_session, stock)) == 1


def test_a_stale_stock_edit_is_refused(db_session, stock):
    from core.exceptions.inventory_exceptions import StockChangedException

    stock.invoice(status="paid")
    with pytest.raises(StockChangedException) as exc:
        _edit(db_session, stock, name="Renamed", current_stock=12.0, expected_stock=10.0)
    assert exc.value.details["current_stock"] == 7.0
    assert stock.level() == 7.0
    assert db_session.get(InventoryItem, stock.item.id).name == "Widget"


def test_turning_tracking_off_and_on_is_recorded(db_session, stock):
    _edit(db_session, stock, track_stock=False, current_stock=999999, minimum_stock=0)
    _edit(db_session, stock, track_stock=True, current_stock=5)
    assert _quantities(db_session, stock) == [("adjustment", "manual", -10.0), ("adjustment", "manual", 5.0)]


def test_optional_fields_can_be_cleared(db_session, stock):
    _edit(db_session, stock, description="Old", sku="OLD-1", cost_price=4)
    item = _edit(db_session, stock, description=None, sku=None, cost_price=None, category_id=None)
    assert (item.description, item.sku, item.cost_price, item.category_id) == (None, None, None, None)


def test_an_item_keeps_a_category_that_was_deactivated(db_session, stock):
    from core.exceptions.inventory_exceptions import CategoryNotFoundException

    kept, other = (InventoryCategory(name=n, is_active=True) for n in ("Kept", "Other"))
    db_session.add_all([kept, other])
    db_session.commit()
    _edit(db_session, stock, category_id=kept.id)
    kept.is_active = other.is_active = False
    db_session.commit()

    assert _edit(db_session, stock, name="Renamed", category_id=kept.id).category_id == kept.id
    with pytest.raises(CategoryNotFoundException):
        _edit(db_session, stock, category_id=other.id)


def test_a_stale_stock_edit_is_a_409(db_session, stock):
    from core.exceptions.inventory_exceptions import StockChangedException
    from core.utils.inventory_error_handler import handle_inventory_exception
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        handle_inventory_exception(StockChangedException(1, 7.0))
    assert exc.value.status_code == 409
    assert exc.value.detail["error_code"] == "STOCK_CHANGED"


def test_an_uncounted_item_stays_readable_after_a_sale(db_session, stock):
    """The form used to save some uncounted materials with 999999; a sale takes them below it."""
    from core.schemas.inventory import InventoryItem as ItemResponse

    stock.item.item_type, stock.item.track_stock, stock.item.current_stock = "material", False, 999999
    db_session.commit()
    stock.invoice(status="paid")
    assert stock.level() == 999996
    assert ItemResponse.model_validate(db_session.get(InventoryItem, stock.item.id)).track_stock is False


def test_an_uncounted_item_follows_its_new_type(db_session, stock):
    stock.item.item_type, stock.item.track_stock, stock.item.current_stock = "service", False, 999997
    db_session.commit()
    _edit(db_session, stock, name="Advice")
    assert stock.level() == 999997
    _edit(db_session, stock, item_type="product")
    assert stock.level() == 0
    _edit(db_session, stock, item_type="service")
    assert stock.level() == 999999
    assert _quantities(db_session, stock) == []


def test_a_new_uncounted_product_cannot_carry_stock():
    from core.schemas.inventory import InventoryItemCreate

    with pytest.raises(ValueError, match="track_stock is False"):
        InventoryItemCreate(name="Bolt", unit_price=1, track_stock=False, current_stock=5)
