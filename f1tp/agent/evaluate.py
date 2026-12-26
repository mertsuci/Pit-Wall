"""Tests a model on the race without giving it the ending, and without needing an API.

`prompts` stops the replay at five points and writes one prompt file per point and prompt variant
(see brief.VARIANTS; the race data in both is identical), plus an answer key taken from what
really happened later. Paste each prompt into a NEW chat (a later prompt gives away the answers of
an earlier one) and save the reply next to it as lap_NN.<variant>.<run>.answer.json, run = 1, 2...
`grade` compares the replies with the key and with two baselines.

Files go to DATA_DIR/eval/<session>, which is not part of the repository: they contain race data.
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
CHECKPOINTS = (0.23, 0.38, 0.53, 0.68, 0.83)  # share of the race; laps 12, 20, 28, 36, 44 of 53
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


def second(ctx: tools.Context) -> str:
    """Our car: whoever is second, so there is a rival on both sides."""
    return [r for r in ctx.tower if not r["retired"]][1]["code"]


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


def render(ctx: tools.Context, asked: list[dict], data: str, role: str) -> str:
    ours = second(ctx)
    lines = "\n".join(f"{q['id']}: {q['text']}" for q in asked)
    return f"""{role}

Driver names are replaced by codes. Our car: {ours}

## Questions
{lines}

## Tool results at the replay clock
{data}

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
        for lap in (round(share * before["total_laps"]) for share in CHECKPOINTS):
            post("lap", lap)
            ctx = context(conn, settle(lambda s, lap=lap: s["lap"] == lap and not s["playing"]))
            asked = questions(ctx)
            alias = brief.Alias(list(ctx.codes), shift=lap)
            data = brief.data_section(ctx, second(ctx))
            for variant, role in brief.VARIANTS.items():
                text = alias.hide(render(ctx, asked, data, role))
                (out / f"lap_{lap}.{variant}.prompt.md").write_text(text)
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


def grade(key: dict, answers: list[tuple[str, dict]]) -> dict:
    """`answers`: (lap, {question id: number}) per reply. Missing counts as wrong or as 50%."""
    right = total = missing = 0
    pairs: dict[str, list] = {}  # group -> (model, nothing changes, truth)
    for lap, given in answers:
        for q in key[lap]:
            value = given.get(q["id"])
            usable = type(value) in (int, float)
            missing += not usable
            if q["kind"] == "number":
                total += 1
                right += usable and abs(value - q["truth"]) <= q["tolerance"]
                continue
            value = min(max(value, 0), 1) if usable else 0.5
            for group in ("all", q["claim"]["type"], f"lap {lap}"):
                pairs.setdefault(group, []).append((value, q["baseline"], q["truth"]))

    def score(rows, column):
        return round(calls.brier([(r[column], r[2]) for r in rows]), 3)

    return {
        "replies": len(answers),
        "numbers_right": right,
        "numbers_asked": total,
        "missing": missing,
        "brier": {
            group: {
                "predictions": len(rows),
                "model": score(rows, 0),
                "nothing_changes": score(rows, 1),
                "always_50": 0.25,
            }
            for group, rows in pairs.items()
        },
    }


def grade_files(out: Path) -> dict:
    """Per variant. Only laps answered for every variant present count, so scores are comparable."""
    if not (out / "key.json").exists():
        raise SystemExit(f"no {out}/key.json; run the prompts step first")
    key = json.loads((out / "key.json").read_text())
    found: dict[str, list[tuple[str, dict]]] = {}
    for path in sorted(out.glob("lap_*.*.*.answer.json")):
        lap, variant, _run = path.name.removesuffix(".answer.json").removeprefix("lap_").split(".")
        if lap not in key:
            raise SystemExit(f"{path}: lap {lap} is not in the key")
        try:
            given = brief.read_json(path.read_text()).get("answers")
        except calls.BadCall as exc:
            raise SystemExit(f"{path}: {exc}") from exc
        found.setdefault(variant, []).append((lap, given if isinstance(given, dict) else {}))
    if not found:
        raise SystemExit(f"no answers yet; save replies as {out}/lap_NN.<variant>.1.answer.json")
    shared = set.intersection(*({lap for lap, _ in replies} for replies in found.values()))
    return {
        "laps_compared": sorted(map(int, shared)),
        "variants": {
            variant: grade(key, [r for r in replies if r[0] in shared])
            for variant, replies in found.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["prompts", "grade"])
    parser.add_argument("--dir", type=Path, default=None)
    args = parser.parse_args()
    out = args.dir or Path(config.DATA_DIR) / "eval" / str(config.SESSION_KEY)
    if args.step == "prompts":
        write_prompts(out)
    else:
        json.dump(grade_files(out), sys.stdout, indent=1)
        print()


if __name__ == "__main__":
    main()
