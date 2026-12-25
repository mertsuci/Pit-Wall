import pytest

from f1tp.bench import percentile, synthetic_event
from f1tp.events import validate


def test_nearest_rank_percentile():
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50
    assert percentile(values, 99) == 99
    assert percentile(values, 100) == 100
    assert percentile([7.0], 1) == 7
    with pytest.raises(ValueError):
        percentile([], 50)


def test_synthetic_events_are_valid_and_unique():
    rows = [validate(synthetic_event(i))[1] for i in range(1000)]
    assert len({(r["driver_number"], r["ts"]) for r in rows}) == 1000
