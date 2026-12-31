"""Wait until the consumer has caught up, then print row counts and DLQ size."""

import argparse
import time

import psycopg
from confluent_kafka import Consumer, KafkaError, KafkaException, TopicPartition

from f1tp import config

# A broker that has just started answers with these until it has loaded the consumer group
COORDINATOR_NOT_READY = {
    KafkaError.COORDINATOR_LOAD_IN_PROGRESS,
    KafkaError.COORDINATOR_NOT_AVAILABLE,
    KafkaError.NOT_COORDINATOR,
}


def committed(consumer: Consumer, partitions: list[TopicPartition], patience: float = 15):
    """Committed offsets, retrying for up to `patience` seconds while the group is loading."""
    deadline = time.monotonic() + patience
    while True:
        try:
            return consumer.committed(partitions, timeout=10)
        except KafkaException as exc:
            if exc.args[0].code() not in COORDINATOR_NOT_READY or time.monotonic() > deadline:
                raise
        time.sleep(0.2)


def lag(consumer: Consumer, topic: str) -> int:
    partitions = [TopicPartition(topic, p) for p in range(config.PARTITIONS)]
    total = 0
    for tp in committed(consumer, partitions):
        _, high = consumer.get_watermark_offsets(tp, timeout=10)
        total += high - max(tp.offset, 0)
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    consumer = Consumer(
        {"bootstrap.servers": config.KAFKA_BOOTSTRAP, "group.id": config.CONSUMER_GROUP}
    )
    deadline = time.monotonic() + args.timeout
    while (remaining := lag(consumer, config.TELEMETRY_TOPIC)) > 0:
        if time.monotonic() > deadline:
            raise SystemExit(f"consumer still {remaining} messages behind")
        time.sleep(1)
    dlq = 0
    for p in range(config.PARTITIONS):
        low, high = consumer.get_watermark_offsets(TopicPartition(config.DLQ_TOPIC, p), timeout=10)
        dlq += high - low
    consumer.close()
    with psycopg.connect(config.DATABASE_URL) as conn:
        for table in ("car_data", "laps"):
            count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            print(f"{table}: {count} rows")
    print(f"dead-letter messages: {dlq}")


if __name__ == "__main__":
    main()
