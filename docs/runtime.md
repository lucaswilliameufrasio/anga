# Runtime, policy and checkpoints · Phases 5–6 implemented

This layer turns the manual memory/cognition primitives into an executable
simulation. It loads the shared scenario file
[`packages/scenarios/forgotten-debt.json`](../packages/scenarios/forgotten-debt.json)
using `ANGA_ROOT` (default `.`), runs one atomic tick at a time under a
PostgreSQL row lock, applies a deterministic automatic policy, appends an
ordered stream and stores a digest-bound checkpoint at every tick. No LLM or
paid inference is used.

## Runs and ticks

- `POST /runs` takes `{version,run_id,scenario,branch}`. Only
  `scenario: "forgotten-debt"` and its branches `rumor` and `receipt` are
  supported. The run starts at `current_tick: 0` with the scenario seed,
  ticks per day, last tick (`10`) and initial agent balances/personas from the
  scenario. Identical creation retries are idempotent; a conflicting
  configuration returns `409`; unknown scenario/branch returns `422`.
- The response run view contains `run_id`, `scenario`, `branch`, `seed`,
  `ticks_per_day`, `current_tick`, `last_tick`, `completed`
  (`current_tick == last_tick`), `parent_run_id`, `fork_tick` and sorted
  `agents` with `agent_id`, `balance` and `persona`.
- `POST /runs/{run_id}/state` takes `{version,run_id}` and returns the current
  run view; missing runs return `404`.
- `POST /runs/{run_id}/advance` takes `{version,run_id,until_tick}`. It locks
  the run row, rejects `until_tick > last_tick` or `until_tick < current_tick`
  with `409` (invalid non-positive values return `422`), and processes every
  tick from `current_tick + 1` through `until_tick` sequentially inside one
  transaction. Repeating `until_tick == current_tick` is a no-op, and
  concurrent advances serialize on the run row. A failed tick rolls back the
  whole request.
- Each processed tick: applies scenario events whose `tick` matches, records
  perceptions and memories for visible agents, updates the automatic policy
  state, appends event entries to the stream, runs the day-end memory
  maintenance sweep, updates `runs.current_tick`, writes a checkpoint and
  appends maintenance and checkpoint entries. Transfers conserve total
  balance and reject insufficient funds with `409`.

## Deterministic policy (`forgotten-debt` v1)

Event visibility is `visible_to`; events and memories use stable IDs of the
form `<event_id>_<agent_id>` (for example `loan_carlos`, `late_carlos`,
`claim_carlos`, `payment_carlos`, `hat_carlos`). The lender is the `from`
agent of the `lend` event; `overdue` and `repay` refer to it through `loan_id`.
Perception source is `direct` for non-message events and `reported` (with the
event speaker) for `message` events.

| Event kind | Automatic effects |
|---|---|
| `lend` | Transfer `amount` from `from` to `to`; create `episodic` memories for visible lender (`I lent <to> <amount> units, due on day <due>.`, importance `0.9`, affect `0.1`, pinned) and borrower (`I borrowed <amount> units from <from>, due on day <due>.`, importance `0.8`, affect `0.2`, unpinned); lender belief `loan_status=open` on the borrower, confidence `0.9`, evidence `loan_<lender>`; lender relationship update with delta `initial_trust` from the scenario (`0.5` here), `affection_delta 0.3`, `attraction_delta 0.1` |
| `overdue` | Create `episodic` memories for visible lender (`The deadline passed without payment from <borrower>.`, `0.8`, `0.6`) and borrower (`I missed the deadline to repay <lender>.`, `0.7`, `0.5`); lender belief `loan_status=overdue`, confidence `0.95`, evidence `late_<lender>`; lender emotion `default` intensity `0.8`; lender relationship delta `-0.3`, `affection_delta -0.6`, `attraction_delta -0.3`, evidence `late_<lender>` |
| `repay` | Transfer `amount` from borrower to lender; create `episodic` memories for visible lender (`I received <amount> units from <borrower> on day <tick>.`, `0.9`, `0.8`) and borrower (`I repaid <amount> units to <lender> on day <tick>.`, `0.8`, `0.5`); lender belief `loan_status=paid`, confidence `0.99`, evidence `payment_<lender>`, settling the pinned `<loan_id>_<lender>` memory; lender emotion `repayment` intensity `0.9`; lender relationship delta `+0.1`, `affection_delta +0.5`, `attraction_delta +0.2`, evidence `payment_<lender>` |
| `observation` | Create an `episodic` memory for every visible agent with the event text, source `direct`, evidence `[event_id]`, importance/affect from the event (defaults `0.5`/`0.0`) |
| `message` | Create a `social` memory for every visible agent with the event text, source `reported`, evidence `[event_id]`, importance/affect from the event (defaults `0.5`/`0.1`); no belief, trust or emotion revision, so hearsay cannot settle a loan. If the event has `expects_reply: true` and a visible non-speaker agent has a model profile, invoke that profile and append a `dialogue` event plus responder/recipient memories as described in [models.md](models.md) |

