"""The pit wall web app: replay controls, a live snapshot over WebSocket, and analysis endpoints.

Run: uvicorn f1tp.web:app
"""

import asyncio
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from confluent_kafka import Consumer, Producer
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from pydantic import BaseModel

from f1tp import config, controller, queries, status
from f1tp.agent import brief, calls, tools, watch
from f1tp.kafka_util import ensure_topics
from f1tp.replay import load_events

log = logging.getLogger("web")
PUSH_SECONDS = 0.2
STATIC = Path(__file__).resolve().parent.parent / "static"

_local = threading.local()


def db():
    """One connection per thread."""
    conn = getattr(_local, "conn", None)
    if conn is None or conn.closed or conn.broken:
        conn = _local.conn = psycopg.connect(
            config.DATABASE_URL, autocommit=True, row_factory=dict_row, connect_timeout=5
        )
    return conn


class Pipeline:
    """The controller's way out: send to Kafka, and remove data on a rewind."""

    def __init__(self, session: int):
        self.session = session
        ensure_topics(config.TELEMETRY_TOPIC, config.DLQ_TOPIC)
        self.producer = Producer(
            {
                "bootstrap.servers": config.KAFKA_BOOTSTRAP,
                "enable.idempotence": True,
                "linger.ms": 5,
                "compression.type": "lz4",
            }
        )
        self.probe = Consumer(
            {"bootstrap.servers": config.KAFKA_BOOTSTRAP, "group.id": config.CONSUMER_GROUP}
        )
        self.failed = 0
        self.probe_lock = threading.Lock()

    def _delivered(self, err, _msg):
        self.failed += bool(err)

    def send(self, batch) -> None:
        for item in batch:
            while True:
                try:
                    self.producer.produce(
                        config.TELEMETRY_TOPIC,
                        item.payload,
                        key=item.key,
                        on_delivery=self._delivered,
                    )
                    break
                except BufferError:
                    self.producer.poll(0.1)
            self.producer.poll(0)
        if len(batch) > 1000 and self.producer.flush(60) or self.failed:
            raise RuntimeError("could not deliver to Kafka")

    def lag(self) -> int:
        with self.probe_lock:
            return status.lag(self.probe, config.TELEMETRY_TOPIC)

    def settle(self) -> None:
        """Wait until everything sent is in the database."""
        self.producer.flush(30)
        deadline = time.monotonic() + 90
        while self.lag() > 0:
            if time.monotonic() > deadline:
                raise RuntimeError("consumer is not catching up; is it running?")
            time.sleep(0.05)

    def reset(self, after: float | None) -> None:
        """Delete this session's rows (all, or those later than `after`).

        Only once the consumer has nothing left to write, or deleted rows would come back.
        """
        self.settle()
        everything = ["laps", "stints"]
        timed = ["car_data", "locations", "positions", "intervals", "pit_stops",
                 "race_control", "weather"]  # fmt: skip
        with db().transaction(), db().cursor() as cur:
            for table in everything + (["drivers"] if after is None else []):
                cur.execute(f"DELETE FROM {table} WHERE session_key = %s", [self.session])
            for table in timed:
                if after is None:
                    cur.execute(f"DELETE FROM {table} WHERE session_key = %s", [self.session])
                else:
                    cur.execute(
                        f"DELETE FROM {table} WHERE session_key = %s AND ts > to_timestamp(%s)",
                        [self.session, after],
                    )


def track_outline(timeline) -> list[list[int]]:
    """The circuit shape, traced by one car over one ordinary lap (geometry, not race data)."""
    for _, lap in timeline:
        if lap["type"] == "lap" and lap["lap_number"] == 3 and lap.get("lap_duration"):
            start = controller.parse_ts(lap["date_start"]).timestamp()
            end = start + lap["lap_duration"]
            points = [
                [e["x"], e["y"]]
                for ts, e in timeline
                if e["type"] == "location"
                and e["driver_number"] == lap["driver_number"]
                and start <= ts.timestamp() <= end
            ]
            if len(points) > 50:
                return points
    return []


class State:
    replay: controller.Replay
    pipeline: Pipeline
    track: list
    screen: dict | None = None  # what the agent last asked to show
    ready = False


