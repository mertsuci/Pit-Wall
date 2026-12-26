"""What the race engineer agent can do.

Every number the agent uses comes from here, not from the model. All tools read the database,
which holds nothing later than the replay clock. Moving the replay is deliberately not a tool:
an agent that could jump ahead would see the answers.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from f1tp import queries, strategy
from f1tp.agent import calls, watch


class ToolError(ValueError):
    """Something the model can fix by calling differently."""


@dataclass
class Context:
    conn: object
    session: int
    clock: float
    total_laps: int
    finished: bool = False
    model: str = "unknown"
    blind: bool = True  # False: this model has already seen a later point of the race
    show: Callable[[dict], None] = lambda _view: None
    codes: dict[str, int] = field(default_factory=dict)

    def __post_init__(self):
        self.tower = queries.tower(self.conn, self.session)
        self.codes = {r["code"]: r["driver_number"] for r in self.tower}
        self.names = {number: code for code, number in self.codes.items()}
        self.laps = queries.laps_by_driver(self.conn, self.session)
        self.pits: dict[int, set[int]] = {}
        for stop in queries.pit_stops(self.conn, self.session):
            self.pits.setdefault(stop["driver_number"], set()).add(stop["lap_number"])

    def number(self, code) -> int:
        if not isinstance(code, str) or code.upper() not in self.codes:
            raise ToolError(f"unknown driver {code!r}; use one of {', '.join(sorted(self.codes))}")
        return self.codes[code.upper()]

    def row(self, number: int) -> dict:
        return next(r for r in self.tower if r["driver_number"] == number)

    def pace(self, number: int) -> float | None:
        return strategy.pace(self.laps.get(number, []), self.pits.get(number, set()))

    def stint_laps(self, number: int) -> list[tuple[int, float]]:
        """Clean laps since the last stop."""
        last_stop = max(self.pits.get(number, set()), default=0)
        clean = strategy.clean_laps(self.laps.get(number, []), self.pits.get(number, set()))
        return [(n, t) for n, t in clean if n > last_stop]


def _r(value, digits=3):
    return None if value is None else round(value, digits)


def _line(row: dict) -> dict:
    return {
        "position": row["position"],
        "driver": row["code"],
        "gap_to_leader_s": 0.0 if row["position"] == 1 else _r(row["gap_s"]),
        "laps_down": row["gap_laps"],
        "interval_s": _r(row["interval_s"]),
        "laps_done": row["laps_done"],
        "last_lap_s": row["last_lap"],
        "tyre": row["compound"],
        "tyre_age_laps": row["tyre_age"],
        "stops": row["stops"],
        "retired": row["retired"],
    }


def race_state(ctx: Context) -> dict:
    weather = queries.weather(ctx.conn, ctx.session) or {}
    return {
        "laps_done_by_leader": max((r["laps_done"] for r in ctx.tower), default=0),
        "total_laps": ctx.total_laps,
        "finished": ctx.finished,
        "track_temperature_c": weather.get("track_temperature"),
        "rainfall": weather.get("rainfall"),
        "order": [_line(r) for r in ctx.tower],
    }


def driver_status(ctx: Context, driver: str) -> dict:
    number = ctx.number(driver)
    row = ctx.row(number)
    near = {}
    for side, step in (("car_ahead", -1), ("car_behind", 1)):
        other = next(
            (
                r
                for r in ctx.tower
                if r["position"] == (row["position"] or 0) + step and not r["retired"]
            ),
            None,
        )
        near[side] = _line(other) if other else None
    recent = strategy.clean_laps(ctx.laps.get(number, []), ctx.pits.get(number, set()))[-5:]
    return (
        _line(row)
        | near
        | {
            "laps_left": max(ctx.total_laps - row["laps_done"], 0),
            "pace_s": _r(ctx.pace(number)),
            "recent_clean_laps": [{"lap": n, "seconds": t} for n, t in recent],
            "stopped_on_laps": sorted(ctx.pits.get(number, set())),
        }
    )


def tyre_report(ctx: Context, driver: str) -> dict:
    number = ctx.number(driver)
    row = ctx.row(number)
    stint = ctx.stint_laps(number)
    gain = strategy.fresh_tyre_gain(ctx.laps, ctx.pits)
    # The longest any car has gone on this compound today: how far into the unknown are we?
    longest = 0
    stints = queries.stints(ctx.conn, ctx.session)
    for i, s in enumerate(stints):
        if s["compound"] != row["compound"]:
            continue
        after = stints[i + 1] if i + 1 < len(stints) else None
        same = after and after["driver_number"] == s["driver_number"]
        end = after["lap_start"] - 1 if same else ctx.row(s["driver_number"])["laps_done"]
        age = (s["tyre_age_at_start"] or 0) + end - s["lap_start"] + 1
        if s["driver_number"] != number:
            longest = max(longest, age)
    return {
        "driver": row["code"],
        "tyre": row["compound"],
        "tyre_age_laps": row["tyre_age"],
        "age_at_the_flag_if_not_changed": (row["tyre_age"] or 0)
        + max(ctx.total_laps - row["laps_done"], 0),
        "longest_any_other_car_has_run_this_tyre_laps": longest,
        "clean_laps_in_stint": len(stint),
        "pace_change_s_per_lap": _r(strategy.trend(stint)),
        "fresh_tyre_gain_s_per_lap": _r(gain[0]) if gain else None,
        "fresh_tyre_gain_measured_from_stops": gain[1] if gain else 0,
        "note": "pace_change includes fuel burn-off, so it understates tyre wear; positive=slower",
    }


def pit_window(ctx: Context, driver: str) -> dict:
    result = queries.pit_window(ctx.conn, ctx.session, ctx.number(driver))
    rejoin = result["rejoin"]
    if not rejoin:
        raise ToolError("no gap known yet (no lap finished), or the car is retired or lapped")

    def car(entry):
        return entry and {"driver": ctx.names[entry["driver"]], "seconds": _r(entry["seconds"])}

    return {
        "rejoin_position": rejoin["position"],
        "car_ahead": car(rejoin["ahead"]),
        "car_behind": car(rejoin["behind"]),
        "pit_loss_s": _r(result["loss"]),
        "pit_loss_source": result["loss_source"],
        "assumes": "others keep their gaps and do not stop; no safety car",
    }


def laps_to_catch(ctx: Context, chaser: str, target: str) -> dict:
    result = queries.catch(
        ctx.conn, ctx.session, ctx.number(chaser), ctx.number(target), ctx.total_laps
    )
    if "error" in result:
        raise ToolError(result["error"])
    return {k: _r(v) if isinstance(v, float) else v for k, v in result.items()} | {
        "assumes": "both keep their recent pace; passing is not guaranteed on arrival"
    }


def stop_or_stay(ctx: Context, driver: str) -> dict:
    number = ctx.number(driver)
    row = ctx.row(number)
    pace, slope = ctx.pace(number), strategy.trend(ctx.stint_laps(number))
    gain = strategy.fresh_tyre_gain(ctx.laps, ctx.pits)
    if pace is None or slope is None or gain is None:
        raise ToolError("not enough clean laps, or no other car has stopped yet, to measure this")
    loss = queries.pit_window(ctx.conn, ctx.session, number)["loss"]
    left = max(ctx.total_laps - row["laps_done"], 0)
    if not left:
        raise ToolError("no laps left")
    result = strategy.stop_or_stay(pace, max(slope, 0.0), gain[0], loss, left)
    return {k: _r(v, 2) for k, v in result.items()} | {
        "laps_left": left,
        "pit_loss_s": _r(loss),
        "fresh_tyre_gain_s_per_lap": _r(gain[0]),
        "assumes": "straight-line tyre ageing, no traffic, no safety car, no tyre drop-off",
    }


def undercut(ctx: Context, attacker: str, defender: str) -> dict:
    a, d = ctx.number(attacker), ctx.number(defender)
    gaps = {r["driver_number"]: 0.0 if r["position"] == 1 else r["gap_s"] for r in ctx.tower}
    if gaps.get(a) is None or gaps.get(d) is None:
        raise ToolError("gap not known for one of the cars")
    gap = gaps[a] - gaps[d]
    if gap <= 0:
        raise ToolError("the attacker is already ahead")
    gain = strategy.fresh_tyre_gain(ctx.laps, ctx.pits)
    if gain is None:
        raise ToolError("no stop has been measured yet, so the fresh-tyre gain is unknown")
    return {
        "gap_s": _r(gap),
        "fresh_tyre_gain_s_per_lap": _r(gain[0]),
        "laps_defender_can_wait": int(gap / gain[0]) if gain[0] > 0 else None,
        "assumes": "both stops cost the same and the attacker has a clear road",
    }


def compare_laps(
    ctx: Context, a: str, b: str, lap_a: int | None = None, lap_b: int | None = None
) -> dict:
    first, second = ctx.number(a), ctx.number(b)

    def pick(number, wanted):
        timed = [r["lap_number"] for r in ctx.laps.get(number, []) if r["lap_duration"]]
        if not timed:
            raise ToolError("no finished lap yet")
        if wanted is not None and wanted not in timed:
            raise ToolError(f"lap {wanted} is not finished; last is {timed[-1]}")
        return wanted or timed[-1]

    la, lb = pick(first, lap_a), pick(second, lap_b)
    result = queries.compare(ctx.conn, ctx.session, first, la, second, lb)
    times = {
        n: next(r["lap_duration"] for r in ctx.laps[n] if r["lap_number"] == lap)
        for n, lap in ((first, la), (second, lb))
    }
    return {
        "lap_a": la,
        "lap_b": lb,
        "b_minus_a_s": _r(times[second] - times[first]),
        "slow_points": strategy.corner_losses(result["a"], result["b"], result["delta"]),
        "note": "distance is estimated from speed at ~4 Hz; differences under 0.05 s are noise",
    }


def strategies(ctx: Context) -> dict:
    cars: dict[int, list] = {}
    for s in queries.stints(ctx.conn, ctx.session):
        cars.setdefault(s["driver_number"], []).append(
            {"from_lap": s["lap_start"], "tyre": s["compound"]}
        )
    return {ctx.names[n]: stints for n, stints in cars.items()}


def alerts(ctx: Context, driver: str) -> list[dict]:
    found = watch.alerts(ctx.conn, ctx.session, ctx.number(driver))[:10]
    return [{k: a[k] for k in ("lap", "kind", "urgency", "text", "id")} for a in found]


def race_control(ctx: Context) -> list[dict]:
    return [
        {"lap": m["lap_number"], "message": m["message"]}
        for m in queries.race_control(ctx.conn, ctx.session)[:12]
    ]


def show_on_screen(
    ctx: Context, view: str, a: str, b: str, lap_a: int | None = None, lap_b: int | None = None
) -> dict:
    if view not in ("Live", "Compare", "Strategy"):
        raise ToolError("view must be Live, Compare or Strategy")
    first, second = ctx.number(a), ctx.number(b)
    if first == second:
        raise ToolError("choose two different drivers")
    ctx.show({"view": view, "drivers": [first, second], "laps": [lap_a, lap_b]})
    return {"shown": view}


def radio_call(ctx: Context, **call) -> dict:
    if ctx.finished:
        raise ToolError("the race is over; calls are closed")
    try:
        checked = calls.check(call, ctx.codes)
    except calls.BadCall as exc:
        raise ToolError(str(exc)) from exc
    return {"logged": calls.save(ctx.conn, ctx.session, ctx.clock, ctx.model, checked, ctx.blind)}


def scorecard(ctx: Context) -> dict:
    rows = calls.log(ctx.conn, ctx.session, ctx.clock, ctx.finished)
    decided = [r for r in rows if r["came_true"] is not None and r["blind"]]
    pairs = [(r["prediction"]["probability"], r["came_true"]) for r in decided]
    return {
        "calls": len(rows),
        "predictions_decided": len(decided),
        "not_blind_and_left_out": sum(not r["blind"] for r in rows),
        "brier": _r(calls.brier(pairs)),
        "always_saying_50_percent_scores": 0.25,
    }


_DRIVER = {"type": "string", "description": "Three-letter driver code, e.g. from race_state"}
_LAP = {"type": "integer", "description": "Lap number; default is the last finished lap"}


@dataclass
class Tool:
    run: Callable
    description: str
    properties: dict = field(default_factory=dict)
    required: tuple = ()
    schema: dict | None = None

    def input_schema(self) -> dict:
        return self.schema or {
            "type": "object",
            "properties": self.properties,
            "required": list(self.required),
        }


TOOLS: dict[str, Tool] = {
    "race_state": Tool(
        race_state, "Running order now: gaps, tyres, stops, laps done and total laps. Start here."
    ),
    "driver_status": Tool(
        driver_status,
        "One car in detail: neighbours ahead and behind, recent clean laps, pace, laps left.",
        {"driver": _DRIVER},
        ("driver",),
    ),
    "tyre_report": Tool(
        tyre_report,
        "Tyre age, how pace is changing in this stint, the age at the flag without a stop, and "
        "the gain other cars got from fresh tyres.",
        {"driver": _DRIVER},
        ("driver",),
    ),
    "pit_window": Tool(
        pit_window,
        "If this car stops now: position and traffic where it rejoins.",
        {"driver": _DRIVER},
        ("driver",),
    ),
    "stop_or_stay": Tool(
        stop_or_stay,
        "Time to the flag for stopping now against staying out. Use for one-stop or two-stop "
        "questions, together with tyre_report.",
        {"driver": _DRIVER},
        ("driver",),
    ),
    "laps_to_catch": Tool(
        laps_to_catch,
        "Laps until the car behind (chaser) reaches the car ahead (target) at current pace.",
        {"chaser": _DRIVER, "target": _DRIVER},
        ("chaser", "target"),
    ),
    "undercut": Tool(
        undercut,
        "If the car behind (attacker) stops first, how many laps the car ahead can wait before "
        "losing the place.",
        {"attacker": _DRIVER, "defender": _DRIVER},
        ("attacker", "defender"),
    ),
    "compare_laps": Tool(
        compare_laps,
        "Where on the lap driver b lost or gained time against driver a, per slow point.",
        {"a": _DRIVER, "b": _DRIVER, "lap_a": _LAP, "lap_b": _LAP},
        ("a", "b"),
    ),
    "strategies": Tool(strategies, "Every car's stints so far: tyre and starting lap."),
    "alerts": Tool(
        alerts,
        "What recently mattered for this car: rival stops, being caught, pace drop, safety car.",
        {"driver": _DRIVER},
        ("driver",),
    ),
    "race_control": Tool(race_control, "Latest race control messages."),
    "show_on_screen": Tool(
        show_on_screen,
        "Open a view on the user's pit wall screen so they can see what you are describing.",
        {
            "view": {"type": "string", "enum": ["Live", "Compare", "Strategy"]},
            "a": _DRIVER,
            "b": _DRIVER,
            "lap_a": _LAP,
            "lap_b": _LAP,
        },
        ("view", "a", "b"),
    ),
    "radio_call": Tool(
        radio_call,
        "Log your decision. Call it once when you have a recommendation; it appears on the pit "
        "wall and its prediction is scored later.",
        schema=calls.CALL_SCHEMA,
    ),
    "scorecard": Tool(scorecard, "How your earlier predictions turned out so far."),
}


def run(ctx: Context, name: str, arguments: dict):
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError(f"unknown tool {name!r}")
    schema = tool.input_schema()
    unknown = set(arguments) - set(schema["properties"])
    missing = set(schema["required"]) - set(arguments)
    if unknown or missing:
        raise ToolError(f"bad arguments; unknown: {sorted(unknown)}, missing: {sorted(missing)}")
    for key, value in arguments.items():
        if schema["properties"][key]["type"] == "integer" and type(value) is not int:
            raise ToolError(f"{key} must be a whole number")
    return tool.run(ctx, **arguments)
