"""The pit wall dashboard: state of the replayed race, refreshed every second."""

DS = {"type": "grafana-postgresql-datasource", "uid": "f1db"}

TEAM_COLOURS = {
    "McLaren": "#FF8000", "Ferrari": "#E8002D", "Red Bull Racing": "#3671C6",
    "Mercedes": "#27F4D2", "Aston Martin": "#229971", "Alpine": "#FF87BC",
    "Williams": "#64C4FF", "RB": "#6692FF", "Haas F1 Team": "#B6BABD", "Kick Sauber": "#52E252",
}  # fmt: skip
TYRE_COLOURS = {
    "SOFT": "#FF3B3B", "MEDIUM": "#FFD12E", "HARD": "#F0F0F0",
    "INTERMEDIATE": "#43B02A", "WET": "#0067AD",
}  # fmt: skip
FLAG_COLOURS = {
    flag: {"color": colour, "index": i}
    for i, (flag, colour) in enumerate(
        [("GREEN", "green"), ("CLEAR", "green"), ("YELLOW", "yellow"),
         ("DOUBLE YELLOW", "yellow"), ("RED", "red")]
    )
}  # fmt: skip
CLOCK = "(SELECT ts FROM car_data WHERE session_key = $session ORDER BY ts DESC LIMIT 1)"


def lap_time(column: str) -> str:
    return f"floor({column} / 60)::int || ':' || to_char(mod({column}::numeric, 60), 'FM00.000')"


def gap(seconds: str, laps: str) -> str:
    return f"""CASE WHEN retired THEN 'OUT' WHEN position = 1 THEN '—'
    WHEN {laps} IS NOT NULL THEN '+' || {laps} || ' LAP'
    ELSE '+' || to_char({seconds}::numeric, 'FM990.000') END"""


TOWER = f"""SELECT position AS "P", code AS "DRIVER", team AS "TEAM",
  {gap("gap_s", "gap_laps")} AS "GAP",
  {gap("interval_s", "interval_laps")} AS "INT",
  {lap_time("last_lap")} AS "LAST",
  {lap_time("best_lap")} AS "BEST",
  compound AS "TYRE", tyre_age AS "AGE", stops AS "PIT"
FROM timing_tower WHERE session_key = $session
ORDER BY retired, position"""


def live(column: str) -> str:
    return f"""SELECT extract(epoch FROM ts - {CLOCK})::double precision AS seconds,
  max({column}) FILTER (WHERE driver = '$driver_a') AS "$driver_a",
  max({column}) FILTER (WHERE driver = '$driver_b') AS "$driver_b"
FROM car_data
WHERE session_key = $session AND driver IN ('$driver_a', '$driver_b')
  AND ts > {CLOCK} - interval '45 seconds'
GROUP BY ts ORDER BY ts"""


GAPS = """SELECT l.lap_number AS lap,
  max(i.gap_s) FILTER (WHERE l.driver = '$driver_a') AS "$driver_a",
  max(i.gap_s) FILTER (WHERE l.driver = '$driver_b') AS "$driver_b"
FROM laps l
CROSS JOIN LATERAL (
  SELECT gap_s FROM intervals x
  WHERE x.session_key = l.session_key AND x.driver_number = l.driver_number
    AND x.ts <= l.date_start + make_interval(secs => l.lap_duration)
  ORDER BY ts DESC LIMIT 1
) i
WHERE l.session_key = $session AND l.driver IN ('$driver_a', '$driver_b')
GROUP BY 1 ORDER BY 1"""

MESSAGES = """SELECT to_char(ts, 'HH24:MI:SS') AS "UTC", lap_number AS "LAP", message AS "MESSAGE"
FROM race_control WHERE session_key = $session ORDER BY ts DESC LIMIT 30"""


def panel(pid, kind, title, sql, x, y, w, h, **extra):
    return {
        "id": pid,
        "type": kind,
        "title": title,
        "datasource": DS,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{"refId": "A", "datasource": DS, "format": "table", "rawSql": sql}],
        **extra,
    }


def stat(pid, title, sql, x, w, unit="none"):
    return panel(
        pid, "stat", title, sql, x, 0, w, 3,
        options={
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/"},
            "colorMode": "value",
            "graphMode": "none",
            "justifyMode": "center",
            "text": {"valueSize": 24},
        },
        fieldConfig={
            "defaults": {
                "unit": unit,
                "decimals": 1 if unit == "celsius" else None,
                "color": {"mode": "fixed", "fixedColor": "text"},
                "mappings": [{"type": "value", "options": FLAG_COLOURS}],
            }
        },
    )  # fmt: skip


