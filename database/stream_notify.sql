-- Live stream wake-ups (docs/websocket.md): every committed INSERT into
-- run_stream sends NOTIFY on channel `anga_stream` with the run ID as payload.
--
-- A statement trigger covers every writer at once: both engines'
-- append_stream, fork copies, portable import and any manual SQL. PostgreSQL
-- delivers notifications only when the transaction commits and folds identical
-- (channel, payload) pairs inside one transaction, so a tick that appends many
-- rows still sends one notification per run. Run IDs are at most 128 printable
-- ASCII characters, far below the 8000-byte payload limit; the channel name is
-- a fixed short identifier. The payload is only a hint: listeners always
-- re-read rows by cursor.
--
-- Not listed in schema.order on purpose: unlisted files run after the listed
-- ones, so run_stream (runtime.sql) already exists here.

CREATE OR REPLACE FUNCTION anga_notify_stream() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('anga_stream', runs.run_id)
    FROM (SELECT DISTINCT run_id FROM anga_new_stream_rows) AS runs;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE TRIGGER run_stream_notify
AFTER INSERT ON run_stream
REFERENCING NEW TABLE AS anga_new_stream_rows
FOR EACH STATEMENT EXECUTE FUNCTION anga_notify_stream();
