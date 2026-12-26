CREATE EXTENSION IF NOT EXISTS timescaledb;

-- The primary keys are the idempotency guarantee: replayed rows hit ON CONFLICT DO NOTHING.
CREATE TABLE IF NOT EXISTS car_data (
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
SELECT create_hypertable('car_data', by_range('ts', INTERVAL '1 day'), if_not_exists => TRUE);

CREATE TABLE IF NOT EXISTS laps (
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
CREATE OR REPLACE VIEW lap_telemetry AS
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

-- Timing data for the pit wall
CREATE TABLE IF NOT EXISTS drivers (
    session_key   integer  NOT NULL,
    driver_number smallint NOT NULL,
    code          text     NOT NULL,
    team          text,
    team_colour   text,
    PRIMARY KEY (session_key, driver_number)
);
-- Car position on the circuit, source coordinates (~2 Hz)
CREATE TABLE IF NOT EXISTS locations (
    session_key   integer     NOT NULL,
    driver_number smallint    NOT NULL,
    ts            timestamptz NOT NULL,
    x             integer     NOT NULL,
    y             integer     NOT NULL,
    PRIMARY KEY (session_key, driver_number, ts)
);
CREATE TABLE IF NOT EXISTS positions (
    session_key   integer     NOT NULL,
    driver_number smallint    NOT NULL,
    ts            timestamptz NOT NULL,
    position      smallint    NOT NULL,
    PRIMARY KEY (session_key, driver_number, ts)
);
-- A gap is either seconds or whole laps ("+1 LAP"); both NULL means unknown
CREATE TABLE IF NOT EXISTS intervals (
    session_key   integer     NOT NULL,
    driver_number smallint    NOT NULL,
    ts            timestamptz NOT NULL,
    gap_s         double precision,
    gap_laps      smallint,
    interval_s    double precision,
    interval_laps smallint,
    PRIMARY KEY (session_key, driver_number, ts)
);
CREATE TABLE IF NOT EXISTS pit_stops (
    session_key   integer     NOT NULL,
    driver_number smallint    NOT NULL,
    lap_number    smallint    NOT NULL,
    ts            timestamptz NOT NULL,
    lane_duration double precision,
    stop_duration double precision,
    PRIMARY KEY (session_key, driver_number, lap_number)
);
CREATE TABLE IF NOT EXISTS stints (
    session_key       integer  NOT NULL,
    driver_number     smallint NOT NULL,
    stint_number      smallint NOT NULL,
    lap_start         smallint NOT NULL,
    compound          text,
    tyre_age_at_start smallint,
    PRIMARY KEY (session_key, driver_number, stint_number)
);
CREATE TABLE IF NOT EXISTS race_control (
    session_key integer     NOT NULL,
    ts          timestamptz NOT NULL,
    message     text        NOT NULL,
    category    text,
    flag        text,
    lap_number  smallint,
    PRIMARY KEY (session_key, ts, message)
);
CREATE TABLE IF NOT EXISTS weather (
    session_key       integer     NOT NULL,
    ts                timestamptz NOT NULL,
    air_temperature   double precision,
    track_temperature double precision,
    rainfall          smallint,
    PRIMARY KEY (session_key, ts)
);

-- One row per driver, as of the newest data received. Nothing here looks into the future:
-- the replay only delivers an event once it has happened.
CREATE OR REPLACE VIEW timing_tower AS
SELECT d.session_key, d.driver_number, d.code, d.team, d.team_colour,
       p.position,
       i.gap_s, i.gap_laps, i.interval_s, i.interval_laps,
       coalesce(l.laps_done, 0) AS laps_done,
       l.last_lap, l.best_lap,
       st.compound,
       st.tyre_age_at_start + greatest(coalesce(l.laps_done, 0) + 1 - st.lap_start, 0) AS tyre_age,
       coalesce(ps.stops, 0) AS stops,
       -- no finished lap for 4 minutes while others keep going: treat as retired
       coalesce(l.last_end < clock.now - interval '4 minutes', false) AS retired
FROM drivers d
CROSS JOIN LATERAL (
    -- the replay clock: newest sample of this session (uses the time index)
    SELECT ts AS now FROM car_data x WHERE x.session_key = d.session_key
    ORDER BY ts DESC LIMIT 1
) clock
LEFT JOIN LATERAL (
    SELECT position FROM positions x
    WHERE x.session_key = d.session_key AND x.driver_number = d.driver_number
    ORDER BY ts DESC LIMIT 1
) p ON true
LEFT JOIN LATERAL (
    SELECT gap_s, gap_laps, interval_s, interval_laps FROM intervals x
    WHERE x.session_key = d.session_key AND x.driver_number = d.driver_number
    ORDER BY ts DESC LIMIT 1
) i ON true
LEFT JOIN LATERAL (
    SELECT max(lap_number) AS laps_done,
           (array_agg(lap_duration ORDER BY lap_number DESC))[1] AS last_lap,
           min(lap_duration) FILTER (WHERE lap_number > 1) AS best_lap,
           max(date_start + make_interval(secs => lap_duration)) AS last_end
    FROM laps x
    WHERE x.session_key = d.session_key AND x.driver_number = d.driver_number
) l ON true
LEFT JOIN LATERAL (
    SELECT compound, tyre_age_at_start, lap_start FROM stints x
    WHERE x.session_key = d.session_key AND x.driver_number = d.driver_number
    ORDER BY stint_number DESC LIMIT 1
) st ON true
LEFT JOIN LATERAL (
    SELECT count(*) AS stops FROM pit_stops x
    WHERE x.session_key = d.session_key AND x.driver_number = d.driver_number
) ps ON true;

-- What the race engineer agent said, when (race time), and on what grounds
CREATE TABLE IF NOT EXISTS agent_calls (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_key    integer          NOT NULL,
    created_at     timestamptz      NOT NULL DEFAULT now(),
    at             timestamptz      NOT NULL,  -- replay clock when the call was made
    lap            smallint         NOT NULL,  -- laps the driver had finished
    driver_number  smallint         NOT NULL,
    model          text             NOT NULL,
    recommendation text             NOT NULL,
    message        text             NOT NULL,
    confidence     double precision NOT NULL,
    evidence       jsonb            NOT NULL,
    prediction     jsonb
);
-- false: the model had already seen a later point of the race, so its prediction is not scored
ALTER TABLE agent_calls ADD COLUMN IF NOT EXISTS blind boolean NOT NULL DEFAULT true;
