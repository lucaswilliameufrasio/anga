# Jandaia: who knows what happened?

In a five-minute desktop session, a simulation enthusiast watches three
residents, pauses at a disagreement and follows a statement back to the
person who witnessed it. A researcher can replay the same moment in two
engines and locate the first divergent observation, retrieval or action.
Use [Jandaia for the city and Angá Lab for experiments](design.md).
Switching workspaces preserves the current simulation and selection.

**Hypothesis:** a visible distinction between a claim and a witnessed event
lets a newcomer explain why two residents disagree. Start with a scripted
loan rather than a procedurally populated economy: the latter creates more
stories but removes the known counterfactual.

## Journeys

- Observer: choose scenario, seed and engine, then play, pause, step or seek
  through committed events. Select a resident, inspect their evidence at that
  instant and switch between map and comparison without losing the cursor.
  Seeking reads history; resuming from a past tick creates a labeled fork.
- Participant: take one vacant resident slot at a tick boundary. See only
  that resident's observations. Send a message or propose a transfer, see
  acceptance or a reason for rejection, and hand control back explicitly.
- Administrator: change speed, pause or fork, inject a named event into a
  fork and compare its effects. Record actor, tick and origin. Never silently
  modify a baseline. Intervention runs are excluded from paired benchmarks.

First playtest: “Would you lend João money? Show what Carlos actually knows.”
Repeat after replacing a rumor with a receipt. If testers need the global
ledger to explain Carlos's answer, revise the evidence view before adding
more residents. In a second session, restart after day five and verify that
the selection, clock and overdue state recover.

## Delivery order and exit evidence

Each row depends on the previous proof unless noted. Owners are work areas.

| Phase | Owner and outcome | Exit evidence / cut line |
|---|---|---|
| 1 | Platform: official CLIs for the two engines, isolated PG19 stores, shared fixture loader — **implemented (local replay)** | Both processes round-trip a decision and reject a foreign run. No paid models. |
| 2 | Memory: owner-scoped perceptions/memories/evidence, exact pgvector retrieval, pinned commitments, retirement rule and persistence — **implemented (local baseline)** | Replay both branches after restart; missing or leaked evidence blocks live calls. |
| 3 | Cognition baseline: provenance-aware belief intervals, directed trust history, reflective memories and obligation settlement — **implemented (deterministic local baseline)** | Separate a direct experience from hearsay; trace trust changes with historical queries. |
| 4 | Appraisal baseline: Big Five profile history, emotion appraisal/decay, relationship affection/attraction dimensions — **implemented (deterministic local baseline)** | Owned evidence, historical profiles/emotions/relationships and label determinism verified across engines and restarts. Model-generated dialogue/reflection and automatic policy inference remain follow-up work. |
| 5 | Runtime: atomic tick runner, scenario loader and deterministic automatic policy for `forgotten-debt` — **implemented (local baseline)** | Run rumor/receipt end-to-end; verify balances, memories, beliefs, emotion, relationships and retirement with restart persistence. |
| 6 | Checkpoints, ordered stream and historical fork — **implemented (local baseline)** | Digest parity across engines; stream ordering/pagination; fork at tick 5 matches uninterrupted parent at tick 10. |
| 7 | Model providers and cassettes: local deterministic policy, LangChain/Rig OpenAI-compatible and Ollama transports, structured responses, timeout/retry limits and record/replay — **implemented (local baseline)** | Identical structured responses and request digests across engines; fake-provider retry/invalid-output handling; replay makes no HTTP call and survives restart. |
| 8 | Persisted agent model profiles, profile-driven replies and model-call usage audit — **implemented (local baseline)** | Default fallback, live/record/replay profile replies, usage counters and profile/cassette persistence across restart; replay makes no HTTP call. |
| 9 | Automatic tick replies and dialogue memories: `expects_reply` events, dialogue stream entries, responder/recipient memories, profile checkpoint snapshots and fork restore — **implemented (local baseline)** | Record/replay dialogue consistency, rollback on provider failure, fork equality and persistence across restart. |
| 10 | Live WebSocket stream: ready/entries frames, history replay, live updates, ping/pong and close codes — **implemented (local baseline)** | Frames match HTTP stream; live ticks 6–7 delivered; invalid cursor/run close codes verified; Python/Rust parity. |
| 11–12 | World and web: physiological needs, time, movement, one original pixel-art block, map and scientific inspector — **implemented (local baseline; `quay-days` world, clock, needs and movement; `/world` PixiJS map with original spritesheet, follow, inspector and ending comparison in PT-BR/EN)** | Import one sprite, follow one resident, compare both endings in PT-BR and EN. Cut extra districts first. |
| 13–14 | Society: jobs, property, economy, participant and administrator controls — **implemented (local baseline; Harbor Works scenario, slots/hand-back and intervention forks)** | Balance transfers, reject duplicate commands, fork and hand back control. |
| 15 | Runtime expansion: synchronized paired views and mixed ownership — **implemented (local baseline; retry-safe advance receipts, human/model/policy ownership, `/lab/paired` and per-tick timings; see [paired runs](paired-runs.md))** | Survive disconnect and retry without advancing twice; measure worker imbalance. |
| 16 | Society: family, births, aging and death; education and knowledge transfer; health and illness; elections and laws; religion and beliefs; random events and disasters; reputation, lies and rumors; culture and traditions — **implemented (deterministic local baseline; eight subsystems in seven small scenarios, plus `town-year` with all of them; see [subsystems](subsystems.md)); new runs are capped at 256 residents by default, see [runtime](runtime.md#population-cap)** | Add one subsystem per scenario with a disabled control and restart test. Defer population growth until measured tick budgets support it. |
| 17–18 | Evaluation and distribution: publish reproducible experiments, Compose, native binaries and desktop — **implemented on linux-x86_64 (local baseline; see [distribution](distribution.md), [portable runs](portable.md), [evaluation](evaluation.md)); desktop is a [feasibility decision](desktop.md), nothing is published** | Reproduce results from a clean environment; test installation, export and recovery on declared targets. |
| Follow-ups | World obstacles, shortest paths and need memories ([world paths](world-paths.md)); semantic embeddings ([embeddings](embeddings.md)); model budgets, cost accounting and policy snapshots ([models](models.md)); streams driven by LISTEN/NOTIFY ([stream wake-ups](stream-notify.md)) — **implemented (local baseline; automated checks use a local fake provider)** | Off by default and no existing digest changes; one run with all of them on matches across engines, forks and export/import. |

Benchmark from phase 1. Before scaling art production, measure one district
on the lowest available target, record hardware, frame times and asset rework;
set the population cap from measurements. Desktop feasibility can start once
the web inspection journey has a baseline.
