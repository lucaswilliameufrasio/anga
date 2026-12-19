-- Phase 11: deterministic world state (places, clock, needs and movement).
-- Run after runtime.sql. The whole per-run world is one integer-only JSON
-- document so both engines round-trip it byte-identically.

CREATE TABLE IF NOT EXISTS run_world (
    run_id text PRIMARY KEY REFERENCES runs (run_id) ON DELETE CASCADE,
    state jsonb NOT NULL
);
