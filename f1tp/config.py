import os

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "localhost:29092")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://f1:f1local@localhost:5433/f1")
DATA_DIR = os.getenv("DATA_DIR", "data")

TELEMETRY_TOPIC = os.getenv("TELEMETRY_TOPIC", "f1.telemetry")
DLQ_TOPIC = os.getenv("DLQ_TOPIC", "f1.dlq")
CONSUMER_GROUP = os.getenv("CONSUMER_GROUP", "f1-writer")
PARTITIONS = 4
