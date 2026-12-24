-- Phase 3: deterministic cognition primitives.
-- Run after memory.sql.

-- A memory originally pinned can be settled without erasing its pin history.
CREATE TABLE IF NOT EXISTS memory_unpins (
    run_id text NOT NULL,
    memory_id text NOT NULL,
    agent_id text NOT NULL,
    unpinned_tick integer NOT NULL CHECK (unpinned_tick > 0),
    PRIMARY KEY (run_id, memory_id),
    FOREIGN KEY (run_id, memory_id)
        REFERENCES memories (run_id, memory_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS beliefs (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    subject_id text NOT NULL,
    predicate text NOT NULL,
    value text NOT NULL,
    confidence double precision NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    evidence_memory_id text NOT NULL,
    valid_from_tick integer NOT NULL CHECK (valid_from_tick > 0),
    valid_until_tick integer CHECK (valid_until_tick IS NULL OR valid_until_tick > valid_from_tick),
    settles_memory_id text,
    PRIMARY KEY (run_id, agent_id, subject_id, predicate, valid_from_tick),
    FOREIGN KEY (run_id, evidence_memory_id)
        REFERENCES memories (run_id, memory_id),
    FOREIGN KEY (run_id, settles_memory_id)
        REFERENCES memories (run_id, memory_id)
);

CREATE INDEX IF NOT EXISTS beliefs_lookup
    ON beliefs (run_id, agent_id, subject_id, predicate, valid_from_tick DESC);

CREATE TABLE IF NOT EXISTS relationships (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    target_id text NOT NULL,
    valid_from_tick integer NOT NULL CHECK (valid_from_tick > 0),
    valid_until_tick integer CHECK (valid_until_tick IS NULL OR valid_until_tick > valid_from_tick),
    trust double precision NOT NULL CHECK (trust >= -1 AND trust <= 1),
    affection double precision NOT NULL CHECK (affection >= -1 AND affection <= 1),
    attraction double precision NOT NULL CHECK (attraction >= 0 AND attraction <= 1),
    delta double precision NOT NULL CHECK (delta >= -1 AND delta <= 1),
    affection_delta double precision NOT NULL CHECK (affection_delta >= -1 AND affection_delta <= 1),
    attraction_delta double precision NOT NULL CHECK (attraction_delta >= -1 AND attraction_delta <= 1),
    evidence_memory_id text NOT NULL,
    PRIMARY KEY (run_id, agent_id, target_id, valid_from_tick),
    FOREIGN KEY (run_id, evidence_memory_id)
        REFERENCES memories (run_id, memory_id)
);

CREATE TABLE IF NOT EXISTS agent_profiles (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    valid_from_tick integer NOT NULL CHECK (valid_from_tick > 0),
    valid_until_tick integer CHECK (valid_until_tick IS NULL OR valid_until_tick > valid_from_tick),
    openness double precision NOT NULL CHECK (openness >= 0 AND openness <= 1),
    conscientiousness double precision NOT NULL CHECK (conscientiousness >= 0 AND conscientiousness <= 1),
    extraversion double precision NOT NULL CHECK (extraversion >= 0 AND extraversion <= 1),
    agreeableness double precision NOT NULL CHECK (agreeableness >= 0 AND agreeableness <= 1),
    neuroticism double precision NOT NULL CHECK (neuroticism >= 0 AND neuroticism <= 1),
    PRIMARY KEY (run_id, agent_id, valid_from_tick)
);

CREATE TABLE IF NOT EXISTS emotion_states (
    run_id text NOT NULL,
    agent_id text NOT NULL,
    tick integer NOT NULL CHECK (tick > 0),
    ticks_per_day integer NOT NULL CHECK (ticks_per_day > 0),
    appraisal text NOT NULL CHECK (appraisal IN (
        'repayment', 'default', 'betrayal', 'gift', 'insult', 'apology', 'grief'
    )),
    intensity double precision NOT NULL CHECK (intensity >= 0 AND intensity <= 1),
    source_memory_id text NOT NULL,
    valence double precision NOT NULL CHECK (valence >= -1 AND valence <= 1),
    arousal double precision NOT NULL CHECK (arousal >= 0 AND arousal <= 1),
    PRIMARY KEY (run_id, agent_id, tick),
    FOREIGN KEY (run_id, source_memory_id)
        REFERENCES memories (run_id, memory_id)
);

CREATE INDEX IF NOT EXISTS relationships_lookup
    ON relationships (run_id, agent_id, target_id, valid_from_tick DESC);

CREATE TABLE IF NOT EXISTS reflection_sources (
    run_id text NOT NULL,
    memory_id text NOT NULL,
    agent_id text NOT NULL,
    supporting_memory_id text NOT NULL,
    PRIMARY KEY (run_id, memory_id, supporting_memory_id),
    FOREIGN KEY (run_id, memory_id)
        REFERENCES memories (run_id, memory_id) ON DELETE CASCADE,
    FOREIGN KEY (run_id, supporting_memory_id)
        REFERENCES memories (run_id, memory_id)
);
