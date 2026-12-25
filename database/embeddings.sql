-- Optional semantic embedding models beside local-hash-v1 (docs/memory.md).
-- Run after memory.sql and runtime.sql. Every statement is idempotent and
-- leaves existing rows untouched: a local-hash-v1 memory keeps its vector in
-- memories.embedding; every other vector lives in memory_embeddings.

-- A memory whose creation model is not local-hash-v1 stores no vector in the
-- fixed vector(32) column. local-hash-v1 rows must still carry one.
ALTER TABLE memories ALTER COLUMN embedding DROP NOT NULL;
DO $$
BEGIN
    ALTER TABLE memories ADD CONSTRAINT memories_lexical_vector
        CHECK (embedding_model <> 'local-hash-v1' OR embedding IS NOT NULL);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Embedding models of a run. No row means the default local-hash-v1 primary.
-- `is_primary` is the model chosen at run creation (and inherited by forks);
-- the other rows are models added later by backfill.
CREATE TABLE IF NOT EXISTS run_embedding_models (
    run_id text NOT NULL REFERENCES runs (run_id) ON DELETE CASCADE,
    embedding_model text NOT NULL,
    provider text NOT NULL CHECK (provider IN ('local-hash-v1', 'openai-compatible', 'ollama')),
    model text NOT NULL,
    dimension integer NOT NULL CHECK (dimension BETWEEN 1 AND 4096),
    mode text NOT NULL CHECK (mode IN ('live', 'record', 'replay')),
    cassette_id text,
    is_primary boolean NOT NULL,
    PRIMARY KEY (run_id, embedding_model),
    CHECK ((mode = 'live') = (cassette_id IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS run_embedding_models_primary
    ON run_embedding_models (run_id) WHERE is_primary;

-- Vectors of every model other than a memory's local-hash-v1 creation vector,
-- list-partitioned by model. Dimensions vary per model, so the column is an
-- untyped vector checked against `dimension`; queries always filter one model,
-- so unlike vectors are never compared. An operator can split a busy model
-- out of the default partition later.
CREATE TABLE IF NOT EXISTS memory_embeddings (
    run_id text NOT NULL,
    memory_id text NOT NULL,
    embedding_model text NOT NULL,
    dimension integer NOT NULL CHECK (dimension BETWEEN 1 AND 4096),
    embedding vector NOT NULL CHECK (vector_dims(embedding) = dimension),
    PRIMARY KEY (run_id, memory_id, embedding_model),
    FOREIGN KEY (run_id, memory_id)
        REFERENCES memories (run_id, memory_id) ON DELETE CASCADE
) PARTITION BY LIST (embedding_model);
CREATE TABLE IF NOT EXISTS memory_embeddings_local_hash_v1
    PARTITION OF memory_embeddings FOR VALUES IN ('local-hash-v1');
CREATE TABLE IF NOT EXISTS memory_embeddings_default
    PARTITION OF memory_embeddings DEFAULT;

-- Record/replay of provider vectors by content digest. Vectors are stored
-- already quantized, so a replay reproduces them exactly with no HTTP call.
CREATE TABLE IF NOT EXISTS embedding_cassettes (
    cassette_id text NOT NULL,
    request_digest text NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    embedding_model text NOT NULL,
    dimension integer NOT NULL CHECK (dimension BETWEEN 1 AND 4096),
    vector integer[] NOT NULL CHECK (cardinality(vector) = dimension),
    PRIMARY KEY (cassette_id, request_digest)
);
