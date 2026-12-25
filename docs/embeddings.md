# Semantic embedding models

`local-hash-v1` (see [memory.md](memory.md)) is a lexical hash, not a semantic
model. A run can instead choose one semantic embedding model served by an
OpenAI-compatible `/embeddings` endpoint, which also covers a local Ollama.
`local-hash-v1` stays the default: a run created without `embedding` behaves,
stores and digests exactly as before.

## Choosing the model

`POST /runs` accepts an optional `embedding` object:

```json
{
  "version": 1,
  "run_id": "town-semantic",
  "scenario": "forgotten-debt",
  "branch": "receipt",
  "embedding": {
    "provider": "ollama",
    "model": "nomic-embed-text",
    "dimension": 768,
    "mode": "record",
    "cassette_id": "town-embeddings"
  }
}
```

| Field | Rule |
|---|---|
| `provider` | `local-hash-v1`, `openai-compatible` or `ollama` |
| `model` | 1..128 printable ASCII; `local-hash-v1` only with that provider |
| `dimension` | integer 1..4096; `32` for `local-hash-v1`; every provider vector must have exactly this length |
| `mode` | `live` (default), `record` or `replay`; `local-hash-v1` is always `live` |
| `cassette_id` | null for `live`, required for `record` and `replay` |

Anything else is a `422`. Omitting `embedding`, sending null, or sending the
explicit `local-hash-v1` object all mean the default. The stored model name
(`embedding_model` in memory views and retrieval responses) is `local-hash-v1`
or `<provider>:<model>:<dimension>`, for example
`ollama:nomic-embed-text:768`: one name per vector space. An identical
creation retry is idempotent; a retry with another embedding model is `409`.
The choice is fixed for the run's life. Forks (and intervention forks) inherit
it with every registered backfill model.

