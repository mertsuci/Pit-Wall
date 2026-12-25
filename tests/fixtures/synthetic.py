"""Made-up race data in the same file layout as `f1tp.fetch`. No real F1 data in the repo."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

START = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


def write_race(root: Path, session_key: int, drivers=(7, 8), samples=50) -> Path:
    race = root / str(session_key)
    race.mkdir(parents=True)
    for i, number in enumerate(drivers):
        ids = {"session_key": session_key, "driver_number": number}
        car = [
            ids
            | {
                "date": (START + timedelta(seconds=n * 0.25 + i * 0.1)).isoformat(),
                "speed": 100 + n % 200,
                "throttle": 80,
                "brake": 0,
                "rpm": 10000,
                "n_gear": 5,
                "drs": 0,
            }
            for n in range(samples)
        ]
        lap = ids | {"lap_number": 1, "date_start": START.isoformat(), "lap_duration": 20.0}
        (race / f"drivers_{number}.json").write_text(json.dumps([{"name_acronym": f"D{number}"}]))
        (race / f"car_data_{number}.json").write_text(json.dumps(car))
        (race / f"laps_{number}.json").write_text(json.dumps([lap]))
    return race
