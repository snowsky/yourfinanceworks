"""Background runner safety: one worker per tenant tick, off the event loop, and dunning
that never sends the same reminder twice."""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import sessionmaker

from core.models.database import set_tenant_context
from core.models.models_per_tenant import Client, Invoice, Settings
from core.services import invoice_dunning as dunning
from core.services import reminder_background_service as rbs
from core.services.invoice_dunning import InvoiceDunningService
from core.services.reminder_background_service import ReminderBackgroundService
from core.utils.advisory_lock import TENANT_TICK_NAMESPACE, advisory_lock


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    set_tenant_context(1)


@pytest.fixture(autouse=True)
def _clean(db_session):
    yield
    db_session.rollback()
    for model in (Invoice, Client):
        db_session.query(model).delete()
    db_session.query(Settings).filter(Settings.key == "invoice_settings").delete()
    db_session.commit()


# ── advisory lock ────────────────────────────────────────────────────────────


def test_a_held_lock_cannot_be_taken_twice_and_is_released_afterwards(db_session):
    engine = db_session.get_bind()
    with advisory_lock(engine, TENANT_TICK_NAMESPACE, 4242) as first:
        assert first is True
        with advisory_lock(engine, TENANT_TICK_NAMESPACE, 4242) as second:
            assert second is False  # another worker is already on this tenant
        with advisory_lock(engine, TENANT_TICK_NAMESPACE, 4243) as other_tenant:
            assert other_tenant is True  # tenants do not block each other
    with advisory_lock(engine, TENANT_TICK_NAMESPACE, 4242) as again:
        assert again is True


def test_the_lock_is_released_when_the_work_raises(db_session):
    engine = db_session.get_bind()
    with pytest.raises(RuntimeError):
        with advisory_lock(engine, TENANT_TICK_NAMESPACE, 4244) as held:
            assert held
            raise RuntimeError("boom")
    with advisory_lock(engine, TENANT_TICK_NAMESPACE, 4244) as again:
        assert again is True


# ── the tick ─────────────────────────────────────────────────────────────────


def _patch_tenant_session(monkeypatch, db_session):
    from core.services.tenant_database_manager import tenant_db_manager

    factory = sessionmaker(bind=db_session.get_bind())
    monkeypatch.setattr(tenant_db_manager, "get_tenant_session", lambda tenant_id: factory)


def test_a_tenant_being_processed_elsewhere_is_skipped(db_session, monkeypatch):
    _patch_tenant_session(monkeypatch, db_session)
    svc = ReminderBackgroundService()
    ran = []
    monkeypatch.setattr(svc, "_run_tenant_tick", lambda db, tenant_id: ran.append(tenant_id) or {"ok": True})

    with advisory_lock(db_session.get_bind(), TENANT_TICK_NAMESPACE, 4245):  # the other replica
        result = svc._process_tenant_reminders_sync(4245)

    assert result["skipped"] == "locked_elsewhere" and ran == []


def test_a_free_tenant_is_processed_and_the_lock_is_given_back(db_session, monkeypatch):
    _patch_tenant_session(monkeypatch, db_session)
    svc = ReminderBackgroundService()
    monkeypatch.setattr(svc, "_run_tenant_tick", lambda db, tenant_id: {"tenant_id": tenant_id, "ok": True})

    assert svc._process_tenant_reminders_sync(4246) == {"tenant_id": 4246, "ok": True}
    with advisory_lock(db_session.get_bind(), TENANT_TICK_NAMESPACE, 4246) as again:
        assert again is True


def test_the_tick_runs_off_the_event_loop(monkeypatch):
    svc = ReminderBackgroundService()
    seen = {}

    def slow_sync(tenant_id):
        seen["thread"] = threading.current_thread()
        time.sleep(0.3)  # a whole tick of database and network work
        return {"tenant_id": tenant_id}

    monkeypatch.setattr(svc, "_process_tenant_reminders_sync", slow_sync)

    async def scenario():
        beats = 0

        async def heartbeat():
            nonlocal beats
            while True:
                await asyncio.sleep(0.01)
                beats += 1

        task = asyncio.create_task(heartbeat())
        loop_thread = threading.current_thread()
        result = await svc._process_tenant_reminders(7)
        task.cancel()
        return loop_thread, beats, result

    loop_thread, beats, result = asyncio.run(scenario())
    assert result == {"tenant_id": 7}
    assert seen["thread"] is not loop_thread
    assert beats >= 10  # the loop kept serving other work while the tick ran


