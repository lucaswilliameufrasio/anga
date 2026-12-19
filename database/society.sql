-- Phase 13/14: jobs, property ownership and participant slots.
-- Run after runtime.sql.

ALTER TABLE runs ADD COLUMN IF NOT EXISTS intervention_id text;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS intervention_actor text;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS intervention_origin text;
ALTER TABLE runs ADD COLUMN IF NOT EXISTS intervention_event jsonb;

CREATE TABLE IF NOT EXISTS run_jobs (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    job_id text NOT NULL,
    employer_id text NOT NULL,
    employee_id text NOT NULL,
    wage integer NOT NULL CHECK (wage > 0),
    pay_every integer NOT NULL CHECK (pay_every > 0),
    started_tick integer NOT NULL CHECK (started_tick >= 0),
    ended_tick integer CHECK (ended_tick IS NULL OR ended_tick >= started_tick),
    status text NOT NULL CHECK (status IN ('active', 'ended')),
    PRIMARY KEY (run_id, job_id),
    FOREIGN KEY (run_id, employer_id) REFERENCES run_agents (run_id, agent_id) ON DELETE CASCADE,
    FOREIGN KEY (run_id, employee_id) REFERENCES run_agents (run_id, agent_id) ON DELETE CASCADE,
    CHECK (employer_id <> employee_id)
);

CREATE TABLE IF NOT EXISTS run_properties (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    property_id text NOT NULL,
    title text NOT NULL,
    owner_id text NOT NULL,
    PRIMARY KEY (run_id, property_id),
    FOREIGN KEY (run_id, owner_id) REFERENCES run_agents (run_id, agent_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS run_slots (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    agent_id text NOT NULL,
    controller text NOT NULL,
    claimed_tick integer NOT NULL CHECK (claimed_tick >= 0),
    PRIMARY KEY (run_id, agent_id),
    UNIQUE (run_id, controller),
    FOREIGN KEY (run_id, agent_id) REFERENCES run_agents (run_id, agent_id) ON DELETE CASCADE
);
