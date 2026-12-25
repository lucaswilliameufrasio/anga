# Runtime, policy and checkpoints · Phases 5–6, 13–14 and 16 (foundation) implemented

This layer turns the manual memory/cognition primitives into an executable
simulation. It loads shared scenario files from
`<ANGA_ROOT>/packages/scenarios/<id>.json` using `ANGA_ROOT` (default `.`),
runs one atomic tick at a time under a PostgreSQL row lock, applies a
deterministic automatic policy, appends an ordered stream and stores a
digest-bound checkpoint at every tick. No LLM or paid inference is used.

## Runs and ticks

- `POST /runs` takes `{version,run_id,scenario,branch}`. Executable scenarios
  are discovered from `packages/scenarios`: `forgotten-debt` (branches `rumor`
  and `receipt`, last tick `10`), the non-spatial `escrow-relay` (branches
  `settled` and `delayed`, last tick `8`) and the non-spatial `harbor-works`
  economy scenario (branches `steady` and `layoff`, last tick `8`); `quay-days` and `evening-school` are listed in their sections. Scenario IDs are validated against
  a safe filename pattern; missing/invalid scenario files and unknown
  branches return `422`, unreadable/malformed files `503`. The run starts at
  `current_tick: 0` with the scenario seed, ticks per day, last tick and
  initial agent balances/personas. Identical creation retries are idempotent;
  a conflicting configuration returns `409`. Optional `embedding` chooses the
  run's embedding model (default `local-hash-v1`); semantic models embed each
  tick's new memories in one batch at the end of the tick, inside its
  transaction, so a provider failure rolls the tick back
  ([embeddings.md](embeddings.md)).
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

### Population cap

`POST /runs` returns `422` when the scenario declares more residents than
`ANGA_MAX_RESIDENTS` (default 256, clamped to 1..100000; a value that is not a
number falls back to the default). Residents declared with `"active": false`
count, because births and arrivals only activate declared residents, so a run
can never grow past its scenario. Set the same value on both engines.

