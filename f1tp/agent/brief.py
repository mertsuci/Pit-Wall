"""What a model is told: the role, and for chat windows without tools, a ready context pack."""

import json
import re

from f1tp.agent import calls, tools

ROLE = """You are the race engineer for one car, on the pit wall of a replayed Formula 1 race.

- Take every number from the tools or data given to you. Do not calculate or recall numbers \
yourself, and do not use anything you may remember about this race's result.
- The data stops at the replay clock. Say so when something cannot be known yet.
- The figures are straight-line arithmetic with stated assumptions. Name the assumption that \
would change your mind.
- Decide. Give one recommendation, short enough for the radio, then the two or three facts \
behind it.
- "No action" is a good call when nothing needs doing.
- Give honest probabilities: 0.7 should come true seven times in ten."""

# Prompt change under test. Written after the first run on Monza, where the model gave 4-8% to
# second stops that did happen; tested on another race before it may go into ROLE.
STOP_ADVICE = """

Before you put a probability on a pit stop, or on a finishing order that depends on one:
- stop_or_stay is arithmetic without tyre drop-off, traffic or safety cars. A few seconds either \
way is a near tie, not a reason to be sure.
- Look at how old the tyres would be at the flag against the longest run anyone has done today, \
and at whether similar cars have already stopped again.
- Teams react to each other. Go below 10% or above 90% only when several facts agree."""

VARIANTS = {"base": ROLE, "stops": ROLE + STOP_ADVICE}

WITH_TOOLS = (
    ROLE
    + """

How to work: start with race_state, then only the tools the question needs. When you recommend \
something, log it once with radio_call, including a prediction that can be checked. Use \
show_on_screen when seeing it helps. To watch the race, call wait_for_alert in a loop; react to \
an alert only if it matters for our car."""
)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def gather(ctx: tools.Context, driver: str) -> dict:
    """Run the tools an engineer would need for a decision about this car."""
    status = tools.run(ctx, "driver_status", {"driver": driver})
    ahead, behind = status["car_ahead"], status["car_behind"]
    wanted = [
        ("race_state", {}),
        ("tyre_report", {"driver": driver}),
        ("pit_window", {"driver": driver}),
        ("stop_or_stay", {"driver": driver}),
        ("strategies", {}),
        ("alerts", {"driver": driver}),
    ]
    if ahead:
        wanted += [
            ("laps_to_catch", {"chaser": driver, "target": ahead["driver"]}),
            ("undercut", {"attacker": driver, "defender": ahead["driver"]}),
        ]
    if behind:
        wanted += [
            ("laps_to_catch", {"chaser": behind["driver"], "target": driver}),
            ("undercut", {"attacker": behind["driver"], "defender": driver}),
            ("tyre_report", {"driver": behind["driver"]}),
        ]
    out = {f"driver_status({driver})": status}
    for name, arguments in wanted:
        label = f"{name}({', '.join(arguments.values())})"
        try:
            out[label] = tools.run(ctx, name, arguments)
        except tools.ToolError as exc:
            out[label] = {"not_available": str(exc)}
    return out


def data_section(ctx: tools.Context, driver: str) -> str:
    return "\n".join(f"### {label}\n{_json(v)}" for label, v in gather(ctx, driver).items())


def prompt(ctx: tools.Context, driver: str, question: str) -> str:
    """Everything needed to answer in a chat window that has no tools."""
    return f"""{ROLE}

Our car: {driver}

## Question
{question}

## Tool results at the replay clock
{data_section(ctx, driver)}

## Answer format
Reply with one JSON object and nothing else. In "evidence", "tool" is the heading the number \
came from. It must match this schema:
{_json(calls.CALL_SCHEMA)}
"""


def read_json(text: str) -> dict:
    """The JSON object in a chat reply, with or without a code fence or words around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise calls.BadCall("no JSON object in the answer")
    try:
        value = json.loads(text[start : end + 1])
    except ValueError as exc:
        raise calls.BadCall(f"the answer is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise calls.BadCall("the answer must be a JSON object")
    return value


class Alias:
    """Replaces driver codes, so a model cannot answer from memory of the real race."""

    def __init__(self, codes: list[str], shift: int = 0):
        ordered = sorted(codes)
        cut = shift % len(ordered)
        self.to = {code: f"C{n:02d}" for n, code in enumerate(ordered[cut:] + ordered[:cut], 1)}

    def hide(self, text: str) -> str:
        # Messages name cars as "CAR 16 (LEC)"; the number would give the driver away
        text = re.sub(r"\b\d+ \(([A-Z]{3})\)", r"(\1)", text)
        pattern = r"\b(" + "|".join(map(re.escape, self.to)) + r")\b"
        return re.sub(pattern, lambda m: self.to[m[1]], text)
