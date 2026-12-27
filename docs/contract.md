# Engine boundary v1 · Phases 1–10 and 13–16 (replay, memory, cognition, appraisal, runtime, models, profiles, auto replies, WebSocket, society, paired runs, subsystems)

## Implemented subset

Local, non-browser clients POST JSON as `application/json` with a 64 KiB limit.
Reject an `Origin` header or another media type with `403`, oversized bodies
with `413`, malformed JSON or invalid fields with `422`, a body `run_id` that
does not match the path with `409`, and database unavailability with `503`.

### Phase 1: recorded decision replay

`POST /runs/{run_id}/decisions` accepts the `Decision` request object; the
response is the stored response object, not the enclosing exchange. Only two
trusted recordings are loaded: `r1` (rumor) and `r2` (receipt), tick 10,
Carlos. They are read independently of the evaluation oracle. Request equality
is structural, ignoring JSON key order and preserving array order. Missing
keys return `404`; a changed input or conflicting route returns `409`. The
primary key serializes concurrent writes.

### Phase 2: owner-scoped memory primitives

All IDs are 1..128 printable ASCII characters, ticks are integers in
`1..2147483647`, and texts are 1..10000 UTF-8 code points unless stated.
`version` must be `1`; unknown fields, duplicate JSON keys, non-finite numbers,
wrong types and out-of-range values return `422`.

- `POST /runs/{run_id}/perceptions` records an observation owned by an agent:
  `{version,run_id,agent_id,event_id,tick,source,speaker,text}` where `source`
  is `direct`, `reported` or `inferred`, and `speaker`/`text` may be omitted or
  null. It is idempotent for identical fields; changed fields for the same key
  return `409`. In live server mode only the coordinator may write perceptions.
- `POST /runs/{run_id}/memories` creates a memory:
  `{version,run_id,memory_id,agent_id,kind,text,source,evidence,importance,affect,created_tick,pinned}`.
  `kind` is one of `episodic`, `semantic`, `social`, `procedural`, `emotional`,
  `reflective`, `prospective`, `working`; `source` is `direct`, `reported` or
  `inferred`; `evidence` has 1..100 distinct IDs, each registered as a
  perception of the same run and agent (otherwise `409`); `importance` and
  `affect` are finite numbers in `[0,1]`; `pinned` is a boolean. The response
  is the normalized memory view with sorted evidence, null retirement/access
  fields and the run's `embedding_model` (`"local-hash-v1"` by default).
  Identical retries are idempotent; conflicts return `409`. In a run with a
  semantic embedding model any text is accepted; a provider failure is `502`
  and a replay cassette miss `404`, with nothing written.
- `POST /runs/{run_id}/memories/retrieve` requests
  `{version,run_id,agent_id,tick,query,top_k,ticks_per_day,embedding_model}`.
  `top_k` defaults to 5 (1..100), `ticks_per_day` defaults to 1 (1..1000000);
  with `local-hash-v1`, `query` must have at least one ASCII alphanumeric
  token. Optional `embedding_model` (1..300 printable ASCII, default the run's
  model) must name a model registered for the run (`404` otherwise); if any
  active memory of the agent lacks a vector for it the answer is `409`. The response contains `pinned` memory
  views (active pinned commitments, sorted by ID), ranked `memories` with
  `similarity`, `recency` and `score`, the embedding model, requested limits
  and weight values. Only the requested agent's memories are eligible. The
  exact ranking formula and retention rules are in [memory.md](memory.md).
- `POST /runs/{run_id}/memories/maintenance` requests
  `{version,run_id,tick,ticks_per_day}` and returns
  `{version,run_id,tick,ticks_per_day,retired}` with the sorted IDs retired at
  day end (`importance < 0.1`, unpinned, older than five days). Repeating at
  the same tick returns an empty list; historical retrievals before retirement
  still see the memory.

Memory retrieval is read-only; `last_used_tick` is not updated in this phase.

### Semantic embedding models

- `POST /runs` accepts optional
  `embedding: {provider, model, dimension, mode, cassette_id}` with `provider`
  `local-hash-v1` | `openai-compatible` | `ollama`, `dimension` 1..4096 (`32`
  for `local-hash-v1`), `mode` `live` (default) | `record` | `replay`, and
  `cassette_id` null exactly for `live`; otherwise `422`. Absent or null means
  `local-hash-v1`. A creation retry with another model is `409`. Forks inherit
  the run's models. The stored name is `local-hash-v1` or
  `<provider>:<model>:<dimension>`.
