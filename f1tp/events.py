"""Message contract between producer and consumer, and validation of it."""

from datetime import datetime, timedelta


class InvalidEvent(ValueError):
    """The message can never be stored; it belongs in the dead-letter queue."""


def parse_ts(value) -> datetime:
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise InvalidEvent(f"bad timestamp: {value!r}") from exc
    if ts.tzinfo is None:
        raise InvalidEvent(f"timestamp without timezone: {value!r}")
    return ts


def _int(row: dict, key: str, low: int, high: int, required: bool = True) -> int | None:
    value = row.get(key)
    if value is None and not required:
        return None
    if type(value) is not int or not low <= value <= high:
        raise InvalidEvent(f"bad {key}: {value!r}")
    return value


def _seconds(row: dict, key: str) -> float | None:
    value = row.get(key)
    if value is None:
        return None
    if type(value) not in (int, float) or not 0 < value < 36_000:
        raise InvalidEvent(f"bad {key}: {value!r}")
    return float(value)


def _pedal(row: dict, key: str) -> int | None:
    """The source sometimes sends 104 for throttle/brake. Keep the sample, drop that value."""
    value = _int(row, key, 0, 255, required=False)
    return value if value is None or value <= 100 else None


def _identity(row: dict) -> dict:
    driver = row.get("driver")
    if not isinstance(driver, str) or not driver or "\x00" in driver:
        raise InvalidEvent(f"bad driver: {driver!r}")
    return {
        "session_key": _int(row, "session_key", 1, 2**31 - 1),
        "driver_number": _int(row, "driver_number", 1, 99),
        "driver": driver,
    }


def validate(event) -> tuple[str, dict]:
    """Return (table, row) for a decoded message, or raise InvalidEvent."""
    if not isinstance(event, dict):
        raise InvalidEvent("not a JSON object")
    kind = event.get("type")
    if kind == "car_data":
        return "car_data", _identity(event) | {
            "ts": parse_ts(event.get("date")),
            "speed": _int(event, "speed", 0, 450),
            "throttle": _pedal(event, "throttle"),
            "brake": _pedal(event, "brake"),
            "rpm": _int(event, "rpm", 0, 20_000, required=False),
            "gear": _int(event, "n_gear", 0, 8, required=False),
            "drs": _int(event, "drs", 0, 20, required=False),
        }
    if kind == "lap":
        start = event.get("date_start")
        pit_out = event.get("is_pit_out_lap")
        if pit_out is not None and type(pit_out) is not bool:
            raise InvalidEvent(f"bad is_pit_out_lap: {pit_out!r}")
        return "laps", _identity(event) | {
            "lap_number": _int(event, "lap_number", 1, 200),
            "date_start": None if start is None else parse_ts(start),
            "lap_duration": _seconds(event, "lap_duration"),
            "sector_1": _seconds(event, "duration_sector_1"),
            "sector_2": _seconds(event, "duration_sector_2"),
            "sector_3": _seconds(event, "duration_sector_3"),
            "is_pit_out_lap": pit_out,
        }
    raise InvalidEvent(f"unknown type: {kind!r}")


def event_time(event: dict) -> datetime | None:
    """When the event happens in race time. A lap is known only once it is finished."""
    if event["type"] == "car_data":
        return parse_ts(event["date"])
    if event.get("date_start") is None:
        return None
    return parse_ts(event["date_start"]) + timedelta(seconds=event.get("lap_duration") or 0)
