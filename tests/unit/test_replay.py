from datetime import timedelta

from f1tp.replay import delay_for, key_for, load_events
from tests.fixtures.synthetic import START, write_race


def test_events_are_merged_in_race_time_order(tmp_path):
    timeline = load_events(write_race(tmp_path, 1, samples=10), [7, 8])
    times = [ts for ts, _ in timeline]
    assert times == sorted(times)
    assert len(timeline) == 2 * (10 + 1)
    # A lap is emitted when it finishes, not when it starts
    assert timeline[-1][1]["type"] == "lap"


def test_delay_scales_with_speed():
    later = START + timedelta(seconds=100)
    assert delay_for(later, START, speed=10, elapsed=4) == 6
    assert delay_for(later, START, speed=10, elapsed=40) == 0


def test_key_groups_by_session_and_driver():
    assert key_for({"session_key": 1, "driver_number": 7}) == "1:7"
