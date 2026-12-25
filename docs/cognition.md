# Cognition and appraisal baseline · Phases 3–4 implemented

These phases add deterministic, provenance-aware cognition on top of Phase 2
memory. They do not call an LLM: callers provide evidence memory IDs and
explicit appraisal/delta inputs, and the engines enforce ownership, history,
settlement, reflection and emotional rules. Generated dialogue and model-driven
decision policies remain future work.

## Phase 4: personality, emotions and relationship dimensions

### Personality profiles

`POST /runs/{run_id}/agents/profile` takes
`{version,run_id,agent_id,tick,openness,conscientiousness,extraversion,agreeableness,neuroticism}`.
All five Big Five traits are finite numbers in `[0,1]`. Profiles are stored as
append-only tick intervals in `agent_profiles`: a new row closes the active row
with `valid_until_tick = tick` and starts at `valid_from_tick = tick`. Identical
retries are idempotent; conflicts and out-of-order ticks return `409`; invalid
traits return `422`. `POST /runs/{run_id}/agents/profile/query` takes
`{version,run_id,agent_id,tick}` and returns the active profile at that tick
with `valid_from_tick`/`valid_until_tick`, or `profile: null`. When no profile
is defined, appraisal uses neutral traits `0.5` for all five.

### Emotions and appraisal

`POST /runs/{run_id}/emotions/appraise` takes
`{version,run_id,agent_id,tick,appraisal,intensity,source_memory_id,ticks_per_day}`
with `appraisal` one of `repayment`, `default`, `betrayal`, `gift`, `insult`,
`apology`, `grief`; `intensity` in `[0,1]`; `source_memory_id` owned by the same agent
(`409` otherwise); and `ticks_per_day` defaulting to 1 (`1..1000000`). Base
appraisal deltas `(valence, arousal)` are:

| Appraisal | Base valence | Base arousal |
|---|---:|---:|
| repayment | +0.50 | +0.20 |
| default | -0.50 | +0.35 |
| betrayal | -0.80 | +0.60 |
| gift | +0.40 | +0.15 |
| insult | -0.45 | +0.30 |
| apology | +0.20 | -0.10 |
| grief | -0.70 | +0.10 |

At `tick`, the previous state is decayed by `2^(-elapsed_days/3)` where
`elapsed_days = (tick - previous_tick) / ticks_per_day` (zero state when no
previous appraisal exists). Using the profile active at `tick`, positive base
valence is modulated by `0.75 + 0.5 * extraversion`, negative base valence by
`0.75 + 0.5 * neuroticism`, and arousal by `0.75 + 0.5 * neuroticism`. New state:

- `valence = clamp(previous_valence + base_valence * intensity * valence_mod, -1, 1)`
- `arousal = clamp(previous_arousal + base_arousal * intensity * arousal_mod, 0, 1)`

Both are rounded half-up to six decimals. The response is the stored appraisal
event including state fields `valence`, `arousal`, `label`, `ticks_per_day`,
`appraisal`, `intensity` and `source_memory_id`. Identical retries at the same
tick are idempotent; conflicts and out-of-order ticks return `409`.

Emotion labels are deterministic thresholds over the state:

- `joy`: valence `>= 0.3` and arousal `>= 0.35`
- `contentment`: valence `>= 0.3`
- `anger`: valence `<= -0.6` and arousal `>= 0.5`
- `sadness`: valence `<= -0.6`
- `fear`: valence `<= -0.3` and arousal `>= 0.5`
- `distress`: valence `<= -0.3`
- `alert`: arousal `>= 0.5`
- `calm`: otherwise

`POST /runs/{run_id}/emotions/query` takes `{version,run_id,agent_id,tick}` and
returns `state: null` when no appraisal exists at or before `tick`. Otherwise it
finds the latest stored state at or before `tick`, decays it to the requested
tick using its stored `ticks_per_day`, recomputes the label, and returns a state
view with `valence`, `arousal`, `label`, `last_appraisal_tick`,
`last_appraisal` and `source_memory_id`. Historical queries therefore show both
the state and the last event that produced it.

### Relationship dimensions

`POST /runs/{run_id}/relationships/update` accepts optional
`affection_delta` and `attraction_delta` (default 0.0, both finite in
`[-1,1]`) alongside the existing required `delta`. Starting from 0 defaults,
the stored state is:

- `trust = clamp(previous_trust + delta, -1, 1)`
- `affection = clamp(previous_affection + affection_delta, -1, 1)`
- `attraction = clamp(previous_attraction + attraction_delta, 0, 1)`

All are rounded half-up to six decimals. Positive affection represents
friendship, negative affection represents rivalry, and attraction captures
romantic interest; the same interval rules, evidence ownership, idempotency and
historical queries as trust apply. The relationship view includes `trust`,
`affection`, `attraction`, the three deltas, evidence and interval ticks.
`POST /runs/{run_id}/relationships/query` returns the active relationship at
the requested historical tick or `relationship: null`.

Phase 4 remains offline and deterministic: generated dialogue, model-driven
reflection/appraisal text, automatic event-to-cognition policy inference and
explicit checkpoint digests/streams are follow-up work.

## Implemented relations

`database/cognition.sql` runs after `memory.sql` and adds:

| Relation | Key after run_id | Data and constraints |
|---|---|---|
| memory_unpins | `memory_id` | agent and `unpinned_tick`; records that an originally pinned commitment was settled; unique per memory |
| beliefs | `(agent_id, subject_id, predicate, valid_from_tick)` | value (ASCII token), confidence in `[0,1]`, evidence memory, exclusive `valid_until_tick`, optional `settles_memory_id`; evidence and settlement memory reference `memories` |
| relationships | `(agent_id, target_id, valid_from_tick)` | directed trust and delta in `[-1,1]`, evidence memory, exclusive `valid_until_tick`; references `memories` |
| reflection_sources | `(memory_id, supporting_memory_id)` | links a reflective memory to the same owner's supporting memories; references `memories` |

Ticks are integer and strictly positive. All new IDs and belief values are
1..128 printable ASCII characters; texts are 1..10000 UTF-8 code points.

## Beliefs

`POST /runs/{run_id}/beliefs/revise` takes
`{version,run_id,agent_id,subject_id,predicate,value,confidence,evidence_memory_id,tick,settles_memory_id}`.
`settles_memory_id` may be omitted or null. The evidence memory must exist and
belong to the same agent (otherwise `409`); a settlement memory must also
belong to the same agent. The engine enforces append-only revisions:

- An identical retry at the same `(agent, subject, predicate, tick)` returns
  the stored row and `changed: true` with reason `created` or `revised`. A
  conflicting retry returns `409`. A tick earlier than the latest revision of
  the same key returns `409`.
- If an active belief already exists at `tick` (interval starts at or before
  `tick` and ends after `tick`), the same value returns
  `changed: false, reason: already_held`. A different value backed only by a
  `reported` memory returns `changed: false, reason: reported_evidence_only`;
  it neither revises the belief nor settles an obligation.
- Otherwise a direct or inferred evidence memory closes the previous row with
  `valid_until_tick = tick` and inserts the new row with `valid_from_tick =
  tick`. When provided, `settles_memory_id` inserts one `memory_unpins` row at
  `tick` and cannot conflict with a settlement at another tick.
- `POST /runs/{run_id}/beliefs/query` takes
  `{version,run_id,agent_id,subject_id,predicate,tick}` and returns the active
  belief at that historical tick, including `evidence_memory_id`,
  `evidence_source`, `valid_from_tick`, `valid_until_tick` and
  `settles_memory_id`, or `belief: null`.

Belief rows are never rewritten or deleted; querying tick 1 after a revision
at tick 5 still returns the tick-1 value with `valid_until_tick: 5`.

## Relationships

`POST /runs/{run_id}/relationships/update` takes
`{version,run_id,agent_id,target_id,tick,delta,evidence_memory_id}`. The target
must differ from the agent, `delta` is finite in `[-1,1]`, and the evidence
memory must belong to the acting agent (`409` otherwise). Starting from 0.0
when no prior relationship exists, the new trust is
`clamp(previous + delta, -1, 1)` rounded half-up to six decimals. The active
row is closed with `valid_until_tick = tick`; the new row records `trust`,
`delta`, evidence and `valid_from_tick = tick`. Identical retries at the same
tick are idempotent; conflicts and out-of-order ticks return `409`.

`POST /runs/{run_id}/relationships/query` takes
`{version,run_id,agent_id,target_id,tick}` and returns the directed relationship
active at that tick or `relationship: null`.

## Reflections

`POST /runs/{run_id}/memories/reflect` takes
`{version,run_id,memory_id,agent_id,text,supporting_memory_ids,importance,affect,created_tick}`.
The supporting IDs are 1..100 distinct memories belonging to the same agent;
the new ID cannot be one of them. The engine unions the supporting memories'
evidence, derives the reflection `source` with precedence `reported` >
`inferred` > `direct`, stores a `reflective` memory with `pinned: false`, and
links it through `reflection_sources`. The response contains the sorted
`supporting_memory_ids` and the normalized memory view. A reported support
keeps the reflection reported, preserving uncertainty; a receipt plus a direct
late observation yields a direct reflection. Retries are idempotent and a
changed request for the same memory ID returns `409`.

## Settlement and historical retrieval

`memory_unpins` is consulted by Phase 2 retrieval and maintenance without
changing existing memory views:

- A memory is pinned at `tick` when it was created pinned and has no unpin
  with `unpinned_tick <= tick`.
- A settled memory therefore still appears in `pinned` at historical ticks
  before `unpinned_tick`, moves into ranked retrieval at and after that tick,
  and may be retired by maintenance only once considered unpinned at the sweep
  tick.
- Settlement never deletes or rewrites the original memory or its audit
  evidence.

## Verification and remaining work

The local suite verifies both implementations across the rumor and receipt
branches: direct beliefs become `overdue`, a reported payment attempt returns
`reported_evidence_only` and leaves the loan pinned, a receipt revision becomes
`paid` and settles the loan, trust histories preserve intervals, reflections
preserve reported versus direct provenance, invalid/foreign evidence is
rejected, and belief/relationship/reflection state survives engine restarts.
Python and Rust responses are compared canonically. Not yet implemented:
LLM-generated dialogue and reflection text, personality traits, emotions,
friendships beyond directed trust intervals, rivalry/romance, and automatic
event-to-belief/trust policy inference. The default embedder is the local
deterministic `local-hash-v1`; semantic models are optional
([embeddings.md](embeddings.md)).