- `POST /runs/{run_id}/embeddings/query` takes `{version,run_id}` and returns
  `{version,run_id,embedding_model,models}`; each model has `embedding_model`,
  `provider`, `model`, `dimension`, `mode`, `cassette_id`, `primary`,
  `memories`, `embedded`, `missing` (missing run `404`).
- `POST /runs/{run_id}/embeddings/backfill` takes
  `{version,run_id,embedding,limit}` (`limit` 1..1000, default 64) and returns
  `{version,run_id,embedding_model,embedded,remaining,unembeddable,complete}`.
  A different configuration under an existing model name is `409`; provider
  failure `502`; replay miss `404`.
- Provider floats are quantized as `sign(f)·floor(|f|·10^6 + 0.5)`, clamped to
  ±2^24, in both engines; a tick whose embedding call fails rolls back whole.
  Details in [embeddings.md](embeddings.md).
The [decision exchange](../packages/contracts/example.json) remains the logical
boundary inside either worker, not an instruction to expose private memories
over a public API.

### Phase 3: deterministic cognition primitives

Phase 3 adds four endpoints on top of Phase 2 storage. Full rules, interval
semantics and provenance precedence are in [cognition.md](cognition.md).

- `POST /runs/{run_id}/beliefs/revise` takes
  `{version,run_id,agent_id,subject_id,predicate,value,confidence,evidence_memory_id,tick,settles_memory_id}`.
  `settles_memory_id` may be omitted or null. The evidence memory must exist and
  belong to the agent (`409` otherwise); the settlement memory must also belong
  to the agent. Responses contain `changed`, `reason` (`created`, `revised`,
  `already_held` or `reported_evidence_only`), the resulting `belief` view and
  `settled_memory_id`. A reported evidence memory cannot revise an existing
  active belief or settle a commitment. Direct/inferred revisions close the
  previous belief at `tick` (`valid_until_tick`) and insert a new row; a receipt
  may settle the named pinned memory via `memory_unpins`. Identical retries are
  idempotent; conflicting retries, out-of-order ticks or foreign evidence return
  `409`. Invalid fields return `422`.
- `POST /runs/{run_id}/beliefs/query` takes
  `{version,run_id,agent_id,subject_id,predicate,tick}` and returns
  `{version,run_id,agent_id,subject_id,predicate,tick,belief}` where `belief`
  is the active historical belief view (including `evidence_source`,
  `valid_from_tick`, `valid_until_tick`, `settles_memory_id`) or null.
- `POST /runs/{run_id}/relationships/update` takes
  `{version,run_id,agent_id,target_id,tick,delta,affection_delta,attraction_delta,evidence_memory_id}`.
  `delta`, `affection_delta` and `attraction_delta` are finite in `[-1,1]`;
  `affection_delta`/`attraction_delta` default to 0.0 when omitted. The target
  must differ from the agent; evidence must belong to the agent (`409`). The
  active row closes at `tick`; `trust` and `affection` are clamped to `[-1,1]`
  and `attraction` to `[0,1]`, all rounded half-up to six decimals. The
  response is the new relationship view with `trust`, `affection`,
  `attraction`, all three deltas, evidence and interval ticks. Conflicting or
  out-of-order updates return `409`; identical retries are idempotent.
- `POST /runs/{run_id}/relationships/query` takes
  `{version,run_id,agent_id,target_id,tick}` and returns the active directed
  relationship at that tick or `relationship: null`.
- `POST /runs/{run_id}/memories/reflect` takes
  `{version,run_id,memory_id,agent_id,text,supporting_memory_ids,importance,affect,created_tick}`
  and creates a `reflective` memory whose evidence is the union of the same
  owner's supporting memories. Source precedence is `reported` > `inferred` >
  `direct`, preserving uncertainty. The response contains
  `supporting_memory_ids` and the normalized `memory` view; changed retries or
  foreign/missing supporting memories return `409`.

Settlement is reflected in Phase 2 retrieval and maintenance: a settled memory
is pinned in historical queries before `unpinned_tick` and ranked from that tick
onward.

### Phase 4: personality, emotions and relationship dimensions

Exact formulas, trait modulation, decay, labels, clamping and validation limits
are in [cognition.md](cognition.md).

