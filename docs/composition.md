# Same-tick composition, society effects and partial transfers · Phase 16

Shared rules that let several subsystems (and core events) act on the same
residents in one tick without leaving a run stuck. Both engines implement
them identically; the contract tables are in [subsystems.md](subsystems.md).

| Piece | Python | Rust |
| --- | --- | --- |
| Composition | `anga_python/cognition_merge.py` | `src/cognition_merge.rs` |
| Society view, economic effects | `anga_python/society_effects.py` | `src/society_effects.rs` |
| Schema | `database/subsystems.sql` (`cognition_merges`, `run_loan_closures`, appraisal check) | same |
| Test-only `probe` subsystem | `subsystems/probe.py` | `subsystems/probe.rs` |
| Integration check | `engines/python/subsystem_checks/composition.py` on `packages/scenarios/subsystem-probe.json` | same run, compared |

## Same-tick composition

The runtime helpers behind belief revision, relationship updates and emotion
appraisal store one row per key and tick. A second write for the same key in
the same tick — a subsystem effect after a core event, a core event after a
subsystem effect, two subsystems, an event outcome and a step, or two core
events — composes in **application order** (scripted events in order, rents,
wages, world step, subsystem steps in name order, effects in outcome order):

| Row (key) | Composition | Row afterwards |
| --- | --- | --- |
| emotion (agent, tick) | the new appraisal starts from the same-tick valence/arousal (no decay) with the usual trait modulation and clamping (`valence ∈ [-1,1]`, `arousal ∈ [0,1]`) | latest `appraisal`, `intensity`, `source_memory_id`; composed valence/arousal |
| relationship (agent, target, tick) | deltas are added to the same-tick values (`trust`, `affection ∈ [-1,1]`, `attraction ∈ [0,1]`); the stored deltas become the accumulated deltas, clamped to `[-1,1]` | latest `evidence_memory_id` |
| belief (agent, subject, predicate, tick) | the later write replaces `value`, `confidence` and `evidence_memory_id`; `settles_memory_id` keeps the earlier one unless the later write settles another memory (both memories stay unpinned) | same validity interval as before |

All values are rounded to six decimals like the original helpers. Every
superseded contribution is recorded in `cognition_merges(run_id, ordinal,
tick, target, agent_id, subject_id, predicate, replaced)`, where `replaced`
holds the superseded row fields (`target` is `emotion`, `relationship` or
`belief`; `subject_id` is the relationship target or belief subject).
Snapshots add `cognition_merges` (ordered by `ordinal`) only when rows exist,
forks restore it and continue the ordinal, and queries
(`beliefs/query`, `relationships/query`, `emotions/query`) read the composed
row. Settling an already settled memory keeps the first unpin.

Decisions:

- Core events compose too. Before Phase 16 a second same-tick write failed
  inside the database (an internal error that left the run stuck), so no
  existing scenario produced one: every existing digest is unchanged.
- The `beliefs/revise`, `relationships/update` and `emotions/appraise`
  endpoints keep their own idempotent-or-`409` rules: composition applies to
  tick processing only.
- Composition is not order-free: emotion clamping and belief replacement
  depend on order, which is deterministic and identical in both engines.

## Society view in the context

`Context` adds three read-only lists (as of the start of the call; in the
step phase, as of the start of that phase), sorted by ID, integers and IDs
only (property `title` is text):

- `jobs`: every job, `{job_id, employer_id, employee_id, wage, pay_every,
  started_tick, ended_tick|null, status: "active"|"ended"}`;
- `properties`: `{property_id, title, owner_id, tenant_id|null, rent,
  rent_every, rent_started_tick}`;
- `loans`: **open** loans, `{loan_id, lender_id, borrower_id, amount,
  due_tick, lent_tick, overdue}`.

A loan is the scripted `lend` event (loan ID = event ID); there is no loan
table. It is open from its tick while no `repay` event for it was recorded
and no subsystem closed it; `overdue` says whether an `overdue` event for it
was recorded.

## Property and loan effects

| `type` | Fields | Behaviour |
| --- | --- | --- |
| `property_owner` | `property_id`, `owner` | new owner (unknown property or agent `409`); same owner is a no-op; if the new owner was the tenant, the tenant is cleared |
| `property_tenant` | `property_id`, `tenant` (ID or `null`) | sets the tenant with `rent_started_tick = tick`, or clears it; same tenant is a no-op; tenant = owner or unknown property `409` |
| `loan_close` | `loan_id`, `status` (`settled`/`cancelled`) | records the closure in `run_loan_closures` with the tick and subsystem; never lent (or not yet) `409`; already repaid or closed is a no-op (the first closure wins) |

