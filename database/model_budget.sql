-- Model budgets, provider spend ledger and policy limits (docs/models.md, "Budgets").

-- Run-wide limits. A row exists only while at least one limit is set.
CREATE TABLE IF NOT EXISTS run_model_budgets (
    run_id text PRIMARY KEY REFERENCES runs (run_id) ON DELETE CASCADE,
    call_limit bigint CHECK (call_limit >= 0),
    token_limit bigint CHECK (token_limit >= 0),
    CHECK (call_limit IS NOT NULL OR token_limit IS NOT NULL)
);

-- Limits attached to an agent model profile.
CREATE TABLE IF NOT EXISTS agent_model_budgets (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    call_limit bigint CHECK (call_limit >= 0),
    token_limit bigint CHECK (token_limit >= 0),
    PRIMARY KEY (run_id, agent_id),
    FOREIGN KEY (run_id, agent_id)
        REFERENCES agent_model_profiles (run_id, agent_id) ON DELETE CASCADE,
    CHECK (call_limit IS NOT NULL OR token_limit IS NOT NULL)
);

-- Provider attempts (retries included) and paid tokens. Written from a
-- separate connection that commits even when the request or tick fails, so it
-- has no foreign key to runs: a tick holds the runs row lock while it calls
-- the provider, and a key-share lock from this table would wait on it.
CREATE TABLE IF NOT EXISTS model_spend (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    provider text NOT NULL,
    model text NOT NULL,
    calls bigint NOT NULL DEFAULT 0 CHECK (calls >= 0),
    input_tokens bigint NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens bigint NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    PRIMARY KEY (run_id, agent_id, provider, model)
);
