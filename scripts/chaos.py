"""Kill consumers and stop the database while a backlog is being written, then check the result.

Uses synthetic data and its own topics and consumer group. It stops and restarts this project's
consumer and db containers, and puts the normal consumer back at the end.
"""

import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

RUN = f"chaos-{uuid.uuid4().hex[:8]}"
# Must be set before f1tp.config is imported; docker compose reads the same variables
CHAOS_ENV = {
    "TELEMETRY_TOPIC": f"{RUN}.telemetry",
    "DLQ_TOPIC": f"{RUN}.dlq",
    "CONSUMER_GROUP": RUN,
    "BATCH_SIZE": "10",  # small batches so the faults land in the middle of the work
}
NORMAL_ENV = dict(os.environ)
os.environ.update(CHAOS_ENV)

import psycopg  # noqa: E402
from confluent_kafka import Consumer, Producer, TopicPartition  # noqa: E402

from f1tp import config, status  # noqa: E402
from f1tp.replay import load_events, replay  # noqa: E402
from tests.fixtures.synthetic import write_race  # noqa: E402

SESSION = 999_998
SAMPLES = 60_000  # per driver
BAD_MESSAGES = 5
DB_OUTAGE_SECONDS = 30


def compose(*args: str, env=None) -> None:
    subprocess.run(["docker", "compose", *args], check=True, capture_output=True, env=env)


def query(sql: str):
    with psycopg.connect(config.DATABASE_URL, connect_timeout=5) as conn:
        return conn.execute(sql, {"s": SESSION}).fetchall()


def stored() -> int:
    return query("SELECT count(*) FROM car_data WHERE session_key = %(s)s")[0][0]


def wipe() -> None:
    with psycopg.connect(config.DATABASE_URL) as conn:
        for table in ("car_data", "laps"):
            conn.execute(f"DELETE FROM {table} WHERE session_key = %s", [SESSION])


def wait_until_stored(target: int, timeout: float = 180) -> int:
    deadline = time.monotonic() + timeout
    while (count := stored()) < target:
        if time.monotonic() > deadline:
            raise SystemExit(f"FAIL: stuck at {count} rows, waiting for {target}")
        time.sleep(0.05)
    return count


def inject(fault: str, at: float, total: int) -> None:
    count = wait_until_stored(int(total * at))
    if count >= total:
        raise SystemExit(f"FAIL: '{fault}' came after all rows were written; raise SAMPLES")
    print(f"[{count:>6}/{total} rows] {fault}")


def restart_count() -> int:
    """How often Docker's restart policy has restarted the consumer after a crash."""
    ids = subprocess.check_output(["docker", "compose", "ps", "-aq", "consumer"], text=True).split()
    out = subprocess.check_output(["docker", "inspect", "-f", "{{.RestartCount}}", *ids], text=True)
    return sum(map(int, out.split()))


def dlq_sources() -> tuple[set[bytes], int]:
    """Distinct source offsets in the DLQ, and how many messages it holds."""
    reader = Consumer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "group.id": f"{RUN}-check",
            "enable.auto.commit": False,
        }
    )
    parts = [TopicPartition(config.DLQ_TOPIC, p, 0) for p in range(config.PARTITIONS)]
    size = sum(reader.get_watermark_offsets(p, timeout=10)[1] for p in parts)
    reader.assign(parts)
    messages = reader.consume(size, timeout=20)
    reader.close()
    return {dict(m.headers())["source"] for m in messages}, size


def main() -> None:
    compose("build", "consumer")  # never test a stale image
    compose("up", "-d", "--wait", "kafka", "db", env=NORMAL_ENV)
    compose("stop", "consumer")
    wipe()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            timeline = load_events(write_race(Path(tmp), SESSION, samples=SAMPLES), [7, 8])
        replay(timeline, speed=0, topic=config.TELEMETRY_TOPIC)
        bad = Producer({"bootstrap.servers": config.KAFKA_BOOTSTRAP})
        for i in range(BAD_MESSAGES):
            bad.produce(config.TELEMETRY_TOPIC, f"{{broken {i}".encode(), key=str(i))
        assert bad.flush(10) == 0
        expected = {
            (e["driver_number"], ts, e["speed"]) for ts, e in timeline if e["type"] == "car_data"
        }
        total = len(expected)
        started = time.monotonic()
        compose("up", "-d", "consumer")

        wait_until_stored(1)
        banner = f"consuming {config.TELEMETRY_TOPIC} (batch size {config.BATCH_SIZE})"
        logs = subprocess.check_output(["docker", "compose", "logs", "consumer"]).decode()
        if banner not in logs:
            raise SystemExit("FAIL: the consumer is not running the current code and settings")

        for at in (0.10, 0.25):
            inject("SIGKILL consumer, then restart", at, total)
            compose("kill", "consumer")
            compose("up", "-d", "consumer")

        inject("scale to 2 consumers (rebalance)", 0.40, total)
        compose("up", "-d", "--scale", "consumer=2", "consumer")
        inject("scale back to 1 consumer (rebalance)", 0.55, total)
        compose("up", "-d", "--scale", "consumer=1", "consumer")

        inject(f"stop database for {DB_OUTAGE_SECONDS}s", 0.70, total)
        compose("stop", "db")
        time.sleep(DB_OUTAGE_SECONDS)
        crashes = restart_count()
        compose("start", "db")
        compose("up", "-d", "--wait", "db")
        print(f"consumer crashed and was restarted {crashes} times during the outage")
        if not crashes:
            raise SystemExit("FAIL: the outage never reached the consumer")

        inject("SIGKILL consumer, then restart", 0.85, total)
        compose("kill", "consumer")
        compose("up", "-d", "consumer")

        wait_until_stored(total)
        probe = Consumer(
            {"bootstrap.servers": config.KAFKA_BOOTSTRAP, "group.id": config.CONSUMER_GROUP}
        )
        deadline = time.monotonic() + 120
        while (behind := status.lag(probe, config.TELEMETRY_TOPIC)) > 0:
            if time.monotonic() > deadline:
                raise SystemExit(f"FAIL: consumer still {behind} messages behind")
            time.sleep(1)
        probe.close()
        elapsed = time.monotonic() - started

        rows = query("SELECT driver_number, ts, speed FROM car_data WHERE session_key = %(s)s")
        laps = query("SELECT count(*) FROM laps WHERE session_key = %(s)s")[0][0]
        sources, dlq_size = dlq_sources()
        missing, extra = expected - set(rows), len(rows) - len(set(rows) & expected)
        print(f"rows {len(rows)}/{total}, missing {len(missing)}, extra {extra}, laps {laps}/2")
        print(f"DLQ: {len(sources)}/{BAD_MESSAGES} distinct bad messages, {dlq_size} entries")
        print(f"all rows written and lag 0 after {elapsed:.0f}s, faults included")
        if missing or extra or laps != 2 or len(sources) != BAD_MESSAGES:
            raise SystemExit("FAIL")
        print("PASS")
    finally:
        compose("start", "db")
        compose("up", "-d", "--wait", "db", env=NORMAL_ENV)
        compose("up", "-d", "--scale", "consumer=1", "consumer", env=NORMAL_ENV)
        wipe()


if __name__ == "__main__":
    main()
