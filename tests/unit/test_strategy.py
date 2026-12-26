import pytest

from f1tp import strategy


def lap(n, seconds, out=False):
    return {"lap_number": n, "lap_duration": seconds, "is_pit_out_lap": out}


def test_pace_ignores_start_pit_laps_and_slow_laps():
    laps = [lap(1, 95), lap(2, 80), lap(3, 82), lap(4, 99), lap(5, 100, out=True), lap(6, 81),
            lap(7, 130)]  # fmt: skip
    assert strategy.pace(laps, pit_laps={4}) == 81


def test_pace_needs_a_clean_lap():
    assert strategy.pace([lap(1, 95)], set()) is None


def test_pit_loss_from_an_observed_stop():
    laps = [lap(2, 80), lap(3, 80), lap(4, 90), lap(5, 94, out=True)]
    assert strategy.pit_loss({16: laps}, {16: {4}}) == 24
    assert strategy.pit_loss({16: laps}, {}) is None


def test_rejoin_between_two_cars():
    gaps = {1: 0.0, 2: 5.0, 3: 20.0, 4: 30.0, 5: None}
    result = strategy.rejoin(2, gaps, loss=22)
    assert result["position"] == 3
    assert result["ahead"] == {"driver": 3, "seconds": 7.0}
    assert result["behind"] == {"driver": 4, "seconds": 3.0}


def test_rejoin_unknown_for_a_lapped_car():
    assert strategy.rejoin(5, {1: 0.0, 5: None}, 22) is None


def test_laps_to_catch():
    result = strategy.laps_to_catch(gap=3.0, chaser_pace=80.0, target_pace=80.5, laps_left=10)
    assert (result["laps"], result["catches"]) == (6, True)
    assert result["needed_per_lap"] == pytest.approx(0.3)
    assert not strategy.laps_to_catch(3.0, 80.0, 80.5, laps_left=5)["catches"]
    assert strategy.laps_to_catch(3.0, 80.5, 80.0, laps_left=10)["laps"] is None


def test_delta_by_distance():
    a = [(100.0, 2.0), (200.0, 4.0)]
    b = [(100.0, 2.5), (200.0, 5.0)]
    assert strategy.delta_by_distance(a, b, step=100) == [(0.0, 0.0), (100.0, 0.5), (200.0, 1.0)]
