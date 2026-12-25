import json

from f1tp.consumer import split_batch
from tests.unit.test_events import SAMPLE


class Msg:
    def __init__(self, value: bytes):
        self._value = value

    def value(self):
        return self._value


def test_bad_messages_do_not_block_good_ones():
    good = Msg(json.dumps(SAMPLE).encode())
    bad = [Msg(b"{not json"), Msg(json.dumps(SAMPLE | {"speed": 999}).encode()), Msg(None)]
    rows, rejected = split_batch([good, *bad])
    assert len(rows["car_data"]) == 1
    assert [m for m, _ in rejected] == bad
