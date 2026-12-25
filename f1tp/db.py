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
