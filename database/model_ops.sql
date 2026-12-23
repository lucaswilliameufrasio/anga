-- Phase 8: persisted per-agent model profiles and model-call usage audit.

CREATE TABLE IF NOT EXISTS agent_model_profiles (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    provider text NOT NULL CHECK (provider IN (
        'local-policy-v1', 'openai-compatible', 'ollama'
    )),
    model text NOT NULL,
    mode text NOT NULL CHECK (mode IN ('live', 'record', 'replay')),
    cassette_id text,
    updated_tick integer NOT NULL CHECK (updated_tick >= 0),
    PRIMARY KEY (run_id, agent_id),
    FOREIGN KEY (run_id, agent_id)
        REFERENCES run_agents (run_id, agent_id) ON DELETE CASCADE,
    CHECK (
        (mode = 'live' AND cassette_id IS NULL)
        OR (mode <> 'live' AND cassette_id IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS model_calls (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    call_id bigserial PRIMARY KEY,
    agent_id text NOT NULL,
    tick integer NOT NULL CHECK (tick >= 0),
    provider text NOT NULL,
    model text NOT NULL,
    mode text NOT NULL,
    cassette_id text,
    request_digest text NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    from_cassette boolean NOT NULL,
    input_tokens integer NOT NULL CHECK (input_tokens >= 0),
    output_tokens integer NOT NULL CHECK (output_tokens >= 0)
);

CREATE INDEX IF NOT EXISTS model_calls_run ON model_calls (run_id);
