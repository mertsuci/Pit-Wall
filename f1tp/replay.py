"""Replay a downloaded race into Kafka in race-time order."""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from confluent_kafka import Producer

from f1tp import config, events
from f1tp.fetch import parse_drivers
from f1tp.kafka_util import ensure_topics


def load_events(race_dir: Path, drivers: list[int]) -> list[tuple[datetime | None, dict]]:
    """All car_data and lap events of the chosen drivers, merged and sorted by race time."""
    merged = []
    for number in drivers:
        driver = json.loads((race_dir / f"drivers_{number}.json").read_text())[0]["name_acronym"]
        for kind, endpoint in (("car_data", "car_data"), ("lap", "laps")):
            for row in json.loads((race_dir / f"{endpoint}_{number}.json").read_text()):
                event = row | {"type": kind, "driver": driver}
                merged.append((events.event_time(event), event))
    # Laps without a start time go first; the sort is stable
    merged.sort(key=lambda pair: pair[0].timestamp() if pair[0] else 0.0)
    return merged


def delay_for(event_ts: datetime, first_ts: datetime, speed: float, elapsed: float) -> float:
    """Seconds to wait so the event is sent at `speed` times race pace."""
    return max(0.0, (event_ts - first_ts).total_seconds() / speed - elapsed)


def key_for(event: dict) -> str:
    # One driver -> one partition -> that driver's samples stay ordered
    return f"{event['session_key']}:{event['driver_number']}"


def replay(timeline, speed: float, topic: str = config.TELEMETRY_TOPIC) -> int:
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
    first_ts = next((ts for ts, _ in timeline if ts), None)
    started = time.monotonic()
    for ts, event in timeline:
        if speed > 0 and ts:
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
    args = parser.parse_args()
    timeline = load_events(Path(config.DATA_DIR) / str(args.session), args.drivers)
    started = time.monotonic()
    count = replay(timeline, args.speed)
    print(f"replayed {count} events in {time.monotonic() - started:.1f}s")


if __name__ == "__main__":
    main()
