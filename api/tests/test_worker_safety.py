"""Kafka workers: the audit consumer never loses or silently drops a message, and the review
processor keeps one reviewer per tenant without blocking its event loop."""
from __future__ import annotations

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.models.database import get_tenant_context, set_tenant_context
from core.models.models_per_tenant import Client, Invoice
from core.utils.advisory_lock import TENANT_REVIEW_NAMESPACE, advisory_lock
from workers import audit_consumer as ac
from workers import review_processor as rp


@pytest.fixture(autouse=True)
def _plain_columns(monkeypatch):
    monkeypatch.setenv("ENCRYPTION_ENABLED", "false")
    set_tenant_context(1)


# ── audit consumer ───────────────────────────────────────────────────────────


class FakeMessage:
    def __init__(self, payload: bytes, offset: int = 5):
        self._payload, self._offset = payload, offset

    def topic(self): return "fraud_audit"
    def partition(self): return 0
    def offset(self): return self._offset
    def value(self): return self._payload
    def key(self): return None


GOOD = b'{"tenant_id": 1, "entity_type": "expense", "entity_id": 9}'


@pytest.fixture
def consumer(monkeypatch):
    c = ac.AuditConsumer.__new__(ac.AuditConsumer)
    c.config = ac.AuditConfig(retry_backoff_seconds=0)
    c.running = True
    c.consumer = Mock()
    c.producer = None
    c._attempts = {}
    c.seeks = []
    monkeypatch.setattr(c, "_seek_back", lambda message: c.seeks.append(message.offset()))
    c.dlq = []
    monkeypatch.setattr(c, "_publish_dlq", lambda message, reason: c.dlq.append(reason) or True)
    return c


def test_a_processed_message_is_committed(consumer, monkeypatch):
    monkeypatch.setattr(consumer, "_handle_payload", AsyncMock())

    asyncio.run(consumer._process_message(FakeMessage(GOOD)))

    consumer.consumer.commit.assert_called_once()
    assert consumer.seeks == [] and consumer.dlq == []


def test_a_failed_message_is_read_again_and_not_committed(consumer, monkeypatch):
    monkeypatch.setattr(consumer, "_handle_payload", AsyncMock(side_effect=RuntimeError("db down")))

    asyncio.run(consumer._process_message(FakeMessage(GOOD)))

    consumer.consumer.commit.assert_not_called()  # a later commit must not skip over it
    assert consumer.seeks == [5] and consumer.dlq == []


def test_a_message_that_keeps_failing_is_dead_lettered_then_committed(consumer, monkeypatch):
    monkeypatch.setattr(consumer, "_handle_payload", AsyncMock(side_effect=RuntimeError("bad data")))
    message = FakeMessage(GOOD)

    for _ in range(consumer.config.max_attempts):
        asyncio.run(consumer._process_message(message))

    assert len(consumer.dlq) == 1 and "failed after 3 attempts" in consumer.dlq[0]
    consumer.consumer.commit.assert_called_once()  # moved on only after the copy was safe
    assert consumer.seeks == [5, 5]  # retried twice before giving up


@pytest.mark.parametrize("payload", [b"\xff\xfenot json", b"[1, 2]", b'{"tenant_id": 1}'])
def test_a_message_that_can_never_be_processed_goes_straight_to_the_dead_letter_topic(consumer, payload, monkeypatch):
    handler = AsyncMock()
    monkeypatch.setattr(consumer, "_handle_payload", handler)

    asyncio.run(consumer._process_message(FakeMessage(payload)))

    handler.assert_not_called()
    assert len(consumer.dlq) == 1
    consumer.consumer.commit.assert_called_once()


def test_when_the_dead_letter_copy_fails_the_message_is_not_lost(consumer, monkeypatch):
    monkeypatch.setattr(consumer, "_publish_dlq", lambda message, reason: False)

    asyncio.run(consumer._process_message(FakeMessage(b"garbage")))

    consumer.consumer.commit.assert_not_called()
    assert consumer.seeks == [5]  # read again later instead of dropped