state = State()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop = threading.Event()
    timeline = load_events(Path(config.DATA_DIR) / str(config.SESSION_KEY))
    if not timeline:
        raise SystemExit("no race data: run `make fetch DRIVERS=all` first")
    state.pipeline = Pipeline(config.SESSION_KEY)
    state.track = track_outline(timeline)
    state.replay = controller.Replay(
        controller.prepare(timeline),
        controller.lap_starts(timeline),
        state.pipeline.send,
        state.pipeline.reset,
        state.pipeline.settle,
    )
    del timeline
    thread = threading.Thread(target=state.replay.run, args=[stop], daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join(5)


app = FastAPI(title="F1 pit wall", lifespan=lifespan)


class Command(BaseModel):
    action: str
    value: float | None = None


@app.post("/api/control", status_code=202)
def control(command: Command):
    replay = state.replay
    valid = (
        command.action in ("play", "pause")
        or (command.action == "speed" and command.value in controller.SPEEDS)
        or (command.action == "lap" and command.value in replay.starts)
        or (command.action == "skip" and command.value is not None)
    )
    if not valid:
        raise HTTPException(422, "unknown command")
    if replay.error:
        raise HTTPException(503, replay.error)
    replay.commands.put((command.action, command.value))
    return {}


@app.get("/api/track")
def track():
    return state.track


@app.get("/api/history")
def history():
    """Everything that changes once a lap."""
    conn, session = db(), config.SESSION_KEY
    return {
        "gaps": queries.gap_history(conn, session),
        "laps": queries.laps_by_driver(conn, session),
        "stints": queries.stints(conn, session),
        "pits": queries.pit_stops(conn, session),
    }


@app.get("/api/compare")
def compare(a: int, lap_a: int, b: int, lap_b: int):
    return queries.compare(db(), config.SESSION_KEY, a, lap_a, b, lap_b)


@app.get("/api/strategy/pit")
def pit(driver: int, loss: float | None = None):
    if loss is not None and not 0 < loss < 120:
        raise HTTPException(422, "loss must be between 0 and 120 seconds")
    return queries.pit_window(db(), config.SESSION_KEY, driver, loss)


@app.get("/api/strategy/catch")
def catch(chaser: int, target: int):
    return queries.catch(db(), config.SESSION_KEY, chaser, target, state.replay.total_laps)


def show(view: dict) -> None:
    previous = state.screen["seq"] if state.screen else 0
    state.screen = view | {"seq": previous + 1}


def agent_context(model: str = "unknown", seen_until: float = 0.0) -> tools.Context:
    replay = state.replay
    if replay.busy:
        raise HTTPException(409, "the replay is moving; try again in a moment")
    conn, clock = db(), replay.clock
    flag = queries.chequered_flag(conn, config.SESSION_KEY)
    # the last cars cross the line within about 100 s of the winner
    finished = clock >= replay.last or (flag is not None and clock > flag + 100)
    return tools.Context(
        conn,
        config.SESSION_KEY,
        clock,
        replay.total_laps,
        finished,
        model,
        blind=clock >= seen_until,
        show=show,
    )


class ToolCall(BaseModel):
    arguments: dict = {}
    model: str = "unknown"
    seen_until: float = 0.0  # latest race time this model has been shown


class Answer(BaseModel):
    text: str
    model: str


@app.get("/api/state")
def replay_state():
    return state.replay.state()


@app.get("/api/agent/tools")
def agent_tools():
    return [
        {"name": name, "description": t.description, "input_schema": t.input_schema()}
        for name, t in tools.TOOLS.items()
    ]


@app.post("/api/agent/tools/{name}")
def agent_tool(name: str, call: ToolCall):
    try:
        return tools.run(agent_context(call.model, call.seen_until), name, call.arguments)
    except tools.ToolError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/agent/feed")
def agent_feed(driver: int):
    ctx = agent_context()
    return {
        "alerts": watch.alerts(ctx.conn, ctx.session, driver),
        "calls": calls.log(ctx.conn, ctx.session, ctx.clock, ctx.finished),
        "scorecard": tools.scorecard(ctx),
    }


@app.get("/api/agent/prompt")
def agent_prompt(driver: str, question: str):
    try:
        return {"prompt": brief.prompt(agent_context(), driver.upper(), question[:1000])}
    except tools.ToolError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/agent/answer")
def agent_answer(answer: Answer):
    """An answer pasted back from a chat window; it passes the same checks as a tool call."""
    try:
        call = brief.read_json(answer.text)
        return tools.radio_call(agent_context(answer.model or "unknown"), **call)
    except (calls.BadCall, tools.ToolError) as exc:
        raise HTTPException(422, str(exc)) from exc


def snapshot(selected: list[int]) -> dict:
    conn, session = db(), config.SESSION_KEY
    started = time.perf_counter()
    replay = state.replay.state()
    data = {
        "replay": replay,
        "tower": queries.tower(conn, session),
        "cars": queries.cars(conn, session, replay["clock"]),
        "traces": queries.traces(conn, session, replay["clock"], selected),
        "race_control": queries.race_control(conn, session),
        "weather": queries.weather(conn, session),
        "lag": state.pipeline.lag(),
        "screen": state.screen,
    }
    data["query_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return data


@app.websocket("/ws")
async def stream(socket: WebSocket):
    await socket.accept()
    selected: list[int] = []

    async def receive():
        while True:
            message = await socket.receive_json()
            chosen = message.get("select") if isinstance(message, dict) else None
            if isinstance(chosen, list):
                selected[:] = [d for d in chosen if type(d) is int and 1 <= d <= 99][:2]

    async def push():
        while True:
            started = time.monotonic()
            await socket.send_json(await asyncio.to_thread(snapshot, list(selected)))
            await asyncio.sleep(max(0.0, PUSH_SECONDS - (time.monotonic() - started)))

    tasks = [asyncio.create_task(receive()), asyncio.create_task(push())]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    for task in done:
        if (error := task.exception()) and not isinstance(error, WebSocketDisconnect):
            log.warning("stream closed: %r", error)


if STATIC.is_dir():
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="ui")
