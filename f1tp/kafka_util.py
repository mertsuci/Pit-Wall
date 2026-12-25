from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from f1tp import config


def ensure_topics(*names: str) -> None:
    """Create the topics if missing. Auto-creation is disabled on the broker."""
    admin = AdminClient({"bootstrap.servers": config.KAFKA_BOOTSTRAP})
    topics = [NewTopic(n, num_partitions=config.PARTITIONS, replication_factor=1) for n in names]
    for future in admin.create_topics(topics).values():
        try:
            future.result(timeout=30)
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
