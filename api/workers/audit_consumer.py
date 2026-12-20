"""
Audit Consumer for asynchronous anomaly detection and fraud prevention.
Processes forensic audit tasks from Kafka and runs the AnomalyDetectionService.
"""

import json
import logging
import os
import signal
import sys
import asyncio
from typing import Optional, Dict, Any
from dataclasses import dataclass
from datetime import datetime, timezone

from core.models.database import clear_tenant_context, set_tenant_context
from core.services.tenant_database_manager import tenant_db_manager
from commercial.anomaly_detection.service import AnomalyDetectionService

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("audit_worker")


@dataclass
class AuditConfig:
    """Configuration for Audit processing"""

    kafka_bootstrap_servers: str = os.getenv(
        "KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"
    )
    kafka_topic: str = os.getenv("KAFKA_FRAUD_AUDIT_TOPIC", "fraud_audit")
    kafka_group: str = os.getenv("KAFKA_AUDIT_GROUP", "invoice-app-audit")
    # Messages that still fail after max_attempts tries (and ones that can never be
    # processed, such as unreadable payloads) are parked on this topic for inspection.
    kafka_dlq_topic: str = os.getenv("KAFKA_FRAUD_AUDIT_DLQ_TOPIC", "fraud_audit_dlq")
    max_attempts: int = 3
    retry_backoff_seconds: float = 2.0


