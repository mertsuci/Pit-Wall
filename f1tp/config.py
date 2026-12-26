import os

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "127.0.0.1:29092")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://f1:f1local@localhost:5433/f1")
DATA_DIR = os.getenv("DATA_DIR", "data")
SESSION_KEY = int(os.getenv("SESSION_KEY", "9590"))

TELEMETRY_TOPIC = os.getenv("TELEMETRY_TOPIC", "f1.telemetry")
DLQ_TOPIC = os.getenv("DLQ_TOPIC", "f1.dlq")
CONSUMER_GROUP = os.getenv("CONSUMER_GROUP", "f1-writer")
PARTITIONS = 4

METRICS_PORT = int(os.getenv("METRICS_PORT", "8000"))
# consume() returns when the batch is full or this many seconds passed
POLL_TIMEOUT = float(os.getenv("POLL_TIMEOUT", "0.05"))
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "1000"))
# How long the group waits for a silent (killed) consumer before reassigning its partitions
SESSION_TIMEOUT_MS = int(os.getenv("SESSION_TIMEOUT_MS", "10000"))