- `POST /runs/{run_id}/agents/profile` takes
  `{version,run_id,agent_id,tick,openness,conscientiousness,extraversion,agreeableness,neuroticism}`
  with all traits finite in `[0,1]`. Profiles are historical intervals
  (`valid_from_tick`, `valid_until_tick`); identical retries are idempotent,
  conflicts/out-of-order ticks return `409`, invalid traits `422`. Response is
  the profile view.
- `POST /runs/{run_id}/agents/profile/query` takes
  `{version,run_id,agent_id,tick}` and returns `profile` active at that tick or
  null.
- `POST /runs/{run_id}/emotions/appraise` takes
  `{version,run_id,agent_id,tick,appraisal,intensity,source_memory_id,ticks_per_day}`
  where `appraisal` is `repayment`, `default`, `betrayal`, `gift`, `insult`,
  `apology` or `grief` (Phase 16), `intensity` is finite in `[0,1]`, `source_memory_id` must belong to
  the agent (`409`), and `ticks_per_day` defaults to 1. The response contains
  the appraisal event and resulting `valence`, `arousal`, `label` and
  `source_memory_id`; identical retries are idempotent and conflicts/out-of-order
  ticks return `409`.
- `POST /runs/{run_id}/emotions/query` takes `{version,run_id,agent_id,tick}`
  and returns `state: null` or the latest state decayed to `tick`, including
  `valence`, `arousal`, `label`, `last_appraisal_tick`, `last_appraisal` and
  `source_memory_id`.
- `POST /runs/{run_id}/relationships/query` takes
  `{version,run_id,agent_id,target_id,tick}` and returns the active directed
  relationship view at that historical tick or null.

### Phases 5–6: ticks, checkpoints, stream and fork

Exact policy tables, snapshot schema, digest encoding, stream ordering and
fork semantics are in [runtime.md](runtime.md).

- `POST /runs` takes `{version,run_id,scenario,branch}`. Scenarios are loaded
  from validated files under `packages/scenarios/`: `forgotten-debt`
  (`rumor`/`receipt`, last tick 10), the non-spatial `escrow-relay`
  (`settled`/`delayed`, last tick 8) and the non-spatial economy
  `harbor-works` (`steady`/`layoff`, last tick 8, with jobs/properties);
  unknown scenarios/branches return `422`.
  It initializes balances, an empty run at tick `0`, the tick-0 checkpoint and
  initial checkpoint stream entry. Identical retries are idempotent;
  conflicting configuration returns `409`.
- `POST /runs/{run_id}/state` takes `{version,run_id}` and returns the run
  view (`seed`, `ticks_per_day`, `current_tick`, `last_tick`, `completed`,
  `parent_run_id`, `fork_tick`, sorted `agents`). Missing runs return `404`.
- `POST /runs/{run_id}/advance` takes `{version,run_id,until_tick}` and
  processes ticks atomically in order under a run-row lock. `until_tick`
  outside `[current_tick, last_tick]` returns `409`; non-positive values return
  `422`; repeating `until_tick == current_tick` is a no-op.
- `POST /runs/{run_id}/checkpoints/query` takes `{version,run_id,tick}` and
  returns `{version,run_id,tick,state_digest,snapshot}` (missing checkpoint
  `404`). `POST /runs/{run_id}/checkpoints` with `{version,run_id}` rebuilds
  and returns/stores the current-tick checkpoint.
- `POST /runs/{run_id}/stream` takes
  `{version,run_id,after_seq,limit}` (defaults `0`, `100`, limit `1..1000`) and
  returns `{version,run_id,after_seq,next_seq,has_more,entries}` with entries
  `{version,run_id,seq,tick,kind,payload}`. Kinds are `event`, `maintenance`
  and `checkpoint`.
- `POST /runs/{run_id}/fork` takes
  `{version,run_id,fork_run_id,tick,branch?}`; it restores the run from the
  parent checkpoint at `tick`, copies checkpoints and stream entries through
  `tick` (including jobs, properties and active slots), and returns the new
  run view. Optional `branch` switches the target branch for future ticks
  (defaults to the parent branch); a branch-changing fork rewrites the
  fork-tick checkpoint/stream digest for the target branch. A fork of an
  intervention run inherits its `intervention` metadata. Missing checkpoint
  or parent returns `404`; conflicting fork IDs/ticks/branches or same run ID
  return `409`; invalid fields or unknown branch return `422`.
