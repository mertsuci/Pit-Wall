"""Prometheus metrics of the consumer."""

import time

from prometheus_client import Counter, Gauge, Histogram

CONSUMED = Counter("f1tp_messages_consumed_total", "Messages committed")
DEAD = Counter("f1tp_messages_dead_lettered_total", "Messages sent to the DLQ")
LAG = Gauge("f1tp_consumer_lag", "Unread messages in the partitions this consumer owns")
BATCH_SECONDS = Histogram(
    "f1tp_batch_seconds",
    "Time to validate, write and commit one batch",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
LATENCY = Histogram(
    "f1tp_end_to_end_latency_seconds",
    "Producer send to offset commit",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 10, 30, 60),
)


def observe(messages, dead: int, batch_seconds: float, lag: int) -> None:
    now = time.time()
    CONSUMED.inc(len(messages))
    DEAD.inc(dead)
    LAG.set(lag)
    BATCH_SECONDS.observe(batch_seconds)
    for msg in messages:
        _, sent_ms = msg.timestamp()  # set by the producer
        LATENCY.observe(max(0.0, now - sent_ms / 1000))
