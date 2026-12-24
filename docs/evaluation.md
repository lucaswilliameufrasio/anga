# The Forgotten Debt · preregistration draft

## Why these tests

| Source | Design implication | Limit |
|---|---|---|
| [Park et al., Generative Agents](https://arxiv.org/abs/2304.03442) | Separate observation, retrieval, reflection and planning. Replay without reflection to isolate its contribution. | Believable conversation does not establish correct accounting. |
| [LongMemEval](https://arxiv.org/abs/2410.10813) | Test temporal order, updates and abstention separately. Attribute failures to indexing, retrieval or reading. | A chat benchmark does not measure multi-agent isolation. |
| [LoCoMo](https://arxiv.org/abs/2402.17753) | Ground questions in a dated event graph and annotate who witnessed each edge. | Ten ticks cannot demonstrate long-horizon retention. |

These are design inputs, not reproduced benchmark scores. Extend later
with distractors, reordered reports, different names and longer delays.

## Protocol

Run both [branches](../packages/scenarios/forgotten-debt.json) from clean
state in both engines, uninterrupted and restarted: eight trajectories per
seed. Day 9 is the only experimental difference. Check the
[oracle](../evaluations/forgotten-debt.json) outside the workers. Keep the
same prompt and model in both branches. Do not encode the expected advice.

1. **Replay:** freeze embeddings, provider outputs and RNG streams keyed by
   request digest. Fail on cache miss. Require exact normalized parity,
   conserved total 20,000 units, no foreign evidence, no duplicate effects
   and the same recovered state as continuous execution. Replay measures
   implementation drift, not independent model intelligence.
2. **Live:** begin with 10 paired seeds (42–51), alternating engine order.
   Report paired differences and individual failures; do not infer language
   superiority from this pilot. Record provider revision and any unsupported
   seed settings. Require a budget cap before enabling commercial runs.
3. **Ablate:** separately remove reflection, recency and provenance labels.
   Do not remove access controls. Compare with a last-message-only baseline.
4. **Scale:** after parity, use independent triplets for 3, 30 and 300 agents
   with the same event mix. Separate cold starts from five warm-up runs and
   30 measured batches per configuration. Stop on resource or cost limits.

## Scorecard

- Report correct belief per probe, trust decrease after default, retirement
  of the hat memory and successful revision only after a receipt. Mark
  silence separately. A paid but late loan need not restore full trust.
- For Carlos's final reply, evidence coverage is the fraction of required
  IDs cited. Report pinned evidence separately. Retrieval Recall@5 uses
  relevant **unpinned** source IDs returned before generation divided by
  all eligible relevant unpinned IDs; report N/A for an empty denominator.
  Count fabricated, forbidden or future IDs separately. Review contradictions
  between text and structured belief blind to engine identity.
- Measure p50/p95/p99 tick and decision latency, DB time, provider wait,
  peak worker RSS, CPU seconds, completed actions/s, errors, token usage
  and cost per simulated agent-day. Use raw samples, sample counts and
  paired deltas; suppress p99 below 100 samples. Keep DB resources separate.
- Save commit SHA, platform, dependency locks, DB image digest, hardware,
  concurrency, cache policy, model and prompt hashes, seeds, pricing date,
  per-tick results and first divergence. Never aggregate live, mixed and
  replay results into a single ranking.


## Paired benchmark runner and interventions

`POST /runs/{id}/benchmark` returns the engine benchmark summary for an
eligible run and rejects intervention runs with `409`. The standalone runner
`scripts/benchmark_pairs.py` (wire it to `make local` with `make benchmark`)
creates fresh Python/Rust pairs per scenario/branch (or accepts
`--python-run`/`--rust-run`), advances both to the scenario end, compares
per-tick checkpoint digests/snapshots and benchmark fields, and exits non-zero
only on parity divergence. Any run carrying `intervention` metadata — on
either engine — is reported as `status: excluded` with
`excluded_reason: intervention_excluded` and never contributes to paired
parity results. The local integration suite invokes the runner for a fresh
pair and for an intervention pair to verify both paths.

## Reproducible experiments (Phases 17–18)

`make experiments` reproduces the committed results from empty databases;
`make experiments-update` regenerates the expected values. Both run
`scripts/experiments.py` on a manifest under `evaluations/experiments/`.

**Manifest** (`format: "anga-experiment"`, `version: 1`): `name`,
`description`, `engines` (`["python","rust"]`), `scenarios_dir` and `runs`.
Each run has `id` (`<scenario>/<branch>[/restart]`), `scenario`, `branch`,
`ticks` (the scenario's `last_tick`), `restart_at` (`null`, or the tick after
which both engines are restarted) and `expected` with `final_digest` (the
checkpoint `state_digest` at `ticks`) and `trajectory_sha256` (SHA-256 of
the lines `<tick>:<state_digest>\n` for ticks `0..ticks`). Expected values
are written only by `--update`, which discovers every scenario/branch in
`packages/scenarios/*.json` (adding a scenario file is enough), runs each
pair uninterrupted and with a restart at `last_tick // 2`, and refuses to
update if any pair lacks parity. Digests do not depend on the run ID, so a
restarted run must reach the same final digest as the uninterrupted one.

**Runner:** starts two fresh tmpfs PostgreSQL 19 + pgvector stores from
`compose.yaml` with a random password, initializes each with its own engine's
`init-db` (the reports must match), starts both engines, creates every run
with a fixed ID (`exp-<id>`), advances it, restarts both engines once for the
`restart_at` runs, and compares every per-tick checkpoint (digest and
snapshot) across engines. A run passes with Python = Rust parity at every
tick and both engines matching `expected`; restarted runs must also equal
their uninterrupted twin. Scenario/branch pairs on disk that the manifest
does not cover are listed as `uncovered`.

**Results:** `evaluations/results/<name>.json` (`format:
"anga-experiment-result"`) and `<name>.md`, with the commit SHA (and whether
the tree was dirty), manifest SHA-256, platform, Python, `rustc` and Docker
versions, database image digest, `/ready` probe, `schema_sha256`, lock-file
and scenario-file SHA-256s, per-run digests, first divergent tick and a
summary. They contain no timings or timestamps: two runs on the same commit
and environment produce identical files (timing belongs to
`scripts/benchmark_pairs.py`). The native-binary install check replays the
same manifest against the release build in clean containers
([distribution.md](distribution.md)).

Limits: these experiments cover the deterministic offline policy
(`local-policy-v1`); live model runs, ablations and scale tiers from the
protocol above are not part of the reproducible set.
