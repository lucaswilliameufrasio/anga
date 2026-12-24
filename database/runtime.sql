-- Phase 5/6: run lifecycle, tick event log, ordered stream and checkpoints.
-- Run after cognition.sql.

CREATE TABLE IF NOT EXISTS runs (
    run_id text PRIMARY KEY,
    scenario text NOT NULL,
    branch text NOT NULL,
    seed integer NOT NULL,
    ticks_per_day integer NOT NULL CHECK (ticks_per_day > 0),
    last_tick integer NOT NULL CHECK (last_tick > 0),
    current_tick integer NOT NULL DEFAULT 0 CHECK (current_tick >= 0),
    parent_run_id text REFERENCES runs (run_id),
    fork_tick integer CHECK (fork_tick IS NULL OR fork_tick >= 0),
    intervention_id text,
    intervention_actor text,
    intervention_origin text,
    intervention_event jsonb,
    CHECK (current_tick <= last_tick),
    CHECK ((parent_run_id IS NULL) = (fork_tick IS NULL)),
    CHECK (
        (intervention_id IS NULL AND intervention_actor IS NULL
            AND intervention_origin IS NULL AND intervention_event IS NULL)
        OR (intervention_id IS NOT NULL AND intervention_actor IS NOT NULL
            AND intervention_origin IS NOT NULL AND intervention_event IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS run_agents (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    agent_id text NOT NULL,
    balance integer NOT NULL CHECK (balance >= 0),
    persona text NOT NULL,
    PRIMARY KEY (run_id, agent_id)
);

CREATE TABLE IF NOT EXISTS run_events (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    seq integer NOT NULL CHECK (seq > 0),
    tick integer NOT NULL CHECK (tick >= 0),
    event_id text NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (run_id, seq),
    UNIQUE (run_id, event_id)
);

CREATE TABLE IF NOT EXISTS run_stream (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    seq integer NOT NULL CHECK (seq > 0),
    tick integer NOT NULL CHECK (tick >= 0),
    kind text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS checkpoints (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    tick integer NOT NULL CHECK (tick >= 0),
    state_digest text NOT NULL CHECK (state_digest ~ '^[0-9a-f]{64}$'),
    snapshot jsonb NOT NULL,
    PRIMARY KEY (run_id, tick)
);
