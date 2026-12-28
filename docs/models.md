# Model providers, structured responses, cassettes, profiles, automatic replies and budgets · Phases 7–9 implemented

This layer adds a provider abstraction with a deterministic offline policy, two
live OpenAI-compatible transports implemented through the project's comparison
stacks, structured response validation, retries, call/token budgets, durable record/replay
cassettes, persisted per-agent model profiles, a model-call usage audit and
automatic tick-time replies written into world-visible dialogue memories. It
does not require a paid provider in local tests.

## Endpoint

`POST /runs/{run_id}/agents/{agent_id}/respond` takes:

```json
{
  "version": 1,
  "run_id": "rt-receipt",
  "agent_id": "carlos",
  "tick": 10,
  "to": "maria",
  "subject_id": "joao",
  "prompt": "Should I lend Joao money? Did he repay you?",
  "provider": "local-policy-v1",
  "model": "local-policy-v1",
  "mode": "live",
  "cassette_id": null
}
```

Defaults: `provider` and `model` are `local-policy-v1`, `mode` is `live`,
`cassette_id` is null. IDs are valid link IDs, `prompt` is 1..4000 characters,
`tick` is non-negative, and the path `run_id`/`agent_id` must match the body
(`409` otherwise). Unknown fields, bad types, unsupported providers/modes,
mismatched local provider/model combinations, or a `cassette_id` present in
`live` / absent in `record`/`replay` return `422`. Missing runs or unknown
agents/recipients/subjects return `404`; a tick beyond `current_tick` returns
`409`. Unknown fields and malformed request shapes follow the shared 64 KiB
JSON boundary.

The response is:

```json
{
  "version": 1,
  "run_id": "rt-receipt",
  "agent_id": "carlos",
  "tick": 10,
  "provider": "openai-compatible",
  "model": "fake-model",
  "mode": "live",
  "cassette_id": null,
  "request_digest": "<64 lowercase hex>",
  "from_cassette": false,
  "response": {
    "action": "say",
    "text": "joao has repaid me. I would lend again.",
    "loan_belief": "paid",
    "evidence_memory_ids": ["payment_carlos"]
  },
  "usage": {"input_tokens": 10, "output_tokens": 5}
}
```

The model response schema is strict: `action` is `say` or `wait`; `text` is at
most 1000 characters and nonblank when `say`; `loan_belief` is one of
`unknown`, `open`, `overdue`, `paid`; `evidence_memory_ids` has at most 100
distinct valid IDs and every ID must be an active memory of the agent in the
provided context. Invalid provider output (bad JSON, wrong schema, fabricated
or invisible evidence, blank `say`, upstream failure after retries) returns
`502`. This endpoint produces an observable structured response only; it does
not mutate run beliefs or world state.

## Context and prompt (shared digest)

At the requested tick the engine builds a deterministic context from the
owner's data only:

- `agent_id`, `tick`, `to`, `subject_id`, `prompt`;
- `loan_belief`: the active `loan_status` belief for `(agent, subject)` with
  `predicate`, `value`, `confidence`, `evidence_memory_id` and
  `evidence_source`, or null;
- `emotion`: the Phase 4 state projected to `tick` (`valence`, `arousal`,
  `label`, `last_appraisal_tick`, `last_appraisal`, `source_memory_id`) or
  null;
- `relationship`: directed active relationship `target_id`, `trust`,
  `affection`, `attraction` toward `subject_id`, or null;
