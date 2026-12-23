-- Phase 16: society subsystem registry state and resident activity status.
-- Run after world.sql. Idempotent.

-- One integer-only JSON document per enabled subsystem and run.
CREATE TABLE IF NOT EXISTS run_subsystems (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    subsystem text NOT NULL,
    state jsonb NOT NULL,
    PRIMARY KEY (run_id, subsystem)
);

-- Present only for runs whose scenario declares subsystems; `disabled` is the
-- sorted JSON array of disabled subsystem names (the disabled control).
CREATE TABLE IF NOT EXISTS run_subsystem_settings (
    run_id text PRIMARY KEY REFERENCES runs (run_id) ON DELETE CASCADE,
    disabled jsonb NOT NULL
);

-- Non-default resident activity. A missing row means "active since tick 0",
-- so runs that never change activity keep their previous snapshots.
CREATE TABLE IF NOT EXISTS run_agent_status (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    active boolean NOT NULL,
    since_tick integer NOT NULL CHECK (since_tick >= 0),
    PRIMARY KEY (run_id, agent_id),
    FOREIGN KEY (run_id, agent_id)
        REFERENCES run_agents (run_id, agent_id) ON DELETE CASCADE
);