- `POST /runs/{run_id}/commands` accepts
  `{version,run_id,command_id,agent_id,kind,to,text?,amount?}` where `kind` is
  `say` (`text` 1..1000 nonblank code points, no `amount`) or `transfer`
  (`amount` integer `1..1000000000`, no `text`). `agent_id != to`; both agents
  must exist (`404`); the run must be active (`1 <= current_tick < last_tick`,
  otherwise `409`). Retrying the same `command_id` with an identical payload
  is idempotent and returns the original `tick`; conflicting reuse or an
  existing event ID returns `409`. `say` writes a `dialogue` event, stream
  entry, direct speaker memory and reported recipient memory; `transfer`
  updates balances atomically (insufficient balance `409`, no partial state),
  writes a `command`/stream `event` with `visible_to`, and direct memories for
  both agents. Each accepted command rewrites the current-tick checkpoint and
  appends a checkpoint stream entry. Response:
  `{version,run_id,command_id,tick,accepted:true,kind,agent_id,to,event_id}`.

### Phases 13–14: jobs, property, participant slots and interventions

Exact scenario semantics, wage scheduling, snapshot fields and edge cases are
in [runtime.md](runtime.md).

- Scenario files may add `jobs` (`id`, `employer`, `employee`, `wage`,
  `pay_every`, `start_tick`, `end_tick`), `properties` (`id`, `title`,
  `owner`, `rent`, `rent_every`, `rent_started_tick`, `tenant`) and `market`
  (`id`, `price`). Events add `hire`, `fire`, `wage`, `sell_property`,
  `lease`, `rent`, `price` and `trade`. Tick processing applies scenario and
  intervention events first, then automatic rent events
  (`rent_<property_id>_<tick>`), then automatic wage events
  (`wage_<job_id>_<tick>`), then maintenance/checkpoint. Both engines
  validate jobs/properties/market at creation (`422`).
- Scenario files may add `world` (`width`, `height`, `start_minute`, `speed`,
  `needs`, `places`, `residents` with schedules; `ticks_per_day` must divide
  1440). Both engines store it in `run_world`, run the deterministic world
  step after events/rents/wages, emit `need`/`depart`/`arrive` events, accept
  `move` events (`agent`, `place`, `until_tick?`) only in world scenarios and
  add `world` (with `clock`) to snapshots of world runs. Validation follows
  `packages/fixtures/world-validation.json`.
- World obstacles and need memories ([world-paths.md](world-paths.md)):
  `world.obstacles` (at most 256 `{x, y, width?, height?}` rectangles; a
  place on a blocked cell or unreachable from another is `422`) and the
  event `block` (`x`, `y`, `width?`, `height?`; world scenarios only, `422`
  when it covers or cuts off a place, `409` at apply time when combined
  closures would). Movement then follows a 4-neighbour shortest path, ties
  east, west, south, north, pinned by `packages/fixtures/world-paths.json`.
  `world.need_memories: true` adds derived `relief` events
  (`relief_<agent>_<need>_<tick>`: `need`, `place`, `waited_minutes`,
  `value`), resident-only perceptions and memories
  (`need_…_<agent>`, `relief_…_<agent>`) and the appraisals `hardship` and
  `relief` (also accepted by `emotions/appraise`). Snapshots add
  `world.obstacles` and resident `hungry_since`/`tired_since` only when used.
- `POST /runs/{run_id}/slots/claim` and `POST /runs/{run_id}/slots/release`
  take `{version,run_id,agent_id,controller}`. Claim requires a non-completed
  run (tick 0 included), is idempotent for the same controller, fails `409` for another
  controller or a second slot by the same controller, and `404` for unknown
  run/agent. Release requires the active controller (`409` otherwise) and is
  allowed on completed runs. Both append slot events/stream entries,
  rewrite the current checkpoint/digest and return
  `{version,run_id,agent_id,controller,status,tick,event_id?}`.
  `POST /runs/{run_id}/commands` accepts optional `controller`; if the target
  resident has an active slot, a missing/mismatched controller returns `403`
  before mutation (idempotent retries keep returning their original response).
- `POST /runs/{run_id}/interventions` takes
  `{version,run_id,intervention_id,fork_run_id,tick,actor,origin,event|events,branch?}`
  with exactly one of `event` or `events` (1..20 events). It creates a fork
  from the parent checkpoint at `tick`, marks it with
  `intervention: {id,actor,origin,events,event}`, validates every event
  (known kind/agents, ticks in `tick+1..last_tick`, unique new IDs), sorts by
  tick/input order, augments stored events with `actor`/`origin`/
  `intervention_id`/`source: "intervention"`, and never mutates the parent.
  Same `fork_run_id` retries are idempotent, conflicting payloads `409`,
  invalid events/fields `422`.
