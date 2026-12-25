"""Throughput and end-to-end latency of the Kafka -> consumer -> TimescaleDB path.

Runs the real consumer loop against a throwaway database and its own topics, with synthetic
events shaped like the real ones. The producer runs in a separate process.
"""

import argparse
import json
import math
import multiprocessing
import os
import platform
import statistics
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
from confluent_kafka import Producer

from f1tp import config, consumer
from f1tp.kafka_util import ensure_topics
from f1tp.replay import key_for

DRIVERS = 20
SESSION = 1
START = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


def percentile(sorted_values: list[float], p: float) -> float:
    """Nearest-rank percentile: the smallest value with at least p% of the data at or below it."""
    if not sorted_values:
        raise ValueError("no values")
    rank = math.ceil(p / 100 * len(sorted_values))
    return sorted_values[max(rank, 1) - 1]


def synthetic_event(i: int) -> dict:
    number = i % DRIVERS + 1
    return {
        "type": "car_data",
        "session_key": SESSION,
        "driver_number": number,
        "driver": f"D{number:02}",
        "date": (START + timedelta(milliseconds=270 * (i // DRIVERS))).isoformat(),
        "speed": 80 + i % 260,
        "throttle": i % 101,
        "brake": 100 * (i % 7 == 0),
        "rpm": 9000 + i % 3000,
        "n_gear": 1 + i % 8,
        "drs": 0,
    }


def produce(topic: str, count: int, rate: float, ready=None) -> None:
    """Send `count` events, at `rate` per second (0 = as fast as possible)."""
    if ready and not ready.wait(60):
        raise RuntimeError("consumer never got its partitions")
    producer = Producer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "enable.idempotence": True,
            "linger.ms": 5,
            "compression.type": "lz4",
        }
    )
    started = time.monotonic()
    for i in range(count):
        if rate:
            wait = started + i / rate - time.monotonic()
            if wait > 0:
                producer.poll(0)
                time.sleep(wait)
        event = synthetic_event(i)
        payload = json.dumps(event, separators=(",", ":"))
        while True:
            try:
                producer.produce(topic, payload, key=key_for(event))
                break
            except BufferError:
                producer.poll(0.05)
        producer.poll(0)
    if producer.flush(120):
        raise RuntimeError("undelivered messages")


def fresh_database() -> str:
    """Recreate f1bench from db/init.sql, so every run starts from the same empty state."""
    with psycopg.connect(config.DATABASE_URL, autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS f1bench WITH (FORCE)")
        admin.execute("CREATE DATABASE f1bench")
    url = config.DATABASE_URL.rsplit("/", 1)[0] + "/f1bench"
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(Path("db/init.sql").read_text())
    return url


def run_once(count: int, rate: float, batch_size: int, poll_timeout: float, backlog: bool):
    """One measurement. `backlog`: produce everything first, then time how fast it drains."""
    name = f"bench-{uuid.uuid4().hex[:8]}"
    topic = f"{name}.telemetry"
    ensure_topics(topic, f"{name}.dlq")
    url = fresh_database()
    spawn = multiprocessing.get_context("spawn")
    # Under paced load the consumer must be in its group first, or join time counts as latency
    ready = None if backlog else spawn.Event()
    producer = spawn.Process(target=produce, args=(topic, count, rate, ready))
    commits: list[tuple[float, int]] = []
    latencies: list[float] = []

    def on_commit(messages):
        now = time.time()
        commits.append((now, len(messages)))
        latencies.extend(now - m.timestamp()[1] / 1000 for m in messages)

    started = time.monotonic()

    def done():
        if time.monotonic() - started > 600:
            raise RuntimeError("benchmark run timed out")
        if producer.exitcode not in (None, 0):
            raise RuntimeError("producer failed")
        return sum(n for _, n in commits) >= count

    producer.start()
    if backlog:
        producer.join()
        started = time.monotonic()
    consumer.run(
        done,
        topic=topic,
        dlq_topic=f"{name}.dlq",
        group=name,
        batch_size=batch_size,
        poll_timeout=poll_timeout,
        database_url=url,
        on_commit=on_commit,
        on_assign=ready.set if ready else None,
    )
    producer.join()
    with psycopg.connect(url) as conn:
        stored = conn.execute("SELECT count(*) FROM car_data").fetchone()[0]
    if stored != count:
        raise RuntimeError(f"lost or duplicated rows: {stored} stored, {count} sent")
    # From the first commit, so group joining is not counted
    throughput = (count - commits[0][1]) / (commits[-1][0] - commits[0][0])
    return throughput, commits, latencies


def throughput_table(events: int, runs: int, batch_sizes) -> list[str]:
    lines = [
        "| batch size | median events/s | min | max | spread |",
        "|---:|---:|---:|---:|---:|",
    ]
    for batch in batch_sizes:
        values = [run_once(events, 0, batch, 0.5, backlog=True)[0] for _ in range(runs)]
        median = statistics.median(values)
        spread = (max(values) - min(values)) / median
        lines.append(
            f"| {batch} | {median:,.0f} | {min(values):,.0f} | {max(values):,.0f} | {spread:.1%} |"
        )
        print(lines[-1], flush=True)
    return lines


def latency_table(rates, seconds: int, poll_timeouts, batch: int) -> list[str]:
    lines = [
        "| events/s | poll timeout | p50 ms | p95 ms | p99 ms |",
        "|---:|---:|---:|---:|---:|",
    ]
    for poll_timeout in poll_timeouts:
        for rate in rates:
            _, _, latencies = run_once(rate * seconds, rate, batch, poll_timeout, backlog=False)
            # Drop the first 20%: group join and cold caches
            steady = sorted(latencies[len(latencies) // 5 :])
            p50, p95, p99 = (percentile(steady, p) * 1000 for p in (50, 95, 99))
            lines.append(f"| {rate:,} | {poll_timeout}s | {p50:,.0f} | {p95:,.0f} | {p99:,.0f} |")
            print(lines[-1], flush=True)
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=int, default=600_000, help="per throughput run")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--seconds", type=int, default=30, help="per latency run")
    parser.add_argument("--out", type=Path, default=Path("docs/benchmark-results.md"))
    args = parser.parse_args()

    throughput = throughput_table(args.events, args.runs, (100, 1000, 5000))
    latency = latency_table((100, 1000, 5000), args.seconds, (0.5, 0.05), batch=1000)
    with psycopg.connect(config.DATABASE_URL) as conn:
        server = conn.execute("SHOW server_version").fetchone()[0]
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    args.out.write_text(
        "\n".join(
            [
                "# Benchmark results",
                "",
                f"Generated by `make bench` on {datetime.now(UTC):%Y-%m-%d}.",
                "",
                f"- Host: {os.getenv('BENCH_HOST', 'unknown')}",
                f"- Docker VM: {os.cpu_count()} CPUs, {memory:.1f} GiB, {platform.machine()}",
                f"- Python {platform.python_version()}, PostgreSQL {server}",
                "- One Kafka broker (4 partitions), one consumer, one TimescaleDB, same machine",
                "",
                "## Throughput (backlog drain)",
                "",
                f"{args.events:,} events per run, {args.runs} runs, fresh database each run.",
                "",
                *throughput,
                "",
                "## End-to-end latency (producer send to offset commit)",
                "",
                f"Paced load, {args.seconds}s per row, batch size 1000, first 20% discarded.",
                "",
                *latency,
                "",
            ]
        )
    )
    print(f"written to {args.out}")


if __name__ == "__main__":
    main()
