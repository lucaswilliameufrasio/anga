# Angá

An open-source cognitive engine for comparing Python and Rust agents in the
same social simulation. **Jandaia** is its first society.

**Phases 1–10 and 13–14 — replay, owner-scoped memory, deterministic
cognition/appraisal, tick runtime, checkpoints, model providers/cassettes,
persisted agent profiles, automatic tick replies, a live WebSocket stream, and
the society/economy controls (jobs, property, wages, participant slots and
administrator interventions).** Start with
[The Forgotten Debt](packages/scenarios/forgotten-debt.json): can Carlos
distinguish a payment he received from one Maria merely heard about?

The local suite exercises both implementations against separate real
PostgreSQL 19 + pgvector 1.0.0 stores:

- **Phase 1:** recorded decisions for `r1` (rumor) and `r2` (receipt), including
  validation, concurrent writes and persistence.
- **Phase 2:** perceptions, episodic/semantic/social/working memories, evidence
  provenance, deterministic local embeddings (`local-hash-v1`, 32 dimensions),
  exact cosine retrieval, pinned commitments, similarity/importance/recency/
  affect ranking, retirement of incidental memories, owner isolation and state
  persistence across engine restarts.
- **Phase 3:** append-only belief intervals with historical queries, provenance
  rules where hearsay cannot revise a direct belief or settle a loan, directed
  trust history, reflective memories that preserve reported/direct uncertainty,
  and settlement of pinned commitments reflected in historical retrieval.
- **Phase 4:** Big Five personality profiles with tick history, deterministic
  emotion appraisal with decay and labels, and relationship dimensions
  (`trust`, `affection` for friendship/rivalry, `attraction`) with historical
  queries and provenance.
- **Phase 5:** atomic tick runtime over the shared scenario; automatic
  deterministic policy for loans, overdue events, repayments, observations and
  messages; balanced transfers, owner-scoped memories, beliefs, emotions,
  relationships and day-end retirement.
- **Phase 6:** per-tick PostgreSQL checkpoints with canonical SHA-256 state
  digests and JSON snapshots, ordered stream with pagination, and historical
  fork restoring state/checkpoints/stream up to any committed tick.
- **Phase 7:** structured agent response endpoint with deterministic offline
  `local-policy-v1`, live `openai-compatible`/`ollama` transports implemented
  through LangChain (Python) and Rig (Rust), timeout/retry/output-token limits,
  strict JSON/evidence validation, canonical request digests and persistent
  record/replay cassettes.
- **Phase 8:** persisted per-agent model profiles, profile-driven `/reply`
  endpoint with offline fallback, and PostgreSQL `model_calls` audit with
  aggregate usage/cassette counters per run.
- **Phase 9:** automatic model replies during tick processing for
  `expects_reply` scenario messages; deterministic `dialogue` events and
  stream entries; responder/recipient dialogue memories and perceptions;
  transactional rollback on failed model calls; `model_profiles` included in
  checkpoint snapshots/digests and restored on fork.
- **Phase 10:** WebSocket live stream at `/runs/{id}/stream/ws` with ready and
  paginated entries frames, history replay, live tick updates, ping/pong and
  close codes, matching the HTTP stream payloads in both engines.
- **Phases 13–14:** the non-spatial `harbor-works` (`steady`/`layoff`)
  scenario adds validated jobs/properties/market, automatic scheduled rents
  and wages, `hire`/`fire`/`wage`/`sell_property`/`lease`/`price`/`trade`
  events, protected property sales and deterministic memories in both
  engines; explicit participant slots (`/slots/claim`, `/slots/release`) with
  conflict/idempotency rules, fork restore, labeled slot events and engine
  command gating by `controller` while a slot is occupied; multi-event
  administrator intervention forks (`/interventions`) recording actor,
  origin and tick without touching the parent; `POST /runs/{id}/benchmark`
  plus the standalone paired runner `scripts/benchmark_pairs.py`
  (`make benchmark`) that compares Python/Rust pairs and excludes
  intervention runs (`intervention_excluded`); and participant hand-back
  through the BFF.
