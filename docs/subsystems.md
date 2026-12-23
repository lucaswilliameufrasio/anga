# Society subsystems · Phase 16 foundation

A **subsystem** is a pure, integer-only module that adds one area of social
life (education, residency, and later family, health, elections, religion,
culture…) to the runtime. The core engine owns every database write: it calls
the subsystem hooks with JSON values and a read-only context, then validates
and applies what the hook returns inside the tick transaction. Both engines
implement every subsystem with identical behaviour; shared fixtures prove it.

Reference implementations: `education` (skills, lessons, practice,
forgetting) and `residency` (arrivals/departures through the central
activity status). Reference scenario:
[`evening-school`](../packages/scenarios/evening-school.json).

| Piece | Python | Rust |
| --- | --- | --- |
| Contract, helpers | `engines/python/src/anga_python/subsystems/__init__.py` | `engines/rust/src/subsystems/mod.rs` |
| Registry (one line each) | `subsystems/registry.py` (`NAMES`) | `register!` block in `subsystems/mod.rs` |
| Pseudo-random helper | `subsystems/rng.py` | `subsystems/rng.rs` |
| Subsystem modules | `subsystems/<name>.py` (`SUBSYSTEM = …`) | `subsystems/<name>.rs` (`impl Subsystem`) |
| Core glue (DB, effects) | `anga_python/subsystem_runtime.py` | `src/subsystem_runtime.rs` |
| Schema | `database/subsystems.sql` (idempotent, loaded by `local.py`) | same |

## Scenario declaration

```json
"agents": [{"id": "lia", "name": "Lia", "balance": 300, "active": false}],
"subsystems": {"education": {"topics": ["letters"]}, "residency": {}},
"events": [{"tick": 3, "id": "lesson_1", "kind": "education.lesson", "teacher": "noemi", "learners": ["rosa"], "topic": "letters"}]
```

- `subsystems` is optional. Each key must be a registered name and each value
  must pass that subsystem's `validate_config`; otherwise `POST /runs` (and
  scenario loading) returns `422`. A scenario without `subsystems` behaves and
  digests exactly as before.
- `agents[].active` is optional (`true`/`false`; anything else `422`).
  `false` pre-declares a resident who starts **inactive** (for arrivals or
  births). Population is therefore bounded by the scenario agent list.
- Scripted kinds are namespaced `"<subsystem>.<kind>"` and accepted in
  `events`, `branches` and interventions. The core checks the generic fields
  (`id`, `tick`, `kind`, `visible_to`), then the subsystem's `event_kinds`
  and `validate_event`. A namespaced event requires the subsystem to be
  declared (`422`). Unknown non-namespaced kinds stay `422`.

## Hook contract

All values are JSON (`dict`/`serde_json::Value`); numbers are integers
(use permille `0..1000` for fractions). Hooks never touch the database, the
clock or global state, never use floats and never mutate their inputs.

| Hook | When | Returns | Failure |
| --- | --- | --- | --- |
| `validate_config(config, info)` | run creation, scenario load | normalized config (stored nowhere; recomputed each call, so it must be deterministic) | `SubsystemError` → `422` |
| `initial_state(config, info)` | run creation, for enabled subsystems | state object | `SubsystemError` → `422` |
| `validate_event(kind, event, config, info)` | creation / intervention validation | nothing | `SubsystemError` → `422` |
| `apply_event(state, config, kind, event, ctx)` | the event's tick, in scripted order | `Outcome` | `SubsystemError` → `409`, tick rolled back |
| `step(state, config, ctx)` | every tick, after the world step | `Outcome` (default: unchanged) | `SubsystemError` → `409`, tick rolled back |

`kind` is the short kind (without `<name>.`). `info` (`ScenarioInfo`) holds
`agents` (sorted IDs, including inactive ones), `ticks_per_day`, `seed`,
`last_tick`, `has_world` and `known(id)`.

`ctx` (`Context`) is read-only:

- `tick`, `ticks_per_day`, `seed`;
- `agents`: every resident sorted by ID as `AgentView {agent_id, balance,
  active}` (balances as of the moment of the call); `agent(id)`,
  `is_active(id)`;
- `events`: payloads already recorded at this tick, in order (scripted,
  rent, wage, world and earlier derived events);
