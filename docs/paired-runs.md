# Paired runs · Phase 15

Phase 15 runs a Python run and a Rust run as one pair at the same tick. A
dropped connection or a reload must not advance either run twice, and the
two workers' tick times are measured without touching parity data.

Exit evidence: "Survive disconnect and retry without advancing twice; measure
worker imbalance." The rest of this page shows where each part is proved.

## Retry-safe advance

`POST /runs/{run_id}/advance` takes two new optional fields:

```json
{"version":1,"run_id":"r","until_tick":4,"request_id":"pair-t4","expected_tick":3}
```

- `request_id` (1..128 printable ASCII) keys a receipt in
  `run_advance_requests (run_id, request_id)`. The receipt holds the original
  response and is written in the same transaction as the ticks. Retrying the
  same request returns that response byte for byte, even after the run moved
  on or the engine restarted. Reusing the ID with a different `until_tick` or
  `expected_tick` returns `409`.
- `expected_tick` (≥ 0) is an optimistic guard. If `current_tick` differs, the
  engine returns `409` and changes nothing.
- The engine checks, in order and under the run-row lock: stored receipt
  (replay or `409`), then the stale guard (`409`), then the existing range
  rule (`409`), then no-op or advance. The shared fixture
  `packages/fixtures/paired-validation.json` holds the decision table, and
  both engines test against it.
- When either field is present, the response is the run view plus
  `advance: {request_id, expected_tick, from_tick, until_tick}`. Requests
  without the new fields get the old response, unchanged.
- Concurrent duplicates wait on the run row and then replay the receipt.
  Distinct requests guarded by the same tick race: one wins, the others get
  `409`.
- If a client disconnects before reading the response, the transaction has
  either committed together with its receipt, or rolled back with nothing
  stored. Python finishes the handler. Rust may drop it, which rolls back. In
  both cases, retrying the same request advances exactly once.
- Receipts, like timings, are not part of snapshots, digests or the stream,
  and forks do not copy them.

## Mixed ownership

`POST /runs/{run_id}/ownership` (`{version,run_id}`) returns
`{version,run_id,tick,residents,counts}`. It is computed from existing rows,
with no second source of truth:

| Owner | Source | Precedence |
|---|---|---|
| `human` | active row in `run_slots` (shows `controller`, `claimed_tick`) | 1 |
| `model` | row in `agent_model_profiles` (shows `provider`, `model`, `mode`) | 2 |
| `policy` | neither: the deterministic scenario policy | 3 |

A model profile on a human-owned resident stays dormant. When the slot is
released, ownership goes back to `model`.

**Tick-boundary rule.** When a `message` event with `expects_reply: true`
reaches a visible non-speaker who is human-owned, the engine never calls the
model for that resident. Instead it records
`reply_awaiting` (`id: await_<message>_<responder>`, `responder`, `asker`,
`subject_id`, `owner: "human"`, `outcome: "awaiting"`,
`visible_to: [responder, asker]`). At the start of the next tick, before
scenario events, each awaiting record from the previous tick resolves to
`reply_outcome` (`id: outcome_<message>_<responder>`). The outcome is
`answered` with `answer_id` if the responder sent a participant `say` to the
asker during the awaiting tick (the earliest by seq). Otherwise it is
`unanswered` with `answer_id: null`.

Both records go into `run_events`, into the stream as `kind: "event"` and
into checkpoints. They are deterministic, so they count toward parity and
forks. If the question arrives on the last tick, as in `forgotten-debt` and
`escrow-relay`, the run stays `awaiting`: there is no next boundary, and
commands are closed on completed runs. Other residents still answer through
their profiles, and the slot command gate (`403`) is unchanged. `/respond`
and `/reply` are evaluator tools that commit nothing to the world, so they
are unchanged.

## Worker imbalance

Each engine times `process_tick` with a monotonic clock (`perf_counter_ns` or
`Instant`) and writes `run_tick_timings (run_id, tick, engine, duration_us)`
in the tick's transaction. `POST /runs/{run_id}/timings` returns
`{version,run_id,engine,unit:"us",ticks,summary}`. The summary holds `count`,
`total_us`, and nearest-rank `median_us`/`p95_us` plus `max_us` (`null` when
empty). The fixture fixes the percentile rule.

