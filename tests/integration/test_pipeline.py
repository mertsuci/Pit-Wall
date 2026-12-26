"""Producer -> Kafka -> consumer -> TimescaleDB against the compose services."""

import json
import time
import uuid
from datetime import timedelta

import psycopg
import pytest
from confluent_kafka import Consumer, Producer

from f1tp import config, consumer, status
from f1tp.replay import load_events, replay
from tests.fixtures.synthetic import START, write_race

pytestmark = pytest.mark.integration

SESSION = 999_999  # synthetic, never collides with a real session_key


@pytest.fixture
def names():
    run = uuid.uuid4().hex[:8]
    return {"topic": f"test.{run}", "dlq_topic": f"test.{run}.dlq", "group": f"test-{run}"}


@pytest.fixture
def conn():
    with psycopg.connect(config.DATABASE_URL, autocommit=True) as c:

        def wipe():
            for table in (
                "car_data",
                "laps",
                "drivers",
                "positions",
                "intervals",
                "pit_stops",
                "stints",
            ):
                c.execute(f"DELETE FROM {table} WHERE session_key = %s", [SESSION])

        wipe()
        yield c
        wipe()


def drain(names):
    """Run the real consumer loop until its group has no lag."""
    probe = Consumer({"bootstrap.servers": config.KAFKA_BOOTSTRAP, "group.id": names["group"]})
    deadline = time.monotonic() + 60

    def caught_up():
        assert time.monotonic() < deadline, "consumer did not catch up"
        return status.lag(probe, names["topic"]) == 0

    try:
        consumer.run(caught_up, **names)
    finally:
        probe.close()


def counts(conn):
    return tuple(
        conn.execute(f"SELECT count(*) FROM {t} WHERE session_key = %s", [SESSION]).fetchone()[0]
        for t in ("car_data", "laps")
    )


def test_replaying_twice_does_not_duplicate_rows(tmp_path, names, conn):
    timeline = load_events(write_race(tmp_path, SESSION), [7, 8])
    for _ in range(2):
        replay(timeline, speed=0, topic=names["topic"])
        drain(names)
        assert counts(conn) == (100, 2)


def test_bad_message_goes_to_dlq_and_the_rest_is_stored(tmp_path, names, conn):
    timeline = load_events(write_race(tmp_path, SESSION, drivers=(7,), samples=5), [7])
    replay(timeline, speed=0, topic=names["topic"])
    producer = Producer({"bootstrap.servers": config.KAFKA_BOOTSTRAP})
    producer.produce(names["topic"], b"{broken", key="x")
    assert producer.flush(10) == 0

    drain(names)

    assert counts(conn) == (5, 1)
    reader = Consumer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "group.id": names["group"] + "-dlq",
            "auto.offset.reset": "earliest",
        }
    )
    reader.subscribe([names["dlq_topic"]])
    dead = reader.consume(1, timeout=20)
    reader.close()
    assert dead[0].value() == b"{broken"
    assert dict(dead[0].headers())["source"].startswith(names["topic"].encode())


class Crash(Exception):
    pass


@pytest.mark.parametrize("when", ["before_db_write", "after_db_write"])
def test_crash_before_offset_commit_loses_and_duplicates_nothing(
    tmp_path, names, conn, monkeypatch, when
):
    replay(load_events(write_race(tmp_path, SESSION), [7, 8]), speed=0, topic=names["topic"])
    real_write = consumer.db.write_batch

    def crashing_write(db_conn, rows):
        if when == "after_db_write":
            real_write(db_conn, rows)
        raise Crash

    monkeypatch.setattr(consumer.db, "write_batch", crashing_write)
    with pytest.raises(Crash):
        consumer.run(lambda: False, batch_size=30, **names)
    stored = sum(counts(conn))
    assert (stored > 0) == (when == "after_db_write")

    monkeypatch.setattr(consumer.db, "write_batch", real_write)
    drain(names)
    assert counts(conn) == (100, 2)


def test_duplicates_inside_one_batch_are_dropped(tmp_path, names, conn):
    timeline = load_events(write_race(tmp_path, SESSION, drivers=(7,), samples=5), [7])
    replay(timeline + timeline, speed=0, topic=names["topic"])
    drain(names)
    assert counts(conn) == (5, 1)


def test_timing_tower_shows_the_latest_state(tmp_path, names, conn):
    race = write_race(tmp_path, SESSION, drivers=(7,), samples=5)
    ids = {"session_key": SESSION, "driver_number": 7}
    at = [(START + timedelta(seconds=s)).isoformat() for s in (0, 1)]
    files = {
        "drivers_7": [ids | {"name_acronym": "D7", "team_name": "T", "team_colour": "FFFFFF"}],
        "position": [ids | {"date": at[0], "position": 3}, ids | {"date": at[1], "position": 2}],
        "intervals": [ids | {"date": at[1], "gap_to_leader": "+1 LAP", "interval": 0.5}],
        "stints": [
            ids | {"stint_number": 1, "lap_start": 1, "compound": "HARD", "tyre_age_at_start": 2}
        ],
    }
    for name, rows in files.items():
        (race / f"{name}.json").write_text(json.dumps(rows))
    replay(load_events(race), speed=0, topic=names["topic"])
    drain(names)
    row = conn.execute(
        "SELECT position, gap_laps, interval_s, compound, tyre_age, laps_done, stops "
        "FROM timing_tower WHERE session_key = %s",
        [SESSION],
    ).fetchone()
    # one finished lap on a set that already had 2 laps: now on lap 2 of the stint
    assert row == (2, 1, 0.5, "HARD", 3, 1, 0)


def test_lap_telemetry_view_integrates_distance(tmp_path, names, conn):
    replay(load_events(write_race(tmp_path, SESSION), [7, 8]), speed=0, topic=names["topic"])
    drain(names)
    distances = [
        row[0]
        for row in conn.execute(
            "SELECT distance_m FROM lap_telemetry "
            "WHERE session_key = %s AND driver_number = 7 ORDER BY t",
            [SESSION],
        )
    ]
    assert len(distances) == 50
    assert distances == sorted(distances)
    # 100..149 km/h for 0.25 s steps (first step has dt = 0)
    assert distances[-1] == pytest.approx(sum((100 + n) / 3.6 * 0.25 for n in range(1, 50)), 0.01)