- `POST /runs/{run_id}/benchmark` (`{version,run_id}`) returns an eligible
  run summary (`eligible`, `excluded_reason`, `final_digest`,
  `total_balance`, `balances`, `event_count`, `stream_entries`, scenario and
  tick metadata) or `409` for intervention runs. `scripts/benchmark_pairs.py`
  runs fresh paired comparisons or explicit pairs and reports intervention
  runs as excluded.
- BFF (server mode): participants may call only `state`,
  `checkpoints/query`, `stream`, `commands`, `slots/claim` and
  `slots/release` for allowed runs; command and slot requests have
  `controller` replaced by the authenticated `sub` and reject another
  `agent_id` with `403`. `POST /api/participant/hand-back`
  `{engine,run_id}` best-effort releases the bound slot and removes the run
  from the participant membership allow-list.

### Phase 15: retry-safe advance, mixed ownership and worker timings

Full rules are in [paired-runs.md](paired-runs.md).

- `POST /runs/{run_id}/advance` also accepts optional `request_id`
  (1..128 printable ASCII) and `expected_tick` (integer ≥ 0; invalid values
  `422`). A stored `request_id` replays the original response (also after
  restart); reuse with another `until_tick`/`expected_tick` is `409`; a
  stale `expected_tick` is `409`. With either field the response adds
  `advance: {request_id, expected_tick, from_tick, until_tick}`; without
  them it is unchanged.
- `POST /runs/{run_id}/ownership` (`{version,run_id}`) returns
  `{version,run_id,tick,residents:[{agent_id,owner,controller,claimed_tick,provider,model,mode}],counts}`
  with `owner` `human` (active slot) > `model` (profile) > `policy`.
- An `expects_reply` message never invokes a model for a human-owned
  responder: the tick records `reply_awaiting` and the next tick records
  `reply_outcome` (`answered` with `answer_id` or `unanswered`), both as
  stream `event` entries and snapshot events.
- `POST /runs/{run_id}/timings` (`{version,run_id}`) returns
  `{version,run_id,engine,unit:"us",ticks:[{tick,duration_us}],summary:{count,total_us,median_us,p95_us,max_us}}`.
  Wall-clock telemetry, excluded from snapshots, digests, stream and parity.
- Missing runs `404`, route/body mismatch `409`, unknown fields `422`.
  The BFF keeps `advance`, `ownership` and `timings` evaluator-only.

### Phase 16: society subsystems (foundation)

Full contract in [subsystems.md](subsystems.md).

- Scenario files may add `subsystems` (`{<registered name>: config}`,
  unknown names or invalid configs `422`) and `agents[].active` (bool,
  default `true`). Events may use namespaced kinds `<subsystem>.<kind>` in
  scenarios, branches and interventions; they require the subsystem to be
  declared (`422`).
- `POST /runs` accepts optional `disabled_subsystems` (declared names, no
  duplicates; `422` otherwise). It is part of idempotent creation (a
  different set for the same `run_id` is `409`) and inherited by forks and
  interventions.
- Run views add `disabled_subsystems` (sorted) when the scenario declares
  subsystems and `inactive_agents` (sorted) when any resident is inactive.
  Snapshots add `subsystems` (`{name: state}`) and `agent_status`
  (`[{agent_id, active, since_tick}]`) only when present, so existing
  digests are unchanged.
- Commands to or from an inactive resident and slot claims for one return
  `409`. A subsystem event or step that conflicts with run state returns
  `409`; a malformed subsystem outcome `503`; both roll the tick back.
- Pure behaviour is pinned by `packages/fixtures/subsystems/<name>.json` and
  `packages/fixtures/subsystem-rng.json`, checked by both engines.
- BFF: participant snapshots omit `subsystems`.
- Same-tick composition ([composition.md](composition.md)): a second belief
  (agent, subject, predicate), relationship (agent, target) or emotion
  (agent) write in the same tick — from subsystem effects or core events, in
  any order — composes instead of failing; superseded contributions appear in
  snapshots as `cognition_merges` (only when present). Subsystem contexts
  add `jobs`, `properties` and open `loans`; effects add
  `property_owner`, `property_tenant`, `loan_close` and `transfer` with
  optional `up_to`/`event_id`. Snapshots add `loan_closures` only when a
  subsystem closed a loan; a scripted `repay`/`overdue` of a closed loan is
  recorded and perceived with no other effect. Existing scenarios keep their
  digests. `database/subsystems.sql` widens the appraisal check for `grief`.
