"""What the web app reads. Everything here is limited to what the replay has delivered so far."""

from datetime import UTC, datetime

from f1tp import strategy

TRACE_SECONDS = 40  # race time shown in the rolling telemetry charts


def _ts(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, UTC)


def tower(conn, session: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM timing_tower WHERE session_key = %s ORDER BY position, driver_number",
        [session],
    ).fetchall()
    return rows


def cars(conn, session: int, clock: float) -> list[dict]:
    """Latest position on track of each car; cars silent for 15 s are not drawn."""
    return conn.execute(
        """SELECT d.driver_number, l.x, l.y
           FROM drivers d CROSS JOIN LATERAL (
               SELECT x, y FROM locations p
               WHERE p.session_key = d.session_key AND p.driver_number = d.driver_number
                 AND ts > %s - interval '15 seconds' AND ts <= %s
               ORDER BY ts DESC LIMIT 1) l
           WHERE d.session_key = %s AND (l.x, l.y) <> (0, 0)""",
        [_ts(clock), _ts(clock), session],
    ).fetchall()


def traces(conn, session: int, clock: float, drivers: list[int]) -> dict[int, list[list]]:
    """driver -> [seconds before the clock, speed, throttle, brake, gear]."""
    out: dict[int, list[list]] = {d: [] for d in drivers}
    rows = conn.execute(
        """SELECT driver_number, extract(epoch FROM ts)::double precision AS at,
                  speed, throttle, brake, gear
           FROM car_data
           WHERE session_key = %s AND driver_number = ANY(%s)
             AND ts > %s AND ts <= %s
           ORDER BY ts""",
        [session, drivers, _ts(clock - TRACE_SECONDS), _ts(clock)],
    ).fetchall()
    for r in rows:
        out[r["driver_number"]].append(
            [round(r["at"] - clock, 2), r["speed"], r["throttle"], r["brake"], r["gear"]]
        )
    return out


def race_control(conn, session: int) -> list[dict]:
    return conn.execute(
        """SELECT extract(epoch FROM ts)::double precision AS at, lap_number, category, flag,
                  message
           FROM race_control WHERE session_key = %s ORDER BY ts DESC LIMIT 30""",
        [session],
    ).fetchall()


def chequered_flag(conn, session: int) -> float | None:
    row = conn.execute(
        """SELECT extract(epoch FROM min(ts))::double precision AS at FROM race_control
           WHERE session_key = %s AND flag = 'CHEQUERED'""",
        [session],
    ).fetchone()
    return row["at"]


def weather(conn, session: int) -> dict | None:
    return conn.execute(
        """SELECT air_temperature, track_temperature, rainfall FROM weather
           WHERE session_key = %s ORDER BY ts DESC LIMIT 1""",
        [session],
    ).fetchone()


def laps_by_driver(conn, session: int) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for row in conn.execute(
        """SELECT driver_number, lap_number, lap_duration, sector_1, sector_2, sector_3,
                  is_pit_out_lap
           FROM laps WHERE session_key = %s ORDER BY driver_number, lap_number""",
        [session],
    ):
        out.setdefault(row["driver_number"], []).append(row)
    return out


def pit_stops(conn, session: int) -> list[dict]:
    return conn.execute(
        """SELECT driver_number, lap_number, lane_duration FROM pit_stops
           WHERE session_key = %s ORDER BY ts""",
        [session],
    ).fetchall()


def stints(conn, session: int) -> list[dict]:
    return conn.execute(
        """SELECT driver_number, stint_number, lap_start, compound, tyre_age_at_start
           FROM stints WHERE session_key = %s ORDER BY driver_number, stint_number""",
        [session],
    ).fetchall()


def gap_history(conn, session: int) -> list[dict]:
    """Gap to the leader at the end of every finished lap."""
    return conn.execute(
        """SELECT l.driver_number, l.lap_number, i.gap_s
           FROM laps l CROSS JOIN LATERAL (
               SELECT gap_s FROM intervals x
               WHERE x.session_key = l.session_key AND x.driver_number = l.driver_number
                 AND x.ts <= l.date_start + make_interval(secs => l.lap_duration)
                 AND x.ts > l.date_start + make_interval(secs => l.lap_duration - 30)
               ORDER BY ts DESC LIMIT 1) i
           WHERE l.session_key = %s AND l.lap_duration IS NOT NULL AND i.gap_s IS NOT NULL
           ORDER BY l.driver_number, l.lap_number""",
        [session],
    ).fetchall()


def lap_trace(conn, session: int, driver: int, lap: int) -> list[dict]:
    return conn.execute(
        """SELECT t, distance_m, speed, throttle, brake, gear FROM lap_telemetry
           WHERE session_key = %s AND driver_number = %s AND lap_number = %s ORDER BY t""",
        [session, driver, lap],
    ).fetchall()


def compare(conn, session: int, a: int, lap_a: int, b: int, lap_b: int) -> dict:
    first = lap_trace(conn, session, a, lap_a)
    second = lap_trace(conn, session, b, lap_b)
    delta = strategy.delta_by_distance(
        [(r["distance_m"], r["t"]) for r in first], [(r["distance_m"], r["t"]) for r in second]
    )
    return {"a": first, "b": second, "delta": delta}


def _pits(stops: list[dict]) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    for stop in stops:
        out.setdefault(stop["driver_number"], set()).add(stop["lap_number"])
    return out


def _running_gaps(rows: list[dict]) -> dict[int, float | None]:
    """Seconds behind the leader; None for lapped cars. Retired cars are left out.

    Empty until a lap is finished: before that the source still holds formation-lap gaps.
    """
    gaps = {}
    if not any(row["laps_done"] for row in rows):
        return gaps
    for row in rows:
        if row["retired"]:
            continue
        if row["position"] == 1:
            gaps[row["driver_number"]] = 0.0
        else:
            gaps[row["driver_number"]] = None if row["gap_laps"] else row["gap_s"]
    return gaps


def pit_window(conn, session: int, driver: int, loss: float | None = None) -> dict:
    """If `driver` stopped now: where would they come out?"""
    laps = laps_by_driver(conn, session)
    observed = strategy.pit_loss(laps, _pits(pit_stops(conn, session)))
    used = loss if loss is not None else observed or strategy.DEFAULT_PIT_LOSS
    source = "manual" if loss is not None else "observed" if observed else "default"
    result = strategy.rejoin(driver, _running_gaps(tower(conn, session)), used)
    return {"loss": used, "loss_source": source, "rejoin": result}


def catch(conn, session: int, chaser: int, target: int, total_laps: int) -> dict:
    """How long until `chaser` reaches `target` at their recent pace."""
    rows = {r["driver_number"]: r for r in tower(conn, session)}
    gaps = _running_gaps(list(rows.values()))
    if gaps.get(chaser) is None or gaps.get(target) is None:
        return {"error": "Gap is not known for one of the drivers (retired or lapped)."}
    gap = gaps[chaser] - gaps[target]
    if gap <= 0:
        return {"error": "The target is not ahead of the chaser."}
    laps = laps_by_driver(conn, session)
    pits = _pits(pit_stops(conn, session))
    paces = [strategy.pace(laps.get(d, []), pits.get(d, set())) for d in (chaser, target)]
    if None in paces:
        return {"error": "Not enough clean laps yet to measure pace."}
    left = max(total_laps - rows[chaser]["laps_done"], 0)
    return strategy.laps_to_catch(gap, paces[0], paces[1], left) | {
        "chaser_pace": paces[0],
        "target_pace": paces[1],
    }
