# F1 Telemetry Replay Platform

Replays historical Formula 1 car telemetry through Kafka into TimescaleDB and compares drivers in Grafana.

```
OpenF1 API → fetch → local JSON → replay (producer) → Kafka → consumer → TimescaleDB → Grafana
                                                                 └→ dead-letter topic
```

## Quickstart

Needs Docker and `make`. Ports used on localhost: 3001, 5433, 9091, 29092.

```bash
make demo
```

For the pit wall (whole grid, timing tower, gaps, tyres, race control, rolling telemetry):

```bash
make live              # replay from lap 1 at race pace
make live LIVE_SPEED=10
```

Then open <http://localhost:3001/d/f1-pitwall?kiosk>. It is a replay of a past race, not a live feed.

Then open <http://localhost:3001/d/f1-compare>. The first run downloads one race (2024 Italian GP, two drivers) into `data/`.

| Command | What it does |
|---|---|
| `make demo SPEED=10` | replay at 10x race pace (default: as fast as possible) |
| `make accept` | replay twice and check that row counts do not change |
| `make chaos` | kill/restart consumers, rebalance and stop the database mid-stream, then verify every row (synthetic data) |
| `make bench` | throughput and latency benchmark (about 10 minutes) |
| `make test` | unit + integration tests (needs Python 3.12+) |
| `make down` / `make clean` | stop / stop and delete this project's data volumes |

## Delivery guarantees

Delivery is at-least-once: the consumer commits offsets only after the database transaction (and DLQ delivery) succeeded. Writes are idempotent through primary keys and `ON CONFLICT DO NOTHING`, so redelivered or replayed messages create no duplicate rows. Messages that cannot be parsed or validated go to `f1.dlq` with the reason and source offset in headers.

`make chaos` checks this: with a 120,000-row backlog it SIGKILLs the consumer three times, scales it to two and back, and stops the database for 30 seconds. It passes only if no row is missing or extra and every bad message reached the DLQ. The DLQ itself is at-least-once, so a crash can leave a bad message there twice.

## Performance

One consumer on an Apple M2 Pro laptop (everything in Docker): about 45,000 events/s draining a backlog, and p95 end-to-end latency of 70 ms or less at 100 and 1,000 events/s. Method, limits and the before/after of two optimizations: [docs/BENCHMARKS.md](docs/BENCHMARKS.md). Live pipeline metrics: <http://localhost:3001/d/f1-pipeline>.

## Data

Race data comes from [OpenF1](https://openf1.org) (CC BY-NC-SA 4.0). It is downloaded by each user and is not part of this repository. This is an unofficial, non-commercial project, not associated with the Formula 1 companies; F1 and related marks belong to Formula One Licensing B.V.