- **Phase 11 (simulation):** optional scenario `world` with a tile grid,
  places, a day clock, `satiety`/`energy` needs with hysteresis, schedules,
  scripted `move` events and deterministic movement emitting
  `need`/`depart`/`arrive` events, all integer-only and with Python/Rust
  digest parity; the `quay-days` scenario (`ordinary`/`festival`) shows two
  comparable endings.
- **Phase 12 (web):** the `/world` page renders the world in PixiJS from an
  original, script-generated pixel-art spritesheet (terrain, five building
  kinds and residents), with a clock, day/night shading, animated movement,
  map selection, resident following, a needs/goal/events inspector, a
  Python = Rust digest check per tick and a side-by-side comparison of both
  endings, in PT-BR and EN.

The embedder is a dependency-free lexical baseline for offline parity; it is
not a semantic model. No provider keys or paid inference are used. See
[memory.md](docs/memory.md), [cognition.md](docs/cognition.md),
[runtime.md](docs/runtime.md) and [models.md](docs/models.md) for models,
rules, limits and remaining work.

## Run on Linux

Use Python 3.14, uv, Rust/Cargo (tested with 1.100.0, rustfmt and Clippy),
Node.js 26 + npm (web client), GNU Make and Docker Compose with `--wait`
support. Select your local Docker context first. From the repository root:

```sh
make check      # backend checks + tests, then web check/lint/build
make local      # Python :8101, Rust :8102; Ctrl+C tears down this isolated session
make web-check  # npm ci, svelte-check, Prettier/ESLint and adapter-node build
make web-e2e    # build, start disposable engines + web, run Playwright live flow
```

`make check` is the complete local gate (backend + web). `make backend-check`
runs only the Rust/Python checks and integration suite. With `make local`
running, `make benchmark` runs the paired Python/Rust benchmark runner (fresh
scenario pairs, per-tick digest/snapshot parity and intervention-exclusion
report). Public GitHub Actions
(`.github/workflows/ci.yml`) runs both `make check` and the Playwright E2E job.

Each session creates two disposable PostgreSQL 19 stores with pgvector 1.0.0.
Data survives requests, not launcher shutdown. `make test` runs the build and
the Phase 1–10 and 13–14 integration suites on dynamically allocated loopback
ports; it restarts both engines and compares persisted memory, cognition,
appraisal, run, checkpoint, stream, fork, cassette, model-profile/usage,
automatic dialogue and society/slot/intervention snapshots. Model tests start a local fake OpenAI-compatible server;
no external keys or paid calls are used.

With `make local` running, use a second terminal with jq and curl:

```sh
jq '.request' packages/contracts/example.json | curl -sS --json @- http://127.0.0.1:8101/runs/r1/decisions
jq '.request' packages/contracts/example.json | curl -sS --json @- http://127.0.0.1:8102/runs/r1/decisions
```

### Web client

`apps/web` is the SvelteKit 3 + TypeScript + PixiJS client scaffolded with
`sv create` and themed with the **Costa clara** direction
([design system](docs/design-system.md)). It consumes the real engine HTTP,
checkpoint and WebSocket APIs through a SvelteKit server proxy (engines reject
browser `Origin` headers and omit CORS, so the browser never calls them
directly):

- `/` — **Jandaia**: PixiJS pixel-art scene, selectable residents, real
  belief/relationship/memory inspector, checkpoint timeline and PT-BR/EN. In
  OIDC participant mode the resident is locked to the bound agent, the Lab
  link is hidden and the inspector includes a participant composer to send a
  message or propose a transfer on active runs.
- `/world` — **Jandaia · Mundo**: the `quay-days` pixel-art quay map. Play,
  pause, step or scrub 30 hourly ticks; select or follow Rosa, Davi or
  Noemi; read their place, goal, satiety/energy meters, scripted moves and
  world events; switch branch (`cotidiano`/`festival`) and engine; check
  Python/Rust digest parity at the current tick; and compare both endings
  per resident. The URL keeps engine, branch, tick, resident and follow
  state. **Preparar mundo** creates and completes the four demo runs.
