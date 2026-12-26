# Design notes

## The path of one sample

1. `f1tp/fetch.py` downloads JSON from OpenF1. Files are written to `.tmp` and renamed, so an interrupted download is never taken as complete. 429 and 5xx are retried with exponential backoff.
2. `f1tp/replay.py` puts all events in race-time order. A lap is sent only when it is **finished**. The Kafka key is `session:driver`, so one driver stays in one partition and in order.
3. Kafka topic `f1.telemetry`, 4 partitions.
4. `f1tp/consumer.py` reads a batch, validates it, writes it in one transaction, sends bad messages to the DLQ, and commits offsets **last**.
5. `db/init.sql` holds the hypertables, primary keys and the views that place samples inside laps.
6. `f1tp/web.py` pushes a snapshot over a WebSocket five times a second. It reads the database, not Kafka, so everything on screen has been written.

## Decisions

| Topic | Choice | Why not the alternative |
|---|---|---|
| Delivery | at-least-once + idempotent writes | Kafka transactions do not cover PostgreSQL |
| Consumer | plain Python | a JDBC sink hides validation and the DLQ; Flink or Spark is too much for this volume |
| Storage | TimescaleDB | ClickHouse has no `ON CONFLICT`; at this volume plain PostgreSQL would also do |
| Bulk load | `COPY` to a temp table, then merge | `COPY` alone cannot skip duplicates; `executemany` was the bottleneck |
| Format | JSON + validation in code | a schema registry is not worth it for one producer and one consumer |
| Errors | crash without committing, let Docker restart | in-process retry with `pause()` restarts less but needs more code |
| Source | OpenF1 | the F1 live timing endpoints refused requests without a login (tried on 25 December 2026) |

## Not seeing the future

The strategy views and the agent are only meaningful if nothing later than the replay clock is visible.

- An event is sent when it happened, not when it started: laps at the finish line, stops at pit exit. The end lap that OpenF1 stores with each stint is removed.
- Rewinding waits until the consumer lag is zero and then deletes every later row. Without the wait, messages still in flight would bring deleted rows back.
- The agent has no tool that moves the replay.

## Failure behaviour

- **Consumer killed after the insert, before the commit:** the batch is read again and the primary keys drop the duplicates.
- **Consumer killed without leaving the group:** its partitions are reassigned after `session.timeout.ms` (10 s here).
- **Database down:** the consumer exits without committing and Docker restarts it until the database is back. These messages do not go to the DLQ, which is only for messages that can never be written.
- **Out-of-range throttle or brake (the source sometimes sends 104):** only that field becomes `NULL`; the sample is kept.

`make chaos` once passed against a stale image. It now builds first, checks in the log that the consumer runs the current settings, and fails if a fault lands after the data was already written.

## Known limits

- One broker, no replication; losing the broker is not tested.
- Throughput with more than one consumer has not been measured.
- There is no tool to reprocess the DLQ.
- `ON CONFLICT DO NOTHING` ignores later corrections from the source.
- Lap distance is integrated from ~3.7 Hz speed samples, so it is an estimate.
- A long jump forward sends everything in between and can take over ten seconds.
