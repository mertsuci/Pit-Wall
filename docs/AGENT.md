# Race engineer agent

A model acts as race engineer for one car. **Code computes every number; the model decides.** Each decision is logged with evidence and a probability, and scored when the replay gets there.

| Part | File |
|---|---|
| 14 tools: state, tyres, pit window, undercut, lap comparison, screen, decision log | `f1tp/agent/tools.py` |
| The arithmetic behind them | `f1tp/strategy.py` |
| Rule-based alerts: when is it worth thinking at all? | `f1tp/agent/watch.py` |
| Role text and prompt variants | `f1tp/agent/brief.py` |
| Decision log: validation and scoring | `f1tp/agent/calls.py` |
| MCP server, including `wait_for_alert` | `f1tp/agent/mcp_server.py` |
| Evaluation of answers | `f1tp/agent/evaluate.py` |
| Check of a tool-using run | `f1tp/agent/trace.py` |

## Keeping it blind

- No tool moves the replay, and rewinding deletes later rows, so the agent cannot look ahead.
- Rewinding does not make a model forget. The MCP server remembers the latest point a conversation has seen; a call made at an earlier point is marked "not blind" and left out of the score.
- A model may remember a real race from training. The evaluation replaces driver names with codes. In MCP use the names are real, so those scores are weaker evidence.

## Using it

**As an agent (MCP).** `.mcp.json` registers the server. Run `make live` and `make .venv`, open Claude Code in this folder, approve `pitwall`, and ask: "Be Leclerc's race engineer and watch the race." No API key is needed.

**In any chat.** The Engineer view copies a prompt with the race data and accepts the JSON answer. This tests reasoning, not tool use.

## Evaluation 1: answers

```bash
make eval-prompts SESSION=9539   # the app must be running this session
make eval-grade SESSION=9539
```

At five points of a race the model gets 3 numbers to read and 7 probabilities to give (finishing order and pit stops among the front runners). Probabilities are scored with the Brier score: 0 is perfect, lower is better. Baselines: always 50%, and "nothing changes" (80% on the current order, 20% on any stop).

### Result: Claude Sonnet 5.6, 26 December 2026

| | Monza 2024 | Barcelona 2024 |
|---|---:|---:|
| Replies (one per point and run) | 5 | 10 |
| Numbers read correctly | 15/15 | 30/30 |
| **Brier, model** | **0.200** | **0.127** |
| Brier, always 50% | 0.250 | 0.250 |
| Brier, "nothing changes" | 0.280 | 0.263 |

The Monza lead over 50% comes almost entirely from the last point; without it the model scores 0.249. In Barcelona it is ahead at four of five points and worse than 50% at lap 25 (0.303).

### Trying to fix a mistake

In Monza the model gave 4-8% to second pit stops that then happened. A prompt addition (`STOP_ADVICE`) tells it to treat small time differences as near ties, to compare tyre age with the longest run so far, and to avoid extreme probabilities. It was written from the Monza mistakes and tested on Barcelona, a race chosen before looking at its data. Two runs per prompt:

| Brier, Barcelona | original | with advice |
|---|---:|---:|
| All 35 questions | 0.127 (runs: 0.111, 0.143) | 0.122 (runs: 0.132, 0.112) |
| Pit stops (15) | 0.134 (0.096, 0.172) | 0.088 (0.103, 0.073) |
| Finishing order (20) | 0.121 (0.122, 0.121) | 0.148 (0.153, 0.142) |

**No clear improvement, so the advice is not in the agent's prompt.** The overall difference (0.005) is much smaller than the difference between two runs of the same prompt (0.032). Pit stop answers got better and finishing-order answers got worse, and with this little data either could be chance. At lap 25 both prompts missed the same stop: they gave Leclerc 2-15%, and he stopped.

**Limits.** Two races. The questions within a race are not independent. Lap counts and lap times may still give the circuit away. The methods differ: Monza answers were pasted into separate chats, Barcelona answers came from separate Claude Code subagents that each saw one prompt file and nothing else, so compare within a race, not across.

## Evaluation 2: tool use

Evaluation 1 hands the model its data. To check a real run, the MCP server records each conversation's tool calls in `data/traces`, and

```bash
make eval-trace
```

reports for every radio call, without using a model as judge:

- does every number in the evidence appear in the output of the tool it names, asked at about the same race time?
- was the race state read, and did a stop/stay decision look at `stop_or_stay` and `tyre_report`?

The checker is covered by unit tests. **No results are published yet**: it was added after the first MCP runs. It checks that numbers are real, not that the conclusion drawn from them is right.
