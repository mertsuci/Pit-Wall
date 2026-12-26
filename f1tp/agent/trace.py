"""Did the agent do its homework? Checks a real tool-using run, not only the final answer.

The MCP server keeps every tool call of a conversation. When the agent logs a radio call, `check`
looks at two things that need no model to judge:

- grounded: every number in the evidence appears in the output of the tool it names, asked at
  about the same race time (older numbers are stale)
- prepared: race_state was called, and a stop/stay decision looked at stop_or_stay and tyre_report

Run `python -m f1tp.agent.trace` to summarise the recorded runs in DATA_DIR/traces.
"""

import json
import re
from pathlib import Path

from f1tp import config

RECENT_SECONDS = 180  # race time, about two laps
NEEDED = {
    "box_now": {"stop_or_stay", "tyre_report", "pit_window"},
    "stay_out": {"stop_or_stay", "tyre_report"},
}
# Not inside a word or a code such as C02; "P4" (a position) does count
NUMBER = re.compile(r"(?<![\w.])P?(\d+(?:\.\d+)?)(?![\d])")


def numbers_in(value) -> set[float]:
    """Every number in a tool result, also those inside texts such as alerts."""
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, int | float):
        return {abs(float(value))}
    if isinstance(value, str):
        return {float(n) for n in NUMBER.findall(value)}
    if isinstance(value, dict):
        value = list(value.values())
    return set().union(*(numbers_in(v) for v in value)) if value else set()


def supported(text: str, known: set[float]) -> bool:
    """Is this number, as written, a tool number rounded to the same number of decimals?"""
    decimals = len(text.partition(".")[2])
    return any(abs(float(text) - k) <= 0.5 * 10**-decimals + 1e-9 for k in known)


def check(call: dict, steps: list[dict]) -> dict:
    """`steps`: the conversation so far, [{"tool", "arguments", "ok", "result", "clock"}]."""
    steps = recent(steps)
    good = [s for s in steps if s["ok"]]
    unsupported, cited = [], 0
    for item in call.get("evidence", []):
        tool = item["tool"].split("(")[0].strip()
        outputs = [s for s in good if s["tool"] == tool]
        known = set().union(*(numbers_in([s["result"], s["arguments"]]) for s in outputs), set())
        for text in NUMBER.findall(item["fact"]):
            cited += 1
            if not supported(text, known):
                unsupported.append({"tool": tool, "number": text})
    used = {s["tool"] for s in steps}  # a refused call still counts as having looked
    needed = NEEDED.get(call.get("recommendation"), set())
    return {
        "numbers_cited": cited,
        "unsupported": unsupported,
        "race_state_called": "race_state" in used,
        "not_consulted": sorted(needed - used),
    }


def recent(steps: list[dict]) -> list[dict]:
    """Steps from about the same race time as the last one, so stale numbers do not count.

    By replay clock, not by order: a client may call tools in parallel, and the replay may have
    been moved in either direction since an earlier decision.
    """
    return [s for s in steps if abs(s["clock"] - steps[-1]["clock"]) <= RECENT_SECONDS]


def summary(records: list[dict]) -> dict:
    cited = sum(r["check"]["numbers_cited"] for r in records)
    wrong = sum(len(r["check"]["unsupported"]) for r in records)
    return {
        "radio_calls": len(records),
        "numbers_cited": cited,
        "numbers_supported": cited - wrong,
        "calls_fully_supported": sum(not r["check"]["unsupported"] for r in records),
        "calls_after_race_state": sum(r["check"]["race_state_called"] for r in records),
        "calls_with_all_needed_tools": sum(not r["check"]["not_consulted"] for r in records),
        "tool_errors": sum(not s["ok"] for r in records for s in r["steps"]),
    }


def main() -> None:
    paths = sorted((Path(config.DATA_DIR) / "traces").glob("*.jsonl"))
    records = [json.loads(line) for path in paths for line in path.read_text().splitlines()]
    if not records:
        raise SystemExit("no traces yet; ask an MCP client for a decision first")
    print(json.dumps(summary(records), indent=1))
    for record in records:
        for item in record["check"]["unsupported"]:
            print(f"unsupported: {item['number']} ({item['tool']}) in {record['call']['message']}")


if __name__ == "__main__":
    main()