The cap applies to new runs only: existing runs keep advancing, forking and
answering a repeated create after it is lowered. Offline `import` does not
check it. The default comes from the
[population measurements](society-family.md#population-cost).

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
| `hire` | Create an active job (`job_id` defaults to the event ID) with `employer`, `employee`, `wage`, `pay_every` (default `1`) starting at the event tick; employer/employee must be distinct known agents and a duplicate job ID returns `409`; direct memories for both (`0.7`) |
| `fire` | End an active job at the event tick; direct memories for employer (`0.6`/`0.2`) and employee (`0.6`/`0.4`); unknown jobs return `422`, already-ended jobs `409` |
| `wage` | Transfer `amount` from `from` to `to` and write direct wage memories (`0.6`/`0.1` payer, `0.7`/`0.3` payee); insufficient balance returns `409` and rolls back the tick |
| `sell_property` | Require `property_id` owned by `from`; transfer `price` from buyer `to` to `from`, change ownership and clear any active lease/tenant; direct memories for seller (`0.8`/`0.2`) and buyer (`0.8`/`0.3`); wrong owner/insufficient funds `409` |
| `lease` | Require `property_id` owned by `from`; set `tenant_id = to` and `rent_started_tick = tick`; direct lease memories for owner (`0.7`/`0.2`) and tenant (`0.7`/`0.3`); wrong owner `409` |
| `rent` | Transfer `amount` from tenant `from` to owner `to` for `property_id`; direct rent memories for tenant (`0.7`/`0.2`) and owner (`0.7`/`0.3`); insufficient funds rolls back the tick (`409`) |
| `price` | Upsert `good_id` in `run_market` at `price`; no memories; recorded as an event |
| `trade` | Transfer `quantity * price` from `buyer` to `seller` for `good_id`; `price` is `unit_price` when supplied, otherwise the current `run_market` price (`422` if unknown); direct memories for buyer and seller (`0.6`/`0.2`); overflow/insufficient funds rejects with `422`/`409` |

Emotion appraisal uses the Phase 4 formulas and the profile active at the tick
(neutral `0.5` traits when no profile was set). At day end each tick runs the
same Phase 2 maintenance sweep: `hat_carlos` (created tick 2, importance
`0.05`) retires at tick 8 in both branches. In the `rumor` branch the loan
remains pinned and Carlos's belief stays `overdue`; in the `receipt` branch the
tick-9 payment closes the loan and makes it ranked from tick 9 onward.

The same event vocabulary powers the non-spatial
[`escrow-relay`](../packages/scenarios/escrow-relay.json) scenario (agents
`ada`, `bruno`, `cora`; no map or residency coordinates): a tick-1 `lend`
(`tranche`, 1200, due tick 4), tick-2 `observation`, tick-4 `overdue`, tick-5
`message` from `cora`, and tick-8 `message` with `expects_reply`; the
`settled` branch repays at tick 6 while `delayed` leaves the loan overdue.
With Ada configured on `local-policy-v1`, the tick-8 automatic reply is
`reply_tranche_check_ada`. The engine contains no Jandaia geography, so the
same deterministic policy, checkpoints and stream serve both scenarios.

### Jobs, property, rent and market (`harbor-works`)

Scenarios may declare optional `jobs` (`id`, `employer`, `employee`, `wage`,
`pay_every`, `start_tick`, `end_tick`), `properties` (`id`, `title`, `owner`,
`rent` default `0`, `rent_every` default `1`, `rent_started_tick` default `1`,
`tenant` optional) and `market` (`id`, `price`). They are validated at
load/creation (`422` for unknown agents, duplicate IDs, non-positive rents/
rent_every, tenant equal to owner or blank titles) and inserted into
`run_jobs`, `run_properties` and `run_market`; forks restore all three and
checkpoints include them.

At each tick both engines process the tick's scenario and intervention events
first, then automatic rent events for leased properties (`tenant_id` set,
`rent > 0`, `tick >= rent_started_tick`,
`(tick - rent_started_tick) % rent_every == 0`), then automatic wages for
active jobs (`started_tick <= tick <= ended_tick` when set and
`(tick - started_tick) % pay_every == 0`). Rent events use
`id: rent_<property_id>_<tick>`; wage events use `id: wage_<job_id>_<tick>`.
Both are recorded in `run_events` and the stream before maintenance/checkpoint
entries, so firing a job or leasing/selling a property at tick `T` affects
payments at `T`. Insufficient tenant/employer balance fails `/advance` with
`409` and rolls back the tick. A property sale clears the tenant, stopping
future rent.

[`harbor-works`](../packages/scenarios/harbor-works.json) (`ines` employer,
`tomas` baker, `lia` seasonal clerk; 8 ticks) starts with the `baker` job,
`bakery`/`cart`/`stall` properties (`stall` rent 50 every 2 ticks) and
`bread` at market price 30. Tick 1 hires `clerk` for Lia, tick 2 leases
`stall` to Tomás, tick 3 sells `cart` from Inês to Tomás for 300, tick 4
raises `bread` to 40 and tick 5 has Lia buy 3 bread from Inês at market price
40 (120 units). The `steady` branch keeps both jobs through tick 8 (balances
Inês 5220, Tomás 700, Lia 1180) while `layoff` fires `clerk` at tick 6 (Inês
5370, Tomás 700, Lia 1030). Total balance stays 7100 in both branches.

### World: clock, needs and movement (`quay-days`)

A scenario may declare an optional `world` object (unknown keys are `422`):
`width`/`height` (`1..64` tiles), `start_minute` (`0..1439`, default `360`),
`speed` (tiles per tick, `1..8`, default `1`), `needs` (`satiety_decay`
default `3`, `energy_decay` default `2`, `hungry_below` default `35`,
`tired_below` default `25`, `satisfied_at` default `90`; all `0..100`),
`places` (`id`, `title`, `kind` in `home|work|market|square|other`, unique
`x`/`y` cell inside the grid, optional `restores: {satiety, energy}` in
`0..100`) and `residents` (`agent`, `home`, optional start `place`, initial
`satiety`/`energy` default `100`, and `schedule` blocks
`{from_hour 0..23, to_hour 1..24, place}`). A world requires
`ticks_per_day` to divide 1440; each tick is `1440 / ticks_per_day` minutes.
Both engines validate the same rules; the shared fixture
[`packages/fixtures/world-validation.json`](../packages/fixtures/world-validation.json)
is checked by the Rust unit tests and the Python suite.

The per-run world lives in `run_world(run_id, state jsonb)` as an integer-only
document (`width`, `height`, `start_minute`, `minutes_per_tick`, `places`,
`residents` with `x`, `y`, `place_id`, `destination_id`, `goal`,
`scripted_to`, `hold_until`, `satiety`, `energy`). After the tick's events,
rents and wages, a pure step runs for each resident in `agent_id` order:

1. If the resident is at a place, add that place's `restores` (capped at 100);
   then subtract the decays (floored at 0). Crossing `hungry_below` or
   `tired_below` from above emits `need` (`need_<agent>_<need>_<tick>`).
2. Choose the goal: `energy` (go home) while energy is below `tired_below`,
   or until it reaches `satisfied_at`; else `satiety` (nearest place with
   `restores.satiety > 0`, Manhattan distance, ties by place ID) under the
   same hysteresis; else an active scripted move; else the first schedule
   block containing the hour (`schedule`), otherwise `home`. Needs defer a
   scripted move without cancelling it.
3. Move up to `speed` tiles toward the target, X first then Y. Leaving a
   place emits `depart` (`depart_<agent>_<tick>`, with `from`, `to`,
   `reason`); reaching the target cell emits `arrive`
   (`arrive_<agent>_<tick>`, with `place`, `reason`). While travelling
   `place_id` is `null`.

The `move` event (`agent`, `place`, optional `until_tick >= tick`) sets a
scripted move that holds until arrival, or through `until_tick` when given.
It is accepted in scenarios and interventions only for world scenarios
(`422` otherwise). Derived `need`/`depart`/`arrive` events are recorded in
`run_events` and the stream, visible only to the resident, and create no
perceptions or memories. Snapshots of world runs add
`world: {..., clock: {day, hour, minute, phase}}` (`phase` is `night` before
06:00, `morning` before 12:00, `afternoon` before 18:00, else `evening`);
runs without a world keep their previous snapshot shape and digests. Forks
restore the world from the checkpoint.

[`quay-days`](../packages/scenarios/quay-days.json) (Rosa the fisher, Davi the
cook and Noemi the teacher; 24 ticks per day, 30 ticks from 06:00 on day 1 to
12:00 on day 2) puts six places on a 12×8 grid. In `ordinary`, residents
follow work schedules, eat at the market when hungry and sleep at home. In
`festival`, Noemi announces a lantern festival at tick 10 and tick 12 sends
everyone to the square until tick 17 (23:00). Hunger delays Noemi until tick
16, everyone gets home after midnight, and on day 2 at 12:00 Davi and Rosa
finish with energy 44 and 51 instead of 79 and 82.

Optional `world.obstacles` (blocked rectangles) and the `block` event close
cells. With obstacles, residents take a 4-neighbour shortest path (ties east,
west, south, north) and pick the nearest food by path distance. Optional
`world.need_memories` turns need episodes into the resident's own memories
and `hardship`/`relief` emotions. Worlds that use neither keep their
behaviour and digests. [`footbridge`](../packages/scenarios/footbridge.json)
(branches `open` and `closed`, last tick `24`) shows both. See
[world-paths.md](world-paths.md).

### Society subsystems (`evening-school`)

A scenario may declare `subsystems: {"<name>": config}` and residents with
`"active": false`. Namespaced scripted events (`<name>.<kind>`) call the
subsystem's pure `apply_event`; after the world step every enabled subsystem
`step` runs in name order. Subsystems return their next state, derived
events and generic effects (perception, memory, transfer, belief,
relationship, emotion, activity) that the core validates and applies in the
tick transaction; any failure rolls the tick back. Inactive residents get no
perceptions, commands, slots, rents, wages or world step, and their jobs end
when they leave. `POST /runs` accepts `disabled_subsystems` for a comparable
control run. Snapshots add `subsystems` and `agent_status` only when
present. The full contract, the `education`/`residency` reference
subsystems and the add-a-subsystem checklist are in
[subsystems.md](subsystems.md). Two writes of the same belief, relationship
or emotion in one tick compose (see [composition.md](composition.md)), so two
subsystems or a subsystem and a core event touching the same resident never
leave a run stuck; `up_to` transfers move only what the payer has, and a
rent or wage the payer cannot afford becomes a `payment_missed` event
instead of failing the tick.
`health` (contagion at shared places, rest, care, sick leave;
[society-health.md](society-health.md)) and `disasters` (seeded storms,
floods and fires, warnings, shelter, mutual aid;
[society-disasters.md](society-disasters.md)) run in `harbor-fever` and
`storm-season`.

`tide-house` (branches `wedding` and `single`, last tick `24`) exercises the
`family` subsystem: partnership, a birth, a natural death whose estate pays
a loan and passes the house and savings to heirs, and shared household
expenses. See [society-family.md](society-family.md).

`civics` (`harbor-vote`), `reputation` (`net-rumor`) and `culture`
(`lantern-tide`) are registered the same way and run independently; see
[society-civics.md](society-civics.md),
[society-reputation.md](society-reputation.md) and
[society-culture.md](society-culture.md).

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
`model_profiles`, `events`, `jobs`, `properties`, `market` and active
`slots`, plus `world` for scenarios that declare one and `model_policy` for
runs that set a model budget (see [models.md](models.md)).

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
`{version,run_id,fork_run_id,tick,branch?}`. It locks the parent run, requires
an existing checkpoint at `tick` (`404` otherwise), creates a new run with the
same scenario/seed/ticks-per-day and `last_tick`, `parent_run_id` and
`fork_tick`, restores every snapshot relation from that checkpoint (agents,
perceptions, memories with recomputed local embeddings, evidence, unpins,
beliefs, relationships, profiles, emotions, reflection sources, model profiles
and run events), and copies checkpoints and stream entries up to and including
`tick`. An optional `policy` switches model profiles and budgets in the fork only
and rewrites the fork-tick checkpoint (see [models.md](models.md)). An
identical retry (same parent, tick and effective branch) returns the
existing fork view; conflicting fork IDs/ticks/branches return `409`; invalid
IDs/same parent ID/tick negative/unknown branch return `422` (or `409` for
same run ID).

`branch` is optional and defaults to the parent branch, preserving identical
behavior for same-branch forks. When it names another branch of the scenario
(`receipt`/`rumor` in `forgotten-debt`, `settled`/`delayed` in
`escrow-relay`), the child run's branch is the target branch: the checkpoint
and stream checkpoint payload at the fork tick are rewritten with the target
branch and recomputed `state_digest`, later checkpoints record the target
branch, and subsequent advances apply the target branch's future scenario
events. Copied checkpoints before the fork tick remain the parent's historical
records. In `forgotten-debt`, a fork at tick 5 from `rumor` to `receipt`
therefore reaches exactly the uninterrupted `receipt` tick-10 snapshot/digest
(the shared history is identical through tick 5 and the tick-9 payment is
applied), while `receipt` to `rumor` skips that payment and reaches the
uninterrupted `rumor` tick-10 state.

## Participant commands

`POST /runs/{run_id}/commands` lets a resident act at a tick boundary
(`1 <= current_tick < last_tick`; tick 0 and completed runs return `409`). The
request is
`{version:1,run_id,command_id,agent_id,kind:"say"|"transfer",to,text?,amount?}`:
`say` needs nonblank `text` (1..1000 code points) and no `amount`; `transfer`
needs integer `amount` `1..1000000000` and no `text`; `agent_id != to`; missing
agents return `404`; route/body mismatch `409`; invalid fields `422`.

- `say` stores a `dialogue` event and stream entry with `source:
  "participant"`, direct speaker perception/memory (`importance 0.6`, `affect
  0.1`) and reported recipient perception/memory (`0.5`, `0.1`).
- `transfer` checks and moves balances atomically inside the run-row lock
  (insufficient funds `409` with no mutation), stores a `command` event and
  stream `event` with `visible_to: [agent, to]`, `from`, `to`, `amount` and
  direct memories for both agents (`0.7`, `0.1`).
- `command_id` is idempotent: an existing event with the same ID and matching
  command payload returns the original accepted response/tick; a conflicting
  payload returns `409`. Each accepted command rewrites the current-tick
  checkpoint with the new snapshot/digest and appends a checkpoint stream
  entry. Command effects participate in state digests, stream replay, fork and
  restart persistence like any committed update.

### Participant slots and hand-back

`POST /runs/{run_id}/slots/claim` and `/slots/release` take
`{version:1,run_id,agent_id,controller}`. A slot is keyed by resident and
controller (`1..128` printable ASCII) and stores `controller` and
`claimed_tick`; the snapshot exposes active `slots` sorted by agent. Claim is
allowed only before completion (`current_tick < last_tick`, otherwise `409`),
is idempotent for the same controller, rejects a slot owned by another
controller (`409`) and rejects one controller holding a second resident slot
(`409`); missing run/agent returns `404`. Release requires the current
controller (`409` otherwise) and is recorded even on a completed run. Both
append a `slot_claim`/`slot_release` event to `run_events` and stream, rewrite
the current-tick checkpoint/digest, and append a checkpoint stream entry.
Forks restore active slots from the checkpoint.

Commands are gated by an active slot in the engine: `POST /runs/{id}/commands`
accepts an optional `controller` (`1..128` printable ASCII). If the target
resident has an active slot, a command without the matching `controller`
returns `403` before any mutation (an idempotent retry of an already accepted
`command_id` still returns its original response); when no slot is active,
baseline/evaluator commands remain available. The BFF injects the session
`sub` as `controller` for both participant commands and slot requests, so a
participant cannot command through a slot controlled by another account.
After `slots/release` the engine slot is vacant, while the BFF hand-back also
removes the run from the participant's allow-list.

The Jandaia participant slot panel claims the bound resident through the BFF
(which overwrites `controller` with the session `sub`, so a browser cannot
claim for another account) and offers `Devolver controle`. That calls
`POST /api/participant/hand-back` with `{engine,run_id}`: the BFF attempts the
engine slot release and removes the run from the participant's membership
allow-list immediately, so later API/WS requests for that run return `403`.

The Jandaia participant composer exposes message/transfer controls for the
bound resident; the BFF proxy allows participants to call only `commands`,
`slots/claim` and `slots/release` with their own `agent_id` and hides
full-state digests and intervention metadata.

### Administrator interventions

`POST /runs/{run_id}/interventions` takes
`{version:1,run_id,intervention_id,fork_run_id,tick,actor,origin,event|events,branch?}`.
It creates a labeled fork from the parent checkpoint at `tick` (a fork of an
intervention run inherits its provenance). `event` (one object) or `events`
(1..20 objects; exactly one field must be supplied) are each validated
against the scenario agent IDs and event vocabulary, require ticks in
`tick+1 .. last_tick`, and require unique event IDs new for the scenario and
parent history. Events are stored sorted by `(tick, input order)`. `actor` is
`1..128` nonblank characters and `origin` `1..256`; each stored event is
augmented with `actor`, `origin`, `intervention_id` and
`source: "intervention"`. Run views expose
`intervention: {id,actor,origin,events,event}` (where `event` mirrors the
first event for older single-event clients) or `null`; the same request is
idempotent on `fork_run_id`, conflicting payloads return `409`, invalid
events/ticks return `422`. The parent run is never modified, events are
applied in order after scenario events at their tick and before automatic
rents/wages, and intervention runs are marked for benchmark exclusion.

`POST /runs/{run_id}/benchmark` (`{version,run_id}`) returns a reproducible
summary for an eligible run (`eligible: true`, `excluded_reason: null`,
`final_digest`, `total_balance`, `balances`, `event_count`, `stream_entries`,
scenario/branch/ticks) and rejects intervention runs with `409` so they can
never enter paired results. `scripts/benchmark_pairs.py` (`make benchmark`
against a running `make local`) is the paired runner: it creates fresh
Python/Rust pairs (or accepts `--python-run/--rust-run`), advances them,
compares per-tick checkpoint digests/snapshots and benchmark fields, and
reports intervention runs as `status: excluded` with
`excluded_reason: intervention_excluded` (exit 1 only on parity divergence).

The Lab exposes an `Intervir` dialog (paired across both engines) supporting
multiple queued events per fork and displays the intervention provenance plus
jobs, properties, rent, market prices, slots and balances in the society
panel.

## Retry-safe advance, ownership and timings (Phase 15)

`/advance` accepts optional `request_id` (receipt replayed on retry, also
after restart; conflicting reuse `409`) and `expected_tick` (stale `409`).
`/ownership` derives `human`/`model`/`policy` per resident from slots and
model profiles; a human-owned responder to an `expects_reply` message gets a
`reply_awaiting` event instead of a model reply, resolved to `reply_outcome`
at the next tick. Each tick's wall-clock duration goes to `run_tick_timings`
(`/timings`), outside snapshots and digests. Details:
[paired-runs.md](paired-runs.md).

## Schema, portability and distribution (Phases 17–18)

Stores are initialized by the engines' idempotent `init-db` (also used by
`local.py` and the container entrypoint); runs move between stores with
`anga-python export|import`, which preserves every digest. See
[distribution.md](distribution.md) and [portable.md](portable.md).