- `/lab` — **Angá Lab**: Python × Rust timeline with per-tick checkpoint
  digests, divergence count, dialogue/evidence card, runs table, stream feed,
  replay/`ao vivo` WebSocket toggle, JSON export and empty/error/partial
  states. Experiments support the spatial **Forgotten Debt** scenario
  (Jandaia residents), the non-spatial **Escrow Relay** scenario (Ada, Bruno
  and Cora; no city/Jandaia links) and the non-spatial economy **Harbor
  Works** scenario (Inês, Tomás and Lia; jobs, property and wages), with
  scenario and branch selection when creating a run. The lab also shows a
  society panel (jobs, properties, slots, intervention provenance) and an
  `Intervir` dialog that injects one named event into a labeled fork pair.
- Workspace switches carry `engine`, `run`, `tick`, `resident`, `mode` and
  `lang` in the URL. If no sample runs exist yet, the UI offers
  `Preparar experimento`, which idempotently creates `fd-receipt-py`,
  `fd-receipt-rs`, `fd-rumor-py` and `fd-rumor-rs`, configures Carlos with
  `local-policy-v1` and advances them to tick 10 for replay.
- `Nova execução` in the Lab opens a dialog to choose scenario and branch,
  creates a fresh Python/Rust pair at tick 0
  (`live-<branch>-<py|rs>-<suffix>`) and switches to `ao vivo`. `Avançar tick`
  and `Até o fim` advance both engines (with autoplay, `Parar no evento`,
  lagging-engine recovery and WebSocket feed updates); live runs preserve
  selection across the Jandaia ↔ Lab switch.
- The Lab rail switches branches for the selected scenario, and `Fork` creates
  a comparable `fork-<branch>-<py|rs>-<suffix>` pair from any chosen tick via
  `POST /runs/{id}/fork`, with a target-branch selector. Same-branch forks
  preserve parity with the parent checkpoint; branch-changing forks keep the
  parent state up to the fork tick and apply the target branch's future events
  (rumor@5 → receipt reaches the uninterrupted receipt tick-10 state).
  `Intervir` creates a labeled intervention fork pair with `actor`, `origin`,
  fork tick and up to 20 queued events; the original run is never modified and
  the run list marks intervention runs.

```sh
# terminal 1: engines + disposable PostgreSQL stores (:8101 Python, :8102 Rust)
DOCKER_CONTEXT=rootless make local

# terminal 2: web client (:3000)
cd apps/web
npm ci
npm run build && HOST=127.0.0.1 PORT=3000 node server.js
# or: npm run dev -- --host 127.0.0.1 --port 3000
```

`server.js` serves the adapter-node build and proxies WebSocket upgrades at
`/api/ws/{python|rust}/runs/{id}/stream/ws` to the loopback engines on the
**same origin** as the app, so the browser never needs direct access to
`:8101`/`:8102`; the Vite dev server proxies the same paths. Behind TLS the
client uses `wss://` automatically.

Environment (declared in `apps/web/src/env.ts`): `ANGA_PYTHON_URL`
(default `http://127.0.0.1:8101`), `ANGA_RUST_URL`
(default `http://127.0.0.1:8102`), `ORIGIN` (public origin in production) and
optional `PUBLIC_PYTHON_WS_URL` / `PUBLIC_RUST_WS_URL` overrides for
split-origin setups.

### Server-mode authentication

Local mode is unauthenticated and loopback-only: `HOST` defaults to
`127.0.0.1`, non-loopback binds fail fast, and browser requests must stay
same-origin. Remote exposure uses `AUTH_MODE=oidc` with a Muira-compatible
OIDC Authorization Code + PKCE flow handled by the SvelteKit BFF (signed
HttpOnly session cookie, no tokens in the browser) and a membership JSON file
mapping `sub` to `evaluator` or `participant` (bound resident + allowed run
IDs). Participants only reach Jandaia for their resident; the proxy and
WebSocket boundary filter snapshots/streams to their own agent, hide model
profiles, digests and intervention metadata, reject mutations (`403`) and
redirect `/lab`. Participants can claim/release their resident slot and use
`Devolver controle` (`POST /api/participant/hand-back`) to release it and
revoke the run grant immediately. Set
`OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI`,
`SESSION_SECRET`, `ANGA_MEMBERSHIP_FILE` (or `ANGA_MEMBERSHIP_DB` for the
SQLite store), `ORIGIN` (and optionally `OIDC_SCOPES`); see
[docs/auth.md](docs/auth.md) for the full contract, env table, membership
format and evidence. Evaluators with step-up MFA manage members at
`/admin/members`; sessions slide from an encrypted rotating refresh cookie.
`make web-e2e` also runs the OIDC Playwright flow (admin/MFA, refresh rotation
and reuse rejection, participant restrictions, commands, slot claim/command
gating and hand-back) against a local fake issuer; concurrent refreshes are
single-flighted in the BFF.

