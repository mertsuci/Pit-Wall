"""Generate grafana/dashboards/compare.json, so the six panels share one definition."""

import json
from pathlib import Path

import pitwall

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

PROM = {"type": "prometheus", "uid": "prom"}


def series(pid, title, unit, x, y, queries):
    return {
        "id": pid,
        "title": title,
        "type": "timeseries",
        "datasource": PROM,
        "gridPos": {"x": x, "y": y, "w": 12, "h": 8},
        "targets": [
            {"refId": chr(65 + i), "datasource": PROM, "expr": expr, "legendFormat": legend}
            for i, (legend, expr) in enumerate(queries)
        ],
        "fieldConfig": {"defaults": {"unit": unit}},
    }


def quantile(q: float, metric: str) -> str:
    return f"histogram_quantile({q}, sum by (le) (rate({metric}_bucket[30s])))"


rate = "sum(rate(f1tp_messages_{}_total[30s]))"
latency = "f1tp_end_to_end_latency_seconds"
pipeline = {
    "uid": "f1-pipeline",
    "title": "F1 pipeline health",
    "schemaVersion": 39,
    "refresh": "5s",
    "time": {"from": "now-15m", "to": "now"},
    "panels": [
        series(1, "Messages committed per second", "ops", 0, 0,
               [("consumed", rate.format("consumed")), ("DLQ", rate.format("dead_lettered"))]),
        series(2, "Consumer lag", "short", 12, 0, [("lag", "sum(f1tp_consumer_lag)")]),
        series(3, "End-to-end latency (estimate from buckets)", "s", 0, 8,
               [(f"p{int(q * 100)}", quantile(q, latency)) for q in (0.5, 0.95, 0.99)]),
        series(4, "Batch write + commit time", "s", 12, 8,
               [(f"p{int(q * 100)}", quantile(q, "f1tp_batch_seconds")) for q in (0.5, 0.95)]),
    ],
}  # fmt: skip

folder = Path(__file__).parent.parent / "grafana/dashboards"
boards = {"compare": dashboard, "pipeline": pipeline, "pitwall": pitwall.dashboard(variable)}
for name, body in boards.items():
    (folder / f"{name}.json").write_text(json.dumps(body, indent=2) + "\n")