def test_one_tenants_context_never_leaks_into_the_next_message(consumer, monkeypatch):
    from core.services.tenant_database_manager import tenant_db_manager

    class Boom:
        def __call__(self):
            raise RuntimeError("tenant database unreachable")

    monkeypatch.setattr(tenant_db_manager, "get_tenant_session", lambda tenant_id: Boom())
    set_tenant_context(None)

    with pytest.raises(RuntimeError):
        asyncio.run(consumer._handle_payload({"tenant_id": 7, "entity_type": "expense", "entity_id": 1}))

    assert get_tenant_context() is None


# ── review processor ─────────────────────────────────────────────────────────


@pytest.fixture
def worker():
    w = rp.ReviewProcessorWorker.__new__(rp.ReviewProcessorWorker)
    w.running = True
    w._kafka_consumer = None
    w.batch_size = 10
    return w


def test_waiting_for_kafka_does_not_block_the_event_loop(worker):
    polled_on = {}

    class SlowConsumer:
        def poll(self, timeout):
            polled_on["thread"] = threading.current_thread()
            time.sleep(0.3)
            worker.running = False
            return None

    worker._kafka_consumer = SlowConsumer()

    async def scenario():
        beats = 0

        async def heartbeat():
            nonlocal beats
            while True:
                await asyncio.sleep(0.01)
                beats += 1

        task = asyncio.create_task(heartbeat())
        loop_thread = threading.current_thread()
        await worker._event_listener_loop()
        task.cancel()
        return loop_thread, beats

    loop_thread, beats = asyncio.run(scenario())
    assert polled_on["thread"] is not loop_thread
    assert beats >= 10  # the periodic poller keeps running while the listener waits


def test_the_poller_skips_a_tenant_another_worker_is_reviewing(worker, db_session, monkeypatch):
    engine = db_session.get_bind()
    master = Mock()
    master.query.return_value.filter.return_value.all.return_value = [SimpleNamespace(id=1, name="t1")]
    monkeypatch.setattr(rp, "get_master_db", lambda: iter([master]))
    monkeypatch.setattr(worker, "_tenant_engine", lambda tenant_id: engine)
    process = AsyncMock(return_value=True)
    monkeypatch.setattr(worker, "process_tenant", process)

    with advisory_lock(engine, TENANT_REVIEW_NAMESPACE, 1):  # another replica, or the event path
        asyncio.run(worker.process_all_tenants())
    process.assert_not_called()

    monkeypatch.setattr(rp, "get_master_db", lambda: iter([master]))
    assert asyncio.run(worker.process_all_tenants()) is True
    process.assert_called_once()  # and the lock was given back afterwards


def _unreviewed_invoice(db):
    client = Client(name="Review Co", email="review@example.com", balance=0.0)
    db.add(client)
    db.commit()
    inv = Invoice(
        number="REV-1", amount=10.0, subtotal=10.0, currency="USD", status="draft",
        due_date=datetime.now(timezone.utc) + timedelta(days=5), client_id=client.id,
        review_status="not_started",
    )
    db.add(inv)
    db.commit()
    return inv.id, client.id


def test_an_event_is_skipped_while_the_poller_holds_the_tenant_and_processed_otherwise(worker, db_session, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    from core.services.tenant_database_manager import tenant_db_manager

    engine = db_session.get_bind()
    inv_id, client_id = _unreviewed_invoice(db_session)
    try:
        monkeypatch.setattr(tenant_db_manager, "get_tenant_session", lambda tenant_id: sessionmaker(bind=engine))
        monkeypatch.setattr(rp.AIConfigService, "is_review_worker_enabled", staticmethod(lambda session: True))
        monkeypatch.setattr(worker, "_tenant_engine", lambda tenant_id: engine)
        single = AsyncMock()
        monkeypatch.setattr(worker, "process_single_invoice", single)
        event = {"tenant_id": 1, "entity_type": "invoice", "entity_id": inv_id}

        with advisory_lock(engine, TENANT_REVIEW_NAMESPACE, 1):  # the poller is mid-tenant
            asyncio.run(worker._process_review_event(event))
        single.assert_not_called()

        asyncio.run(worker._process_review_event(event))
        single.assert_awaited_once()
        assert single.await_args.args[:2] == (1, inv_id)
    finally:
        db_session.rollback()
        db_session.query(Invoice).filter(Invoice.id == inv_id).delete()
        db_session.query(Client).filter(Client.id == client_id).delete()
        db_session.commit()
