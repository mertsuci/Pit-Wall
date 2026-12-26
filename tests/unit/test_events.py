import pytest

from f1tp.events import InvalidEvent, validate

SAMPLE = {
    "type": "car_data",
    "session_key": 1,
    "driver_number": 7,
    "driver": "AAA",
    "date": "2030-01-01T12:00:00.100000+00:00",
    "speed": 280,
    "throttle": 99,
    "brake": 0,
    "rpm": 11000,
    "n_gear": 7,
    "drs": 0,
}


def test_valid_sample():
    table, row = validate(SAMPLE)
    assert table == "car_data"
    assert (row["speed"], row["gear"], row["ts"].year) == (280, 7, 2030)


@pytest.mark.parametrize("field", ["throttle", "brake"])
def test_out_of_range_pedal_becomes_null_but_sample_is_kept(field):
    assert validate(SAMPLE | {field: 104})[1][field] is None


@pytest.mark.parametrize(
    "change",
    [
        {"speed": None},
        {"speed": -1},
        {"speed": "280"},
        {"date": "yesterday"},
        {"date": "2030-01-01T12:00:00"},
        {"driver": ""},
        {"driver": "A\x00"},  # PostgreSQL cannot store NUL
        {"session_key": None},
        {"type": "telepathy"},
    ],
)
def test_invalid_events_are_rejected(change):
    with pytest.raises(InvalidEvent):
        validate(SAMPLE | change)


def test_non_object_is_rejected():
    with pytest.raises(InvalidEvent):
        validate([1, 2])