- `memories`: active memories of the agent at `tick` (created no later than
  `tick`, not retired at `tick`) sorted by `memory_id`, each with `memory_id`,
  `kind`, `source`, `text`, `evidence`, `created_tick`, `pinned`. A run can
  limit them: see [Context budget](#context-budget).

The shared system message is:

> You are an Anga resident. Answer using only your own memories and beliefs.
> Return JSON with keys action, text, loan_belief, evidence_memory_ids. action
> is say or wait; loan_belief is unknown, open, overdue or paid;
> evidence_memory_ids must be IDs from the provided memories.

A run with a [context budget](#context-budget) sends a longer system message
instead, `LIMITED_SYSTEM_TEXT`, which explains how to read the memories.

The user message is:

```text
Question from <to> to <agent_id> at tick <tick> about <subject_id>: <prompt>
Context: <compact sorted JSON of the context>
```

`request_digest` is the SHA-256 of the Phase 6 canonical byte encoding over
`{task:"respond", provider, model, system, user}`. Both implementations produce
the same digest for the same state, provider and model; changing context or
prompt changes the digest.

## Providers

- `local-policy-v1` is offline and deterministic. It requires
  `model: "local-policy-v1"` and returns zero token usage. Based on the active
  `loan_belief` value it emits:
  - `paid`: `action: say`, `text: "<subject> has repaid me. I would lend again."`,
    `loan_belief: paid`, evidence `[evidence_memory_id]`;
  - `overdue`: `action: say`,
    `text: "I have not received repayment from <subject>. I would wait."`,
    `loan_belief: overdue`, evidence `[evidence_memory_id]`;
  - `open`: `action: say`,
    `text: "The matter with <subject> is still open."`, `loan_belief: open`,
    evidence `[evidence_memory_id]`;
  - no active belief (or another value): `action: wait`, empty text,
    `loan_belief: unknown`, empty evidence.
- `openai-compatible` uses the Python **LangChain OpenAI** chat model
  (`ChatOpenAI`) and the Rust **Rig** OpenAI chat wire
  (`OpenAIConfig::chat`). Base URL comes from `ANGA_OPENAI_BASE_URL` (default
  `https://api.openai.com/v1`); API key from `ANGA_OPENAI_API_KEY` (empty
  value falls back to a non-secret placeholder; never logged or returned).
  The `model` field is passed through verbatim and must not be
  `local-policy-v1`.
- `ollama` uses the same OpenAI-compatible chat wire against the Ollama daemon's
  `/v1` endpoint. Base daemon URL comes from `ANGA_OLLAMA_BASE_URL` (default
  `http://127.0.0.1:11434`), with `/v1` appended; optional
  `ANGA_OLLAMA_API_KEY` is sent as bearer token. `model` must not be
  `local-policy-v1`.

All non-local calls use temperature `0`. Runtime limits are configured by
environment variables: `ANGA_MODEL_TIMEOUT_SECONDS` (default 10, clamped
0.1..120), `ANGA_MODEL_MAX_RETRIES` (default 1, clamped 0..5; total attempts
= retries + 1) and `ANGA_MODEL_MAX_OUTPUT_TOKENS` (default 512, clamped
1..4096). A timeout, transport error or provider error is retried after 50 ms;
the final failure returns `502`. Provider responses must be strict JSON
matching the schema above.

## Cassettes

`database/models.sql` adds
`model_cassettes(cassette_id, request_digest, provider, model, response, usage)`
with primary key `(cassette_id, request_digest)`. Modes:

- `live`: call the provider, store nothing.
- `record`: call the provider after validation, then upsert the validated
  `response` and `usage` under `(cassette_id, request_digest)`. Response has
  `from_cassette: false`.
- `replay`: never call the provider; read the stored row for
  `(cassette_id, request_digest)`. Missing row returns `404`; a stored
  provider/model mismatch returns `409`; a valid row returns the stored
  response and usage with `from_cassette: true`. The response remains subject
  to the same schema/evidence validation.

Because the digest covers provider, model, system prompt and full context,
replaying against changed state or prompt is a miss, not stale data. Cassettes
survive engine restarts and work for both the offline policy and live
providers.

## Verification and limits

The local suite starts an in-process fake OpenAI-compatible HTTP server on
loopback only (not a real provider) and configures both engines to use it. It
verifies Python and Rust against local policy, `openai-compatible`, and
`ollama` live calls, identical structured outputs and canonical response
digests across engines, 503-then-retry recovery, `broken-model` invalid JSON
returning `502`, record/replay with a replay that performs no HTTP call,
cassette miss `404`, validation errors, and replay after engine restart. It
requires no external API keys or paid calls.

## Phase 8: persisted agent model profiles, profile-driven replies and usage audit

`database/model_ops.sql` adds:

| Relation | Key | Data |
|---|---|---|
| agent_model_profiles | `(run_id, agent_id)` | provider, model, mode, nullable cassette_id, `updated_tick`; references `run_agents`; live requires null cassette, record/replay require a cassette |
| model_calls | serial `call_id` | run/agent/tick, provider, model, mode, cassette_id, request_digest, `from_cassette`, input/output token counts; references `runs` |

`POST /runs/{run_id}/agents/{agent_id}/model-profile` body:

```json
{
  "version": 1,
  "run_id": "mp-receipt",
  "agent_id": "carlos",
  "provider": "openai-compatible",
  "model": "fake-model",
  "mode": "record",
  "cassette_id": "cas-profile"
}
```

It validates provider/model/mode/cassette with the same rules as `/respond`,
requires an existing run and agent (`404` otherwise), and returns:

```json
{
  "version": 1,
  "run_id": "mp-receipt",
  "agent_id": "carlos",
  "provider": "openai-compatible",
  "model": "fake-model",
  "mode": "record",
  "cassette_id": "cas-profile",
  "updated_tick": 10
}
```

An identical retry returns the stored profile unchanged (including its
`updated_tick`). A different configuration upserts the profile and sets
`updated_tick` to the run's current tick. Path/body mismatches return `409`;
invalid configuration returns `422`. `POST
/runs/{run_id}/agents/{agent_id}/model-profile/query` with
`{version,run_id,agent_id}` returns the profile view in `profile`, or null when
unset (missing run/agent `404`).

`POST /runs/{run_id}/agents/{agent_id}/reply` takes
`{version,run_id,agent_id,tick,to,subject_id,prompt}`. It resolves the stored
profile for the agent; if none exists it falls back to `local-policy-v1` /
`local-policy-v1` / `live` / no cassette. It then runs the same context,
prompt, digest, provider, validation, cassette and error flow as `/respond` and
returns the same envelope with the resolved provider/model/mode/cassette. The
explicit `/respond` endpoint remains unchanged for choosing provider/model/mode
per call.

Every successful `/respond` or `/reply` (including replay) appends a row to
`model_calls` with `from_cassette` true only for replay. `POST
/runs/{run_id}/models/usage` with `{version,run_id}` returns aggregate counters:

```json
{
  "version": 1,
  "run_id": "mp-receipt",
  "calls": 3,
  "replayed_calls": 1,
  "provider_calls": 2,
  "input_tokens": 30,
  "output_tokens": 15
}
```

`provider_calls` counts calls whose result was not served from a cassette
(`live` and `record` records); token sums use the stored usage counters.
Missing runs return `404`, route/body mismatches `409`, malformed requests
`422`.

### Verification and limits (Phase 8)

The local suite creates isolated receipt/rumor runs and verifies default reply
fallback with no profile, profile creation/idempotency/update, live,
record-then-replay profile-driven replies (replay performs no HTTP call),
schema/route/agent/tick/validation errors, usage counters across local, live,
record and replay calls, identical Python/Rust responses and snapshots, and
persistence of profiles/usage/cassettes across restart with a post-restart
replay that still makes no HTTP call.

## Phase 9: automatic tick replies, dialogue memories and profile checkpoints

### Automatic policy reply

The scenario's `message` event can set `"expects_reply": true` and
`"subject_id": "<agent>"`; the `question` event at tick 10 does so with
`subject_id: "joao"`. When a tick processes such a message event, the normal
`message` policy first stores its perception and `social` memories for every
visible agent. Then, for each visible agent that is not the message speaker
(in `visible_to` order) and has a stored `agent_model_profiles` row, the
engine invokes the same model flow as `/reply` at the tick using the stored
profile's provider/model/mode/cassette, `to = speaker`, `subject_id` from the
event, `prompt = event text`, and the current tick's context (including the
just-recorded message perception/memory because it runs in the same tick
transaction). A profile with no row means no automatic reply; there is no
fallback generation for unconfigured agents.

The dialogue id is `reply_<event_id>_<responder>` (for the fixture,
`reply_question_carlos`) and the generated dialogue event has kind `dialogue`
with payload fields:

`id`, `kind`, `tick`, `speaker` (responder), `to` (original speaker),
`subject_id`, `text`, `action`, `loan_belief`, `evidence_memory_ids`,
`provider`, `model`, `mode`, `cassette_id`, `from_cassette`,
`request_digest`, `usage`.

The event is appended to `run_events` and to the ordered stream as a
`dialogue` entry after that tick's scenario event entry and before the
`maintenance` and `checkpoint` entries. When `action == "say"` and text is
nonempty, the policy also writes:

- a perception for the responder (`source: direct`, `speaker: responder`) and
  one for the original speaker (`source: reported`, `speaker: responder`) on
  the dialogue event id;
- a `social` memory for the responder with id
  `<dialogue_id>_<responder>`, `source: direct`, importance `0.6`, affect
  `0.1`, `pinned: false`, evidence `[dialogue_id]`;
- a `social` memory for the original speaker with id
  `<dialogue_id>_<speaker>`, `source: reported`, importance `0.5`, affect
  `0.1`, `pinned: false`, evidence `[dialogue_id]`.

A `wait` with empty text records the dialogue event only. Model calls made
during the tick are written to `model_calls` in the same transaction and are
visible to `/models/usage`. Provider/context/validation failures abort the
whole tick transaction (for example a broken provider returns `502` and
`current_tick`/memories/stream remain at the previous tick); retrying after
fixing the profile processes the tick normally.

### Checkpoints and fork with profiles

The checkpoint snapshot now includes `model_profiles` sorted by `agent_id`
with `agent_id`, `provider`, `model`, `mode`, `cassette_id` and
`updated_tick`. It joins `state_digest` over the canonical snapshot encoding,
so a profile change is part of checkpoint state once captured. Dialogue
memories, perceptions, evidence, `run_events` with `kind: dialogue` and the
resulting stream entries already flow through the existing snapshot/fork
copy rules. Forking restores the snapshot's `model_profiles` rows into the new
run; automatic replies on the fork therefore use the copied profile and
cassette. `model_calls` remains per-run telemetry and is not copied by fork.
A profile set after a checkpoint is captured at the next processed tick or
when `POST /runs/{run_id}/checkpoints` refreshes the current tick.

### Verification and limits (Phase 9)

The local suite creates receipt and rumor runs with `local-policy-v1`,
`record` and `replay` profiles before advancing to tick 10. It verifies the
exact automatic dialogue payload, direct/reported memory pair and perception
ownership, retrieval visibility for responder and recipient, stream ordering
`event, dialogue, maintenance, checkpoint` and counts, profile presence in
checkpoint snapshots and restored on fork, record making one provider call and
replay/fork replay making none while matching the recorded digest and usage,
fork checkpoint digest/snapshot/stream equality with the uninterrupted parent,
rollback of a failed `broken-model` tick (502, state remains tick 9) followed by
successful retry, canonical Python/Rust parity, and persistence of profiles,
usage, checkpoints and cassette auto-replay across engine restarts.

## Budgets, cost accounting and policy snapshots

`database/model_budget.sql` adds three tables. The pure rules live in
`engines/python/src/anga_python/model_budget.py` and
`engines/rust/src/model_budget.rs` and are checked by both engines against
`packages/fixtures/model-budget-validation.json`.

| Relation | Key | Data |
|---|---|---|
| run_model_budgets | `run_id` | nullable `call_limit`, `token_limit` (bigint ≥ 0, at least one set) |
| agent_model_budgets | `(run_id, agent_id)` | same limits; references `agent_model_profiles`, so a limit belongs to a profile |
| model_spend | `(run_id, agent_id, provider, model)` | `calls` (provider attempts, retries included), `input_tokens`, `output_tokens` |

### What counts

Only a provider attempt counts: `openai-compatible` or `ollama` in `live` or
`record` mode, through `/respond`, `/reply` or an automatic tick reply.
`local-policy-v1` (any mode) and cassette `replay` never read or consume a
budget and keep working when a budget is exhausted. Every attempt adds one
call, including failed attempts and retries (`ANGA_MODEL_MAX_RETRIES`); a
successful attempt adds its input and output tokens. Spend is recorded for
every provider attempt, with or without limits, so a limit set later counts
earlier calls.

### One rule, before every attempt

A budget view is `call_limit`, `token_limit`, `calls_used`, `tokens_used`
(input + output), `calls_remaining`, `tokens_remaining` (null without a limit)
and `exhausted`. A budget is exhausted when `calls_used >= call_limit` or
`tokens_used >= token_limit`. Before each attempt the engine checks the run
budget and the agent's profile budget (if any); if either is exhausted the
provider is not called. The token limit is admission-based: a call is admitted
while the used tokens are below the limit, so the last admitted call may end
above it, and no call is admitted after that. A limit of `0` refuses every
provider call.

Each provider call opens its own PostgreSQL connection and takes the session
lock `pg_advisory_lock(hashtextextended('anga.model_budget.' || run_id, 0))`.
Then, for each attempt, it checks the budgets, commits the charge for the
attempt, calls the provider and commits the tokens. Closing the connection
releases the lock, also when the client disconnects mid-call. Provider calls
of one run are therefore serialized: concurrent requests cannot both spend
the last call, and the spend survives a failed request or a rolled-back tick. `model_spend` has no
foreign key on purpose: a tick holds the `runs` row lock while it calls the
provider, and a key-share lock taken from the spend connection would wait on
it forever.

### What an exhausted budget does

- `/respond` and `/reply`: `429` with no body. No provider call, no cassette
  write, no `model_calls` row.
- Automatic tick reply: the tick completes. The `dialogue` event is written
  with the profile's provider/model/mode/cassette, the request digest,
  `action: "wait"`, empty `text`, `loan_belief: "unknown"`, no evidence,
  `from_cassette: false`, zero `usage` and an extra `budget_exhausted: true`
  field (present only in this case, so older dialogue payloads keep their
  bytes). No memories are written, as for any `wait`.
- If the budget runs out between a failed attempt and its retry, the request
  fails with `502` as before (the provider was called and failed). A tick that
  failed this way rolls back; the next advance finds the budget exhausted and
  completes with the `budget_exhausted` dialogue. With a budget, a broken
  provider can therefore stop a run only for a bounded number of attempts.

### Endpoints

`POST /runs/{run_id}/models/budget` with
`{version, run_id, agent_id?, call_limit?, token_limit?}` sets the run budget
(`agent_id` null or absent) or the budget of the agent's model profile; both
limits null clears it. Limits are integers `0..9007199254740991`. It returns
`{version, run_id, agent_id, call_limit, token_limit}`. Missing run or agent
`404`, an agent without a model profile `409`, invalid body `422`, path/body
mismatch `409`. Limits enter checkpoints like profiles: at the next processed
tick or `POST /runs/{run_id}/checkpoints`.

`POST /runs/{run_id}/models/accounting` with `{version, run_id, prices?}`
returns provider usage and the active policy:

```json
{
  "version": 1, "run_id": "mb-respond", "tick": 10, "revision": "respond-v1",
  "budget": {"call_limit": 2, "token_limit": null, "calls_used": 2, "tokens_used": 30,
             "calls_remaining": 0, "tokens_remaining": null, "exhausted": true},
  "agents": [{"agent_id": "carlos",
              "profile": {"provider": "openai-compatible", "model": "fake-model",
                          "mode": "live", "cassette_id": null, "updated_tick": 10},
              "budget": {"call_limit": null, "...": "..."},
              "calls": 2, "input_tokens": 20, "output_tokens": 10, "cost_micros": 9}],
  "usage": [{"agent_id": "carlos", "provider": "openai-compatible", "model": "fake-model",
             "calls": 2, "input_tokens": 20, "output_tokens": 10, "cost_micros": 9}],
  "models": [{"provider": "openai-compatible", "model": "fake-model",
              "calls": 2, "input_tokens": 20, "output_tokens": 10, "cost_micros": 9}],
  "total": {"calls": 2, "input_tokens": 20, "output_tokens": 10, "cost_micros": 9}
}
```

`agents` lists every resident (profile null means the offline default and no
automatic replies). Usage comes from `model_spend`; `/models/usage` still
reports `model_calls` (successful responses, replays included).

Prices are optional and always supplied by the caller; the engines know no
provider price. Each entry is `{provider, model, input_micros_per_million,
output_micros_per_million}` (integers `0..9007199254740991`, at most 100,
unique per provider/model, otherwise `422`). A usage row costs
`floor((input_tokens × input_price + output_tokens × output_price) / 1000000)`
micro-units, saturated at `9223372036854775807`. Without a price for its
provider/model a row's `cost_micros` is null; a group total is null when any
of its rows is null, otherwise the sum of its rows.

### Policy snapshots

The policy that decides a reply is the agent's model profile (provider,
model, mode, cassette), the prompt/schema revision and the limits. The
revision is `respond-v1`: the system message and response schema above. It is
the only revision; requests cannot choose it.