Timings are wall-clock telemetry. They are never added to snapshots, digests,
the stream or benchmark parity fields. The integration suite checks that a
run advanced with guards has the same per-tick digests as a plain run.
`scripts/benchmark_pairs.py` adds `imbalance` to each compared pair
(per-engine summary plus Python÷Rust `median_ratio`, `p95_ratio`,
`max_ratio`) and a top-level `imbalance` aggregate. Timings never make a pair
divergent.

## Paired view (`/lab/paired`)

The Lab links to `/lab/paired`. The route defaults to the demo pair
`fd-receipt-py`/`fd-receipt-rs`, follows `?py=&rs=`, and can create a fresh
`live-*` pair (with the responder on `local-policy-v1`). It shows:

- the pair tick, a sync chip (`synced`, `stepping`, `recovering`, `lagging`,
  `failed`, `diverged`, `complete`), Pair step, Run to end and Resume
  <engine>;
- both engines side by side: tick, digest at the pair tick, parity, and the
  last advance receipt (marked when it was an idempotent replay);
- ownership per resident on both engines, mismatch flags, Take over / Hand
  back (paired slot claim/release as `lab-operator`, from tick 1), and the
  awaiting/answered/unanswered reply records;
- imbalance: median, p95 and max per engine, the median ratio and per-tick
  bars.

Step algorithm (`src/lib/engine/paired.ts`, unit-tested in
`tests/paired.test.mjs`):

1. Plan one tick. A pending step saved in `localStorage` wins. Otherwise, if
   the ticks differ, only the lagging side advances, one tick at a time.
   Otherwise both advance to `tick + 1`.
2. Save the pending step, then send both sides in parallel with
   `request_id: pair-t<target>` and `expected_tick: target - 1`. Receipts
   are scoped per run, so the ID is deterministic.
3. A `409` is resolved by reading the run: if it already reached the target,
   that side is done; otherwise it is behind. A network error or 5xx marks
   the side failed and keeps the step pending.
4. On reload or reconnect, the page resumes the pending step with the same
   requests. The engine replays the stored receipt, so nothing advances
   twice.
5. After each step, the page compares digests for every tick it has. The
   first mismatch shows "Divergence at tick N" and disables stepping.

The BFF needs no new allowlist. Evaluators reach every `runs/...` path.
Participants can still reach only their state, checkpoint, stream, commands
and slots, so `advance`, `ownership` and `timings` return `403`. The page
hook now redirects participants away from all of `/lab/*`, not only `/lab`.

## Verification

- `engines/python/paired_checks.py` (called by `local.py`, run by
  `make backend-check`) covers, on both engines: the fixture; the legacy
  response shape; guarded advance, replay, conflicting reuse, stale guard and
  invalid fields; 8 concurrent duplicates; a 6-way guarded race; a raw socket
  that sends and disconnects, then a retry; checkpoint ticks committed once;
  receipt rows; timings shape and errors; digest equality with an unguarded
  run; mixed ownership (human Carlos, model João, policy Maria) through an
  intervention fork, with `reply_awaiting` instead of a model reply, exactly
  one model call, the `403` gate, answered and unanswered outcomes, release
  handing back to `model`, and fork reproduction; a canonical cross-engine
  comparison; the benchmark imbalance report; and receipts, ownership and
  timings after an engine restart.
- `apps/web/e2e/paired.spec.ts` creates a pair, lets Python commit a step but
  aborts its response, reloads, and checks that the step recovers as a
  replay. It then checks on both engines that the checkpoint stream is
  `[0, 1]` and timings are `[1]`. Next it takes over Carlos, runs to tick 10
  and checks `reply_awaiting` with no `reply_question_carlos`. The OIDC suite
  checks the participant redirect and the `403`s.

## Limits

- Timings measure the engine's own tick processing in its own database, so
  they mix CPU and PostgreSQL time. There is no p99 (fewer than 100 samples
  per run), no RSS and no cross-host normalization.
- Receipts are kept for the life of the run (no TTL). The `request_id`
  namespace is per run.
- A human owner answers only through a `say` command in the awaiting tick.
  Questions on a run's last tick stay `awaiting`.
- Claiming a slot at tick 0 fails in both engines because of the existing
  `run_events.tick > 0` constraint, so the view enables Take over from tick 1.
  This predates Phase 15 and is not changed here.
- The pending step lives in one browser's `localStorage`. Another tab or
  device recovers through the engine's receipts and `409` reconciliation,
  not through the saved plan.