## Verification and limits

The local suite verifies both engines against real PostgreSQL 19 stores:
rumor and receipt runs advanced through tick 10; balances; automatic beliefs,
emotion and relationship history; memory retirement at tick 8; checkpoint
digests and snapshots at ticks 0, 5, 7, 8 and 10; stream ordering, pagination
and tail; concurrent advances; fork at tick 5, its prefix stream and final
digest equality with the uninterrupted parent; branch-changing forks in both
directions (including idempotency, conflicts and unknown-branch rejection);
the non-spatial `escrow-relay` scenario on both branches with Ada's automatic
reply, retirement and balances; participant `say`/`transfer` commands
(idempotency, validation/rejection, snapshot/stream mutations and digest
updates); `harbor-works` wages, rent/lease, property sale, market price/trade,
hire/fire branches, memory texts and conservation; slot claim/release
conflicts, idempotency, checkpoint rewrites, command gating (`403` without
matching controller) and fork restore; interventions (multiple events,
idempotency/conflicts, event provenance, baseline immutability, inherited
provenance and fork digest equality); benchmark eligibility (`409` for
intervention runs) and the paired benchmark runner (fresh parity + exclusion
report); the `quay-days` world (initial state, clock, need/depart/arrive
events, both endings, scripted moves deferred by needs, fork digest equality,
branch-changing fork convergence, move interventions and their rejections,
and the shared validation fixture); `footbridge` obstacles, paths and need
memories ([world-paths.md](world-paths.md)); explicit current checkpoint; and
persistence across engine restarts.
Responses and snapshots are compared canonically between Python and Rust.

