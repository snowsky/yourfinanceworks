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