Endpoints and keys come from the chat provider environment
([models.md](models.md)): `ANGA_OPENAI_BASE_URL` / `ANGA_OPENAI_API_KEY`, and
`ANGA_OLLAMA_BASE_URL` (with `/v1` appended) / `ANGA_OLLAMA_API_KEY`. Requests
use `ANGA_MODEL_TIMEOUT_SECONDS` and `ANGA_MODEL_MAX_RETRIES` with the same 50
ms pause between attempts. A timeout, transport error, non-200 reply, wrong
item count or wrong dimension is retried; the final failure is `502`. Nothing
is downloaded or installed by the engines. The Compose distribution can run
`bge-m3` beside them ([distribution.md](distribution.md#semantic-embeddings-make-dist-embeddings)).

Python posts `{"model", "input": [...], "encoding_format": "float"}` with
httpx; Rust uses Rig's OpenAI embeddings wire. LangChain's `OpenAIEmbeddings`
is not used because it tokenizes inputs with tiktoken and asks for base64
float32 vectors, which would not match the decimal floats Rust parses.

## Quantization (identical in both engines)

Each provider number `f` is parsed as the nearest IEEE-754 binary64 value
(Rust enables serde_json `float_roundtrip`, Python's parser is already exact)
and stored as

```text
q = sign(f) * floor(|f| * 1000000 + 0.5)    in binary64
q = clamp(q, -16777216, 16777216)
```

so every integer is exact in pgvector's float4. A non-finite or non-numeric
item, or a vector of the wrong length, is rejected; an all-zero result becomes
`[1, 0, …]` (as in `local-hash-v1`), which keeps cosine distance defined.
`packages/fixtures/embedding-quantization.json` holds scalar, vector and
digest cases checked by both engines' tests.

## Record and replay by content digest

The digest of one text is SHA-256 over the Phase 6 canonical bytes of
`{task:"embed", provider, model, dimension, text}`. `embedding_cassettes`
stores `(cassette_id, request_digest) -> (embedding_model, dimension, vector
integer[])`.

- `live`: call the provider for every text; store nothing in the cassette.
- `record`: reuse a stored vector when the digest is present, otherwise call
  the provider and store the quantized vector.
- `replay`: never call the provider; a missing digest is `404`, a stored row of
  another model or dimension is `409`.

A replay run therefore stores the exact vectors of the recorded run with no
HTTP call; query texts for retrieval go through the same cassette.

## Storage

[database/embeddings.sql](../database/embeddings.sql) is idempotent and does
not rewrite existing rows:

- `memories.embedding` (still `vector(32)`) becomes nullable, guarded by the
  `memories_lexical_vector` check: a `local-hash-v1` memory must keep its
  vector there. A semantic memory stores null there.
- `memory_embeddings(run_id, memory_id, embedding_model, dimension, embedding)`
  holds every other vector: semantic creation vectors and every backfilled
  vector. It is `PARTITION BY LIST (embedding_model)` with a
  `memory_embeddings_local_hash_v1` partition and a default partition; the
  column is an untyped `vector` with `vector_dims(embedding) = dimension`.
  An operator can detach a busy model into its own partition later.
- `run_embedding_models(run_id, embedding_model, provider, model, dimension,
  mode, cassette_id, is_primary)`: the primary row is the creation choice (no
  row means `local-hash-v1`); other rows are backfill models.

Every query filters one model, so vectors of different models or dimensions
are never compared.

## Writing memories

All write paths use the run's primary model: `POST /memories`,
`POST /memories/reflect`, tick policies (messages, automatic replies,
subsystems, missed payments), participant commands and forks.

- HTTP create and reflect embed the text **before** opening the write
  transaction, then insert the memory and its vector together.
- Ticks and commands insert the memory rows first and call `flush_pending` at
  the end of each tick (before maintenance and the checkpoint) and of each
  command. It finds the run's memories without a vector and embeds them in
  batches of at most 64 texts per request (duplicates once; cassette hits
  need no request), inside the tick transaction. A provider failure aborts
  the whole tick or advance: no memory without a vector, no advanced tick, and
  a retry processes it normally. The cost is that the provider call holds the
  run's row lock for at most `timeout × attempts` per batch; `record`/`replay`
  avoid repeated calls. Lexical runs only pay one primary-key lookup per
  memory.
- Text the lexical model rejects (no ASCII alphanumeric token) is a `422` only
  in `local-hash-v1` runs; semantic runs embed any text.
- Forks recompute `local-hash-v1` vectors as before and copy every other
  vector of the copied memories from the parent; no provider call.

## Retrieval

`POST /memories/retrieve` accepts optional `embedding_model` (1..300 printable
ASCII). Absent means the run's primary model; another value must be a model
registered for the run (`404` otherwise). Before ranking, the engine counts
the agent's active memories at `tick` (pinned or not) that have no vector for
that model. **If any is missing the answer is `409`**: retrieval never mixes
models and never ranks a silent subset. The response's `embedding_model` names
the model used; scores follow [memory.md](memory.md) unchanged.

## Backfill

`POST /runs/{run_id}/embeddings/backfill` with
`{version, run_id, embedding, limit}` (`limit` 1..1000, default 64) registers
`embedding` as a run model (a different configuration under the same model
name is `409`; the primary model must match exactly), then embeds up to
`limit` memories that lack a vector for it, ordered by `memory_id`. Pending
memories are read in one short transaction, the provider is called outside
any transaction, and the vectors are inserted with `ON CONFLICT DO NOTHING`
in a second one. Memory rows, evidence and checkpoints are never changed.

```json
{"version":1,"run_id":"town-semantic","embedding_model":"local-hash-v1",
 "embedded":2,"remaining":5,"unembeddable":["m-ja"],"complete":false}
```

The Lab has no button for backfill: it only creates new semantic runs.

Repeat until `complete` (no embeddable memory left). Each call commits its
batch, so a failure loses at most one batch and the next call resumes.
`unembeddable` lists memories the target model rejects (only possible for
`local-hash-v1`); while any of them is active for an agent, that agent's
retrieval with the model stays `409`. Memories written after a backfill get
only the primary model; retrieval with the backfilled model answers `409`
until backfill runs again.

`POST /runs/{run_id}/embeddings/query` with `{version, run_id}` returns the
primary `embedding_model` and, for each run model sorted by name, its
configuration, `primary`, and run-wide `memories`, `embedded`, `missing`.

## Portability

Exports read `memory_embeddings` through its parent table (partitions are
skipped), carry `run_embedding_models` like any run table and add the
`embedding_cassettes` referenced by those rows. Old exports, and exports of
lexical runs (which have the same shape), import unchanged.

## Evaluation

`retrieval-eval/` holds a hand-labelled query set and a script comparing
lexical and semantic retrieval through the HTTP API
([retrieval-eval/README.md](../retrieval-eval/README.md)). The suite runs it
only against the fake provider, so those numbers prove the plumbing, not
quality. A manual run with `bge-m3` on llama.cpp found 97.5% of the bilingual
set's answers in the top 3, against 22.5% for `local-hash-v1`. Both engines
gave identical reports.

## Verification and limits

`engines/python/embedding_checks.py` (run by `make test`) extends the suite's
loopback fake OpenAI-compatible server with `/v1/embeddings` (a hash of
Unicode words, not semantic) and runs on both engines: configuration errors,
idempotent creation, one batched request per tick, non-ASCII memories and
queries, resumable and idempotent backfill with `unembeddable`, `409` on
incomplete coverage, replay with zero HTTP calls and identical vectors, fork
inheritance, a provider outage inside a tick (rollback, then retry), a
transient 503 retried, a wrong dimension (`502`), the Ollama wire, portable
export/import of vectors, replay after restart, and identical responses and
stored vectors across engines.

The suite never calls a real model. One was measured by hand (`bge-m3`), on
two small sets; Ollama and hosted providers were not tried. Vectors can differ
between machines or server builds, so use `record` and `replay` to repeat a
run exactly. No approximate (HNSW) index: distances stay exact. Ticks
re-scan the run's memories for missing vectors in semantic runs.