Containerised web client (Linux; engines run on host loopback or point the
URLs at reachable engines):

```sh
docker compose -f compose.web.yaml up --build -d
```

Local checks: `make web-check`, `make web-e2e` (install Chromium once with
`cd apps/web && npx playwright install chromium`), `make web-container-check`,
`japu verify http://127.0.0.1:3000` and `japu verify
http://127.0.0.1:3000/lab`. Captures live in `docs/screens/`. E2E lives in
`apps/web/e2e/` and starts its own disposable engines/stores, web server and
Playwright browser checks; it covers local live flows, mobile ≥44px touch
targets/keyboard/focus/reduced-motion hardening, the non-spatial scenario and
branch-changing fork, plus OIDC server-mode flows with a fake issuer
(MFA-gated admin membership UI, refresh rotation/reuse, participant restricted
views and participant message/transfer commands).
Server-mode OIDC authentication and participant-restricted views are
implemented and documented in [docs/auth.md](docs/auth.md); production TLS
reverse-proxy deployment is in [docs/deploy.md](docs/deploy.md). CI pins
`astral-sh/setup-uv`, `Swatinem/rust-cache` and `actions/cache` revisions and
caches uv, Rust builds and Playwright Chromium (see `.github/workflows/ci.yml`).

For the payment variant use [receipt.json](packages/contracts/receipt.json)
and `r2` in both URLs. The endpoints for Phase 2 are `POST
/runs/{run_id}/perceptions`, `/memories`, `/memories/retrieve` and
`/memories/maintenance`; Phase 3 adds `/memories/reflect`, `/beliefs/revise`,
`/beliefs/query`, `/relationships/update` and `/relationships/query`; Phase 4
adds `/agents/profile`, `/agents/profile/query`, `/emotions/appraise` and
`/emotions/query`; Phases 5–6 add `POST /runs`, `/runs/{id}/state`,
`/advance`, `/checkpoints`, `/checkpoints/query`, `/stream` and `/fork`;
Phase 7 adds `POST /runs/{id}/agents/{agent}/respond`; Phase 8 adds
`.../model-profile`, `.../model-profile/query`, `.../reply` and
`/runs/{id}/models/usage`; Phase 10 adds the
`WS /runs/{id}/stream/ws?after_seq=N` live stream; Phases 13–14 add
`POST /runs/{id}/commands`, `/slots/claim`, `/slots/release`,
`/interventions` and `/benchmark`. Request fields, status codes and response
fields are specified in [contract.md](docs/contract.md) and
[websocket.md](docs/websocket.md).
The Python graph uses LangGraph
and LangChain Core; the Rust service uses Axum/Tokio and Rig's cosine metric
to cross-check the database probe. Each `GET /ready` checks the PG major,
vector extension and nearest neighbor.

## Design notes

1. [Product and delivery plan](docs/jandaia.md)
2. [Architecture decisions](docs/architecture.md)
3. [Memory and storage model](docs/memory.md)
4. [Cognition baseline](docs/cognition.md)
5. [Runtime, policy, checkpoints and fork](docs/runtime.md)
6. [Model providers, responses and cassettes](docs/models.md)
7. [Live WebSocket stream](docs/websocket.md)
8. [Engine contract](docs/contract.md) and [sample exchange](packages/contracts/example.json)
9. [Research and evaluation protocol](docs/evaluation.md) and [held-out checks](evaluations/forgotten-debt.json)
10. [Jandaia and Angá Lab workspaces](docs/design.md) and [design system](docs/design-system.md)
11. [Authentication, server mode and participant restrictions](docs/auth.md)
12. [Server deployment: TLS reverse proxy, OIDC and operations](docs/deploy.md)

Code and documentation use English; the interface targets Brazilian Portuguese
and English. Licensed under [Apache-2.0](LICENSE).
