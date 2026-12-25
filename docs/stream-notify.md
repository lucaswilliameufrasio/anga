# Live stream wake-ups with LISTEN/NOTIFY

The live WebSocket stream ([websocket.md](websocket.md)) used to read
PostgreSQL every 100 ms per connected client. Both engines now sleep until
PostgreSQL says a run has new stream rows. The frame protocol, ping/pong and
close codes did not change.

## Notification: a trigger, not an explicit call

`database/stream_notify.sql` adds `anga_notify_stream()` and the statement
trigger `run_stream_notify` (`AFTER INSERT ON run_stream ... FOR EACH
STATEMENT`, with a transition table). For each statement it sends
`pg_notify('anga_stream', run_id)` once per distinct run.

Why a trigger instead of calling `pg_notify` from `append_stream`:

- every writer is covered by one definition: both engines' `append_stream`,
  the fork copy (`INSERT ... SELECT` from the parent), portable import
  (`jsonb_populate_recordset`), and any future or manual SQL. With explicit
  calls, each of those paths in each engine would need the same call, and
  missing one would only show up as up-to-5-second lag;
- Python/Rust parity is structural: the engines do not send notifications at
  all;
- delivery is transactional either way: PostgreSQL sends notifications only
  when the transaction commits and drops them on rollback;
- PostgreSQL folds identical `(channel, payload)` pairs inside a
  transaction, so an advance that appends many rows in many statements still
  sends one notification per run. The checks assert exactly one notification
  for an advance, one for a fork, and one per run for an import.

Limits respected: the channel is the fixed identifier `anga_stream` (well
under 63 bytes) and the payload is the run ID, at most 128 printable ASCII
bytes against PostgreSQL's 8000-byte payload limit. The payload is only a
hint; rows are always read by cursor.

`init-db` (either engine) installs the function and trigger idempotently
(`CREATE OR REPLACE`), so an existing database gets them on its next
`init-db` run. The file is not listed in `database/schema.order`: unlisted
files are applied after the listed ones, so `run_stream` already exists.

## Listener and fan-out

`engines/python/src/anga_python/stream_live.py` and
`engines/rust/src/stream_live.rs` implement the same `StreamHub`:

- one dedicated listener connection per engine process, outside the
  4-connection request pool (application name `anga-stream-listener`), so
  50 sockets still use one listener and at most four pooled connections;
- subscribers are kept per run as coalescing flags (`asyncio.Event` /
  `tokio::sync::Notify` permits), never queues. Waking is non-blocking and
  constant memory per subscriber, so a slow socket only delays itself;
- a socket subscribes after the `ready` frame and before its first read,
  clears its flag before each read (Python) or keeps the stored permit
  (Rust), and re-reads by cursor after every wake-up. A commit between the
  history drain and the first wait therefore wakes it immediately;
- when the listener connects or reconnects, every subscriber is woken,
  because notifications sent while nothing was listening are lost. Reconnect
  uses exponential backoff from 100 ms to 5 s;
- every socket also re-reads every 5 s without a wake-up (safety poll);
- the subscription is removed when the socket ends for any reason (client
  close, aborted TCP connection, send failure, server shutdown).

`GET /stream/subscribers` returns `{"version": 1, "subscribers": N,
"listening": true|false}` for diagnostics and the checks.

Shutdown: Python stops the listener task in the FastAPI lifespan after
uvicorn closes open sockets; Rust exits with the process. In both cases the
listener backend disappears and PostgreSQL drops its `LISTEN` registration.
After a restart the new process listens again and clients resume with
`after_seq`.

## Checks

`engines/python/stream_checks.py` (run by `make test` / `make
backend-check`) gives each engine a fresh database and verifies:

- `init-db` installs the trigger, and reinstalls it after it is dropped
  (a database from before this change);
- exactly one notification per run for an advance, a fork, and a portable
  import of a fork with its parent;
- a commit made while the engine pauses between the history drain and the
  first wait (test-only `ANGA_STREAM_TEST_DRAIN_PAUSE_MS=1500`) arrives
  right after the pause, not at the safety poll;
- terminating the listener backend (`pg_terminate_backend`) while a client
  is connected, then committing before it reconnects, still delivers the frame
  in under 4 s; the listener reconnects with a new backend, and the next
  commit arrives in under 2 s;
- 20 more WebSocket clients plus a raw client that never reads share one
  listener and at most five backends (pool plus listener), and all readers get
  the same frame;
- aborted and closed clients release their subscriptions (count back to 1);
- stopping the engine with a client connected closes the client within 5 s
  and leaves no backends; after restart the client resumes by cursor;
- Python and Rust send canonically identical frames throughout.

Temporary mutations confirmed the drain check catches lost wake-ups:
`notify_waiters()` instead of `notify_one()` in Rust, and clearing the
Python flag just before waiting, both fail it.

## Measurements

`scripts/stream_bench.py` starts a throwaway PostgreSQL, initializes it with
the engine's own `init-db`, and measures database transactions per second
while no rows are written (from `pg_stat_database`; the 0-client value is
background activity such as the container health check) and the time from
issuing an autocommitted `INSERT` into `run_stream` to receiving the frame
(30 samples, randomly spaced). Debug Rust builds, the same
script for both versions:

```sh
uv run --locked --project engines/python scripts/stream_bench.py --output after.json
uv run --locked --project engines/python scripts/stream_bench.py \
  --root <main checkout> --python <its anga-python> --rust <its anga-rust> \
  --output before.json
```

Measured 2026-12-25 on an AMD Ryzen 9 7900 (12 cores, 24 threads), 64 GB
RAM, Linux 7.3, rootless Docker. **The machine was shared**: other agents'
builds and test suites ran at the same time (load average 15–30), so treat
latencies as indicative.

| Engine | Version | Idle tx/s, 0 clients | 1 client | 50 clients | Commit→frame p50 / p95 / max |
|---|---|---:|---:|---:|---|
| Python | before (main `9330cf3`, 100 ms poll) | 1.2 | 11.0 | 480.8 | 65.5 / 106.7 / 125.3 ms |
| Python | after (LISTEN/NOTIFY) | 1.2 | 1.3 | 14.5 | 2.0 / 3.2 / 7.1 ms |
| Rust | before (main `9330cf3`, 100 ms poll) | 1.3 | 10.9 | 487.5 | 62.8 / 92.7 / 105.8 ms |
| Rust | after (LISTEN/NOTIFY) | 1.3 | 1.3 | 15.7 | 1.5 / 3.0 / 3.4 ms |

After the change the idle cost is the 5 s safety poll (50 clients ≈ 10 reads
per second over the background), and latency no longer depends on the poll
phase.

## Limits

- A listener connection that dies silently (no TCP reset) is noticed only by
  the operating system's TCP timeouts; clients keep receiving rows through
  the safety poll meanwhile.
- The safety poll still costs one read per socket every 5 s.
- Notifications are per run, not per entry kind; filtering stays at the
  client or the OIDC web proxy.
