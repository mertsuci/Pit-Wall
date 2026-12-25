# F1 Telemetry Replay Platform

Replays historical Formula 1 car telemetry through Kafka into TimescaleDB and compares drivers in Grafana.

```
OpenF1 API → fetch → local JSON → replay (producer) → Kafka → consumer → TimescaleDB → Grafana
                                                                 └→ dead-letter topic
```

## Quickstart

Needs Docker and `make`. Ports used on localhost: 3001, 5433, 29092.

```bash
make demo
```

Then open <http://localhost:3001/d/f1-compare>. The first run downloads one race (2024 Italian GP, two drivers) into `data/`.

| Command | What it does |
|---|---|
| `make demo SPEED=10` | replay at 10x race pace (default: as fast as possible) |
| `make accept` | replay twice and check that row counts do not change |
| `make test` | unit + integration tests (needs Python 3.12+) |
| `make down` / `make clean` | stop / stop and delete this project's data volumes |

## Delivery guarantees

Delivery is at-least-once: the consumer commits offsets only after the database transaction (and DLQ delivery) succeeded. Writes are idempotent through primary keys and `ON CONFLICT DO NOTHING`, so redelivered or replayed messages create no duplicate rows. Messages that cannot be parsed or validated go to `f1.dlq` with the reason and source offset in headers.

## Data

Race data comes from [OpenF1](https://openf1.org) (CC BY-NC-SA 4.0). It is downloaded by each user and is not part of this repository. This is an unofficial, non-commercial project, not associated with the Formula 1 companies; F1 and related marks belong to Formula One Licensing B.V.

