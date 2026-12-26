"""Gives the pit wall tools to any MCP client (Claude Code, Claude Desktop, ...) over stdio.

It only forwards to the running web app, so the replay and the database stay in one place.
Start the app with `make live`; the client starts this file itself.
"""

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from f1tp import config
from f1tp.agent import trace
from f1tp.agent.brief import WITH_TOOLS

URL = os.getenv("PITWALL_URL", "http://127.0.0.1:8050")
MODEL = os.getenv("PITWALL_MODEL", "claude-via-mcp")
WAIT_SECONDS = 45  # keep one wait shorter than a typical client's tool timeout

WAIT_TOOL = {
    "name": "wait_for_alert",
    "description": "Wait for the next thing that matters to this car while the replay runs. "
    f"Returns after at most {WAIT_SECONDS} s, with an empty list if nothing happened.",
    "input_schema": {
        "type": "object",
        "properties": {
            "driver": {"type": "string", "description": "Our car, three-letter code"},
            "seen": {
                "type": "array",
                "items": {"type": "string"},
                "description": "ids of alerts you already have",
            },
        },
        "required": ["driver"],
    },
}


def request(path: str, body: dict | None = None):
    """(ok, decoded answer or error text)"""
    data = None if body is None else json.dumps(body).encode()
    call = urllib.request.Request(URL + path, data, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(call, timeout=30) as response:
            return True, json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            return False, str(json.load(exc)["detail"])
        except (ValueError, KeyError, TypeError):
            return False, f"the pit wall answered {exc.code}"
    except OSError:
        return False, f"the pit wall is not running at {URL}; start it with `make live`"


seen_until = 0.0  # one server runs per conversation, so this is what the model has seen
steps: list[dict] = []  # every tool call of this conversation
TRACE = Path(config.DATA_DIR) / "traces" / f"{uuid.uuid4().hex[:12]}.jsonl"


def record(call: dict) -> None:
    """Keep how the decision was made, for `python -m f1tp.agent.trace`. Contains race data."""
    line = {
        "model": MODEL,
        "call": call,
        "check": trace.check(call, steps),
        "steps": trace.recent(steps),
    }
    TRACE.parent.mkdir(parents=True, exist_ok=True)
    with TRACE.open("a") as out:
        out.write(json.dumps(line) + "\n")


def run_tool(name: str, arguments: dict):
    """Rewinding the replay does not make the model forget; tell the app how far it has seen."""
    global seen_until
    body = {"arguments": arguments, "model": MODEL, "seen_until": seen_until}
    result = request(f"/api/agent/tools/{name}", body)
    ok, state = request("/api/state")
    if ok:
        seen_until = max(seen_until, state["clock"])
    if name == "radio_call":
        if result[0]:
            record(arguments)
    else:
        clock = state["clock"] if ok else seen_until
        steps.append(
            {
                "tool": name,
                "arguments": arguments,
                "ok": result[0],
                "result": result[1],
                "clock": clock,
            }
        )
    return result


def wait_for_alert(driver: str, seen: list[str] | None = None):
    """New alerts for `driver`. Without `seen`, only what happens from now on counts."""
    ok, first = run_tool("alerts", {"driver": driver})
    if not ok:
        return ok, first
    known = {a["id"] for a in first} if seen is None else set(seen)
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        ok, now = run_tool("alerts", {"driver": driver})
        if not ok:
            return ok, now
        fresh = [a for a in now if a["id"] not in known]
        if fresh or time.monotonic() > deadline:
            return True, {"new": fresh, "seen": sorted(known | {a["id"] for a in now})}
        time.sleep(1)


async def list_tools(_ctx, _params) -> types.ListToolsResult:
    ok, listed = await anyio.to_thread.run_sync(request, "/api/agent/tools")
    if not ok:
        raise RuntimeError(listed)
    return types.ListToolsResult(tools=[types.Tool(**t) for t in [*listed, WAIT_TOOL]])


async def call_tool(_ctx, params) -> types.CallToolResult:
    arguments = params.arguments or {}

    def work():
        if params.name != "wait_for_alert":
            return run_tool(params.name, arguments)
        if "driver" not in arguments or set(arguments) - {"driver", "seen"}:
            return False, "wait_for_alert takes driver and optionally seen"
        return wait_for_alert(**arguments)

    ok, result = await anyio.to_thread.run_sync(work)
    text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)], is_error=not ok
    )


async def main() -> None:
    server = Server(
        "pitwall", instructions=WITH_TOOLS, on_list_tools=list_tools, on_call_tool=call_tool
    )
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
