-- Optional size limit for the context sent with a model reply (docs/models.md,
-- "Context budget"). No row means every active memory is sent, as before.
CREATE TABLE IF NOT EXISTS run_context_limits (
    run_id text PRIMARY KEY REFERENCES runs (run_id) ON DELETE CASCADE,
    token_limit integer NOT NULL CHECK (token_limit BETWEEN 1000 AND 1000000)
);
