import pytest
from confluent_kafka import KafkaError, KafkaException

from f1tp import config, status


class FakeConsumer:
    """Fails with the given error codes first, then reports 3 of 10 messages read everywhere."""

    def __init__(self, *errors):
        self.errors = list(errors)

    def committed(self, partitions, timeout):
        if self.errors:
            raise KafkaException(KafkaError(self.errors.pop(0)))
        for tp in partitions:
            tp.offset = 3
        return partitions

    def get_watermark_offsets(self, tp, timeout):
        return 0, 10


def test_lag_waits_while_the_group_coordinator_loads():
    consumer = FakeConsumer(KafkaError.COORDINATOR_LOAD_IN_PROGRESS, KafkaError.NOT_COORDINATOR)
    assert status.lag(consumer, "t") == 7 * config.PARTITIONS


def test_lag_does_not_hide_other_errors():
    with pytest.raises(KafkaException):
        status.lag(FakeConsumer(KafkaError.GROUP_AUTHORIZATION_FAILED), "t")


def test_committed_gives_up_after_its_patience():
    consumer = FakeConsumer(*[KafkaError.NOT_COORDINATOR] * 5)
    with pytest.raises(KafkaException):
        status.committed(consumer, [], patience=0)