def column(name, width=None, colours=None, align=None):
    properties = []
    if width:
        properties.append({"id": "custom.width", "value": width})
    if align:
        properties.append({"id": "custom.align", "value": align})
    if colours:
        mapping = {k: {"color": v, "index": i} for i, (k, v) in enumerate(colours.items())}
        properties += [
            {"id": "mappings", "value": [{"type": "value", "options": mapping}]},
            {"id": "custom.cellOptions", "value": {"type": "color-text"}},
        ]
    return {"matcher": {"id": "byName", "options": name}, "properties": properties}


def trace(pid, title, column_name, unit, y, h, x_field="seconds", sql=None, x=13, w=11):
    return panel(
        pid, "trend", title, sql or live(column_name), x, y, w, h,
        options={
            "xField": x_field,
            "legend": {"showLegend": pid in (7, 10), "placement": "bottom"},
            "tooltip": {"mode": "multi"},
        },
        fieldConfig={
            "defaults": {
                "unit": unit,
                "custom": {"spanNulls": True, "lineWidth": 1.5, "showPoints": "never"},
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": x_field},
                    "properties": [{"id": "unit", "value": "none"}],
                }
            ],
        },
    )  # fmt: skip


def dashboard(variable):
    drivers = "SELECT code FROM drivers WHERE session_key = $session ORDER BY code"
    tower = panel(
        6, "table", "Timing", TOWER, 0, 3, 13, 21,
        options={"cellHeight": "sm", "showHeader": True},
        fieldConfig={
            "defaults": {"custom": {"align": "right", "filterable": False}},
            "overrides": [
                column("P", 40), column("DRIVER", 66, align="left"),
                column("TEAM", 124, TEAM_COLOURS, align="left"),
                column("GAP", 80), column("INT", 72), column("LAST", 80), column("BEST", 80),
                column("TYRE", 84, TYRE_COLOURS), column("AGE", 46), column("PIT", 42),
            ],
        },
    )  # fmt: skip
    return {
        "uid": "f1-pitwall",
        "title": "F1 pit wall (race replay)",
        "schemaVersion": 39,
        "refresh": "1s",
        "time": {"from": "now-5m", "to": "now"},
        "timepicker": {"refresh_intervals": ["1s", "2s", "5s", "10s"]},
        "links": [{"title": "Lap comparison", "type": "link", "url": "/d/f1-compare"}],
        "templating": {
            "list": [
                variable("session", "Session", "SELECT DISTINCT session_key FROM drivers", "9590"),
                variable("driver_a", "Driver A", drivers, "LEC"),
                variable("driver_b", "Driver B", drivers, "PIA"),
            ]
        },
        "panels": [
            stat(1, "Lap", "SELECT max(laps_done) + 1 FROM timing_tower "
                 "WHERE session_key = $session", 0, 3),
            stat(2, "Track", "SELECT flag FROM race_control WHERE session_key = $session "
                 "AND category = 'Flag' AND message NOT LIKE '%BLUE%' "
                 "AND flag IN ('GREEN','YELLOW','DOUBLE YELLOW','RED','CLEAR','CHEQUERED') "
                 "ORDER BY ts DESC LIMIT 1", 3, 6),
            stat(3, "Track temp", "SELECT track_temperature FROM weather "
                 "WHERE session_key = $session ORDER BY ts DESC LIMIT 1", 9, 4, "celsius"),
            stat(4, "Air temp", "SELECT air_temperature FROM weather "
                 "WHERE session_key = $session ORDER BY ts DESC LIMIT 1", 13, 4, "celsius"),
            stat(5, "Replay clock (UTC)", f"SELECT to_char({CLOCK}, 'HH24:MI:SS')", 17, 7),
            tower,
            trace(7, "Speed, last 45 s", "speed", "velocitykmh", 3, 8),
            trace(8, "Throttle", "throttle", "percent", 11, 4),
            trace(9, "Brake", "brake", "percent", 15, 3),
            trace(10, "Gap to leader at end of each lap", "", "s", 24, 9,
                  x_field="lap", sql=GAPS, x=0, w=24),
            panel(
                11, "table", "Race control", MESSAGES, 13, 18, 11, 6,
                options={"cellHeight": "sm"},
                fieldConfig={
                    "defaults": {"custom": {"align": "left", "wrapText": True}},
                    "overrides": [column("UTC", 80), column("LAP", 50)],
                },
            ),
        ],
    }  # fmt: skip
