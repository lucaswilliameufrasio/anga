-- Phase 7: recorded model responses keyed by canonical request digest.

CREATE TABLE IF NOT EXISTS model_cassettes (
    cassette_id text NOT NULL,
    request_digest text NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    provider text NOT NULL,
    model text NOT NULL,
    response jsonb NOT NULL,
    usage jsonb NOT NULL,
    PRIMARY KEY (cassette_id, request_digest)
);
