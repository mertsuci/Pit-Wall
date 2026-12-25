# Benchmarks: what was measured and what changed

Raw output: [baseline](benchmark-baseline.md) and [current](benchmark-results.md). Same machine (Apple M2 Pro, on battery), same day, same harness (`make bench`).

| | baseline | current |
|---|---:|---:|
| Throughput, batch 1000 (events/s, median of 3) | 16,575 | 45,654 |
| p50 / p95 latency at 100 events/s (ms) | 275 / 505 | 43 / 70 |
| p50 / p95 latency at 1,000 events/s (ms) | 318 / 560 | 39 / 66 |

## Change 1: bulk load with COPY

Profiling 100,000 events showed where the time went: parse + validation 0.5 s, `executemany` insert 5.0 s. Loading each batch with `COPY` into a temporary table and merging with `INSERT ... ON CONFLICT DO NOTHING` took 1.5 s and keeps the same idempotency. In the full benchmark throughput rose about 2.75x.

## Change 2: consumer poll timeout 0.5 s → 0.05 s

`consume()` returns when the batch is full **or** the timeout passes, so at low rates a message waited for the timeout. The latency tables contain both settings; 0.05 s is now the default.

## How to read these numbers

- Throughput is one consumer draining a backlog. It is not the limit of Kafka or TimescaleDB.
- For scale: telemetry for 20 cars at about 3.7 Hz is roughly 75 events/s.
- Everything (producer, broker, consumer, database) shares one laptop inside a Docker VM, with one broker and no replication.
- Latency runs are 30 s each and measured once per setting.
- Events are synthetic with the same fields as the real ones.
