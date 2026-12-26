import psycopg

_TABLES = {
    "car_data": [
        "session_key", "driver_number", "ts", "driver",
        "speed", "throttle", "brake", "rpm", "gear", "drs",
    ],
    "laps": [
        "session_key", "driver_number", "lap_number", "driver", "date_start",
        "lap_duration", "sector_1", "sector_2", "sector_3", "is_pit_out_lap",
    ],
    "drivers": ["session_key", "driver_number", "code", "team", "team_colour"],
    "locations": ["session_key", "driver_number", "ts", "x", "y"],
    "positions": ["session_key", "driver_number", "ts", "position"],
    "intervals": [
        "session_key", "driver_number", "ts",
        "gap_s", "gap_laps", "interval_s", "interval_laps",
    ],
    "pit_stops": [
        "session_key", "driver_number", "lap_number", "ts", "lane_duration", "stop_duration",
    ],
    "stints": [
        "session_key", "driver_number", "stint_number", "lap_start",
        "compound", "tyre_age_at_start",
    ],
    "race_control": ["session_key", "ts", "message", "category", "flag", "lap_number"],
    "weather": ["session_key", "ts", "air_temperature", "track_temperature", "rainfall"],
}  # fmt: skip


def write_batch(conn: psycopg.Connection, rows: dict[str, list[dict]]) -> None:
    """Insert one consumed batch in a single transaction. Duplicates are ignored.

    Rows are bulk-loaded with COPY into a temporary staging table and merged from there, because
    COPY cannot skip conflicting rows by itself.
    """
    with conn.transaction(), conn.cursor() as cur:
        for table, batch in rows.items():
            if not batch:
                continue
            columns = _TABLES[table]
            names = ", ".join(columns)
            cur.execute(
                f"CREATE TEMP TABLE IF NOT EXISTS stage_{table} (LIKE {table}) "
                "ON COMMIT DELETE ROWS"
            )
            with cur.copy(f"COPY stage_{table} ({names}) FROM STDIN") as copy:
                for row in batch:
                    copy.write_row([row[column] for column in columns])
            cur.execute(
                f"INSERT INTO {table} ({names}) SELECT {names} FROM stage_{table} "
                "ON CONFLICT DO NOTHING"
            )
