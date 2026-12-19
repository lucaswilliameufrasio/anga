# Live stream WebSocket · Phase 10 implemented

The existing HTTP stream can be polled with `POST /runs/{run_id}/stream`. For
clients that need push-style updates, both engines expose the same committed
stream over a WebSocket:

```text
WS /runs/{run_id}/stream/ws?after_seq=<non-negative integer, default 0>
```

The stream payloads and entry objects are identical to the HTTP stream
([runtime.md](runtime.md)); `seq` is the resume cursor.

## Connection lifecycle and close codes

The server accepts the WebSocket and then validates:

- a non-integer, negative or out-of-range `after_seq` closes with code `4400`;
- an unknown run closes with code `4404`;
- database failure during replay/live polling closes with code `1011`;
- a normal client close ends the loop.

Invalid/missing query values use the same close-code behavior in Python and
Rust (`4400` and `4404`). Authentication is not enabled in local mode; remote
deployment is expected to sit behind the server-mode authentication boundary.
In OIDC server mode `apps/web/server.js` authenticates the upgrade, checks run
membership and filters participant frames; the engines themselves remain
loopback-only and unauthenticated.

## Message protocol

All server messages are JSON text frames.

1. Immediately after validation the server sends a ready frame:

```json
{
  "version": 1,
  "run_id": "ws-rumor",
  "type": "ready",
  "after_seq": 0
}
```

2. The server drains existing stream entries after `after_seq` in batches of
   at most 100 entries. Each batch frame has the HTTP stream shape plus
   `type: "entries"`:

```json
{
  "version": 1,
  "run_id": "ws-rumor",
  "type": "entries",
  "after_seq": 0,
  "next_seq": 14,
  "has_more": false,
  "entries": [
    {
      "version": 1,
      "run_id": "ws-rumor",
      "seq": 1,
      "tick": 0,
      "kind": "checkpoint",
      "payload": {"tick": 0, "state_digest": "<sha256>"}
    }
  ]
}
```

`after_seq` in a batch is the cursor before that batch, `next_seq` is the
sequence of its last entry (or unchanged when empty), `has_more` is true when
more than 100 rows were available (the server immediately continues with
another batch). If there are no historical entries after `after_seq`, only the
ready frame is sent until new entries commit.

3. While connected, the server polls PostgreSQL every 100 ms for rows with
   `seq > cursor` and sends an `entries` frame whenever new rows appear. Live
   frames use the same fields; `after_seq` is the previous cursor, `next_seq`
   advances to the latest committed entry and `has_more` is false unless more
   than 100 new rows are waiting. Each entry is exactly the corresponding
   HTTP stream entry (`event`, `dialogue`, `maintenance`, `checkpoint`).

4. A client text frame equal to `ping` receives a text frame `pong`. Other
   client text frames are ignored. Binary frames are ignored; close frames end
   the connection.

## Implementation and tests

- Python uses FastAPI/Starlette WebSocket with the psycopg pool and a 100 ms
  receive/projection cycle; `stream_batch` is shared with the HTTP stream.
- Rust uses Axum's WebSocket upgrade (`ws` feature) with the SQLx pool and a
  100 ms `tokio::select!` cycle; `stream_batch` is shared with the HTTP stream.
- The local suite verifies, for both engines: connection to a completed tick-5
  run with `after_seq=0`, ready frame, history frame matching HTTP stream
  entries exactly, live connection after the latest sequence, `ping`/`pong`,
  an advance to tick 6 delivering event/maintenance/checkpoint entries, an
  advance to tick 7 delivering maintenance/checkpoint entries, close code
  `4400` for negative `after_seq`, close code `4404` for an unknown run, and
  canonical Python/Rust frame parity.

Limits: the WebSocket currently awaits live updates by polling PostgreSQL every
100 ms rather than `LISTEN/NOTIFY`; the engines have no per-kind subscription
filters or WebSocket-level authentication of their own (the OIDC-mode web proxy
authenticates upgrades and filters participant frames); clients resume with
`after_seq` from either HTTP or WebSocket streams. Frontend Jandaia/Angá Lab
consumption remains future work.
