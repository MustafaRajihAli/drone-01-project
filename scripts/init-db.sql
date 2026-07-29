-- Iraq Spray Drone #01 — PostgreSQL initialization
-- Runs once when the drone-postgres container first starts.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Mission log table
CREATE TABLE IF NOT EXISTS missions (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at  TIMESTAMPTZ,
    ended_at    TIMESTAMPTZ,
    status      TEXT NOT NULL DEFAULT 'planned',  -- planned, active, completed, aborted
    field_name  TEXT,
    pilot       TEXT,
    area_ha     FLOAT,
    total_l_sprayed FLOAT DEFAULT 0,
    notes       TEXT
);

-- Waypoint log per mission
CREATE TABLE IF NOT EXISTS mission_waypoints (
    id          SERIAL PRIMARY KEY,
    mission_id  UUID REFERENCES missions(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,
    lat         DOUBLE PRECISION NOT NULL,
    lon         DOUBLE PRECISION NOT NULL,
    alt_agl_m   FLOAT,
    reached_at  TIMESTAMPTZ,
    spray_rate  FLOAT
);

-- Detection events
CREATE TABLE IF NOT EXISTS detections (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    mission_id  UUID REFERENCES missions(id) ON DELETE SET NULL,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    lat         DOUBLE PRECISION NOT NULL,
    lon         DOUBLE PRECISION NOT NULL,
    pest_id     TEXT NOT NULL,
    pest_name   TEXT NOT NULL,
    confidence  FLOAT NOT NULL,
    severity    TEXT NOT NULL,
    frame_id    INTEGER,
    CONSTRAINT chk_confidence CHECK (confidence >= 0 AND confidence <= 1)
);

-- Safety events (geofence violations, battery warnings, etc.)
CREATE TABLE IF NOT EXISTS safety_events (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    mission_id  UUID REFERENCES missions(id) ON DELETE SET NULL,
    event_type  TEXT NOT NULL,  -- geofence_violation, battery_rtl, watchdog_timeout, etc.
    severity    TEXT NOT NULL,  -- warning, critical
    description TEXT NOT NULL,
    lat         DOUBLE PRECISION,
    lon         DOUBLE PRECISION
);

-- System health snapshots
CREATE TABLE IF NOT EXISTS health_snapshots (
    id          SERIAL PRIMARY KEY,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    armed       BOOLEAN NOT NULL,
    mode        TEXT,
    battery_pct INTEGER,
    battery_v   FLOAT,
    gps_fix     INTEGER,
    lat         DOUBLE PRECISION,
    lon         DOUBLE PRECISION,
    alt_agl_m   FLOAT,
    pump_active BOOLEAN,
    flow_lpm    FLOAT,
    tank_l      FLOAT
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_detections_mission ON detections(mission_id);
CREATE INDEX IF NOT EXISTS idx_detections_time ON detections(detected_at);
CREATE INDEX IF NOT EXISTS idx_safety_events_type ON safety_events(event_type);
CREATE INDEX IF NOT EXISTS idx_health_time ON health_snapshots(recorded_at);

GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO drone;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO drone;
