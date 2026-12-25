"""Kafka -> TimescaleDB writer.

At-least-once delivery + idempotent inserts: offsets are committed only after the batch is in the
database (and bad messages are in the DLQ). A crash in between means the batch is read again, and
the primary keys drop the duplicates.
"""

import json
import logging
import signal

import psycopg
from confluent_kafka import Consumer, KafkaException, Producer

from f1tp import config, db, events
from f1tp.kafka_util import ensure_topics

log = logging.getLogger("consumer")


def split_batch(messages) -> tuple[dict[str, list[dict]], list[tuple[object, str]]]:
    """Separate a batch into rows per table and (message, reason) rejects."""
    rows: dict[str, list[dict]] = {"car_data": [], "laps": []}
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


def run(
    stop,
    topic: str = config.TELEMETRY_TOPIC,
    dlq_topic: str = config.DLQ_TOPIC,
    group: str = config.CONSUMER_GROUP,
    batch_size: int = 1000,
) -> None:
    ensure_topics(topic, dlq_topic)
    consumer = Consumer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "group.id": group,
            "enable.auto.commit": False,
            "auto.offset.reset": "earliest",
        }
    )
    dlq = Producer({"bootstrap.servers": config.KAFKA_BOOTSTRAP, "enable.idempotence": True})
    consumer.subscribe([topic])
    try:
        with psycopg.connect(config.DATABASE_URL, autocommit=True) as conn:
            log.info("consuming %s", topic)
            while not stop():
                messages = consumer.consume(batch_size, timeout=0.5)
                if not messages:
                    continue
                for msg in messages:
                    if msg.error():
                        raise KafkaException(msg.error())
                rows, rejected = split_batch(messages)
                db.write_batch(conn, rows)
                if rejected:
                    send_to_dlq(dlq, rejected, dlq_topic)
                    log.warning("sent %d messages to %s", len(rejected), dlq_topic)
                consumer.commit(asynchronous=False)
    finally:
        consumer.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stopping = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.append(True))
    run(lambda: bool(stopping))


if __name__ == "__main__":
    main()
