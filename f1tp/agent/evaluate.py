"""Tests a model on the race without giving it the ending, and without needing an API.

`prompts` stops the replay at several laps and writes one prompt file for each, plus an answer
key taken from what really happened later. Paste each prompt into a NEW chat (a later prompt
gives away the answers of an earlier one) and save the reply next to it as lap_NN.answer.json.
`grade` compares the replies with the key and with two baselines.

Files go to DATA_DIR/eval, which is not part of the repository: they contain race data.
"""

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from f1tp import config, queries
from f1tp.agent import brief, calls, tools

URL = "http://127.0.0.1:8050"
CHECKPOINTS = (12, 20, 28, 36, 44)
STATUS_QUO = 0.8  # the "nothing changes" baseline puts this on the current order


def post(action: str, value: float | None = None) -> None:
    body = json.dumps({"action": action, "value": value}).encode()
    urllib.request.urlopen(
        urllib.request.Request(URL + "/api/control", body, {"Content-Type": "application/json"}),
        timeout=10,
    ).read()


def replay_state() -> dict:
    with urllib.request.urlopen(URL + "/api/state", timeout=10) as response:
        return json.load(response)


def settle(reached) -> dict:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        state = replay_state()
        if state["error"]:
            raise SystemExit(f"replay stopped: {state['error']}")
        if not state["busy"] and reached(state):
            return state
        time.sleep(0.2)
    raise SystemExit("the replay did not reach the requested point")


def context(conn, state: dict, finished: bool = False) -> tools.Context:
    return tools.Context(conn, config.SESSION_KEY, state["clock"], state["total_laps"], finished)


def questions(ctx: tools.Context) -> list[dict]:
    """Numbers that must be read correctly, and predictions about the front of the field."""
    front = [r for r in ctx.tower if not r["retired"]][:5]
    ours = front[1]["code"]
    out = []

    def number(text, tool, arguments, key, tolerance):
        try:
            value = tools.run(ctx, tool, arguments)[key]
        except tools.ToolError:
            return
        if value is not None:
            out.append({"kind": "number", "text": text, "truth": value, "tolerance": tolerance})

    number(f"If {ours} stops now, in which position does it rejoin?", "pit_window",
           {"driver": ours}, "rejoin_position", 0)  # fmt: skip
    number(f"How many seconds does {ours} gain over the rest of the race by staying out instead "
           "of stopping now, according to the tool? Negative if stopping is better.",
           "stop_or_stay", {"driver": ours}, "stay_out_better_by_s", 0.05)  # fmt: skip
    number(f"How old will {ours}'s tyres be at the flag if it does not stop again?",
           "tyre_report", {"driver": ours}, "age_at_the_flag_if_not_changed", 0)  # fmt: skip

    def predict(text, claim, status_quo):
        done = calls.laps_done(ctx.conn, ctx.session, claim["driver"])
        claim = claim | {"from_lap": done}
        out.append({"kind": "probability", "text": text, "claim": claim, "baseline": status_quo})

    for ahead, behind in zip(front, front[1:], strict=False):
        a, b = ahead["driver_number"], behind["driver_number"]
        predict(f"Probability that {ahead['code']} finishes ahead of {behind['code']}?",
                {"type": "finishes_ahead", "driver": a, "other": b}, STATUS_QUO)  # fmt: skip
    for row in front[:3]:
        predict(f"Probability that {row['code']} makes a pit stop within the next 10 laps?",
                {"type": "pits_within", "driver": row["driver_number"], "laps": 10},
                1 - STATUS_QUO)  # fmt: skip
    for n, question in enumerate(out, 1):
        question["id"] = f"q{n}"
    return out


def render(ctx: tools.Context, asked: list[dict]) -> str:
    ours = [r for r in ctx.tower if not r["retired"]][1]["code"]
    lines = "\n".join(f"{q['id']}: {q['text']}" for q in asked)
    return f"""{brief.ROLE}

Driver names are replaced by codes. Our car: {ours}

## Questions
{lines}

## Tool results at the replay clock
{brief.data_section(ctx, ours)}

## Answer format
Reply with one JSON object and nothing else: {{"answers": {{"q1": 0, "q2": 0, ...}}}}
Every value is a number. Give probabilities from 0 to 1.
"""


def write_prompts(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    before = replay_state()
    post("pause")
    key = {}
    with psycopg.connect(config.DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        for lap in CHECKPOINTS:
            post("lap", lap)
            ctx = context(conn, settle(lambda s, lap=lap: s["lap"] == lap and not s["playing"]))
            asked = questions(ctx)
            alias = brief.Alias(list(ctx.codes), shift=lap)
            (out / f"lap_{lap}.prompt.md").write_text(alias.hide(render(ctx, asked)))
            key[str(lap)] = asked
            print(f"lap {lap}: {len(asked)} questions")
        post("skip", 100_000)
        settle(lambda s: s["lap"] == s["total_laps"] and s["clock"] - before["clock"] >= 0)
        if queries.chequered_flag(conn, config.SESSION_KEY) is None:
            raise SystemExit("the race data has no finish")
        for asked in key.values():
            for q in asked:
                if q["kind"] == "probability":
                    q["truth"] = calls.outcome(conn, config.SESSION_KEY, q["claim"], True)
    (out / "key.json").write_text(json.dumps(key, indent=1))
    post("lap", before["lap"])
    print(f"wrote prompts and key to {out}; the replay is back at lap {before['lap']}")


def grade(key: dict, answers: dict) -> dict:
    """`answers`: lap -> {question id: number}. A missing answer counts as wrong or as 50%."""
    right = total = missing = 0
    model, status_quo, coin = [], [], []
    for lap, given in answers.items():
        for q in key[lap]:
            value = given.get(q["id"])
            usable = type(value) in (int, float)
            missing += not usable
            if q["kind"] == "number":
                total += 1
                right += usable and abs(value - q["truth"]) <= q["tolerance"]
            else:
                value = min(max(value, 0), 1) if usable else 0.5
                model.append((value, q["truth"]))
                status_quo.append((q["baseline"], q["truth"]))
                coin.append((0.5, q["truth"]))
    return {
        "numbers_right": right,
        "numbers_asked": total,
        "predictions": len(model),
        "brier_model": calls.brier(model),
        "brier_nothing_changes": calls.brier(status_quo),
        "brier_always_50": calls.brier(coin),
        "missing": missing,
    }


def grade_files(out: Path) -> dict:
    key = json.loads((out / "key.json").read_text())
    answers = {}
    for lap in key:
        path = out / f"lap_{lap}.answer.json"
        if path.exists():
            try:
                given = brief.read_json(path.read_text()).get("answers")
            except calls.BadCall as exc:
                raise SystemExit(f"{path}: {exc}") from exc
            answers[lap] = given if isinstance(given, dict) else {}
    if not answers:
        raise SystemExit(f"no answers yet; save replies as {out}/lap_NN.answer.json")
    return {"laps_answered": sorted(map(int, answers))} | grade(key, answers)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["prompts", "grade"])
    parser.add_argument("--dir", type=Path, default=Path(config.DATA_DIR) / "eval")
    args = parser.parse_args()
    if args.step == "prompts":
        write_prompts(args.dir)
    else:
        json.dump(grade_files(args.dir), sys.stdout, indent=1)
        print()


if __name__ == "__main__":
    main()
