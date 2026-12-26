"""Decides when something is worth an engineer's attention. Rules only, no model involved.

Recomputed from the data every time, so rewinding the replay also rewinds the alerts.
"""

from f1tp import queries, strategy

CLOSING_LAPS = 3
CATCH_WITHIN = 8
PACE_DROP = 0.6
RIVAL_RANGE = 30.0  # seconds; a stop further away does not change our race


def laps_with_end(conn, session: int) -> dict[int, dict[int, float]]:
    """driver -> lap -> race time (epoch) at which the lap ended."""
    out: dict[int, dict[int, float]] = {}
    for row in conn.execute(
        """SELECT driver_number, lap_number,
                  extract(epoch FROM date_start)::double precision + lap_duration AS ended
           FROM laps WHERE session_key = %s AND lap_duration IS NOT NULL
             AND date_start IS NOT NULL""",
        [session],
    ):
        out.setdefault(row["driver_number"], {})[row["lap_number"]] = row["ended"]
    return out


def closing(
    ours: dict[int, float], theirs: dict[int, float], pitted: set[int]
) -> list[tuple[int, float, float]]:
    """(lap, gap, seconds gained per lap) each time a car behind starts to come within reach.

    Inputs: gap to the leader at the end of each lap. `pitted`: laps on which either car stopped.
    """
    found, active = [], False
    for lap in sorted(set(ours) & set(theirs)):
        earlier = lap - CLOSING_LAPS
        if earlier not in ours or earlier not in theirs:
            continue
        gap = theirs[lap] - ours[lap]
        gain = ((theirs[earlier] - ours[earlier]) - gap) / CLOSING_LAPS
        settled = not any(earlier <= p <= lap for p in pitted)
        near = settled and gap > 0 and gain >= 0.15 and gap / gain <= CATCH_WITHIN
        if near and not active:
            found.append((lap, gap, gain))
        active = near
    return found


def pace_drops(laps: list[dict], pit_laps: set[int]) -> list[tuple[int, float]]:
    """(lap, seconds) the first time in each stint that pace falls off the stint's best."""
    clean = strategy.clean_laps(laps, pit_laps)
    found = []
    edges = [0, *sorted(pit_laps), 10_000]
    for start, stop in zip(edges, edges[1:], strict=False):
        stint = [(n, t) for n, t in clean if start < n <= stop]
        for i in range(6, len(stint) + 1):
            now = sum(t for _, t in stint[i - 3 : i]) / 3
            best = min(sum(t for _, t in stint[j : j + 3]) / 3 for j in range(i - 2))
            if now - best >= PACE_DROP:
                found.append((stint[i - 1][0], now - best))
                break
    return found


def alerts(conn, session: int, driver: int) -> list[dict]:
    """Everything that mattered to `driver` so far, newest first."""
    codes = {
        r["driver_number"]: r["code"]
        for r in conn.execute(
            "SELECT driver_number, code FROM drivers WHERE session_key = %s", [session]
        )
    }
    ended = laps_with_end(conn, session)
    laps = queries.laps_by_driver(conn, session)
    gaps: dict[int, dict[int, float]] = {}
    for row in queries.gap_history(conn, session):
        gaps.setdefault(row["driver_number"], {})[row["lap_number"]] = row["gap_s"]
    stops = conn.execute(
        """SELECT driver_number, lap_number, lane_duration,
                  extract(epoch FROM ts)::double precision + coalesce(lane_duration, 0) AS at
           FROM pit_stops WHERE session_key = %s ORDER BY ts""",
        [session],
    ).fetchall()
    pitted: dict[int, set[int]] = {}
    for stop in stops:
        pitted.setdefault(stop["driver_number"], set()).add(stop["lap_number"])
    own_gaps, out = gaps.get(driver, {}), []

    def add(at, lap, kind, urgency, text, **facts):
        out.append(
            {
                "id": f"{kind}-{lap}-{facts.get('other', '')}",
                "at": at, "lap": lap, "kind": kind, "urgency": urgency, "text": text,
                "facts": facts,
            }
        )  # fmt: skip

    for stop in stops:
        other, lap = stop["driver_number"], stop["lap_number"]
        if other == driver:
            add(stop["at"], lap, "own_stop", "info", f"We stopped at the end of lap {lap}.")
            continue
        before = lap - 1
        if before in own_gaps and before in gaps.get(other, {}):
            gap = gaps[other][before] - own_gaps[before]
            if abs(gap) <= RIVAL_RANGE:
                side = "behind" if gap > 0 else "ahead"
                add(
                    stop["at"], lap, "rival_stop", "high" if abs(gap) <= 10 else "normal",
                    f"{codes.get(other)} stopped at the end of lap {lap}; "
                    f"was {abs(gap):.1f} s {side} of us.",
                    other=codes.get(other), gap_before_s=round(gap, 1),
                )  # fmt: skip
    for other, theirs in gaps.items():
        if other == driver:
            continue
        both = pitted.get(driver, set()) | pitted.get(other, set())
        for lap, gap, gain in closing(own_gaps, theirs, both):
            if lap in ended.get(other, {}):
                add(
                    ended[other][lap], lap, "being_caught", "high",
                    f"{codes.get(other)} is {gap:.1f} s behind, gaining {gain:.2f} s a lap.",
                    other=codes.get(other), gap_s=round(gap, 2), gain_per_lap_s=round(gain, 3),
                )  # fmt: skip
        for lap, gap, gain in closing(theirs, own_gaps, both):
            if lap in ended.get(driver, {}):
                add(
                    ended[driver][lap], lap, "catching", "normal",
                    f"We are {gap:.1f} s behind {codes.get(other)}, gaining {gain:.2f} s a lap.",
                    other=codes.get(other), gap_s=round(gap, 2), gain_per_lap_s=round(gain, 3),
                )  # fmt: skip
    for lap, drop in pace_drops(laps.get(driver, []), pitted.get(driver, set())):
        if lap in ended.get(driver, {}):
            add(
                ended[driver][lap], lap, "pace_drop", "normal",
                f"Our pace is {drop:.1f} s a lap off the best of this stint.",
                drop_s=round(drop, 2),
            )  # fmt: skip
    for m in conn.execute(
        """SELECT extract(epoch FROM ts)::double precision AS at, lap_number, message
           FROM race_control WHERE session_key = %s
             AND (category = 'SafetyCar' OR flag IN ('RED', 'CHEQUERED'))""",
        [session],
    ):
        add(m["at"], m["lap_number"] or 0, "race_control", "high", m["message"])
    return sorted(out, key=lambda a: -a["at"])