- Checkpoints already carry `model_profiles`. A run with a run or agent limit
  also gets `model_policy`:
  `{revision, run_limits: {call_limit, token_limit} | null, agent_limits:
  [{agent_id, call_limit, token_limit}]}` (sorted by agent). Runs that never
  set a limit have no `model_policy` key, so their snapshots and digests are
  unchanged; clearing every limit removes the key again.
- Fork restores `model_profiles` and `model_policy` from the checkpoint at the
  fork tick, so the fork runs the policy active at that tick, not the
  parent's later changes.
- Fork may switch policy explicitly with an optional `policy`:
  `{profiles: [{agent_id, provider, model, mode, cassette_id?}],
  budgets: [{agent_id?, call_limit?, token_limit?}]}`. Profiles are replaced
  with `updated_tick` = fork tick; budgets follow the budget endpoint rules
  (null `agent_id` is the run, both limits null clears). The switch is applied
  to the fork's snapshot, so the fork's checkpoint and stream checkpoint entry
  at the fork tick are rewritten with the new digest; the parent is not
  touched. Validation: unknown fields, bad IDs or limits, duplicate agents or
  scopes and invalid provider/mode/cassette combinations `422`; unknown
  resident `404`; a budget for a resident without a profile after the switch
  `409`. A retry with the same `policy` returns the existing fork; a retry
  with another policy returns `409`. A retry without `policy` keeps the
  earlier behaviour.
