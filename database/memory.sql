-- Phase 2: owner-scoped memory primitives, exact pgvector retrieval.
-- Run after replay.sql, which creates the vector extension.

CREATE TABLE IF NOT EXISTS perceptions (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    event_id text NOT NULL,
    tick integer NOT NULL CHECK (tick > 0),
    source text NOT NULL CHECK (source IN ('direct', 'reported', 'inferred')),
    speaker text,
    text text,
    PRIMARY KEY (run_id, agent_id, event_id)
);

CREATE TABLE IF NOT EXISTS memories (
    run_id text NOT NULL,
    memory_id text NOT NULL,
    agent_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN (
        'episodic', 'semantic', 'social', 'procedural',
        'emotional', 'reflective', 'prospective', 'working'
    )),
    text text NOT NULL CHECK (length(text) > 0),
    source text NOT NULL CHECK (source IN ('direct', 'reported', 'inferred')),
    importance double precision NOT NULL CHECK (importance >= 0 AND importance <= 1),
    affect double precision NOT NULL CHECK (affect >= 0 AND affect <= 1),
    created_tick integer NOT NULL CHECK (created_tick > 0),
    pinned boolean NOT NULL,
    retired_tick integer CHECK (retired_tick IS NULL OR retired_tick > created_tick),
    last_used_tick integer CHECK (last_used_tick IS NULL OR last_used_tick >= created_tick),
    embedding_model text NOT NULL,
    embedding vector(32) NOT NULL,
    PRIMARY KEY (run_id, memory_id)
);

CREATE TABLE IF NOT EXISTS memory_evidence (
    run_id text NOT NULL,
    memory_id text NOT NULL,
    agent_id text NOT NULL,
    event_id text NOT NULL,
    PRIMARY KEY (run_id, memory_id, event_id),
    FOREIGN KEY (run_id, memory_id)
        REFERENCES memories (run_id, memory_id) ON DELETE CASCADE,
    FOREIGN KEY (run_id, agent_id, event_id)
        REFERENCES perceptions (run_id, agent_id, event_id)
);

CREATE INDEX IF NOT EXISTS memories_retrieval
    ON memories (run_id, agent_id, embedding_model, created_tick)
    WHERE retired_tick IS NULL;
CREATE INDEX IF NOT EXISTS memory_evidence_owner
    ON memory_evidence (run_id, agent_id, memory_id);