- `others`: states of the *other enabled* subsystems (by name);
- `world`: the world state without clock, or `null`;
- `draw(key, bound)` / `chance(key, permille)`: the shared pseudo-random
  helper bound to the run seed and tick.

`Outcome {state, events, effects}`:

- `state`: the full next state (an object; anything else `503`). It is
  stored even when unchanged.
- `events`: derived events, each `{id, tick, kind, ...}` with `tick == ctx.tick`,
  `kind` starting with `"<name>."`, a valid ID (`1..128` printable ASCII) not
  used in the run (`409`), optional `visible_to` of known residents. They are
  recorded in `run_events` and the stream and **create no perceptions**; use
  `perception` effects for that.
- `effects`: applied in order, see below.

Malformed outcomes (bad schema, unknown effect type, bad event shape) are a
subsystem bug: `503`. Conflicts with run state (unknown agent, duplicate ID,
missing evidence, insufficient funds, same-tick row, activity already in that
status) are `409`. Either way the whole tick rolls back: nothing is written,
the run stays at the previous tick and no checkpoint is created.

### Generic effects

| `type` | Fields (all required unless marked) | Applied through |
| --- | --- | --- |
| `perception` | `agent`, `event_id`, `source` (`direct`/`reported`/`inferred`), `speaker?` (ID or null), `text?` | `perceptions` insert (duplicate agent+event `409`) |
| `memory` | `agent`, `memory_id`, `kind` (`episodic`, `semantic`, `social`, `procedural`, `emotional`, `reflective`, `prospective`, `working`), `text`, `source`, `evidence` (1..100 unique event IDs the agent perceived, else `409`), `importance` and `affect` (`0..1000`), `pinned` (bool) | runtime memory creation (embedding included); duplicate `memory_id` `409` |
| `transfer` | `from`, `to` (different), `amount` (`1..1e9`) | balance transfer (`409` if insufficient) |
| `belief` | `agent`, `subject`, `predicate`, `value` (IDs), `confidence` (`0..1000`), `evidence_memory_id`, `settles_memory_id?` (memories the agent owns) | belief revision; same subject+predicate at this tick `409` |
| `relationship` | `agent`, `target` (different), `trust`, `affection`, `attraction` (deltas `-1000..1000`), `evidence_memory_id` | relationship update; same pair at this tick `409` |
| `emotion` | `agent`, `appraisal` (`repayment`, `default`, `betrayal`, `gift`, `insult`, `apology`), `intensity` (`0..1000`), `source_memory_id` | emotion appraisal; second emotion for the agent at this tick `409` |
| `activity` | `agent`, `active` (bool) | central activity status (same status `409`) |

Permille values are divided by 1000 for the existing float columns, exactly
as the core does. Every agent in an effect must be a scenario resident.

Is this enough for the planned subsystems? Yes, with these mappings:

- **Death / departure**: `activity false` (plus `transfer` of the estate to
  heirs, memories and an `emotion` such as `default`/`betrayal` for grief —
  only the six appraisals above exist; add a new appraisal in both engines
  first if grief needs its own decay).
- **Birth / arrival**: `activity true` on a resident pre-declared with
  `"active": false`. There is no way to create residents at runtime.
- **Health, disasters**: subsystem state (health points per resident),
  `transfer` for costs, `activity false` for death, memories/emotions.
- **Elections, reputation, religion, culture**: state for votes/scores,
  `belief` for opinions, `relationship` deltas, memories and perceptions.

### Activity status

Status lives in `run_agent_status(run_id, agent_id, active, since_tick)`;
only non-default rows exist (default is active), so runs without inactive
residents keep their digests. An inactive resident:

- gets no perceptions of core or subsystem events (and therefore no
  automatic replies);
- cannot send or receive participant commands, nor have a slot claimed
  (`409`);
- is frozen in the world step (no needs decay, no movement);
- is skipped by automatic rents and wages (as owner, tenant, employer or
  employee);
- on deactivation, their active jobs end with `ended_tick = max(started_tick,
  tick)` and their slot is vacated. If deactivation happens in the event
  phase, that tick's rents and wages involving them are skipped; in the step
  phase they were already settled;
- keeps their balance (a subsystem moves it with `transfer`) and memories.

