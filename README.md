# Angá

Angá simulates a small coastal town whose residents remember, believe and
trust others only on the basis of what they themselves saw or were told. The
same simulation runs in two independent engines, one written in Python and
one in Rust, and Angá checks at every step that both reach exactly the same
state.

![Jandaia, the town view: a pixel-art seaside square with residents; Carlos is selected and the side panel shows his reply "joao has repaid me. I would lend again.", his belief that the loan is paid with the evidence payment_carlos, his relationship with João and his recent memories, above a timeline at tick 10 of 10.](docs/screens/readme-jandaia-1440x900.png)

![Jandaia · Mundo, the world map: a pixel-art quay with houses, a market and a fountain at day 1, 15:00 (tick 9 of 30) on the festival branch; the inspector shows Rosa at the quay market with the goal "eat", her satiety and energy meters, what happened to her so far and a note that Python and Rust agree at this tick.](docs/screens/readme-world-1440x900.png)

![Angá Lab: the Forgotten Debt experiment comparing Python and Rust on a timeline of ticks 0 to 10 with zero divergences, Carlos's dialogue and evidence at tick 10, a table of four runs marked identical and the latest stream events.](docs/screens/readme-lab-1440x900.png)

The screenshots are captures of the running app (Compose distribution, demo
data created by the app's own "Preparar experimento" and "Preparar mundo"
buttons). The interface is in Brazilian Portuguese and English.

## What it is for

- **Explaining why two people disagree.** In *The Forgotten Debt*, Carlos
  lends João money. In one branch Carlos receives the repayment himself; in
  the other, Maria only hears a rumour about it. You can select a resident,
  read what they believe at any tick and follow each statement back to the
  event they witnessed or the person who told them.
- **Asking "what if".** Every scenario has branches that differ in one event:
  rumour or receipt, an ordinary day or a festival on the quay, a steady job
  or a layoff in the harbour economy. Forks start a new branch from any past
  tick, and administrators can inject events into a labelled copy without
  touching the original.
- **Checking that two implementations agree.** Each tick stores a SHA-256
  digest of the full state in both engines. The Lab compares the two engines
  tick by tick and counts divergences, and `make experiments` replays every
  scenario from empty databases and compares the result with committed
  expected digests.
- **Taking part.** A participant can take a vacant resident's place, see only
  that resident's observations, send messages or propose transfers, and hand
  control back.
- **Keeping and moving results.** Runs can be exported to a checksummed file
  and imported into another database of either engine, and the Compose
  distribution has a rehearsed backup and restore procedure.

## What problem it solves

Agent simulations usually let every character read a global truth, and their
results are hard to reproduce or to compare between implementations. Angá
keeps knowledge owner-scoped: each memory, belief and trust change records
whether it came from direct experience or hearsay, so hearsay cannot settle a
loan. The default policy is deterministic and offline (no paid model calls),
models can be recorded and replayed from cassettes, and the two engines must
return identical responses, snapshots and digests over identical PostgreSQL
schemas. Differences between Python and Rust therefore show up as a concrete
tick and field rather than as a vague change in behaviour.

## Why the name

The name comes from *anga*, "soul" or "spirit" in Tupi and Nheengatu,
Indigenous languages of Brazil. It refers to the part of the simulation that
gives each resident an inner life: what they remember, believe and feel.

Teodoro Sampaio's
[*O tupi na geografia nacional*](https://brasilianadigital.com.br/colecao-brasiliana/obra/433/o-tupi-na-geografia-nacional/pagina/194/txt)
glosses *anga* as soul, shadow, figure, spirit and conscience. It lists the
accented *angá*, the spelling this project uses, as a separate word for
affection and tenderness.

## Try it

### Compose distribution (Linux, Docker with Compose)

```sh
make dist-secrets   # once: random database password in deploy/compose/secrets/
make dist-up        # builds and starts stores, engines and web
# open http://127.0.0.1:3000/ and press "Preparar experimento"
make dist-down
```

`make dist-embeddings` starts the same thing with `bge-m3`, a model that finds
memories by meaning (634 MB download; then choose it when creating a
run in the Lab; see
[distribution.md](docs/distribution.md#semantic-embeddings-make-dist-embeddings)).

Only the web port is published, on loopback. Stores keep their data in
volumes; `make dist-backup` / `make dist-restore DIR=…` back them up and
restore them. See [docs/distribution.md](docs/distribution.md) for the
security properties, pinned images and the rehearsal (`make dist-rehearsal`).

### From source

Requirements: Python 3.14 and uv, Rust 1.100 (rustfmt, Clippy), Node.js 26 and
npm, GNU Make, and Docker Compose with `--wait`. Select your Docker context
first.

```sh
make local      # Python engine :8101, Rust engine :8102, disposable stores; Ctrl+C stops
cd apps/web && npm ci && npm run build && HOST=127.0.0.1 PORT=3000 node server.js
```

### Native Rust engine

`make dist-rust` builds `dist/anga-rust-<version>-linux-x86_64.tar.gz`
(binary, SQL, scenarios, licence, checksums) and `make dist-rust-check`
installs it in clean Debian 12 and 13 containers. It needs PostgreSQL 19 with
pgvector 1.0.0; `bin/anga-rust init-db` prepares an empty database. Tested
target: linux-x86_64 only (see [distribution.md](docs/distribution.md)).

## Commands

| Command | What it does |
|---|---|
| `make check` | Backend checks (fmt, Clippy, Rust tests, Ruff, ty, full integration suite) and web check/lint/unit/build |
| `make backend-check` / `make test` | Backend checks only / integration suite only, on random loopback ports |
| `make web-check` / `make web-e2e` | Web checks / Playwright flows against disposable engines (fixed ports) |
| `make experiments` | Reproduce [evaluations/results/baseline.md](evaluations/results/baseline.md) from empty databases |
| `make experiments-update` | Regenerate expected digests by running every scenario on disk |
| `make benchmark` | Paired Python/Rust benchmark against `make local` |
| `make schema-init` | Initialize `ANGA_DB_URL` idempotently from `database/*.sql` |
| `make export OUT=f [RUN=id]` / `make import FILE=f` | Portable run files ([docs/portable.md](docs/portable.md)) |
| `make dist-embeddings` / `make dist-embeddings-check` | Compose distribution with the optional bge-m3 server / its check |
| `make dist-up`, `dist-down`, `dist-backup`, `dist-restore`, `dist-export`, `dist-import`, `dist-rehearsal` | Compose distribution operations |
| `make dist-rust` / `make dist-rust-check` | Native tarball and its install check |
| `make screens` | Recapture these README screenshots |
| `make desktop-probe BASE_URL=…` | Desktop feasibility probe ([docs/desktop.md](docs/desktop.md)) |

With `make local` running, a recorded decision round-trips in both engines:

```sh
jq '.request' packages/contracts/example.json | curl -sS --json @- http://127.0.0.1:8101/runs/r1/decisions
jq '.request' packages/contracts/example.json | curl -sS --json @- http://127.0.0.1:8102/runs/r1/decisions
```

## How it is built

- **Engines:** `engines/python` (FastAPI, LangGraph, LangChain) and
  `engines/rust` (Axum, Tokio, Rig) implement the same HTTP and WebSocket
  contract ([docs/contract.md](docs/contract.md)). Each has its own
  PostgreSQL 19 + pgvector store; the schema lives in `database/` and both
  engines initialize it with `init-db`.
- **Scenarios:** JSON files in `packages/scenarios/` (such as Forgotten
  Debt, Harbor Works, Quay Days, Footbridge and Town Year). Ticks run atomically, write a
  checkpoint with a canonical SHA-256 digest and append to an ordered stream.
- **Web:** `apps/web` is SvelteKit + TypeScript + PixiJS with the "Costa
  clara" design ([docs/design-system.md](docs/design-system.md)). Its Node
  server proxies engine HTTP and WebSocket on the same origin, so the browser
  never talks to an engine. Local mode is unauthenticated and loopback-only;
  server mode uses OIDC with evaluator and participant roles
  ([docs/auth.md](docs/auth.md), [docs/deploy.md](docs/deploy.md)).
- **Pages:** `/` Jandaia (town, resident inspector, timeline), `/world`
  (quay map with needs, movement and ending comparison), `/lab` (Python ×
  Rust timelines, runs, stream, forks and interventions).

The default embedder is a dependency-free lexical baseline for offline
parity, not a semantic model. A run can choose a semantic model from an
OpenAI-compatible or Ollama server instead
([docs/embeddings.md](docs/embeddings.md)), and chat calls can be capped per
run and per resident. A run can also limit how much of a resident's memory goes
to the model, sending what helps most with the question
([docs/models.md](docs/models.md#context-budget)). No provider keys or
paid inference are used by the checks, which run these features against a local
fake server. In a separate small bilingual test, `bge-m3` found 39 of 40
memories in its top 3 and the default found 9
([retrieval-eval](retrieval-eval/README.md)).

## Delivery history

| Phases | Delivered |
|---|---|
| 1–2 | Recorded decision replay; owner-scoped perceptions, memories and evidence; exact pgvector retrieval; pinned commitments and retirement |
| 3–4 | Provenance-aware beliefs, directed trust, reflection; Big Five profiles, emotion appraisal and relationship dimensions |
| 5–6 | Atomic tick runtime and deterministic policy; checkpoints with digests, ordered stream and historical forks |
| 7–9 | Model providers with record/replay cassettes, persisted model profiles and usage audit, automatic replies during ticks |
| 10 | Live WebSocket stream |
| 11–12 | Integer-only world (clock, needs, movement) and the `/world` PixiJS map with original script-generated sprites |
| 13–14 | Jobs, property, rent and market; participant slots and hand-back; administrator interventions; paired benchmark runner |
| 15 | Retry-safe advance, human/model/policy ownership per resident, the paired Python × Rust view and per-tick timings ([docs/paired-runs.md](docs/paired-runs.md)) |
| 16 | Eight optional society subsystems, each with a disabled control and shown in a small scenario: education, residency, family, health, disasters, elections and laws, reputation, and culture; the Town Year scenario runs all of them together ([docs/subsystems.md](docs/subsystems.md)) |
| 17–18 | Reproducible experiments, idempotent schema initialization, portable export/import, Compose distribution with backup/restore, native Rust tarball, desktop feasibility study |
| Follow-ups | World obstacles, shortest paths and memories of hunger and tiredness ([docs/world-paths.md](docs/world-paths.md)); optional semantic embeddings; model budgets, cost accounting and policy snapshots; stream delivery by PostgreSQL notifications ([docs/stream-notify.md](docs/stream-notify.md)) |

All roadmap phases have a local baseline; known limits are listed in
[docs/design-system.md](docs/design-system.md#remaining-work).

## Documentation

1. [Product and delivery plan](docs/jandaia.md) · [architecture decisions](docs/architecture.md)
2. [Memory](docs/memory.md) · [cognition](docs/cognition.md) · [runtime](docs/runtime.md) · [world paths](docs/world-paths.md) · [embeddings](docs/embeddings.md) · [models](docs/models.md) · [WebSocket](docs/websocket.md)
3. [Engine contract](docs/contract.md) and [sample exchange](packages/contracts/example.json)
4. [Evaluation protocol and reproducible experiments](docs/evaluation.md) · [held-out checks](evaluations/forgotten-debt.json)
5. [Workspaces](docs/design.md) · [design system](docs/design-system.md)
6. [Authentication](docs/auth.md) · [server deployment](docs/deploy.md)
7. [Distribution](docs/distribution.md) · [portable runs](docs/portable.md) · [desktop feasibility](docs/desktop.md)

Code and documentation use English; the interface targets Brazilian
Portuguese and English. Licensed under [Apache-2.0](LICENSE).
