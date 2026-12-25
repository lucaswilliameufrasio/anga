# Memory and storage · Phase 2 implemented + Phase 3 settlement

PostgreSQL 19 with the `vector` extension is authoritative. The disposable
stores use the pinned image below; availability of the image is only a
prerequisite, and `/ready` plus the local suite verify the real server:

- image: `pgvector/pgvector:1.0.0-pg19`
- pinned digest: `sha256:982950097fbc56a7e66f3e2a064d767c7421bd58cf879d9ea1e4be403e2bb837`
- verified server: PostgreSQL 19, pgvector 1.0.0; `readiness` also checks cosine
  distance through the extension.

## Implemented relations

All keys and filters start with `run_id`; IDs are 1..128 printable ASCII
characters. Ticks and amounts are integers; text is UTF-8. Times are measured
in integer ticks.

| Relation | Key after run_id | Implemented data and constraints |
|---|---|---|
| perceptions | `(agent_id, event_id)` | tick, source (`direct`, `reported`, `inferred`), optional speaker and text; only the owner can cite it |
| memories | `memory_id` | agent, kind (`episodic`, `semantic`, `social`, `procedural`, `emotional`, `reflective`, `prospective`, `working`), text, source, importance and affect in `[0,1]`, created tick, `pinned`, nullable `retired_tick` and `last_used_tick`, embedding model, `vector(32)` (null for semantic models, whose vectors live in `memory_embeddings`) |
| memory_evidence | `(memory_id, event_id)` | references a perception of the same run and agent; evidence is retained when a memory is retired |

`memories` is transactional across the memory row and its evidence rows.
Creation is idempotent by `(run_id, memory_id)` only when the creation fields
are identical; a conflicting retry returns `409`. Concurrent duplicate
creation produces one row. A memory cannot cite an event not registered as a
perception of that agent.

## Embedding baseline

The current model revision is `local-hash-v1`, dimension 32. It tokenizes
ASCII alphanumeric runs, hashes each lowercase token with 32-bit FNV-1a into a
signed bucket, and returns an integer vector. Text with no ASCII alphanumeric
token is rejected. This is a deterministic, dependency-free lexical baseline
for offline parity and reproducible tests, **not** a semantic model, and it
stays the default. A run can instead choose a semantic model served by an
OpenAI-compatible `/embeddings` endpoint (or Ollama): vectors are quantized to
integers identically in both engines, recorded and replayed by content
digest, stored per model in `memory_embeddings` (list-partitioned by model),
inherited by forks and backfilled resumably. See [embeddings.md](embeddings.md).

## Retrieval

1. Working memory and active commitments (`pinned = true` and not yet settled
   at the requested tick, as recorded in `memory_unpins`) are returned
   separately in `pinned`, ordered by `memory_id`, and do not consume the
   ranked `top_k` budget. Settled memories move into ranked retrieval from
   their `unpinned_tick` onward while remaining pinned in earlier historical
   queries; see [cognition.md](cognition.md).
2. Unpinned memories are eligible when they belong to the requested run and
   agent, have `created_tick <= tick`, and are not retired at that tick
   (`retired_tick IS NULL OR retired_tick > tick`). Ranking uses one embedding
   model: the run's model, or a backfilled model named in `embedding_model`.
   If any active memory of the agent lacks a vector for that model the request
   is `409`; vectors of different models are never compared.
   Exact pgvector cosine distance is computed for every eligible memory; no
   HNSW approximation is used yet.
3. With cosine distance `d` returned by pgvector, `s = clamp(1 - d/2, 0, 1)`.
   With ticks per day configured on the request (default 1),
   `r = 2^(-((tick - created_tick) / ticks_per_day) / 3)`.
   The score is
   `0.40*s + 0.25*importance + 0.20*r + 0.15*affect`, rounded half-up to six
   decimal places. Results sort by score descending, then `memory_id`
   ascending, and are truncated to `top_k` (1..100, default 5).
4. Responses include the weights, `similarity`, `recency`, `score`, evidence,
   source, importance and affect for inspection. Retrieval is read-only in
   this phase: `last_used_tick` stays `null` and evaluator probes cannot mutate
   access times.

## Forgetting and history

`POST /runs/{run_id}/memories/maintenance` implements the day-end sweep:
update unpinned memories whose `importance < 0.1`, whose age is strictly
greater than five days (`tick - created_tick > 5 * ticks_per_day`), and whose
`retired_tick` is null; set `retired_tick` to the sweep tick. It returns the
sorted retired IDs. Pinned memories, memories with importance `>= 0.1`, and
memories five days old or younger remain. Retired rows and their evidence are
preserved; at an earlier historical tick before retirement they still resolve,
while at the sweep tick and later they are excluded from normal retrieval.
The sweep is idempotent at the same tick.

## Durable state and remaining work

Memory rows, evidence and retirement survive engine restarts because they are
committed in PostgreSQL; the local suite stops and restarts both engines
against the same stores and compares retrieval snapshots before and after.
There is no separate checkpoint digest/stream yet. Beliefs, trust history,
reflection links and settlement are implemented as a deterministic Phase 3
baseline in [cognition.md](cognition.md); personality, emotions, generated
dialogue, prospective triggers and model-driven consolidation remain later
work. A run's embedding model is fixed at creation; another model is added by
backfill and used only when coverage is complete ([embeddings.md](embeddings.md)).
