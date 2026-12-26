import pytest

from f1tp.controller import LAP_MARGIN, Item, Replay


def make(times=(0, 10, 20, 30), kinds=("driver", "car_data", "lap", "car_data")):
    sent, resets = [], []
    items = [Item(t, kind, "k", str(t)) for t, kind in zip(times, kinds, strict=True)]
    replay = Replay(items, {1: 5.0, 2: 19.0}, lambda b: sent.extend(i.at for i in b), resets.append)
    replay.start()
    return replay, sent, resets


def test_start_clears_and_sends_up_to_the_first_lap():
    replay, sent, resets = make()
    assert (resets, sent, replay.clock) == ([None], [0], 5.0)


def test_clock_moves_only_while_playing_and_at_the_chosen_speed():
    replay, sent, _ = make()
    replay.step(10)
    assert replay.clock == 5.0
    replay.apply("speed", 5)
    replay.apply("play")
    replay.step(1.0)
    assert (replay.clock, sent) == (10.0, [0, 10])


def test_rewind_deletes_the_future_and_resends_only_small_tables():
    replay, sent, resets = make()
    replay.apply("skip", 100)  # clamped to the last event
    assert sent == [0, 10, 20, 30]
    sent.clear()
    replay.apply("skip", -5)
    assert resets[-1] == 25.0
    assert sent == [20]  # the lap; car_data before 25 s is still in the database


def test_jump_to_lap():
    replay, _, _ = make()
    replay.apply("lap", 2)
    assert (replay.clock, replay.lap) == (19.0 + LAP_MARGIN, 2)


def test_stops_at_the_end():
    replay, _, _ = make()
    replay.apply("play")
    replay.step(1000)
    assert not replay.playing


@pytest.mark.parametrize("command", [("speed", 7), ("lap", 99), ("jump", None)])
def test_bad_commands_are_rejected(command):
    replay, _, _ = make()
    with pytest.raises(ValueError):
        replay.apply(*command)
