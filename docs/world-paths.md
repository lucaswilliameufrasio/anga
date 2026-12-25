# World obstacles, paths and need memories

Two opt-in additions to the [world layer](runtime.md#world-clock-needs-and-movement-quay-days):
blocked cells that residents walk around, and need episodes that become the
resident's own memories. Both engines implement them identically, every value
is an integer, and a world that uses neither keeps its trajectories,
snapshots and digests: `quay-days` and every other scenario still match the
digests in `evaluations/experiments/baseline.json`.

| Piece | Python | Rust |
| --- | --- | --- |
| Validation, `block`, movement | `anga_python/world.py` | `src/world.rs` |
| Shortest paths | `anga_python/world_path.py` | `src/world_path.rs` |
| Need episodes | `anga_python/world_needs.py` | `src/world_needs.rs` |
| Shared fixtures | `packages/fixtures/world-validation.json`, `packages/fixtures/world-paths.json` | same |
| Integration check | `engines/python/world_path_checks.py` | same runs, compared |

## Obstacles

`world.obstacles` is an optional list of at most 256 rectangles
`{x, y, width = 1, height = 1}` that must fit inside the grid (unknown keys,
non-integers and zero sizes are `422`). Rectangles may overlap. A world is
rejected when a place lies on a blocked cell or when any place cannot reach
every other place.

The scripted, branch and intervention event `block` (`x`, `y`, optional
`width`/`height`) closes one more rectangle while the run is going. It is
accepted only in world scenarios and validated statically against the
declared obstacles (`422` when it covers a place, leaves the grid or cuts a
place off). When it is applied, the check is repeated against the run's
current obstacles: two closures that are fine alone but together cut the
map fail that tick with `409` and the tick rolls back. Like other core
events it is perceived by its `visible_to` residents (default: everyone).

The stored world, and therefore the snapshot, gains
`obstacles: [{x, y, width, height}]` (declaration order, then closures in
the order applied) only when there is at least one. Forks restore it from
the checkpoint.

## Movement and tie-breaking

Without obstacles nothing changes: residents step X first, then Y, and the
nearest food is chosen by Manhattan distance.

With obstacles, every target gets a breadth-first distance field over the
open cells (4 neighbours). Each step moves to the neighbour with the
smallest distance to the target; ties prefer **east, west, south, north**.
On an empty grid that order reproduces the legacy X-then-Y walk, which the
fixture case "an obstacle off the route keeps the legacy walk" pins. The
nearest food is the place with the smallest path distance, ties by place ID.

Two edge cases come from closures:

- A resident standing on a cell that was just closed steps off it onto the
  reachable neighbour closest to the target.
- A resident with no reachable neighbour (closed in) steps as on an empty
  grid, X first, then Y, through blocked cells until it rejoins the open
  grid. Places are always open and connected, so this always ends.

`packages/fixtures/world-paths.json` pins nine walks (legacy order, west and
north preference, equal detours around a wall preferring south, a river
crossing, nearest food by path instead of Manhattan, equal food distance by
place ID, closed under the resident, closed in) and seven `block` cases.
The Rust unit tests and the Python suite replay all of them.

### Cost

A step computes at most one field per target place (at most 64) and only
when obstacles exist; each field is one breadth-first pass over at most
64 × 64 cells. Measured by `world_path_checks.verify_cost` on a generated
64 × 64 world with 64 places (32 with food), eight snake-like walls, 256
residents at speed 8 and need memories on. Timings are full HTTP advances,
PostgreSQL included, on a Ryzen 9 7900 with a debug Rust build, while other
workloads shared the machine. Each run prints its own numbers.

| Engine | Mean per tick | Max per tick |
| --- | --- | --- |
| Python | 276 ms | 463 ms |
| Rust | 279 ms | 453 ms |

The pure Python step for that world takes about 67 ms with the walls and
4 ms without them. The check fails above 5 s per tick and compares the final
digest across engines. The default population cap of 256 residents
([runtime](runtime.md#population-cap)) and the 64 × 64 grid bound the cost.

## Need memories

`world.need_memories: true` (default `false`) turns need episodes into the
resident's own memories. An episode is the time a need spends below its
threshold (`hungry_below` for satiety, `tired_below` for energy). Residents
then carry `hungry_since` and `tired_since` (the tick the episode started,
or `null`) in the stored world. With the flag off neither key exists.

After the world step, for each active resident in `agent_id` order and for
satiety then energy:

| Moment | Event | Memory (`<event>_<agent>`, episodic, direct) | Emotion |
| --- | --- | --- | --- |
| The value crosses below the threshold | existing `need_<agent>_<need>_<tick>` | "I got hungry at Estaleiro." / "I got exhausted on the way to Casa da Bia." (importance 0.6, affect 0.4) | `hardship`, intensity 0.5 |
| The value is back at or above the threshold | new `relief_<agent>_<need>_<tick>` with `need`, `place`, `waited_minutes`, `value` | "I finally ate at Mercado da margem after 17 hours hungry." / "I finally rested at …" (importance 0.5 to 1.0 and affect 0.3 to 1.0, growing with the wait up to 12 hours) | `relief` when the wait is at least 3 hours, intensity growing to 1.0 at 12 hours |

A resident who starts below a threshold has the wait counted from tick 1
with no start memory. A need can only rise at a place, so the relief always
names where it happened. That gives at most two memories per episode, never
one per tick.

Each memory comes with a perception of its event and cites that event as
evidence. Events, perceptions and memories are visible only to the
resident. They go through the subsystem effect path
([subsystems.md](subsystems.md)), so the usual checks apply (owned evidence,
no duplicate IDs). Because of that path they also follow the
[same-tick composition](composition.md) rules: if an `overdue` loan makes
the resident feel `default` in the tick they get hungry, the `hardship`
appraisal composes with it, and the superseded row is in `cognition_merges`.
The world step runs after scripted events, rents and wages and before
subsystem steps. `hardship` (valence −0.35, arousal 0.3) and `relief`
(0.3, −0.15) are two new appraisals, also accepted by
`POST /runs/{id}/emotions/appraise`. `database/subsystems.sql` widens the
appraisal check for them.

What changes downstream, through existing mechanisms only:

- **Retrieval.** `POST /runs/{id}/memories/retrieve` ranks by similarity,
  importance, recency and affect. A longer wait means more importance and
  affect, so after the closed footbridge Cauã's relief memory ranks first
  for "hungry at the market", with a higher score than in the open branch.
- **Emotion.** Valence and arousal move with every episode, decay as usual
  and show in `emotions/query` and in snapshots.
- **Model context.** A model reply's request context lists the resident's
  unretired memories and current emotion, so the episode reaches it too.
  The request digest changes with it, so old cassettes for such a resident
  no longer match.
- **Retention.** Day-end maintenance keeps or retires these memories by
  their importance, like any other memory.

## Scenario `footbridge`

[`footbridge`](../packages/scenarios/footbridge.json) puts a river across a
12 × 8 grid (24 ticks per day, 24 ticks from 06:00). The footbridge at
(6, 2) is the short way and a second crossing at (6, 7) the long way. Cauã
builds boats on the west bank and eats at the market across the river. Bia
cooks there and never crosses.

- `open`: Cauã gets hungry at the boatyard at tick 6, crosses the
  footbridge, reaches the market at tick 11 and is relieved at tick 13
  ("after 7 hours hungry").
- `closed`: at tick 3 the footbridge closes (`block`, perceived by both).
  Cauã gets hungry at the same moment, walks south to the far crossing,
  reaches the market at tick 21 and is relieved at tick 23 ("after 17 hours
  hungry"), with a stronger `relief` emotion and a higher-ranked memory.

Bia's trajectory is identical in both branches and she learns nothing about
Cauã's hunger.

The integration check covers both branches on both engines, the obstacle and
relief payloads, owner-only perceptions and memories, evidence, emotions,
retrieval scores, a fork at tick 10 in the middle of the episode (it keeps
`hungry_since` and reaches the same final digest), closing the footbridge
by intervention (it reproduces the closed episode), composition with an
injected overdue loan, static (`422`) and runtime (`409`) `block`
rejections, a `block` in a scenario without a world (`422`), canonical
Python/Rust parity, and persistence across an engine restart.

## Web (`/world`)

`/world` opens Quay Days by default; the scenario switch (or
`?scenario=footbridge`) shows Footbridge, and each scenario compares its own
two branches. The map draws obstacles present at tick 0 as a river with
sandy banks, a one-cell gap in a channel as a plank footbridge and cells
closed later as a striped barrier. The art is generated by
`apps/web/scripts/generate-world-sprites.mjs` into the same spritesheet.
Roads and the animation between ticks follow the same shortest-path rule
as the engines (`apps/web/src/lib/world/model.ts`), so residents walk around
the river instead of sliding across it. The inspector shows
`hungry_since`/`tired_since`, the resident's own need memories with
evidence and emotion, and `relief`/`block` events. The Lab links a
footbridge run to its map. The E2E journey is
`apps/web/e2e/world-paths.spec.ts`.

## Limits

- Movement is still one cell per step on a grid. There is no congestion
  between residents, no diagonal moves and no cost per terrain. Distance
  fields are recomputed every tick rather than cached between ticks.
- Obstacles can be closed but not reopened.
- Only satiety and energy produce episodes. Their texts are fixed English
  sentences with place titles, and no automatic dialogue mentions them unless
  a model profile retrieves them.
