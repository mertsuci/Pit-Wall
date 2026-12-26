# F1 Telemetry Replay Platform

A pit wall for a replayed Formula 1 race: car telemetry and timing go through Kafka into TimescaleDB, and a web app shows them with playback controls, lap comparison and strategy arithmetic.

```
OpenF1 API → fetch → local JSON → replay → Kafka → consumer → TimescaleDB → web app (FastAPI + React)
                                                      └→ dead-letter topic       Grafana: pipeline metrics
```

![Live view: timing tower, telemetry of two drivers, track map and race control](docs/img/live.png)

- **Pipeline:** no lost or duplicate rows after killing consumers and stopping the database mid-stream ([how it is tested](#delivery-guarantees)); about 45,000 events/s on a laptop.
- **Agent:** a race engineer over MCP that can only use tested tools and cannot see the future; its probabilities are [scored against baselines](docs/AGENT.md).

## Quickstart

Needs Docker and `make`. Ports used on localhost: 3001, 5433, 8050, 9091, 29092.

```bash
make live
```

Then open <http://localhost:8050>. The first run downloads one race (2024 Italian GP, all drivers, about 200 MB, roughly 10 minutes because of the API rate limit) into `data/`. Another race: `make live SESSION=9539`. It is a replay of a past race, not a live feed.

| View | What is on it |
|---|---|
| Live | timing tower, rolling telemetry of two drivers, car positions on the circuit, race control |
| Compare | two laps over distance: time delta, speed, throttle, brake, sector times |
| Engineer | rule-based alerts for one car, the agent's radio calls with evidence, and whether its predictions came true |
| Strategy | where a car would rejoin after a stop, laps needed to catch the car ahead, tyre stints, gap history |

Playback: play/pause (space), 1× to 30×, ±30 s (arrow keys), jump to any lap. Rewinding deletes everything later than the new clock from the database, so no view or calculation can see the future. Click a driver in the tower to select A, shift-click for B.

The strategy figures are plain arithmetic on the data so far, not predictions: pace is the median of the last five clean laps, and tyre wear, overtaking and safety cars are not modelled.

`make demo` runs the smaller two-driver pipeline with a Grafana comparison dashboard at <http://localhost:3001/d/f1-compare>.

| Command | What it does |
|---|---|
| `make demo SPEED=10` | replay at 10x race pace (default: as fast as possible) |
| `make accept` | replay twice and check that row counts do not change |
| `make chaos` | kill/restart consumers, rebalance and stop the database mid-stream, then verify every row (synthetic data) |
| `make bench` | throughput and latency benchmark (about 10 minutes) |
| `make eval-prompts` / `make eval-grade` | write blind evaluation prompts / score the replies |
| `make eval-trace` | check that a recorded agent run took its numbers from the tools |
| `make test` | unit + integration tests (needs Python 3.12+) |
| `make down` / `make clean` | stop / stop and delete this project's data volumes |

<details>
<summary>Compare and Strategy views</summary>

![Compare view: two laps over distance](docs/img/compare.png)
![Strategy view: pit window, laps to catch and tyre stints](docs/img/strategy.png)

</details>

## Race engineer agent

The app exposes 14 tools (race state, tyres, pit window, stop-or-stay, undercut, lap comparison, screen control, decision log) and an MCP server, so an MCP client such as Claude Code can act as race engineer. Code computes every number; the model decides. It cannot move the replay, so it cannot look ahead. Decisions carry a probability that is scored once the replay gets there.

![Engineer view: alerts, logged radio calls and whether their predictions came true](docs/img/engineer.png)

Evaluated blind (driver names hidden) with Claude Sonnet 5.6. Brier score, lower is better:

| | Monza 2024 | Barcelona 2024 |
|---|---:|---:|
| Model | 0.200 | 0.127 |
| Always 50% | 0.250 | 0.250 |
| "Nothing changes" | 0.280 | 0.263 |

It read 45 of 45 numbers correctly. In Monza its lead comes almost entirely from the last of five points. A prompt change written to fix its Monza mistakes made no clear difference in Barcelona, so it was not adopted. Two races are a small sample; method, limits and the tool-use check are in [docs/AGENT.md](docs/AGENT.md).

## Delivery guarantees

Delivery is at-least-once: the consumer commits offsets only after the database transaction (and DLQ delivery) succeeded. Writes are idempotent through primary keys and `ON CONFLICT DO NOTHING`, so redelivered or replayed messages create no duplicate rows. Messages that cannot be parsed or validated go to `f1.dlq` with the reason and source offset in headers.

`make chaos` checks this: with a 120,000-row backlog it SIGKILLs the consumer three times, scales it to two and back, and stops the database for 30 seconds. It passes only if no row is missing or extra and every bad message reached the DLQ. The DLQ itself is at-least-once, so a crash can leave a bad message there twice.

## Performance

One consumer on an Apple M2 Pro laptop (everything in Docker): about 45,000 events/s draining a backlog, and p95 end-to-end latency of 70 ms or less at 100 and 1,000 events/s. Method, limits and the before/after of two optimizations: [docs/BENCHMARKS.md](docs/BENCHMARKS.md). Live pipeline metrics: <http://localhost:3001/d/f1-pipeline>.

## Data

Race data comes from [OpenF1](https://openf1.org) (CC BY-NC-SA 4.0). It is downloaded by each user and is not part of this repository. This is an unofficial, non-commercial project, not associated with the Formula 1 companies; F1 and related marks belong to Formula One Licensing B.V.

UI development: `make live`, then `cd web && npm ci && npm run dev`.

Design decisions, failure behaviour and known limits: [docs/DESIGN.md](docs/DESIGN.md).

## License

The code is under the [MIT license](LICENSE). Race data, including what the screenshots show, comes from OpenF1 under CC BY-NC-SA 4.0 and is not covered by it.
