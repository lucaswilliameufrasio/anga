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

-- Same-tick composition provenance: every belief, relationship or emotion
-- contribution superseded by a later write for the same key and tick (see
-- engines/*/cognition_merge.*). `replaced` holds the superseded row fields.
CREATE TABLE IF NOT EXISTS cognition_merges (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    ordinal integer NOT NULL CHECK (ordinal > 0),
    tick integer NOT NULL CHECK (tick > 0),
    target text NOT NULL CHECK (target IN ('belief', 'relationship', 'emotion')),
    agent_id text NOT NULL,
    subject_id text,
    predicate text,
    replaced jsonb NOT NULL,
    PRIMARY KEY (run_id, ordinal)
);

-- Loans (scripted `lend` events) settled or cancelled by a subsystem.
CREATE TABLE IF NOT EXISTS run_loan_closures (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    loan_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('settled', 'cancelled')),
    tick integer NOT NULL CHECK (tick > 0),
    subsystem text NOT NULL,
    PRIMARY KEY (run_id, loan_id)
);

-- `grief` appraisal (Phase 16) and the need-episode `hardship`/`relief`
-- appraisals (docs/world-paths.md). Re-create the check so existing
-- databases created with fewer appraisals accept them; safe to re-run.
ALTER TABLE emotion_states DROP CONSTRAINT IF EXISTS emotion_states_appraisal_check;
ALTER TABLE emotion_states ADD CONSTRAINT emotion_states_appraisal_check CHECK (appraisal IN (
    'repayment', 'default', 'betrayal', 'gift', 'insult', 'apology', 'grief',
    'hardship', 'relief'
));
