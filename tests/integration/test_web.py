"""Web queries and the rewind against the real database."""

from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.rows import dict_row

from f1tp import config, db, events, queries, web
from f1tp.agent import brief, calls, tools

pytestmark = pytest.mark.integration

SESSION = 999_997
START = datetime(2030, 1, 1, tzinfo=UTC)
TABLES = (
    "car_data",
    "locations",
    "laps",
    "drivers",
    "positions",
    "intervals",
    "stints",
    "agent_calls",
)


def at(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).isoformat()


def race():
    """Two cars, five laps: car 2 is 4 s behind and 0.5 s a lap faster."""
    for number, code, behind, lap_time, position in ((1, "AAA", 0, 80.5, 1), (2, "BBB", 4, 80, 2)):
        base = {"session_key": SESSION, "driver_number": number}
        yield base | {"type": "driver", "name_acronym": code}
        for n in range(1, 6):
            yield base | {
                "type": "lap", "driver": code, "lap_number": n,
                "date_start": at((n - 1) * lap_time + behind), "lap_duration": lap_time,
            }  # fmt: skip
        yield base | {"type": "position", "date": at(399), "position": position}
        yield base | {"type": "interval", "date": at(399), "gap_to_leader": float(behind)}
        for t in (390, 400):
            yield base | {"type": "location", "date": at(t), "x": t, "y": number}
            yield base | {"type": "car_data", "driver": code, "date": at(t), "speed": 200,
                          "throttle": 100, "brake": 0}  # fmt: skip


@pytest.fixture
def conn():
    with psycopg.connect(config.DATABASE_URL, autocommit=True, row_factory=dict_row) as c:

        def wipe():
            for table in TABLES:
                c.execute(f"DELETE FROM {table} WHERE session_key = %s", [SESSION])

        wipe()
        rows: dict[str, list] = {}
        for event in race():
            table, row = events.validate(event)
            rows.setdefault(table, []).append(row)
        db.write_batch(c, rows)
        yield c
        wipe()


def test_screen_queries_stop_at_the_clock(conn):
    clock = (START + timedelta(seconds=395)).timestamp()
    assert {(c["driver_number"], c["x"]) for c in queries.cars(conn, SESSION, clock)} == {
        (1, 390),
        (2, 390),
    }
    assert queries.traces(conn, SESSION, clock, [1])[1] == [[-5.0, 200, 100, 0, None]]


def test_strategy_from_the_database(conn):
    result = queries.catch(conn, SESSION, chaser=2, target=1, total_laps=20)
    assert (result["gap"], result["closing_per_lap"], result["laps"]) == (4.0, 0.5, 8)
    window = queries.pit_window(conn, SESSION, driver=1)
    assert (window["loss_source"], window["rejoin"]["position"]) == ("default", 2)


def test_rewind_removes_only_what_is_later(conn):
    pipeline = web.Pipeline(SESSION)
    pipeline.settle = lambda: None  # no consumer is running for this test
    pipeline.reset((START + timedelta(seconds=395)).timestamp())
    count = "SELECT count(*) AS n FROM {} WHERE session_key = %s"
    assert conn.execute(count.format("car_data"), [SESSION]).fetchone()["n"] == 2
    assert conn.execute(count.format("positions"), [SESSION]).fetchone()["n"] == 0
    assert conn.execute(count.format("drivers"), [SESSION]).fetchone()["n"] == 2
    pipeline.reset(None)
    assert conn.execute(count.format("drivers"), [SESSION]).fetchone()["n"] == 0


def context(conn, finished=False):
    clock = (START + timedelta(seconds=400)).timestamp()
    return tools.Context(conn, SESSION, clock, total_laps=20, finished=finished)


def test_agent_call_is_logged_and_scored(conn):
    claim = {"type": "finishes_ahead", "driver": "AAA", "other": "BBB", "probability": 0.6}
    tools.run(context(conn), "radio_call", {
        "driver": "AAA", "recommendation": "defend", "message": "Car behind is faster.",
        "confidence": 0.6, "evidence": [{"tool": "laps_to_catch", "fact": "8 laps"}],
        "prediction": claim,
    })  # fmt: skip
    clock = (START + timedelta(seconds=400)).timestamp()
    assert calls.log(conn, SESSION, clock - 1, False) == []  # rewound past the call
    assert calls.log(conn, SESSION, clock, False)[0]["came_true"] is None
    assert calls.log(conn, SESSION, clock, True)[0]["came_true"] is True
    assert tools.run(context(conn, finished=True), "scorecard", {})["brier"] == 0.16


def test_window_predictions(conn):
    window = {"type": "passes_within", "driver": 2, "other": 1, "from_lap": 2, "laps": 3}
    assert calls.outcome(conn, SESSION, window, False) is False
    assert calls.outcome(conn, SESSION, window | {"laps": 4}, False) is None
    stop = {"type": "pits_within", "driver": 2, "from_lap": 2, "laps": 2}
    assert calls.outcome(conn, SESSION, stop, False) is False
    assert calls.outcome(conn, SESSION, stop | {"laps": 3}, False) is None


def test_every_tool_answers_or_explains(conn):
    ctx = context(conn)
    samples = {"driver": "BBB", "chaser": "BBB", "target": "AAA", "attacker": "BBB",
               "defender": "AAA", "a": "AAA", "b": "BBB", "view": "Live"}  # fmt: skip
    for name, tool in tools.TOOLS.items():
        if name == "radio_call":
            continue
        required = tool.input_schema()["required"]
        try:
            tools.run(ctx, name, {k: samples[k] for k in required})
        except tools.ToolError as exc:
            assert str(exc)
    assert "laps_to_catch(BBB, AAA)" in brief.prompt(ctx, "BBB", "Can we catch them?")
    with pytest.raises(tools.ToolError):
        tools.run(ctx, "driver_status", {"driver": "BBB", "lap": 3})


def test_no_rejoin_position_before_the_first_finished_lap(conn):
    conn.execute("DELETE FROM laps WHERE session_key = %s", [SESSION])
    assert queries.pit_window(conn, SESSION, driver=2)["rejoin"] is None
    with pytest.raises(tools.ToolError):
        tools.run(context(conn), "pit_window", {"driver": "BBB"})


def test_call_after_seeing_the_future_is_not_scored(conn):
    ctx = context(conn)
    ctx.blind = False
    claim = {"type": "finishes_ahead", "driver": "AAA", "other": "BBB", "probability": 1.0}
    tools.run(ctx, "radio_call", {
        "driver": "AAA", "recommendation": "defend", "message": "Hold.", "confidence": 1.0,
        "evidence": [{"tool": "race_state", "fact": "leading"}], "prediction": claim,
    })  # fmt: skip
    card = tools.run(context(conn, finished=True), "scorecard", {})
    assert (card["predictions_decided"], card["not_blind_and_left_out"]) == (0, 1)
