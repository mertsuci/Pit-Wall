import json

import pytest

from f1tp.events import InvalidEvent, parse_gap, validate
from f1tp.replay import load_events, start_of_lap
from tests.fixtures.synthetic import START, write_race


def test_gap_is_seconds_or_laps():
    assert parse_gap(1.5) == (1.5, None)
    assert parse_gap("+1 LAP") == (None, 1)
    assert parse_gap("+12 LAPS") == (None, 12)
    assert parse_gap(None) == (None, None)
    with pytest.raises(InvalidEvent):
        parse_gap("soon")


def test_track_events_need_no_driver():
    event = {"type": "race_control", "session_key": 1, "date": START.isoformat(), "message": "X"}
    assert validate(event)[0] == "race_control"


def test_stint_is_sent_at_its_start_and_hides_its_end(tmp_path):
    race = write_race(tmp_path, 1, drivers=(7,), samples=10)
    stint = {"session_key": 1, "driver_number": 7, "stint_number": 1, "lap_start": 1}
    (race / "stints.json").write_text(json.dumps([stint | {"lap_end": 30}]))
    timeline = load_events(race)
    when, event = next(pair for pair in timeline if pair[1]["type"] == "stint")
    assert when == START == start_of_lap(timeline, 1)
    assert "lap_end" not in event
