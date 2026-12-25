CREATE EXTENSION IF NOT EXISTS timescaledb;

-- The primary keys are the idempotency guarantee: replayed rows hit ON CONFLICT DO NOTHING.
CREATE TABLE car_data (
    session_key   integer     NOT NULL,
    driver_number smallint    NOT NULL,
    ts            timestamptz NOT NULL,
    driver        text        NOT NULL,
    speed         smallint    NOT NULL,
    throttle      smallint,               -- NULL: source sent an out-of-range value
    brake         smallint,               -- 0 or 100 (the source has on/off only)
    rpm           integer,
    gear          smallint,
    drs           smallint,
    PRIMARY KEY (session_key, driver_number, ts)
);
SELECT create_hypertable('car_data', by_range('ts', INTERVAL '1 day'));

CREATE TABLE laps (
    session_key   integer  NOT NULL,
    driver_number smallint NOT NULL,
    lap_number    smallint NOT NULL,
    driver        text     NOT NULL,
    date_start    timestamptz,
    lap_duration  double precision,
    sector_1      double precision,
    sector_2      double precision,
    sector_3      double precision,
    is_pit_out_lap boolean,
    PRIMARY KEY (session_key, driver_number, lap_number)
);

-- Each sample placed inside its lap, with time and distance from the lap start.
-- Distance is integrated from speed, so it is an estimate (~3.7 Hz source).
CREATE VIEW lap_telemetry AS
WITH s AS (
    SELECT l.session_key, l.driver_number, l.driver, l.lap_number,
           extract(epoch FROM c.ts - l.date_start)::double precision AS t,
           c.speed, c.throttle, c.brake, c.gear
    FROM laps l
    JOIN car_data c
      ON c.session_key = l.session_key AND c.driver_number = l.driver_number
     AND c.ts >= l.date_start
     AND c.ts < l.date_start + make_interval(secs => l.lap_duration)
),
d AS (
    SELECT *, t - coalesce(lag(t) OVER w, 0) AS dt
    FROM s
    WINDOW w AS (PARTITION BY session_key, driver_number, lap_number ORDER BY t)
)
SELECT session_key, driver_number, driver, lap_number, t, speed, throttle, brake, gear,
       sum(speed / 3.6 * dt) OVER (
           PARTITION BY session_key, driver_number, lap_number ORDER BY t
       ) AS distance_m
FROM d;