- Spend (`model_spend`) and `model_calls` are not copied to forks. They record
  provider calls that one run really made: copying them would count the same
  paid call twice when spend is summed across runs. A fork therefore starts
  with zero spend against the limits it inherits.

### Export and import

Portable exports carry the new tables (they have `run_id`). Each run in
`digests` also gets `model_state_sha256`: SHA-256 of the canonical JSON of the
run's `agent_model_profiles`, `run_model_budgets`, `agent_model_budgets` and
`model_spend` rows. Import recomputes it from the inserted rows and refuses a
mismatch with `digest_mismatch`, even when the file's payload hash was
recomputed. Files without the field (exports made before budgets) are
accepted unchanged; no existing table changed its columns.

### Lab

The Lab shows a "Modelos"/"Models" panel for evaluators (and local mode):
run budget, total usage, per-resident policy, usage and remaining budget, and
a form to set or clear run and resident limits. Participants are redirected
away from `/lab`, the web proxy denies them every `/models/*` path, and
`model_policy` is removed from their checkpoint snapshots.

### Verification and limits (budgets)

`engines/python/model_budget_checks.py` runs against both engines with the
in-process fake provider only and compares results across engines: endpoint
errors, offline and replay calls that ignore an exhausted budget, `429` on
`/respond` and `/reply`, prices and null costs, a retry charged even when it
fails, concurrent bursts (8 requests against 3 calls; 6 requests against 20
tokens at 15 per call; 4 requests against an agent limit of 1) that never
exceed the limit or call the fake provider more often, an exhausted automatic
reply that completes the tick, a broken provider resolved by its budget,
checkpoints holding the policy active at each tick, plain and policy-switching
forks with untouched parents and cassette replay, export/import of the new
state (current file, pre-budget file, edited spend refused) and persistence
across restarts. `apps/web/e2e/models.spec.ts` covers the Lab panel on both
engines.

