# Society subsystem: `disasters` · Phase 16

Storms, floods and fires drawn deterministically from the run seed, with
damage to property and money, warnings by a lookout, shelter and mutual aid.
Pure and integer-only, identical in both engines. Works on its own (its
scenario declares no other subsystem).

| Piece | Path |
| --- | --- |
| Python | `engines/python/src/anga_python/subsystems/disasters.py` |
| Rust | `engines/rust/src/subsystems/disasters.rs` |
| Shared fixture | `packages/fixtures/subsystems/disasters.json` (29 config, 13 event, 11 trace cases) |
| Scenario | `packages/scenarios/storm-season.json` (`alone` / `neighbours`) |
| Integration check | `engines/python/subsystem_checks/disasters.py` |
| Lab presenter | `apps/web/src/lib/subsystems/presenters/disasters.ts` |
| E2E journey | `apps/web/e2e/health-disasters.spec.ts` |

## Config

| Key | Default | Meaning |
| --- | --- | --- |
| `builder` | required | resident who is paid for repairs |
| `hazards` | required, 1..3 | `{kind: storm|flood|fire, chance 0..1000, cost 1..1e6, zones? (1..16 IDs, default all), warning 0..24 (default 0), from_tick ≥ 1 (default 1)}`, unique kinds |
| `sites` | required, 1..64 | `{property_id, zone}`: properties exposed to hazards (unknown properties are skipped at run time) |
| `lookout` | `null` | resident who foresees hazards with `warning > 0` |
| `warn_to` | `[]` | residents the lookout warns (needs a lookout, must not contain it) |
| `shelter` | `null` | property where warned residents take shelter |
| `aid_amount` | 0 | automatic aid per unaffected neighbour after a strike (0 = off) |
| `aid_min_balance` | 0 | minimum balance to send automatic aid |
| `repair_per_tick` | 50 | condition points recovered per tick |

State: `sites` (`condition 0..1000`, `damage_total`), `strikes`
(`{hazard, tick, severity, warned, sites}`), `warnings`
(`{hazard, tick, issued}`) and `aid_given` (amount requested, not moved).

## Draws

A hazard strikes at tick `t` when `chance(seed, t, "disasters:<kind>",
chance)` and `t ≥ from_tick`; severity is `1 + draw(seed, t,
"disasters:<kind>:severity", 3)`; a fire burns one site drawn with
`disasters:<event>:site`. Because the draw depends only on seed and tick, a
lookout can compute it `warning` ticks ahead, and forks and restarts replay
the same disasters.

## Step (every tick)

1. Repairs: every site gains `repair_per_tick` condition.
2. Warnings: if the lookout is active and a hazard with `warning = L` will
   strike at `tick + L`, derived `disasters.warning`
   (`disasters_warning_<kind>_<target>`): the lookout perceives it
   `direct`, the active `warn_to` residents `reported` with the lookout as
   speaker; each gets a `prospective` memory. Nobody else learns of it.
3. Strikes, in kind order (see below).

`disasters.strike {hazard, severity?}` forces a strike at the event tick
(severity drawn with `disasters:<event_id>:severity` when absent; derived ID
`<event_id>_damage`). `disasters.aid {from, to, amount 1..1e6}` is scripted
mutual aid: `up_to` transfer (report `<event_id>_transfer`), memories,
receiver → giver relationship (trust +80, affection +60) and a `gift`
emotion; both must be in `visible_to`.

## A strike

- Damaged sites: storms and floods hit every site in their zones, fires one.
  Each loses `250 × severity` condition and costs `cost × severity`, halved
  when a warning for this hazard and tick exists.
- Derived `disasters.struck` (`disasters_<kind>_<tick>`), perceived by every
  active resident.
- Owners pay the builder with `up_to` transfers (report
  `<base>_repair_<property>`), so a poor owner pays what they have and the
  tick never fails. Owners and tenants get an episodic memory and, when not
  warned, a `grief` emotion (150 / 100 × severity). The builder remembers
  being called.
- Shelter: when warned, the lookout and warned residents remember sheltering
  at the shelter property and gain trust (+60) and affection (+40) toward its
  owner.
- Automatic aid (`aid_amount > 0`): every active resident not affected and
  with at least `aid_min_balance` sends `aid_amount` (`up_to`, report
  `<base>_aid_<giver>`) to the neediest affected resident (lowest balance,
  then ID), with memories, relationship and a `gift` emotion. A same-tick
  `grief` and `gift` compose (see [composition.md](composition.md)).

## `storm-season`

Seed 173: Vito the lookout foresees a storm at tick 6 (severity 2, warned at
tick 4); an unannounced flood (severity 3) hits the shore at tick 8; another
foreseen storm comes at tick 24. Rui (fisher, hut on the shore) employs Ceci,
who rents a room from Naza; João is the carpenter.

| Branch | Ending | Why |
| --- | --- | --- |
| `alone` | Rui's flood repairs (120) take his last 40; Ceci's wages at ticks 13, 17 and 21 are recorded as `payment_missed` | repairs empty the employer; the core records the missed wage instead of failing the tick |
| `neighbours` | Vito (40) and João (30) help Rui at tick 9; every wage is paid and Ceci ends with 52 instead of 7 | mutual aid refills the employer |
| `neighbours` with `disasters` disabled | no strike, no repairs, aid events skipped, all rents and wages paid | control |

The check also covers warning provenance, halved repairs when warned,
shelter relationships, grief composed with aid, money conservation, a fork
and a branch-changing fork, a forced fire intervention, six `422` events, a
`409` rollback and restart persistence.