- `family` ([society-family.md](society-family.md)): scripted kinds
  `family.partner {a, b, household?}`, `family.separate {a, b}`,
  `family.birth {child, parents, household?}` (activates a pre-declared
  inactive resident) and `family.death {agent}`; derived `family.death`,
  `family.estate`, `family.shortfall` and `family.transfer`. Event IDs are
  at most 96 characters (`422`); a second birth or death is a `409`.

### Phase 16: civics, reputation and culture

No new endpoints, fields or tables: three registered subsystems on the
foundation above, each with its own fixture and scenario. `civics`
(`harbor-vote`: candidacy, campaign, election with seeded tie-breaks, laws
on a tax rate or fine, `up_to` taxes and fines reported as
`civics.transfer`), `reputation` (`net-rumor`: witnessed facts, tells,
lies, seeded gossip and distortion with `reported` provenance; hearsay never
replaces a direct belief) and `culture` (`lantern-tide`: invented faiths,
gatherings, adoption by exposure, tolerance, lapses). Details in
[society-civics.md](society-civics.md),
[society-reputation.md](society-reputation.md) and
[society-culture.md](society-culture.md).

- Missed payments ([composition.md](composition.md#missed-automatic-payments)):
  in a scenario that declares subsystems, an automatic `rent` or `wage` the
  payer cannot afford is recorded as a `payment_missed` event (`payment`,
  `property_id` or `job_id`, `from`, `to`, `amount`, `available`) with
  perceptions and memories for both parties, instead of a `409`. Nothing
  moves and no debt is created. Scenarios without subsystems still `409`.
- Subsystems `health` ([society-health.md](society-health.md); kinds
  `health.infect|rest|care`, derived `health.exposed|ill|recovered|absence|cared|transfer`)
  and `disasters` ([society-disasters.md](society-disasters.md); kinds
  `disasters.strike|aid`, derived `disasters.warning|struck|transfer`), with
  scenarios `harbor-fever` and `storm-season`.

### Phase 7: model providers, structured responses and cassettes

Exact context schema, prompts, provider config, budgets/retries, schema
validation and cassette rules are in [models.md](models.md).

- `POST /runs/{run_id}/agents/{agent_id}/respond` takes
  `{version,run_id,agent_id,tick,to,subject_id,prompt,provider,model,mode,cassette_id}`
  where `provider` is `local-policy-v1`, `openai-compatible` or `ollama`,
  `model` defaults to `local-policy-v1`, `mode` is `live`, `record` or `replay`,
  and `cassette_id` is required for `record`/`replay` and omitted/null for
  `live`. `prompt` is 1..4000 characters; `tick` is non-negative. The response
  contains `provider`, `model`, `mode`, `cassette_id`, canonical
  `request_digest`, `from_cassette`, the strict structured `response`
  (`action`, `text`, `loan_belief`, `evidence_memory_ids`) and `usage`
  (`input_tokens`, `output_tokens`).
- Validation: unsupported provider/model combinations, mode/cassette
  mismatches and malformed fields return `422`; route/body mismatches and ticks
  beyond `current_tick` return `409`; missing runs/agents/recipients/subjects
  return `404`; replay misses return `404`; stored provider/model mismatches
  return `409`; invalid provider JSON/schema/evidence or exhausted
  timeout/retry calls return `502`.
- `local-policy-v1` is deterministic/offline with zero usage.
  `openai-compatible` and `ollama` use OpenAI chat-completions transports
  (LangChain `ChatOpenAI` in Python, Rig OpenAI chat wire in Rust) with
  temperature `0`, environment-configured base URL/key, timeout, max retries
  and max output tokens. Cassettes are persisted in `model_cassettes` keyed by
  `(cassette_id, request_digest)`; `replay` never calls the provider.

### Phase 8: persisted model profiles and usage audit

Exact fields, validation and counter definitions are in
[models.md](models.md).

- `POST /runs/{run_id}/agents/{agent_id}/model-profile` sets or updates the
  agent's provider/model/mode/cassette profile and returns it with
  `updated_tick`; identical retries are idempotent. The query variant
  `.../model-profile/query` returns `profile` or null. Missing run/agent
  `404`; config errors `422`; route/body mismatch `409`.
- `POST /runs/{run_id}/agents/{agent_id}/reply` takes the same prompt fields
  as `/respond` without explicit provider configuration and resolves the
  stored profile (or `local-policy-v1`/`live` default), returning the same
  envelope and performing the same provider/cassette/validation flow.
- `POST /runs/{run_id}/models/usage` returns aggregate
  `{calls,replayed_calls,provider_calls,input_tokens,output_tokens}` from
  `model_calls` rows written by successful `/respond` and `/reply` calls,
  including replay calls.

### Phase 9: automatic tick replies and profile checkpoints

Full payload, memory IDs, stream ordering, rollback and fork rules are in
[models.md](models.md) and [runtime.md](runtime.md).

- When a scenario `message` event carries `expects_reply: true` and
  `subject_id`, each visible non-speaker agent with a stored model profile is
  invoked at that tick using the profile. For the fixture's tick-10 question,
  responder Carlos produces dialogue id `reply_question_carlos`.
- The committed `dialogue` event is appended to `run_events`, the ordered
  stream (kind `dialogue` after the event entry, before maintenance/checkpoint)
  and checkpoint snapshots. A `say` response writes direct responder and
  reported recipient `social` memories and perceptions; a `wait` response
  records the dialogue event only. Model calls/usage are logged in the same
  tick transaction; provider/validation failure rolls back the tick. A failed
  automatic reply returns `502` during `/advance`, leaving `current_tick` and
  state at the previous tick.
- Checkpoint snapshots now include `model_profiles` (sorted by agent,
  including `updated_tick`) in `state_digest`; fork restores them. `model_calls`
  usage telemetry remains per-run and is not copied by fork.

### Model budgets, cost accounting and policy snapshots

Rules, examples and the exhaustion outcome are in [models.md](models.md).

- `POST /runs/{run_id}/models/budget`
  `{version,run_id,agent_id?,call_limit?,token_limit?}` sets or clears (both
  null) the run budget or the budget of an agent's model profile; integers
  `0..9007199254740991`. Returns the stored limits. `404` missing run/agent,
  `409` agent without profile or path mismatch, `422` invalid.
- `POST /runs/{run_id}/models/accounting` `{version,run_id,prices?}` returns
  `revision`, the run `budget`, per-agent `profile`/`budget`/usage, `usage`
  rows per agent/provider/model, `models` and `total`, with `cost_micros`
  from caller-supplied integer prices (micro-units per million tokens) or
  null.
- `POST /runs/{run_id}/models/context` `{version,run_id,token_limit}` limits
  the estimated size of a reply's context (`1000..1000000`, null removes the
  limit). `404` missing run, `409` path mismatch, `422` invalid. Replies of a
  limited run add `context`
  `{token_limit,estimated_tokens,memories_sent,memories_omitted}`, its
  snapshots add `model_context`, and `/models/accounting` always reports
  `context_token_limit`.
- Budgets are checked before every provider attempt (`live`/`record` with a
  non-local provider), retries included; offline policy and replays never
  count. Exhausted: `/respond` and `/reply` return `429`; an automatic tick
  reply becomes a `wait` dialogue with `budget_exhausted: true` and the tick
  completes. Concurrent requests never exceed a call limit.
- Snapshots of runs with limits add `model_policy`
  `{revision,run_limits,agent_limits}`; other runs keep their digests.
  `POST /runs/{run_id}/fork` accepts optional
  `policy: {profiles:[…], budgets:[…]}` to switch policy in the fork only.
  Spend is not copied to forks.

### Phase 10: live WebSocket stream

Protocol details, close codes and frame examples are in
[websocket.md](websocket.md).

- `WS /runs/{run_id}/stream/ws?after_seq=N` (default `0`): after validation the
  server sends a `ready` frame, then `type: "entries"` frames carrying the same
  `after_seq`/`next_seq`/`has_more`/`entries` fields as the HTTP stream, in
  batches of up to 100 for history and on new commits while connected.
- Invalid/negative/out-of-range `after_seq` closes with `4400`; unknown run
  closes with `4404`; database failure closes with `1011`; client close ends
  the loop. Client text `ping` receives `pong`; other text/binary frames are
  ignored.
- Both engines share `stream_batch` with the HTTP stream. Live updates are
  woken by PostgreSQL LISTEN/NOTIFY: the `run_stream_notify` statement
  trigger (database/stream_notify.sql, installed by `init-db`) sends
  `NOTIFY anga_stream, '<run_id>'` on commit, once per run per transaction,
  for every writer (advance, commands, fork, portable import). Each engine
  process keeps one shared listener connection outside its request pool,
  reconnects with backoff, wakes every client on (re)connect and re-reads by
  cursor after every wake-up, with a 5 s safety poll
  ([stream-notify.md](stream-notify.md)). Frames are unchanged.
- `GET /stream/subscribers` returns
  `{"version": 1, "subscribers": <live WebSocket subscriptions>, "listening": <bool>}`
  (engine-local diagnostics, identical shape in both engines).

Profiles/dialogue memories/checkpoints/fork survive restarts; model calls
usage audit does not copy on fork. Model-generated mutations beyond dialogue
replies and WebSocket subscription filters remain future work. Participant
filtering is handled at the OIDC web proxy boundary; semantic embedding models
are described in [embeddings.md](embeddings.md).

### Phases 17–18: operations commands (not HTTP)

- `anga-python init-db` and `anga-rust init-db` read `ANGA_DB_URL` and
  `ANGA_ROOT`, apply `database/schema.order` then any other `database/*.sql`
  in name order inside one transaction under advisory lock `0x616E6761`, and
  print the same canonical JSON: `{"files":[{"name","sha256"}],
  "schema_sha256","version":1}`, where `schema_sha256` hashes the lines
  `<name>\0<sha256>\n`. All schema files must stay idempotent.
- `anga-python export (--run ID…|--all) --output FILE|-` and
  `anga-python import FILE|-` implement the portable format in
  [portable.md](portable.md); refusals exit `3` with
  `{"error": "corrupted"|"unknown_version"|"unknown_format"|"conflict"|"schema_mismatch"|"digest_mismatch"|"unknown_run"|"empty", "message"}`.
- `ANGA_HOST` sets the engines' bind address (default `127.0.0.1`); the
  distribution images set `0.0.0.0` on an internal network.

## Scenario adapter

Load one [scenario](../packages/scenarios/forgotten-debt.json) and merge one
branch with the common events by tick, common inputs first, preserving array
order. Process empty days too. Apply transfers once, close the due window
before the overdue observation, and restart after the day-five commit for
the recovery variant. Only `visible_to` receives each event. Messages are
claims, not commands. Do not expose the branch name, future schedule,
expected results, other agents' balances or evaluator probes to a model.

In this fixture all transfers are scheduled. Days 1–9 update memory and
relationships without unscheduled world actions. At tick 10 ask Carlos to
reply to Maria. Read evaluator probes from projections without modifying
access times. Score at commit before delivery of the reply on the next tick.

## Decision rules

Required shared identity: `version=1`, `run_id`, `tick`, `agent_id`. Requests
include ordered `observations` and `memories`. Each memory has an ID, text,
source (`direct`, `reported` or `inferred`) and nonempty event evidence.
Responses echo identity and include:

- `action`: either `{"kind":"wait"}` or `say` with an existing recipient
  `to` and nonblank `text` of at most 1,000 Unicode code points.
- `loan_belief`: fixture-specific `unknown`, `open`, `overdue` or `paid`.
  This is the agent's assertion, never a ledger update.
- `evidence`: distinct event IDs supplied in this request. An empty array
  is permitted for abstention. A reported claim alone cannot prove payment.

Key retries by `(run_id,tick,agent_id)`. Return the previous result for the
same canonical input digest; reject a conflicting duplicate. Invalid identity,
foreign evidence or stale ownership cannot commit. Log a typed failure and
pause a strict replay on failure. In exploratory mode a deadline may produce
an explicit `wait` with a timeout marker, never a fabricated model answer.

Stream only committed updates as `{version,run_id,seq,tick,kind,payload}`.
Use a monotonic sequence per authorized view, discard duplicates and resume
after the last acknowledged sequence. If history expired, replace the view
from a matching snapshot and its cursor before resuming.

## Parity gates

Compare normalized events, visible evidence, ordered retrieval IDs, actions,
balances, trust and checkpoint state after every tick. Remove only run IDs,
wall times, tracing and usage metadata; map local memory IDs to stable source
keys. Serialize with [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785)
and SHA-256. On mismatch show the first differing path and tick, not just
the final hash. Test duplicate repayment, foreign evidence, stale response,
lost acknowledgment and interruption before and after commit.