Limits: provider calls of one run are serialized while budgets are checked,
so a slow provider delays other provider calls of the same run (not offline
or replay calls). The token limit can be passed by the usage of the last
admitted call. When an engine stops, or a client leaves the Rust engine, while
the provider is answering, the attempt stays charged but its tokens are not
known, so they are not counted.

Remaining work: model-generated mutations beyond dialogue replies, budgets for
embedding calls, and a second prompt/schema revision.

## Context budget

By default a reply sends every active memory of the resident, so its cost
grows with the resident's life and ends above the model's context window. A
run can set a limit instead. It is off by default, and a run that never sets
one keeps its requests, digests and snapshots byte for byte.

`POST /runs/{run_id}/models/context` with `{version, run_id, token_limit}`
sets it (integer `1000..1000000`) or, with null, removes it. It returns the
same fields. Missing run `404`, path/body mismatch `409`, invalid body `422`.
`/models/accounting` reports it as `context_token_limit`, and the Lab's Models
panel has a field for it.

**Size.** Providers do not share a tokenizer, so the limit counts estimated
tokens: UTF-8 bytes of the system and user messages, divided by two. On 300
short memories, the `bge-m3` tokenizer counted 23,849 tokens where this
estimate gives about 24,200. Leave room for the reply and for a tokenizer that
splits text more.

