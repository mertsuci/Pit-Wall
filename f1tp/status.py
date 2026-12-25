"""Wait until the consumer has caught up, then print row counts and DLQ size."""

import argparse
import time

import psycopg
from confluent_kafka import Consumer, TopicPartition

from f1tp import config


def lag(consumer: Consumer, topic: str) -> int:
    partitions = [TopicPartition(topic, p) for p in range(config.PARTITIONS)]
    total = 0
    for tp in consumer.committed(partitions, timeout=10):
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