`loan_close` moves no money: an estate that settles a debt emits a
`transfer` (usually `up_to`) to the lender first and then `loan_close
settled`, or `loan_close cancelled` to write it off. A scripted `repay` or
`overdue` whose loan is closed is still recorded and perceived but has no
other effect (no transfer, memory, belief, emotion or relationship), so a
repay that the borrower could no longer pay does not get the run stuck.
Snapshots add `loan_closures: [{loan_id, status, tick, subsystem}]` only when
present.

Rent and wages remain core behaviour: a tenant set by `property_tenant`
pays rent on the usual schedule counted from this tick (set in the event
phase, the first rent is due at this same tick, after the scripted events),
and an automatic rent or
wage the payer cannot afford is handled as below.

## Missed automatic payments

In a scenario that declares at least one subsystem (a non-empty
`subsystems` object; disabling all of them does not change this), an
automatic `rent` or `wage` whose payer has less than the amount when it is
due no longer fails the tick. The core records a `payment_missed` event
instead, at the same place in the tick order:

```json
{"id": "rent_loft_3_missed", "kind": "payment_missed", "tick": 3,
 "payment": "rent", "property_id": "loft", "from": "tito", "to": "olga",
 "amount": 20, "available": 5, "visible_to": ["tito", "olga"]}
```

(`job_id` instead of `property_id` for wages; the ID is the payment's ID
plus `_missed`.) Nothing moves and no debt or loan is created: the next due
payment is attempted normally. Payer and payee (when active) get a `direct`
perception and an episodic memory citing the event — `I could not pay olga
20 units rent for loft; I had only 5.` (importance 0.8, affect 0.4) and
`tito could not pay me 20 units rent for loft.` (0.7, 0.3); wages read
`… 10 units of wages (deck)`. Later subsystem steps see the event in
`ctx.events`, so a subsystem can react to it (a grudge, an eviction).
Scenarios without subsystems keep the previous behaviour (`409`, tick rolled
back) and their digests. Implemented in `anga_python/missed_payments.py` and
`src/missed_payments.rs`; covered by
`engines/python/subsystem_checks/missed_payments.py` on
`packages/scenarios/missed-payments.json` (both branches, fork, an
intervention that funds the tenant, restart, parity).

## Transfers and stale balances

`ctx.agents` balances are captured when the hook is called, so within one
outcome (effects apply in order) and between subsystems in the step phase a
subsystem may see more money than the payer has when its effect is applied.
A plain `transfer` the payer cannot afford is a genuine conflict (`409`, tick
rolled back). The rule for subsystems:

- use `up_to: true` whenever the amount is a "pay what you can" (estates,
  fines, fees, taxes) or the payer may have been touched earlier in the same
  tick. It moves `min(amount, current balance)`, possibly `0`, and never
  fails for lack of funds;
- add `event_id` to get a report: the core records a derived event
  `{id, tick, kind: "<name>.transfer", from, to, requested, amount}` (the
  moved amount). Like other derived events it creates no perceptions; its ID
  must be unused (`409`). Later hooks in the event phase see it in
  `ctx.events`; the subsystem itself sees the new balances next tick;
- keep plain transfers for amounts that are guaranteed (for example a fee
  the subsystem checked against a balance nobody else touches).

Balances stay conserved: every transfer debits and credits the same amount.

## Errors

Unchanged from [subsystems.md](subsystems.md): malformed effects (missing or
extra fields, wrong types, `up_to` not a boolean, unknown `status`) are
`503`; conflicts with run state (unknown agent or property, insufficient
funds without `up_to`, duplicate IDs, unknown loan, tenant = owner) are
`409`; both roll the whole tick back.

## Test-only `probe` subsystem

`probe` is not registered. `find("probe")` resolves it only when the engine
runs with `ANGA_TEST_SUBSYSTEMS=1`, which `local.py --test` sets; elsewhere
the `subsystem-probe` scenario is rejected with `422`. `probe.apply` returns
the event's `effects`/`events` verbatim (optional `capture` stores the
context view in the state, `fail` raises, `state` overrides the next state),
and `config.steps[]` does the same in the step phase. The check covers
subsystem-after-core (tick 2), education + probe event + probe step on one
pair (tick 3), core-after-subsystem for all three rows (tick 5), fork and
restart digests, Python/Rust parity, the estate branch (`up_to` transfers,
`loan_close`, owner/tenant, departure, then a scripted repay of the closed
loan), `grief` as an effect and over HTTP, rollback for real conflicts and
`503` for an unknown effect type, a non-object state, a foreign derived kind
and a non-boolean `up_to`.