Limits: scenario files must stay under `packages/scenarios/` and use the
shared event vocabulary; the stream is also available over WebSocket
([websocket.md](websocket.md)), woken by PostgreSQL LISTEN/NOTIFY through
one shared listener per engine with a 5 s safety poll
([stream-notify.md](stream-notify.md)); branch-changing forks preserve parent state and only switch
future events (earlier branch events are not replayed); participant commands
are point-in-time messages/transfers gated while a slot is actively
controlled (a vacant slot returns to baseline/evaluator access, while the BFF
revokes released runs); the economy covers deterministic wages, rent and a
one-good price/trade ledger without inventory, supply/demand curves or loans
between arbitrary agents; interventions inject up to 20 events per fork and
benchmark eligibility is enforced by the engine endpoint plus the standalone
runner (no hosted benchmark service); checkpoints capture state at committed
ticks (manual API changes can be re-captured with
`POST /runs/{run_id}/checkpoints`); policy effects are inspectable through
state/query endpoints rather than expanded individually inside stream event
payloads; the world is a tile grid with straight X-then-Y movement unless it
declares obstacles (then shortest paths), two needs and scripted/scheduled
goals; only worlds with `need_memories` turn need episodes into perceptions
and memories, and no derived world event feeds dialogue directly; and a
model can only write replies ([models.md](models.md)), not policies.
