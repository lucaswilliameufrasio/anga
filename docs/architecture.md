# Architecture decisions · 2026-12-16

## Accepted scope

One monorepo keeps scenario, contract and engine revisions together. Python
uses FastAPI, LangChain and LangGraph; Rust uses Axum, Rig and Tokio. Compare
independent implementations rather than wrapping Python in Rust. Share data
and conformance examples, not orchestration code. Keep Jandaia's rules out of
generic memory interfaces until a second simulation demonstrates reuse.

Each agent can select a local or commercial provider. Freeze provider,
prompt, embedding model and sampling settings for paired experiments.
Deterministic world rules own time, movement constraints, needs and money;
models propose social actions. The SvelteKit/TypeScript client uses PixiJS
for the city and subscribes over WebSocket. OpenTelemetry traces connect
retrieval to commits; Prometheus and Grafana expose aggregate measurements.

## Proposed: one writer per world

```text
client -> coordinator -> tick snapshot -> Python and/or Rust workers
              |                                  |
              +-- validate <- action proposals --+
              +-- PostgreSQL 19 + pgvector: events, memories, checkpoint
              +-- committed stream -> map, inspector, evaluator
```

The coordinator is a role hosted by either engine. In single mode it invokes
only local workers. Paired mode starts two independent coordinators with
identical inputs and separate databases; align the viewers by simulated tick,
never by arrival time. In mixed mode one coordinator assigns each resident
to exactly one engine for the run. Record coordinator choice; repeat with
roles reversed. Mixed results measure integration, not language speed.

For each tick, apply scheduled inputs, freeze perceptions, retrieve memories,
collect proposals, validate in stable agent-ID order, then atomically commit
events, projections, checkpoint and outbox. An agent sees another's new action
on the next tick. A competing transfer cannot overdraw the ledger. Enforce
one coordinator lease per run with a fencing generation checked at commit.
This barrier costs throughput but makes conflict resolution reproducible.
Reconsider partitioning only if measured waiting dominates tick duration.

## Access and deployment

Unauthenticated local mode binds to loopback only, checks browser origins
and rejects remote exposure. Server mode requires an explicitly configured
OIDC issuer (including Muira), authorization code with PKCE, verified issuer,
audience, expiry and nonce. Map issuer + subject to run membership and role.
Authorize every command, subscription and replay; recheck on reconnect.
Participant views cannot access another resident's memory or evaluator data.
Keep provider credentials server-side. Export event IDs, timings and usage
by default, not private prompts or raw conversations.

## Open: desktop

[Tauri](https://v2.tauri.app/start/frontend/sveltekit/) can reuse the web
client. [Rune](https://github.com/anomalyco/rune) offers native Rust rendering
and headless inspection but is pre-release and needs a separate view.
Before choosing, pin a Rune revision and prototype the same recorded stream,
sprite selection, PT-BR labels, timeline seek and reconnect in both. Measure
cold start, RSS, p95 frame time and maintenance effort on identical hardware.
Retain web delivery independently. Neither desktop framework is selected yet.
