"""Kafka -> TimescaleDB writer.

At-least-once delivery + idempotent inserts: offsets are committed only after the batch is in the
database (and bad messages are in the DLQ). A crash in between means the batch is read again, and
the primary keys drop the duplicates.

Errors are not handled here on purpose: if the database or the commit fails, the process exits
without committing, Docker restarts it, and it resumes from the last committed offset.
"""

import json
import logging
import signal
import time
from collections import defaultdict

import psycopg
from confluent_kafka import Consumer, KafkaException, Producer
from prometheus_client import start_http_server

from f1tp import config, db, events, metrics
from f1tp.kafka_util import ensure_topics

log = logging.getLogger("consumer")


def split_batch(messages) -> tuple[dict[str, list[dict]], list[tuple[object, str]]]:
    """Separate a batch into rows per table and (message, reason) rejects."""
    rows: dict[str, list[dict]] = defaultdict(list)
    rejected = []
    for msg in messages:
        try:
            table, row = events.validate(json.loads(msg.value()))
        except (events.InvalidEvent, ValueError, TypeError) as exc:
            rejected.append((msg, str(exc)))
        else:
            rows[table].append(row)
    return rows, rejected


def send_to_dlq(producer: Producer, rejected, topic: str) -> None:
    for msg, reason in rejected:
        producer.produce(
            topic,
            msg.value(),
            key=msg.key(),
            headers={
                "error": reason[:500],
                "source": f"{msg.topic()}/{msg.partition()}/{msg.offset()}",
            },
        )
    if producer.flush(30):
        raise RuntimeError("could not deliver to the DLQ; offsets not committed")


def local_lag(consumer: Consumer) -> int:
    """Messages not yet read in the partitions this consumer owns (no extra broker calls)."""
    total = 0
    for tp in consumer.position(consumer.assignment()):
        _, high = consumer.get_watermark_offsets(tp, cached=True)
        if tp.offset >= 0 and high >= 0:
            total += max(high - tp.offset, 0)
    return total


def run(
    stop,
    topic: str = config.TELEMETRY_TOPIC,
    dlq_topic: str = config.DLQ_TOPIC,
    group: str = config.CONSUMER_GROUP,
    batch_size: int = config.BATCH_SIZE,
    poll_timeout: float = config.POLL_TIMEOUT,
    database_url: str = config.DATABASE_URL,
    on_commit=None,
    on_assign=None,
) -> None:
    ensure_topics(topic, dlq_topic)
    consumer = Consumer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
            "session.timeout.ms": config.SESSION_TIMEOUT_MS,
            "heartbeat.interval.ms": config.SESSION_TIMEOUT_MS // 4,
        }
    )
    dlq = Producer({"bootstrap.servers": config.KAFKA_BOOTSTRAP, "enable.idempotence": True})
    if on_assign:
        consumer.subscribe([topic], on_assign=lambda *_: on_assign())
    else:
        consumer.subscribe([topic])
    try:
        with psycopg.connect(database_url, autocommit=True, connect_timeout=5) as conn:
            log.info("consuming %s (batch size %d)", topic, batch_size)
            processed, last_report = 0, time.monotonic()
            while not stop():
                if processed and time.monotonic() - last_report >= 5:
                    log.info("processed %d messages, lag %d", processed, local_lag(consumer))
                    processed, last_report = 0, time.monotonic()
                messages = consumer.consume(batch_size, timeout=poll_timeout)
                if not messages:
                    metrics.LAG.set(local_lag(consumer))
                    continue
                batch_started = time.monotonic()
                for msg in messages:
                    if msg.error():
                        raise KafkaException(msg.error())
                rows, rejected = split_batch(messages)
                db.write_batch(conn, rows)
                if rejected:
                    send_to_dlq(dlq, rejected, dlq_topic)
                    log.warning("sent %d messages to %s", len(rejected), dlq_topic)
                consumer.commit(asynchronous=False)
                processed += len(messages)
                elapsed = time.monotonic() - batch_started
                metrics.observe(messages, len(rejected), elapsed, local_lag(consumer))
                if on_commit:
                    on_commit(messages)
    finally:
        consumer.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stopping = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.append(True))
    start_http_server(config.METRICS_PORT)
    run(lambda: bool(stopping))


if __name__ == "__main__":
    main()
