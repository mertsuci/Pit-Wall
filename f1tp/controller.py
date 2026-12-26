"""Replay that can be paused, sped up and moved to any point of the race.

It still sends everything through Kafka. Going forward means sending more events. Going back
means removing what is "in the future" from the database, so nothing later than the replay clock
is ever visible.
"""

import json
import logging
import queue
import threading
import time
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass

from f1tp.events import parse_ts
from f1tp.replay import key_for

log = logging.getLogger("replay")

SPEEDS = (1, 2, 5, 10, 30)
LAP_MARGIN = 1.0  # seconds of race time
# Small tables without a plain time column: cleared completely and sent again after a rewind
RESENT_AFTER_REWIND = ("lap", "stint")


@dataclass
class Item:
    at: float  # race time, epoch seconds; 0 for events without one
    kind: str
    key: str
    payload: str


def prepare(timeline) -> list[Item]:
    """Serialise once: smaller in memory than dicts, and nothing to do while replaying."""
    return [
        Item(
            ts.timestamp() if ts else 0.0,
            event["type"],
            key_for(event),
            json.dumps(event, separators=(",", ":")),
        )
        for ts, event in timeline
    ]


def lap_starts(timeline) -> dict[int, float]:
    """lap number -> when the first car started it."""
    starts: dict[int, float] = {}
    for _, event in timeline:
        if event["type"] == "lap" and event.get("date_start"):
            at = parse_ts(event["date_start"]).timestamp()
            lap = event["lap_number"]
            starts[lap] = min(at, starts.get(lap, at))
    return starts


class Replay:
    """The clock and the cursor. All changes go through a queue handled by one thread."""

    def __init__(
        self,
        items: list[Item],
        starts: dict[int, float],
        send: Callable[[list[Item]], None],
        reset: Callable[[float | None], None],
        settle: Callable[[], None] = lambda: None,
    ):
        self.items = items
        self.times = [item.at for item in items]
        self.starts = starts
        self.send = send
        self.reset = reset  # None: delete everything; a time: delete what is after it
        self.settle = settle  # returns once everything sent is in the database
        self.total_laps = max(starts, default=0)
        self.first = starts.get(1, next((t for t in self.times if t), 0.0))
        self.last = self.times[-1] if self.times else 0.0
        self.clock = self.first
        self.index = 0
        self.playing = False
        self.speed = 1
        self.busy = True
        self.error: str | None = None
        self.sent = 0
        self.commands: queue.Queue = queue.Queue()

    @property
    def lap(self) -> int:
        return max((lap for lap, at in self.starts.items() if at <= self.clock), default=1)

    def state(self) -> dict:
        return {
            "clock": self.clock,
            "playing": self.playing,
            "speed": self.speed,
            "lap": self.lap,
            "total_laps": self.total_laps,
            "busy": self.busy,
            "error": self.error,
            "sent": self.sent,
        }

    def _emit(self, batch: list[Item]) -> None:
        if batch:
            self.send(batch)
            self.sent += len(batch)

    def advance_to(self, target: float) -> None:
        end = bisect_right(self.times, target, lo=self.index)
        self._emit(self.items[self.index : end])
        self.index, self.clock = end, target

    def start(self) -> None:
        self.reset(None)
        self.index, self.clock = 0, self.first
        self.advance_to(self.first)
        self.settle()

    def seek(self, target: float) -> None:
        target = min(max(target, self.first), self.last)
        if target >= self.clock:
            self.advance_to(target)
        else:
            self.reset(target)
            self.index = bisect_right(self.times, target)
            self.clock = target
            self._emit([i for i in self.items[: self.index] if i.kind in RESENT_AFTER_REWIND])
        self.settle()

    def apply(self, action: str, value: float | None = None) -> None:
        if action == "play":
            self.playing = True
        elif action == "pause":
            self.playing = False
        elif action == "speed" and value in SPEEDS:
            self.speed = int(value)
        elif action == "lap" and value in self.starts:
            # the leader's previous lap is recorded a few milliseconds after the new one starts
            self.seek(self.starts[int(value)] + LAP_MARGIN)
        elif action == "skip" and value is not None:
            self.seek(self.clock + value)
        else:
            raise ValueError(f"bad command: {action} {value}")

    def step(self, elapsed: float) -> None:
        """Move the clock by `elapsed` wall seconds, if playing."""
        if self.playing:
            self.advance_to(min(self.clock + elapsed * self.speed, self.last))
            if self.clock >= self.last:
                self.playing = False

    def run(self, stop: threading.Event, tick: float = 0.05) -> None:
        try:
            self.start()
            self.busy = False
            previous = time.monotonic()
            while not stop.is_set():
                try:
                    command = self.commands.get(timeout=tick)
                except queue.Empty:
                    command = None
                now = time.monotonic()
                self.step(now - previous)
                previous = now
                if command:
                    self.busy = True
                    self.apply(*command)
                    self.busy = False
                    previous = time.monotonic()  # time spent seeking is not race time
        except Exception as exc:  # shown in the UI; a half-finished reset needs a restart
            log.exception("replay stopped")
            self.error, self.playing, self.busy = str(exc), False, False
