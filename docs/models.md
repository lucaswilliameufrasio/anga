# Model providers, structured responses, cassettes, profiles and automatic replies · Phases 7–9 implemented

This layer adds a provider abstraction with a deterministic offline policy, two
live OpenAI-compatible transports implemented through the project's comparison
stacks, structured response validation, budgets/retries, durable record/replay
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
  `kind`, `source`, `text`, `evidence`, `created_tick`, `pinned`.

The shared system message is:

> You are an Anga resident. Answer using only your own memories and beliefs.
> Return JSON with keys action, text, loan_belief, evidence_memory_ids. action
> is say or wait; loan_belief is unknown, open, overdue or paid;
> evidence_memory_ids must be IDs from the provided memories.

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

Remaining work: policy snapshots for arbitrary fork/policy changes beyond
model profiles, model-generated mutations beyond dialogue replies, fork
copying of `model_calls` telemetry, per-profile budgets/cost accounting,
streaming/WebSocket delivery and UI surfaces.

## Embedding models

Semantic embedding models reuse this layer's provider environment
(`ANGA_OPENAI_*`, `ANGA_OLLAMA_*`), timeout and retry settings and the
`live`/`record`/`replay` vocabulary, but are chosen per run (`POST /runs`
`embedding`) rather than per agent, store quantized vectors in their own
`embedding_cassettes` keyed by a content digest, and are not counted in
`model_calls`. See [embeddings.md](embeddings.md).
