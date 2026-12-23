-- Phase 15: retry-safe advance receipts and per-tick worker timings.
-- Run after runtime.sql. Neither table is part of checkpoint snapshots,
-- state digests or the ordered stream, and forks do not copy them.

-- One row per (run, request_id): the original advance response is returned
-- verbatim for identical retries, including across engine restarts.
CREATE TABLE IF NOT EXISTS run_advance_requests (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    request_id text NOT NULL,
    until_tick integer NOT NULL CHECK (until_tick > 0),
    expected_tick integer CHECK (expected_tick IS NULL OR expected_tick >= 0),
    from_tick integer NOT NULL CHECK (from_tick >= 0),
    response jsonb NOT NULL,
    PRIMARY KEY (run_id, request_id)
);

-- Wall-clock processing time of each committed tick, written in the same
-- transaction as the tick. Telemetry only: excluded from parity comparison.
CREATE TABLE IF NOT EXISTS run_tick_timings (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    tick integer NOT NULL CHECK (tick > 0),
    engine text NOT NULL,
    duration_us bigint NOT NULL CHECK (duration_us >= 0),
    PRIMARY KEY (run_id, tick)
);

-- A resident can be claimed or released before the first tick, which records
-- a slot event at tick 0. Upgrade databases created with the older check.
ALTER TABLE run_events DROP CONSTRAINT IF EXISTS run_events_tick_check;
ALTER TABLE run_events ADD CONSTRAINT run_events_tick_check CHECK (tick >= 0);