**Choice.** `context_budget.py` and `context_budget.rs`, checked against
`packages/fixtures/context-budget.json`, fill the space in this order:

1. the memory behind the current `loan_belief`, always sent;
2. pinned memories;
3. the rest by `similarity + 0.05 × 2^(-age_days / 3)`, where similarity to the
   question comes from the run's embedding model. Importance and emotion do
   not count: in the measurements they pushed the answer out.

A memory with the text of the question is the question itself, asked now or
before. It always ranked first and answers nothing, so it is left out unless
pinned or required.

Repeats of one text (same kind and source) take one place: the best-scored one
is sent with `times` and `first_tick`. A memory that does not fit is skipped
and smaller ones may still enter. Memories go to the model oldest first, and
the context gains `memories_omitted`, so the model can know it does not see
everything. Each memory also gains `days_ago`, in calendar days of the run, and
the system message says how to read `days_ago`, `times` and memories that
disagree. Nothing is deleted or changed in the database.

The response of `/respond` and `/reply` gains `context`:
`{token_limit, estimated_tokens, memories_sent, memories_omitted}`, where
omitted memories are those neither sent nor counted in a `times`. Only the
question and the belief's memory can take `estimated_tokens` above the limit.

**Checkpoints.** A run with a limit has `model_context`
`{revision: "context-v2", token_limit}` in its snapshots; forks restore it and
exports carry it (`run_context_limits`). Participants do not see it. A
checkpoint made with `context-v1` restores its limit and continues with
`context-v2`; `replay` of cassettes recorded with `context-v1` in a run with a
limit is a miss, because the prompt changed.

