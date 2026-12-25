"""Generate grafana/dashboards/compare.json, so the six panels share one definition."""

import json
from pathlib import Path

DS = {"type": "grafana-postgresql-datasource", "uid": "f1db"}


def pivot(column: str) -> str:
    return f"""SELECT round(distance_m)::int AS distance,
  max({column}) FILTER (WHERE driver = '$driver_a') AS "$driver_a",
  max({column}) FILTER (WHERE driver = '$driver_b') AS "$driver_b"
FROM lap_telemetry
WHERE session_key = $session AND lap_number = $lap AND driver IN ('$driver_a', '$driver_b')
GROUP BY 1 ORDER BY 1"""


def panel(pid, title, sql, x, unit, y, h, w=24, xpos=0):
    return {
        "id": pid,
        "title": title,
        "type": "trend",
        "datasource": DS,
        "gridPos": {"x": xpos, "y": y, "w": w, "h": h},
        "targets": [{"refId": "A", "datasource": DS, "format": "table", "rawSql": sql}],
        "options": {"xField": x, "legend": {"showLegend": True}, "tooltip": {"mode": "multi"}},
        "fieldConfig": {
            "defaults": {
                "unit": unit,
                "custom": {"spanNulls": True, "lineWidth": 2, "showPoints": "never"},
            },
            "overrides": [
                {
                    "matcher": {"id": "byName", "options": x},
                    "properties": [{"id": "unit", "value": "none"}],
                }
            ],
        },
    }


def variable(name, label, sql, current):
    return {
        "name": name,
        "label": label,
        "type": "query",
        "datasource": DS,
        "query": sql,
        "refresh": 2,
        "current": {"text": current, "value": current},
    }


drivers_sql = "SELECT DISTINCT driver FROM laps WHERE session_key = $session ORDER BY 1"
lap_times = """SELECT lap_number AS lap,
  max(lap_duration) FILTER (WHERE driver = '$driver_a') AS "$driver_a",
  max(lap_duration) FILTER (WHERE driver = '$driver_b') AS "$driver_b"
FROM laps WHERE session_key = $session AND driver IN ('$driver_a', '$driver_b')
GROUP BY 1 ORDER BY 1"""

dashboard = {
    "uid": "f1-compare",
    "title": "F1 driver comparison (race replay)",
    "schemaVersion": 39,
    "templating": {
        "list": [
            variable("session", "Session", "SELECT DISTINCT session_key FROM laps", "9590"),
            variable("driver_a", "Driver A", drivers_sql, "LEC"),
            variable("driver_b", "Driver B", drivers_sql, "PIA"),
            variable(
                "lap",
                "Lap",
                "SELECT DISTINCT lap_number FROM laps WHERE session_key = $session ORDER BY 1",
                "10",
            ),
        ]
    },
    "panels": [
        panel(1, "Speed by distance, lap $lap", pivot("speed"), "distance", "velocitykmh", 0, 10),
        panel(2, "Throttle %", pivot("throttle"), "distance", "percent", 10, 7),
        panel(3, "Brake (on/off)", pivot("brake"), "distance", "percent", 17, 6),
        panel(4, "Lap time (s), whole race", lap_times, "lap", "s", 23, 9),
    ],
}

out = Path(__file__).parent.parent / "grafana/dashboards/compare.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
