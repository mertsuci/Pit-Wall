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
}  # fmt: skip

_INSERTS = {
    table: (
        f"INSERT INTO {table} ({', '.join(cols)}) "
        f"VALUES ({', '.join(f'%({c})s' for c in cols)}) ON CONFLICT DO NOTHING"
    )
    for table, cols in _TABLES.items()
}


def write_batch(conn: psycopg.Connection, rows: dict[str, list[dict]]) -> None:
    """Insert one consumed batch in a single transaction. Duplicates are ignored."""
    with conn.transaction(), conn.cursor() as cur:
        for table, batch in rows.items():
            if batch:
                cur.executemany(_INSERTS[table], batch)