**Does it work?** On synthetic lives with questions of known answer, a limit
of 2,000 estimated tokens kept every needed memory with `bge-m3`, up to 5,000
memories (about 401,000 tokens if all were sent). With the default
`local-hash-v1` it kept them for only 14% to 31% of the questions, so **use a limit
with a semantic run** ([embeddings.md](embeddings.md)). Method and tables are
in [retrieval-eval](../retrieval-eval/README.md#context-budget-2026-12-27).

With a local 9B chat model, 91% to 94% of the answers were right with this
limit, from 300 to 5,000 memories. In an earlier run with 300 memories,
`context-v1` got 94% where sending everything got 79% with 13 times more tokens
([answers](../retrieval-eval/README.md#answers-of-a-chat-model-2026-12-28)).

Limits: one small model and synthetic lives were measured. For a fact that
changed (home, job, debt) that model still gave an old value or missed it in
about one answer in four. Grouping needs identical text; the same fact in
other words takes two places. In a semantic run the question is
embedded for every reply, which is not counted by the chat budgets; in
`replay` it must be in the embedding cassette. Old memories are not summarized.

## Embedding models

Semantic embedding models reuse this layer's provider environment
(`ANGA_OPENAI_*`, `ANGA_OLLAMA_*`), timeout and retry settings and the
`live`/`record`/`replay` vocabulary, but are chosen per run (`POST /runs`
`embedding`) rather than per agent, store quantized vectors in their own
`embedding_cassettes` keyed by a content digest, and are not counted in
`model_calls` or `model_spend`: **budgets cap chat calls only**, so a semantic run
still calls its embedding provider after a chat budget is exhausted. See [embeddings.md](embeddings.md).