Scripted core events that name an inactive resident are not rejected; avoid
them in scenarios. Run views add `inactive_agents` (sorted IDs) and snapshots
add `agent_status: [{agent_id, active, since_tick}]`, each only when at least
one status row exists.

### Tick order

1. Scripted and intervention events in order. A namespaced event calls
   `apply_event`: the core first gives a `direct` perception (with the
   event's `text`, if any) to each active resident in `visible_to` (default:
   all residents), records the event, then applies the outcome.
2. Automatic rents, then wages.
3. World step (world scenarios).
4. `step` of every enabled subsystem in name order. All of them see the
   subsystem states and event list captured at the start of this phase.
5. Memory maintenance, stream entry, checkpoint and digest.

### Deterministic pseudo-random helper

`draw(seed, tick, key, bound)` = first 8 bytes of
`SHA-256("{seed}:{tick}:{key}")` read as an unsigned big-endian integer,
modulo `bound` (`1..1_000_000_000`, otherwise an error). `chance(seed, tick,
key, permille)` is `draw(seed, tick, key, 1000) < permille`. Build keys from
the subsystem name, the event ID and the resident ID (for example
`education:<event_id>:<learner>`) so draws never collide. The fixture
[`packages/fixtures/subsystem-rng.json`](../packages/fixtures/subsystem-rng.json)
is checked by both engines.

## Persistence, snapshots and forks

- `run_subsystems(run_id, subsystem, state jsonb)`: one row per enabled
  subsystem; `run_subsystem_settings(run_id, disabled jsonb)` exists iff the
  scenario declares subsystems.
- Snapshots add `subsystems: {<name>: state}` only when the run has subsystem
  states (and `agent_status`, see above). Digests of other scenarios are
  unchanged.
- Forks and interventions inherit the disabled set from the parent and
  restore states and activity from the checkpoint. Everything survives an
  engine restart.
- Participant (BFF) snapshots drop `subsystems`, like other evaluator-only
  data.

## Disabled control

`POST /runs` accepts optional `disabled_subsystems` (array of declared names,
no duplicates, at most 64; otherwise `422`). For a disabled subsystem there is
no state row, no `step`, no derived events, and its scripted events are
skipped without being recorded (nothing else changes). The run view shows
`disabled_subsystems` (sorted, possibly empty) for every run whose scenario
declares subsystems. The set is part of idempotent creation: the same
`run_id` with a different set returns `409`. Forks inherit it.
`scripts/benchmark_pairs.py` accepts `SCENARIO:BRANCH[:a,b]`, for example
`evening-school:weekly:education`.

## Lab panel

The Lab renders a "Subsistemas da sociedade" card for any run whose scenario
declares subsystems (`apps/web/src/lib/components/SubsystemPanel.svelte`):
enabled/disabled chip per subsystem, sections and the last six namespaced
events up to the selected tick, and inactive residents. Without a presenter
the state is rendered generically (scalars in a summary section, arrays of
objects as one section each with a row per item) and events as
`key: value` lines. A presenter file
`apps/web/src/lib/subsystems/presenters/<name>.ts` (default export
`SubsystemPresenter {name, titleKey?, descriptionKey?, sections?,
eventLine?}`) is discovered automatically. The new-run dialog lists the
scenario's subsystems as toggles to create a disabled control.

## Add a subsystem — checklist

Replace `<name>` with a lowercase identifier (`[a-z][a-z0-9_]*`). Keep all
logic in new files; shared files get one line each.

1. **Design** the config (with defaults and integer bounds), the state
   (sorted lists, integers only), scripted kinds and their fields, derived
   kinds, and which generic effects each hook returns. Pick effect IDs that
   cannot collide: `<event_id>_<agent>` for memories, `<name>_<what>_<tick>`
   for step events.
2. **Python module** `engines/python/src/anga_python/subsystems/<name>.py`:
   subclass `Subsystem`, set `name` and `event_kinds`, implement the hooks
   (raise `SubsystemError` for invalid input), end with
   `SUBSYSTEM = <Class>()`. Add `"<name>",` to `NAMES` in `registry.py`
   (keep it sorted).
3. **Rust module** `engines/rust/src/subsystems/<name>.rs`: `pub struct
   <Class>;` plus `impl Subsystem for <Class>` mirroring Python line by line
   (same validation order, same integer arithmetic, `BTreeMap`/sorted output).
   Add `<name> => <name>::<Class>,` to the `register!` block in
   `subsystems/mod.rs` (sorted). JSON object key order does not matter;
   array order does.