class AuditConsumer:
    def __init__(self, config: AuditConfig):
        self.config = config
        self.running = True
        self.consumer = None
        self.producer = None
        # (topic, partition, offset) -> failed attempts so far for that message
        self._attempts: Dict[tuple, int] = {}
        self._setup_signal_handlers()

    def _setup_signal_handlers(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, self._handle_exit)

    def _handle_exit(self, signum, frame):
        logger.info(f"Received signal {signum}, shutting down...")
        self.running = False

    async def _ensure_topic_exists(self):
        """Ensure the audit topic and its dead-letter topic exist"""
        try:
            from confluent_kafka.admin import AdminClient, NewTopic

            admin = AdminClient({"bootstrap.servers": self.config.kafka_bootstrap_servers})
            md = admin.list_topics(timeout=5)

            for topic in (self.config.kafka_topic, self.config.kafka_dlq_topic):
                if topic in md.topics and not md.topics[topic].error:
                    logger.debug(f"Kafka topic '{topic}' already exists")
                    continue

                partitions = 1
                replication_factor = 1
                new_topic = NewTopic(topic=topic, num_partitions=partitions, replication_factor=replication_factor)
                fut = admin.create_topics([new_topic]).get(topic)
                try:
                    fut.result(timeout=10)
                    logger.info(f"Created Kafka topic '{topic}' (partitions={partitions}, rf={replication_factor})")
                except Exception as e:
                    logger.warning(f"Topic creation for '{topic}' may have failed or already exists: {e}")

        except Exception as e:
            logger.warning(f"Unable to ensure Kafka topics: {e}")

    async def start(self):
        """Initialize and start the Kafka consumer loop"""
        try:
            from confluent_kafka import Consumer, KafkaError
        except ImportError:
            logger.error("confluent-kafka not installed. Audit worker cannot start.")
            return 1

        # Ensure topic exists
        await self._ensure_topic_exists()

        conf = {
            "bootstrap.servers": self.config.kafka_bootstrap_servers,
            "group.id": self.config.kafka_group,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }

        self.consumer = Consumer(conf)
        self.consumer.subscribe([self.config.kafka_topic])

        logger.info(f"Audit Worker started. Subscribed to {self.config.kafka_topic}")

        try:
            while self.running:
                msg = self.consumer.poll(1.0)
                if msg is None:
                    continue
                if msg.error():
                    if msg.error().code() == KafkaError._PARTITION_EOF:
                        continue
                    else:
                        logger.error(f"Kafka error: {msg.error()}")
                        break

                await self._process_message(msg)

        finally:
            self._cleanup()

        return 0

    async def _process_message(self, message):
        """Process one audit task, then commit it, retry it, or park it on the dead-letter topic.

        An offset is committed only once the message is done with. A failure must never
        let a later message's commit move the offset past it, so a failed message is
        re-read (seek back) up to ``max_attempts`` times and only then dead-lettered.
        """
        key = (message.topic(), message.partition(), message.offset())

        raw = message.value()
        if raw is None:  # a tombstone / empty record: nothing to audit, and nothing to crash on
            await self._dead_letter(message, "record has no value")
            return

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            await self._dead_letter(message, f"undecodable payload: {e}")
            return

        if not isinstance(payload, dict) or not all(
            [payload.get("tenant_id"), payload.get("entity_type"), payload.get("entity_id")]
        ):
            await self._dead_letter(message, "payload is missing tenant_id, entity_type or entity_id")
            return

        try:
            await self._handle_payload(payload)
        except Exception as e:
            attempts = self._attempts.get(key, 0) + 1
            if attempts < self.config.max_attempts:
                self._attempts[key] = attempts
                logger.error(
                    f"Audit message {key} failed (attempt {attempts}/{self.config.max_attempts}); will retry: {e}",
                    exc_info=True,
                )
                self._seek_back(message)
                await asyncio.sleep(self.config.retry_backoff_seconds * attempts)
                return
            self._attempts.pop(key, None)
            logger.error(f"Audit message {key} failed {attempts} times; dead-lettering: {e}", exc_info=True)
            await self._dead_letter(message, f"failed after {attempts} attempts: {e}")
            return

        self._attempts.pop(key, None)
        self.consumer.commit(message=message, asynchronous=False)

    async def _handle_payload(self, payload: Dict[str, Any]) -> None:
        """Run the audit for one decoded, valid message. Raises on any failure."""
        tenant_id = payload.get("tenant_id")
        entity_type = payload.get("entity_type")
        entity_id = payload.get("entity_id")
        reprocess_mode = payload.get("reprocess_mode", False)  # Default to False for normal audit

        logger.info(
            f"Processing audit for {entity_type} {entity_id} in tenant {tenant_id} (reprocess_mode: {reprocess_mode})"
        )

        # Setup database session for tenant
        set_tenant_context(tenant_id)
        try:
            tenant_session = tenant_db_manager.get_tenant_session(tenant_id)()
            try:
                # Resolve entity from DB
                from core.models.models_per_tenant import (
                    Expense,
                    BankStatementTransaction,
                    Invoice,
                )

                entity = None
                if entity_type == "expense":
                    entity = tenant_session.query(Expense).get(entity_id)
                elif entity_type == "bank_statement_transaction":
                    entity = tenant_session.query(BankStatementTransaction).get(entity_id)
                elif entity_type == "invoice":
                    entity = tenant_session.query(Invoice).get(entity_id)

                if not entity:
                    logger.warning(f"Entity {entity_type} {entity_id} not found in tenant {tenant_id}")
                    return

                # Run Anomaly Detection
                service = AnomalyDetectionService(tenant_session)
                created = await service.analyze_entity(entity, entity_type, reprocess_mode=reprocess_mode)
                logger.info(f"Completed audit for {entity_type} {entity_id}")
                # Slice 2: immediate in-app alerts for new high/critical anomalies
                # (suppressed for bulk reprocess; digest catches those).
                from commercial.anomaly_detection.alert_service import AnomalyAlertService
                AnomalyAlertService(tenant_session).notify_new_anomalies(
                    created or [], reprocess_mode=reprocess_mode
                )
            finally:
                tenant_session.close()
        finally:
            # the worker handles many tenants in one process: never leak one into the next message
            clear_tenant_context()

    def _seek_back(self, message) -> None:
        """Make the consumer deliver ``message`` again on the next poll."""
        from confluent_kafka import TopicPartition

        self.consumer.seek(TopicPartition(message.topic(), message.partition(), message.offset()))

    def _publish_dlq(self, message, reason: str) -> bool:
        """Copy the message to the dead-letter topic. True only when Kafka confirmed it."""
        try:
            if self.producer is None:
                from confluent_kafka import Producer

                self.producer = Producer({"bootstrap.servers": self.config.kafka_bootstrap_servers})
            outcome = {"error": None}

            def delivered(err, _msg):
                outcome["error"] = err

            self.producer.produce(
                self.config.kafka_dlq_topic,
                key=message.key(),
                value=message.value(),
                headers=[
                    ("error", reason[:500].encode("utf-8")),
                    ("source", f"{message.topic()}[{message.partition()}]@{message.offset()}".encode("utf-8")),
                ],
                on_delivery=delivered,
            )
            remaining = self.producer.flush(10)
            return remaining == 0 and outcome["error"] is None
        except Exception as e:
            logger.error(f"Could not publish to dead-letter topic: {e}")
            return False

    async def _dead_letter(self, message, reason: str) -> None:
        """Park a message that cannot be processed, then move past it.

        The offset is committed only after the dead-letter copy is confirmed; if that
        fails the message is read again later rather than lost.
        """
        if self._publish_dlq(message, reason):
            logger.error(f"Dead-lettered audit message {message.topic()}[{message.partition()}]@{message.offset()}: {reason}")
            self.consumer.commit(message=message, asynchronous=False)
            return
        self._seek_back(message)
        await asyncio.sleep(self.config.retry_backoff_seconds)

    def _cleanup(self):
        if self.consumer:
            self.consumer.close()
            logger.info("Kafka consumer closed")


async def main_async():
    config = AuditConfig()
    consumer = AuditConsumer(config)
    return await consumer.start()


def main():
    try:
        return asyncio.run(main_async())
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        logger.error(f"Audit Worker failed: {e}")
        return 1


if __name__ == "__main__":
    from core.utils.llm_structured import configure_litellm

    configure_litellm()
    sys.exit(main())
