CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS recordings (
    run_id text NOT NULL,
    tick integer NOT NULL CHECK (tick > 0),
    agent_id text NOT NULL,
    input jsonb NOT NULL,
    output jsonb NOT NULL,
    PRIMARY KEY (run_id, tick, agent_id)
);

CREATE TABLE IF NOT EXISTS decisions (
    run_id text NOT NULL,
    tick integer NOT NULL,
    agent_id text NOT NULL,
    input jsonb NOT NULL,
    output jsonb NOT NULL,
    PRIMARY KEY (run_id, tick, agent_id),
    FOREIGN KEY (run_id, tick, agent_id) REFERENCES recordings
);

-- Fixed, non-semantic vectors for the driver compatibility check.
CREATE TABLE IF NOT EXISTS probe (label text PRIMARY KEY, embedding vector(2) NOT NULL);
INSERT INTO probe VALUES ('far', '[0,1]'), ('near', '[3,4]')
ON CONFLICT (label) DO NOTHING;

CREATE OR REPLACE VIEW readiness AS
SELECT current_setting('server_version_num')::integer / 10000 AS major,
       (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS extension,
       label, embedding <=> '[1,0]'::vector AS distance
FROM probe ORDER BY distance, label LIMIT 1;