4. **Shared fixture** `packages/fixtures/subsystems/<name>.json` (copy
   `residency.json` for the shape): `scenario`, `config`, `config_cases`
   (`set`/`remove`/`replace` with `valid`), `event_cases`, and `traces`
   (`state` or `null` for the initial state, `ctx`, optional `event`).
   Fill expectations from Python with
   `uv run --project engines/python scripts/subsystem_fixture.py packages/fixtures/subsystems/<name>.json`,
   review the diff, then `cargo test --locked --manifest-path engines/rust/Cargo.toml`
   must pass (the Rust test iterates the registry and requires the file).
   Use `--check` to verify without rewriting.
5. **Scenario** `packages/scenarios/<id>.json` with `subsystems`, any
   `"active": false` residents and two comparable branches.
6. **Integration check** `engines/python/subsystem_checks/<name>.py` with
   `verify(url) -> dict` (run the scenario through `client.py` helpers,
   assert outcomes, return payloads compared across engines),
   `persisted(url) -> dict` (re-read after the restart check) and optionally
   `verify_pairs(python_url, rust_url)`. It is discovered automatically; do
   not edit `local.py`. Cover enabled vs disabled, a fork digest, an
   intervention with a namespaced event and one conflict that rolls back.
7. **Web**: add the scenario to `apps/web/src/lib/data/scenarios.ts`
   (`subsystems: ['<name>', …]`), optional presenter
   `apps/web/src/lib/subsystems/presenters/<name>.ts`, and PT-BR + EN keys in
   `apps/web/src/lib/i18n.ts` (at least `subsystem<Name>Title`, or
   `subsystem_<name>_title` for the generic panel). E2E scenario counts use
   `SCENARIO_IDS.length`, so they need no edit.
8. **Benchmark**: add pairs to `DEFAULT_PAIRS` in `scripts/benchmark_pairs.py`
   if the scenario should be part of the default comparison.
9. **Docs**: describe the subsystem in its own section or file and link it
   here.
10. **Verify**: `make backend-check` (fixtures, parity, restart), `make
    web-check`, and `flock /tmp/opencode/anga-ports.lock make web-e2e`.

## Reference: `education`

Config: `topics` (1..16 unique IDs, required), `skills` (`agent`, `topic`,
`level 0..1000`), `rate` (default 25, `1..100`), `practice_bonus` (5,
`0..50`), `practice_cap` (4, `0..20`), `max_gain` (150, `1..1000`),
`attention` (1000 permille), `forget_every` (24 ticks, `1..10000`),
`forget_amount` (20, `0..1000`). State: `lessons` and `skills` (`agent`,
`topic`, `level`, `practice`, `last_tick`, sorted by agent then topic).

- `education.lesson` (`teacher`, `learners` 1..16 unique, `topic`,
  `fee 0..1e6` optional): an inactive teacher teaches nobody; inactive
  learners are skipped. For each active learner `gap = teacher − learner`;
  if `gap > 0`, `gain = min(max(gap × (rate + min(practice, cap) ×
  practice_bonus) ÷ 100, 1), max_gain, gap)`, halved when
  `chance("education:<event_id>:<learner>", attention)` fails. Effects:
  teacher episodic memory, per learner `transfer` of the fee, a procedural
  memory and a relationship toward the teacher (trust +50, affection +30).
  Derived `education.progress` (`<event_id>_progress`).
- `education.practice` (`agent`, `topic`): `practice + 1` and a memory
  (ignored for inactive residents).
- `step`: each active resident with `level > 0` loses `forget_amount` every
  `forget_every` idle ticks since `last_tick`; emits `education.forgot`.

`residency` has an empty config, `residency.arrive {agent}` (activity true,
perception, memory; `409` if already active) and `residency.depart {agent,
heir?}` (whole balance to an active heir, then activity false).

In `evening-school` (Noemi teaches Rosa, Davi and newcomer Lia, who arrives
at tick 9), the `weekly` branch keeps lessons going (6 lessons) while
`lapsed` closes the school at tick 15 (3 lessons) and lets skills fade; with
`education` disabled both branches run the same economy and arrivals with no
skill state.