Emotion appraisal uses the Phase 4 formulas and the profile active at the tick
(neutral `0.5` traits when no profile was set). At day end each tick runs the
same Phase 2 maintenance sweep: `hat_carlos` (created tick 2, importance
`0.05`) retires at tick 8 in both branches. In the `rumor` branch the loan
remains pinned and Carlos's belief stays `overdue`; in the `receipt` branch the
tick-9 payment closes the loan and makes it ranked from tick 9 onward.

## Checkpoints and state digest

A checkpoint is written at creation (tick `0`) and after every processed tick
in `checkpoints(run_id, tick, state_digest, snapshot)`. The response of
`POST /runs/{run_id}/checkpoints/query` (`{version,run_id,tick}`) returns
`{version,run_id,tick,state_digest,snapshot}` or `404`. Missing checkpoint at
a future/unknown tick returns `404`; invalid tick returns `422`.
`POST /runs/{run_id}/checkpoints` (`{version,run_id}`) rebuilds and
returns/stores the checkpoint for the current tick, useful after direct manual
API mutations outside a tick.

The snapshot is a normalized JSON document with:

`version`, `scenario`, `branch`, `seed`, `ticks_per_day`, `tick`, `agents`,
`perceptions`, `memories`, `memory_evidence`, `memory_unpins`, `beliefs`,
`relationships`, `profiles`, `emotions`, `reflection_sources`,
`model_profiles` and `events`.

All arrays are ordered deterministically (IDs, ticks, sequence), and the
snapshot excludes run lineage (`run_id`, `parent_run_id`, `fork_tick`) and
derived embedding vectors (recomputed from text with `local-hash-v1` when a
fork is restored). The SHA-256 `state_digest` is computed over a canonical
byte encoding: type tags (`N`, `T`, `F`, `I`, `D`, `S`, `L`, `O`), byte-length
prefixes for strings, sorted object keys, and six-decimal fixed formatting for
numbers. Both implementations produce identical digests for identical state.

## Ordered stream

`run_stream` records committed updates in monotonic per-run `seq` order. Each
tick appends:

1. `kind: "event"` for every applied scenario event, with the original event
   object as payload;
2. `kind: "dialogue"` for each automatic model reply produced by that event
   (see [models.md](models.md)), with the dialogue event object as payload;
3. `kind: "maintenance"` with `{tick, retired: [memory IDs]}`;
4. `kind: "checkpoint"` with `{tick, state_digest}`.

Run creation appends the initial tick-0 `checkpoint` entry. The endpoint
`POST /runs/{run_id}/stream` takes
`{version,run_id,after_seq,limit}` (defaults `after_seq: 0`, `limit: 100`,
limit range `1..1000`) and returns
`{version,run_id,after_seq,next_seq,has_more,entries}`. Entries carry
`version`, `run_id`, `seq`, `tick`, `kind` and `payload`. Fetch `limit + 1`
rows internally to compute `has_more`; use `next_seq` as the next
`after_seq`. Missing runs return `404`; invalid pagination returns `422`.

## Fork from historical checkpoint

`POST /runs/{run_id}/fork` takes
`{version,run_id,fork_run_id,tick}`. It locks the parent run, requires an
existing checkpoint at `tick` (`404` otherwise), creates a new run with the
same scenario/branch/seed/ticks-per-day and `last_tick`, `parent_run_id` and
`fork_tick`, restores every snapshot relation from that checkpoint (agents,
perceptions, memories with recomputed local embeddings, evidence, unpins,
beliefs, relationships, profiles, emotions, reflection sources, model profiles
and run events), and copies checkpoints and stream entries up to and including
`tick`. An identical retry returns the existing fork view; conflicting fork
IDs/ticks return `409`; invalid IDs/same parent ID/tick negative return `422`
(or `409` for same run ID). Advancing the fork applies future scenario events
from its restored state, so a fork at tick 5 of the receipt branch reaches the
same tick-10 snapshot digest and stream content as the uninterrupted parent.
Fork keeps the parent branch; branch switching at fork is future work.

## Verification and limits

The local suite verifies both engines against real PostgreSQL 19 stores:
rumor and receipt runs advanced through tick 10; balances; automatic beliefs,
emotion and relationship history; memory retirement at tick 8; checkpoint
digests and snapshots at ticks 0, 5, 7, 8 and 10; stream ordering, pagination
and tail; concurrent advances; fork at tick 5, its prefix stream and final
digest equality with the uninterrupted parent; explicit current checkpoint;
and persistence across engine restarts. Responses and snapshots are compared
canonically between Python and Rust.

Limits: only the `forgotten-debt` scenario is executable; the stream is also
available over WebSocket ([websocket.md](websocket.md)), which polls PostgreSQL
rather than using LISTEN/NOTIFY; fork preserves the parent branch; checkpoints
capture state at committed ticks (manual API changes can be re-captured with
`POST /runs/{run_id}/checkpoints`); policy effects are inspectable through
state/query endpoints rather than expanded individually inside stream event
payloads; and semantic embeddings, LLM dialogue/policies and WebSocket
delivery remain future work.
