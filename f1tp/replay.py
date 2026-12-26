"""Replay a downloaded race into Kafka in race-time order."""

import argparse
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from confluent_kafka import Producer

from f1tp import config, events
from f1tp.fetch import parse_drivers
from f1tp.kafka_util import ensure_topics


def _read(path: Path) -> list[dict]:
    return json.loads(path.read_text()) if path.exists() else []


def load_events(
    race_dir: Path, drivers: list[int] | None = None
) -> list[tuple[datetime | None, dict]]:
    """All events of the chosen drivers (None: every downloaded one), sorted by race time."""
    if drivers is None:
        drivers = sorted(int(p.stem.split("_")[-1]) for p in race_dir.glob("car_data_*.json"))
    merged = []
    lap_starts: dict[tuple[int, int], datetime] = {}
    for number in drivers:
        info = _read(race_dir / f"drivers_{number}.json")[0]
        driver = info["name_acronym"]
        if "session_key" in info:
            merged.append((None, info | {"type": "driver"}))
        laps = _read(race_dir / f"laps_{number}.json")
        for row in laps:
            if row.get("date_start"):
                lap_starts[number, row["lap_number"]] = events.parse_ts(row["date_start"])
        for row in laps:
            event = row | {"type": "lap", "driver": driver}
            when = events.event_time(event)
            # A lap without a start time is over when the next one starts
            merged.append((when or lap_starts.get((number, row["lap_number"] + 1)), event))
        for row in _read(race_dir / f"car_data_{number}.json"):
            event = row | {"type": "car_data", "driver": driver}
            merged.append((events.event_time(event), event))
        # Every second sample (~2 Hz) is enough to draw cars on a map and halves the volume
        for row in _read(race_dir / f"location_{number}.json")[::2]:
            event = row | {"type": "location"}
            merged.append((events.parse_ts(event["date"]), event))
    chosen = set(drivers)
    for name, kind in (
        ("position", "position"),
        ("intervals", "interval"),
        ("pit", "pit"),
        ("stints", "stint"),
        ("race_control", "race_control"),
        ("weather", "weather"),
    ):
        for row in _read(race_dir / f"{name}.json"):
            if kind not in ("race_control", "weather") and row["driver_number"] not in chosen:
                continue
            event = row | {"type": kind}
            if kind == "stint":
                # Known when the stint begins; where it ends is still in the future
                event.pop("lap_end", None)
                when = lap_starts.get((row["driver_number"], row["lap_start"]))
            else:
                when = events.parse_ts(row["date"])
                if kind == "pit":  # the duration is known only at pit exit
                    when += timedelta(seconds=row.get("lane_duration") or 0)
            merged.append((when, event))
    # Events without a time go first; the sort is stable
    merged.sort(key=lambda pair: pair[0].timestamp() if pair[0] else 0.0)
    return merged


def start_of_lap(timeline, lap: int) -> datetime | None:
    """When the first car started this lap."""
    starts = [
        events.parse_ts(e["date_start"])
        for _, e in timeline
        if e["type"] == "lap" and e["lap_number"] == lap and e.get("date_start")
    ]
    return min(starts, default=None)


def delay_for(event_ts: datetime, first_ts: datetime, speed: float, elapsed: float) -> float:
    """Seconds to wait so the event is sent at `speed` times race pace."""
    return max(0.0, (event_ts - first_ts).total_seconds() / speed - elapsed)


def key_for(event: dict) -> str:
    # One driver -> one partition -> that driver's samples stay ordered
    return f"{event['session_key']}:{event.get('driver_number') or 'track'}"


def replay(
    timeline, speed: float, topic: str = config.TELEMETRY_TOPIC, start_at: datetime | None = None
) -> int:
    """Send the timeline. With `start_at`, everything before it is sent without waiting."""
    ensure_topics(topic)
    errors = []

    def on_delivery(err, _msg):
        if err:
            errors.append(err)

    producer = Producer(
        {
            "bootstrap.servers": config.KAFKA_BOOTSTRAP,
            "enable.idempotence": True,
            "linger.ms": 5,
            "compression.type": "lz4",
        }
    )
    first_ts = start_at or next((ts for ts, _ in timeline if ts), None)
    started = None
    for ts, event in timeline:
        if speed > 0 and ts and ts >= first_ts:
            started = started or time.monotonic()
            wait = delay_for(ts, first_ts, speed, time.monotonic() - started)
            if wait:
                producer.poll(0)
                time.sleep(wait)
        payload = json.dumps(event, separators=(",", ":"))
        while True:
            try:
                producer.produce(topic, payload, key=key_for(event), on_delivery=on_delivery)
                break
            except BufferError:  # local queue full: let deliveries drain
                producer.poll(0.1)
        producer.poll(0)
    remaining = producer.flush(60)
    if remaining or errors:
        raise RuntimeError(f"{remaining} undelivered, {len(errors)} delivery errors: {errors[:3]}")
    return len(timeline)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=int, default=9590)
    parser.add_argument("--drivers", type=parse_drivers, default=[16, 81])
    parser.add_argument("--speed", type=float, default=0, help="x race pace; 0 = max")
    parser.add_argument("--from-lap", type=int, help="send earlier events instantly")
    args = parser.parse_args()
    timeline = load_events(Path(config.DATA_DIR) / str(args.session), args.drivers)
    started = time.monotonic()
    start_at = start_of_lap(timeline, args.from_lap) if args.from_lap else None
    if args.from_lap and not start_at:
        raise SystemExit(f"no start time for lap {args.from_lap}")
    count = replay(timeline, args.speed, start_at=start_at)
    print(f"replayed {count} events in {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    main()
