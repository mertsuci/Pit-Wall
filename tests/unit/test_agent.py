import pytest

from f1tp import strategy
from f1tp.agent import brief, calls, evaluate, tools, watch

CODES = {"AAA": 1, "BBB": 2}


def call(**changes):
    return {
        "driver": "AAA",
        "recommendation": "stay_out",
        "message": "Stay out.",
        "confidence": 0.7,
        "evidence": [{"tool": "pit_window", "fact": "rejoins P5"}],
    } | changes


def test_valid_call_uses_driver_numbers():
    claim = {"type": "passes_within", "driver": "bbb", "other": "AAA", "laps": 5,
             "probability": 0.2}  # fmt: skip
    checked = calls.check(call(prediction=claim), CODES)
    assert checked["driver_number"] == 1
    assert checked["prediction"] == claim | {"driver": 2, "other": 1}


@pytest.mark.parametrize(
    "changes",
    [
        {"driver": "ZZZ"},
        {"recommendation": "pray"},
        {"message": ""},
        {"confidence": 1.2},
        {"confidence": True},
        {"evidence": []},
        {"evidence": [{"tool": "x"}]},
        {"prediction": {"type": "wins", "driver": "AAA", "probability": 0.5}},
        {"prediction": {"type": "pits_within", "driver": "AAA", "probability": 0.5}},
        {"prediction": {"type": "finishes_ahead", "driver": "AAA", "other": "AAA",
                        "probability": 0.5}},
    ],
)  # fmt: skip
def test_bad_calls_are_rejected(changes):
    with pytest.raises(calls.BadCall):
        calls.check(call(**changes), CODES)


def test_brier():
    assert calls.brier([(1.0, True), (0.5, False)]) == 0.125
    assert calls.brier([]) is None


def test_json_is_found_inside_a_chat_reply():
    assert brief.read_json('Sure!\n```json\n{"a": {"b": 1}}\n```\nGood luck') == {"a": {"b": 1}}
    for bad in ("no json", "{broken}", "} {"):
        with pytest.raises(calls.BadCall):
            brief.read_json(bad)


def test_alias_hides_codes_and_car_numbers():
    alias = brief.Alias(["LEC", "MAG"])
    hidden = alias.hide("CARS 16 (LEC) AND 20 (MAG): LEC ahead; ELECTRIC")
    assert hidden == "CARS (C01) AND (C02): C01 ahead; ELECTRIC"


def test_no_tool_can_move_the_replay():
    assert not {"play", "seek", "jump", "lap", "skip"} & set(tools.TOOLS)


def test_closing_alert_fires_once_and_not_across_a_stop():
    ours = dict.fromkeys(range(1, 11), 0.0)
    theirs = {lap: 6 - 0.5 * lap for lap in range(1, 11)}
    found = watch.closing(ours, theirs, pitted=set())
    assert [lap for lap, _, _ in found] == [4]
    assert found[0][2] == pytest.approx(0.5)
    assert watch.closing(ours, theirs, pitted=set(range(1, 11))) == []


def test_pace_drop_once_per_stint():
    times = [80.0] * 6 + [81.0] * 4
    laps = [
        {"lap_number": n, "lap_duration": t, "is_pit_out_lap": False}
        for n, t in enumerate(times, 2)
    ]
    ((lap, drop),) = watch.pace_drops(laps, set())
    assert (lap, round(drop, 2)) == (9, 0.67)


def test_trend_and_fresh_tyre_gain():
    assert strategy.trend([(n, 80 + 0.1 * n) for n in range(6)]) == pytest.approx(0.1)
    assert strategy.trend([(1, 80.0)]) is None
    times = {2: 80, 3: 80, 4: 80, 5: 90, 6: 95, 7: 79, 8: 79, 9: 79}
    laps = [{"lap_number": n, "lap_duration": t, "is_pit_out_lap": n == 6}
            for n, t in times.items()]  # fmt: skip
    assert strategy.fresh_tyre_gain({1: laps}, {1: {5}}) == (1, 1)


def test_stop_or_stay_breaks_even_when_gain_repays_the_loss():
    result = strategy.stop_or_stay(80.0, slope=0.05, gain=1.0, loss=20.0, laps_left=20)
    assert result["stay_out_better_by_s"] == pytest.approx(0)
    assert result["gain_needed_to_justify_stop_s_per_lap"] == 1.0


def test_corner_losses_find_the_slow_corner():
    def lap(minimum):
        speeds = [300 if abs(i - 20) > 4 else minimum + 10 * abs(i - 20) for i in range(41)]
        return [{"distance_m": i * 25.0, "speed": s} for i, s in enumerate(speeds)]

    delta = [(i * 25.0, 0.0 if i < 18 else 0.2) for i in range(41)]
    (corner,) = strategy.corner_losses(lap(100), lap(90), delta)
    assert (corner["at_m"], corner["min_speed_a"], corner["min_speed_b"]) == (500, 100, 90)
    assert corner["b_lost_s"] == 0.2


def test_grading_counts_missing_answers_against_the_model():
    key = {"12": [
        {"id": "q1", "kind": "number", "truth": 5, "tolerance": 0},
        {"id": "q2", "kind": "probability", "truth": True, "baseline": 0.8},
        {"id": "q3", "kind": "probability", "truth": False, "baseline": 0.2},
    ]}  # fmt: skip
    result = evaluate.grade(key, {"12": {"q1": 5, "q2": 1.0}})
    assert (result["numbers_right"], result["numbers_asked"], result["missing"]) == (1, 1, 1)
    assert result["brier_model"] == pytest.approx(0.125)
    assert result["brier_nothing_changes"] == pytest.approx(0.04)