# ── dunning: claim before sending ────────────────────────────────────────────

CADENCE = [3, 7]


@pytest.fixture
def email(monkeypatch):
    svc = Mock()
    svc.send_email.return_value = True
    svc.config = SimpleNamespace(from_email="billing@acme.com", from_name="Acme")
    monkeypatch.setattr(dunning, "build_tenant_email_service", lambda db: svc)
    return svc


def _setup(db, *, invoices=1):
    db.add(Settings(key="invoice_settings", value={"payment_reminders_enabled": True, "reminder_cadence": CADENCE}))
    client = Client(name="Payer Co", email="payer@example.com", balance=0.0)
    db.add(client)
    db.commit()
    created = []
    for n in range(invoices):
        inv = Invoice(
            number=f"DUN-{n}", amount=300.0, subtotal=300.0, currency="USD", status="overdue",
            due_date=datetime.now(timezone.utc) - timedelta(days=5), client_id=client.id,
        )
        db.add(inv)
        db.commit()
        created.append(inv.id)
    return created


def _offset(engine, inv_id):
    other = sessionmaker(bind=engine)()
    try:
        return other.query(Invoice.reminder_last_offset).filter(Invoice.id == inv_id).scalar()
    finally:
        other.close()


def test_a_worker_with_a_stale_view_cannot_send_a_step_that_was_already_taken(db_session, email):
    (inv_id,) = _setup(db_session)
    engine = db_session.get_bind()
    other_db = sessionmaker(bind=engine)()
    try:
        stale = other_db.query(Invoice).filter(Invoice.id == inv_id).one()  # offset still None here
        assert stale.reminder_last_offset is None

        assert InvoiceDunningService(db_session).process()["sent"] == 1  # the first worker sends step 3
        assert email.send_email.call_count == 1

        email_b = Mock()
        email_b.send_email.return_value = True
        email_b.config = email.config
        sent = InvoiceDunningService(other_db)._maybe_send(
            stale, CADENCE, datetime.now(timezone.utc).date(), email_b, "Acme", None,
            dunning.get_invoice_branding(other_db),
        )
        assert sent is False
        email_b.send_email.assert_not_called()  # the second worker never emails
    finally:
        other_db.close()


def test_a_failed_send_gives_the_step_back_so_the_next_tick_retries(db_session, email):
    (inv_id,) = _setup(db_session)
    email.send_email.return_value = False

    assert InvoiceDunningService(db_session).process()["sent"] == 0
    assert _offset(db_session.get_bind(), inv_id) is None

    email.send_email.return_value = True
    assert InvoiceDunningService(db_session).process()["sent"] == 1
    assert _offset(db_session.get_bind(), inv_id) == 3


def test_an_exception_while_sending_gives_the_step_back(db_session, email):
    (inv_id,) = _setup(db_session)
    email.send_email.side_effect = RuntimeError("provider down")

    assert InvoiceDunningService(db_session).process()["sent"] == 0
    assert _offset(db_session.get_bind(), inv_id) is None


def test_reminders_already_sent_stay_recorded_when_a_later_invoice_fails(db_session, email):
    first, second = _setup(db_session, invoices=2)
    calls = {"n": 0}

    def send(message):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("provider down")
        return True

    email.send_email.side_effect = send

    stats = InvoiceDunningService(db_session).process()

    assert stats["sent"] == 1
    engine = db_session.get_bind()
    assert _offset(engine, first) == 3  # committed with its own send, not at the end of the batch
    assert _offset(engine, second) is None  # released, will be retried
