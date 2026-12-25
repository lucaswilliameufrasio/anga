# Angá design system · Costa clara · 2026-12-19

Owner-selected direction: **1 — Costa clara**, chosen from the second research
round after the first three proposals were rejected. Composition C still holds:
two independent full-viewport workspaces, one simulation. This file is the
token and component source of truth; `docs/design.md` keeps the reference
research and direction rationale.

## Product split

| Workspace | Role | Climate | Theme |
|---|---|---|---|
| **Jandaia** | Follow the city and a resident | Vivid daylight coastal pixel diorama, glass dark-indigo HUD | `theme="jandaia"` |
| **Angá Lab** | Find the first divergence in an experiment | Calm graphite scientific instrument with neon data marks | `theme="lab"` |

Both use the same semantic token names, spacing, focus rules and component
geometry. Values change per theme. The workspace switch preserves run, branch,
selected resident, tick, cursor and live/replay mode. Lab works without a city
or spatial data.

## Typography

Fonts ship locally from `apps/web/static/fonts/` (SIL Open Font License 1.1).
No runtime network font requests.

| Token | Family | Weights | Use |
|---|---|---|---|
| `--font-display` | `Jersey 10` | 400 | Jandaia wordmark and tick numerals only. Never body copy. |
| `--font-ui` (Jandaia) | `Sora` | 400, 500, 600, 700 | Jandaia UI, headings, body, buttons |
| `--font-ui` (Lab) | `Inter Tight` | 400, 500, 600, 700 | Lab UI, headings, body, buttons |
| `--font-mono` | `JetBrains Mono` | 400, 500, 600 | IDs, hashes, counts, labels, ticks, table figures |

Scale (desktop, 1440×900 reference):

| Role | Size / line-height | Weight | Notes |
|---|---|---|---|
| Display wordmark | 29 px / 1, tracking .04em | 400 Jersey 10 | uppercase `ANGÁ` |
| Screen title | 31 px / 1.05, tracking −.02em | 600 `--font-ui` | Lab h1 |
| Resident name | 23 px / 1.1, tracking −.015em | 600 | inspector |
| Quote | 22 px / 1.35, tracking −.018em | 500 | dialogue evidence |
| Body/subtitle | 13–14 px / 1.4 | 500 | |
| Section label | 11 px / 1.2, tracking .11em | 600 mono | uppercase |
| Table/feed data | 12 px / 1.2 mono | 500 | |
| Fine print | never below 10.5 px | 500 | AA contrast required |

## Color tokens

### Jandaia — daylight coast

Source palette: saturated Sea of Stars/Eastward daylight pixel scenes, glass
indigo HUD kept neutral so the scene carries color.

| Token | Value | Role |
|---|---|---|
| `--panel` | `rgba(8,19,34,.84)` + blur(20px) | glass surfaces |
| `--panel-solid` | `#0A1424` | fallback / solid panels |
| `--panel-2` | `rgba(255,255,255,.075)` | inset blocks |
| `--border` | `rgba(255,255,255,.17)` | 1 px panel edge |
| `--hair` | `rgba(255,255,255,.13)` | row dividers |
| `--text` | `#F6F9FC` | primary text |
| `--muted` | `#BCC9D5` | secondary text |
| `--accent` | `#FF7A59` | action, active tab, selected tick |
| `--accent-ink` | `#200C06` | text on accent |
| `--accent-soft` | `rgba(255,122,89,.16)` | active tick wash |
| `--accent-2` | `#4FD1C5` | info, trust bars, pin icon |
| `--success` | `#9BE564` | paid belief, completed status |
| `--success-bg` | `rgba(155,229,100,.16)` | chip fill |
| `--success-border` | `rgba(155,229,100,.38)` | chip edge |

Scene palette (assets, not UI chrome): sea `#2FB9BC` / `#0F7C8C`, roofs
`#D85A3A` / `#2F8F94`, walls `#E86A4A` / `#E8B04C` / `#EDF0E8` / `#E88FA0` /
`#4F97C7`, foliage `#2F7449` / `#63B86B`, ink outline `#14243B`.

### Angá Lab — graphite instrument

Source palette: Rerun Viewer graphite framing and Arize Phoenix chroma on dark,
without copying either identity.

| Token | Value | Role |
|---|---|---|
| `--bg` | `#0A0C10` | canvas |
| `--side` | `#0D1015` | left rail |
| `--top` | `#0B0D12` | top bar |
| `--panel` | `#11151B` | cards/rail blocks |
| `--panel-2` | `#171D25` | inset blocks/chips |
| `--border` | `#222A35` | hairlines |
| `--border-2` | `#313B49` | controls/selected edges |
| `--text` | `#F2F5F8` | primary text |
| `--muted` | `#93A0B1` | secondary text |
| `--faint` | `#8492A3` | micro labels (still ≥ 4.5:1) |
| `--accent` | `#F45BCB` | action/selection, Python series |
| `--accent-ink` | `#1B0716` | text on accent |
| `--py` / `--py-soft` | `#F45BCB` / `rgba(244,91,203,.18)` | Python lane/data |
| `--rust` / `--rust-soft` | `#BDEE4B` / `rgba(189,238,75,.16)` | Rust lane/data |
| `--cyan` | `#56CFE1` | info, trust bars |
| `--warm` | `#FF8A4C` | dialogue/warnings |
| `--ok` | `#8FE388` | success text/dots |
| `--ok-bg` | `rgba(143,227,136,.12)` | success chip fill |
| `--ok-border` | `rgba(143,227,136,.28)` | success chip edge |

Series rules: data colors identify engines/runs only. Never use color as the
only status signal; pair with text (`paid`, `idêntico`, `0 divergências`).

## Contrast contract

All pairs below pass WCAG AA for normal text (≥ 4.5:1), checked 2026-12-19:

- Jandaia: text/panel 17.5:1 · muted/panel 10.9:1 · ink on coral 7.3:1 ·
  coral/panel 7.2:1 · cyan/panel 9.9:1 ·
  success/panel 12.1:1.
- Angá Lab: text/panel 16.7:1 · muted/panel 6.9:1 · faint/panel 5.8:1 ·
  magenta/panel 6.3:1 · lime/panel 13.5:1 · cyan/panel 9.9:1 ·
  success/panel 11.8:1.

Glass panels are composited over scene pixels; during implementation verify
the worst-case bright scene area behind glass still keeps muted text ≥ 4.5:1
(raise panel opacity to `.88` if needed).

## Space, shape, elevation

- Spacing scale: `4, 8, 12, 16, 20, 24, 32, 40` px.
- Desktop stage reference 1440×900; main horizontal padding 24 px (Jandaia)
  and 28 px (Lab). Dense row height 31–37 px; control heights 32–40 px;
  primary CTA 46 px; touch targets ≥ 44 px on mobile.
- Radii: Jandaia/Lab panels `16 px`/`12 px` respectively; inner blocks 10 px;
  chips 6–8 px; pills 999 px. Jandaia uses frosted glass
  `blur(20px) saturate(1.2)` + long soft shadow; Lab uses flat hairline panels
  with at most `0 12px 30px rgba(0,0,0,.18)`.
- Icons: inline stroke SVGs, 1.7–1.9 px stroke, currentColor. Logo mark is a
  3-block pixel glyph (coral, aqua, white on transparent) drawn from an 8×8
  viewBox with crisp edges; no third-party marks.
- Focus ring: `outline: 2px solid var(--accent-2)` (Jandaia) /
  `var(--accent)` (Lab), offset 2 px, never removed. All interactive elements
  are native buttons/links with visible PT-BR/EN labels.

## Components

### Jandaia (`/`)

- **Top bar**: floating over scene; brand glass pill (logo, `ANGÁ` wordmark,
  divider, `Jandaia` + run label), workspace switch (Jandaia active, Angá Lab
  link), live/replay status pill with dot + tick.
- **Place chip**: pin icon + place/sector, top-left under bar.
- **City viewport**: full-bleed original pixel-art scene rendered in PixiJS
  (`pixi.js` v8, WebGL/Canvas fallback). Resident sprites and selection ring
  are Pixi layers; DOM overlay provides an accessible resident list/markers.
  Selected resident gets a ring at the feet, a name tag above the head and a
  pressed state on the accessible marker so selection is never color-only.
- **Resident inspector**: 356 px glass panel, right 24 px, top 92 px, bottom
  24 px. Sections: selected label + tick chip; 56 px pixel avatar, name, role;
  dialogue quote block (accent eyebrow, 17 px quote, attribution); belief
  block (success chip + evidence mono chip + confidence/source); relationship
  metrics (label/value rows with 6 px bars: trust cyan, affection coral,
  attraction green); recent memories (mono IDs + provenance, hairline rows);
  bottom CTA `Abrir no Angá Lab` (coral, ink text, 46 px, arrow).
- **Timeline scrubber**: bottom-left glass bar spanning to 12 px before the
  inspector; round coral play button, ticks 0–10 with dots; done ticks use
  text color, active tick 10 is a coral pill with dark numeral, status
  `10 / 10` + `concluído` success chip. Keyboard: left/right step ticks,
  Home/End jump, Enter/Space activates.
- **Mobile (< 900 px)**: top bar wraps to brand + status on row 1 and switch
  on row 2 (or switch in menu); city viewport becomes a 16:10 top region with
  the selected resident centered; inspector becomes a bottom sheet under the
  map in document flow (no fixed overlap); timeline becomes a full-width
  sticky bottom scrubber; tap targets ≥ 44 px.

### Angá Lab (`/lab`) — expansion after the first validated screen

- 234 px left rail: brand, experiment meta, 4 runs with engine dots + tags,
  environment key/values, checkpoint digest block, `Abrir Jandaia` switch.
- Top bar: breadcrumb, replay/live segmented control, export ghost button,
  primary `+ Novo experimento` (magenta fill, ink text).
- Main: title `Python × Rust`; timeline panel with shared tick axis 0–10,
  Python (magenta) and Rust (lime) lanes, checkpoint dots each tick, event dots
  at ticks 1/2/5/6/9/10 and event band labels `lend/hat/late/claim/repay/reply`;
  selected tick column wash + accent label.
- Detail grid: left dialogue card (quote, dialogue/evidence chips, belief,
  relationship metrics, memory rows, evidence chain `payment_carlos → paid ·
  0.99 → reply_question_carlos → say · 0 tokens`, card footer); right runs card
  (runs table with engine dots + status chips, stream feed rows with seq/tick/
  kind/detail, card footer).
- Lab works for non-spatial experiments: hide Jandaia switch/city actions and
  omit place references.
- Mobile: rail becomes top summary + horizontally scrollable run chips;
  timeline and cards stack single-column; table and feed horizontal scroll
  with sticky first column where needed.

### Shared states

Every data view defines: loading skeleton (no layout shift), empty (Lab
non-spatial / no runs), error with retry, disconnected with reconnect action,
paused/replay, restricted (participant cannot see other residents' memories or
evaluator data). Loading/error copy uses plain language; no fake data shown as
live. Demo data must be labelled `exemplo`/`sample`.

## Motion

- Jandaia: 180–240 ms ease-out for panel/tick selection, 120 ms marker press,
  subtle 8 s opacity pulse on selection ring; optional water/sprite ambient
  motion later in PixiJS ticker.
- Lab: 140 ms hover/selection transitions; no decorative looping motion.
- `prefers-reduced-motion: reduce` disables pulse, parallax and transitions
  longer than a cross-fade; timeline stepping still updates immediately.

## Internationalization

- Default locale `pt-BR`; English `en` complete for every visible string,
  including aria-labels, status chips, provenance labels (`direct`, `reported`,
  `inferred`), timestamps and empty/error states. Locale persists per session;
  no string concatenation for grammar-sensitive sentences. Dates/numbers use
  `Intl` formatting; JSON IDs/hashes stay verbatim.

## Assets and provenance

- Preview scene in `docs/visual-directions/1-costa-clara-jandaia.png` is
  original programmatic pixel art generated for this project (no third-party
  sprites). It is a design reference, not a shipped asset.
- Shipped fonts: `Jersey 10`, `Sora`, `Inter Tight`, `JetBrains Mono` under
  SIL OFL 1.1; keep license files alongside `apps/web/static/fonts/`.
- No reference game's palette, artwork, logo or UI layout is copied. PixiJS
  renders original/CC0-compatible art only.
- The world spritesheet `apps/web/static/sprites/quay-block.png` (16 px
  terrain tiles, 32 px buildings, 16 px two-frame residents) and the
  `rosa`/`davi`/`noemi` avatars are drawn from rectangles and a seeded
  generator by `apps/web/scripts/generate-world-sprites.mjs`; rerun it to
  regenerate. Frame coordinates live in `src/lib/world/sprites.ts`.

## Implementation tokens

`apps/web/src/lib/styles/tokens.css` mirrors this document:
`:root` / `[data-theme="jandaia"]` / `[data-theme="lab"]` custom properties,
with `--font-display`, `--font-ui`, `--font-mono`, surfaces, text, accents,
series, radii, spacing and motion tokens. Components consume tokens only; no
hard-coded palette values in route components.

## Implemented slices — 2026-12-19

### Slice 1 — tokens + Jandaia shell

- `apps/web` created with the official SvelteKit CLI (`npx sv create
  --template minimal --types ts --add prettier eslint`), SvelteKit 3.2, PixiJS
  8.24 loaded dynamically and `@sveltejs/adapter-node`. Fonts + OFL texts ship
  in `apps/web/static/fonts/`; original scene and avatars in
  `apps/web/static/scenes/` and `static/avatars/`.
- `src/lib/styles/tokens.css` + `base.css` hold the Costa clara tokens, type
  faces, focus ring and reduced-motion reset.
- Jandaia (`/`): PixiJS scene with `<img>` fallback; DOM hotspots for Carlos,
  João and Maria; ring + name tag (not color-only); glass inspector; playback
  timeline; PT-BR/EN toggle; workspace switch preserves state through URL
  parameters.

### Slice 2 — real API wiring + Angá Lab (`/lab`)

- **Server proxy**: `src/routes/api/engine/[engine]/[...path]/+server.ts`
  forwards allowlisted JSON `runs/...` paths to the local engines through
  Node, stripping browser `Origin` (engines reject it and omit CORS) with a
  64 KiB body limit, 15 s timeout, `application/json` only and `503` when an
  engine is unreachable. `src/env.ts` (`@sveltejs/kit/env`) declares:
  `ANGA_PYTHON_URL` (default `http://127.0.0.1:8101`), `ANGA_RUST_URL`
  (`http://127.0.0.1:8102`), and optional public `PUBLIC_PYTHON_WS_URL` /
  `PUBLIC_RUST_WS_URL` (fallback `ws://<hostname>:8101|8102`).
- **Engine client** (`src/lib/engine/`): typed state, checkpoint, stream,
  model-profile, advance and run creation calls; idempotent sample setup
  (`fd-receipt-py`, `fd-receipt-rs`, `fd-rumor-py`, `fd-rumor-rs`, Carlos
  profile `local-policy-v1`, advanced to tick 10); checkpoint loading for
  ticks `0..current_tick`; HTTP stream loader; WebSocket subscriber with cursor
  resume and reconnect. `view.ts` derives active belief, relationship
  interval, active/retired memories and dialogue events only from real
  checkpoint snapshots (no fixture data; owner visibility preserved).
- **Jandaia** now loads real `state` + historical `checkpoints`; timeline
  seeks across checkpoint ticks; resident selections show real memories,
  beliefs and relationship values; replay/live mode toggles the stream
  subscription; URLs carry `engine`, `run`, `tick`, `resident`, `mode`, `lang`.
- **Angá Lab** is full: 234 px rail with experiment meta, 4 real runs,
  environment and checkpoint digest; shared-axis timeline with Python/Rust
  lanes, per-tick checkpoint digests, event markers/labels and clickable
  ticks; divergence count and parity chip; dialogue/evidence card with
  resident tabs, real quote/memory, belief, relationship bars, memories,
  evidence chain and footer; clickable runs table; stream feed (HTTP replay,
  WebSocket when `ao vivo`); JSON export; refresh; loading, empty (prepare
  runs), error/retry, partial-engine banner and empty tick states. Mobile
  (≤ 920 px) stacks the rail, uses a 2-column run grid, fits the timeline and
  table without horizontal clipping, wraps the stream rows and keeps controls
  reachable.
- **Captures**: `docs/screens/jandaia-1440x900.png`,
  `jandaia-390x844.png`, `lab-1440x900.png`, `lab-390x844.png`,
  `lab-live-1440x900.png`.

### Slice 3 — live runs + tick advance (2026-12-19)

- Lab topbar `Nova execução` creates a fresh Python/Rust pair with unique ids
  `live-<branch>-<py|rs>-<suffix>` at tick `0` (Carlos profile configured,
  `local-policy-v1`), selects the Python run and switches to `ao vivo`. The
  sidebar/table show the 4 baseline runs plus the active live pair (max 6
  rows; starting another live pair replaces the previous one in the view).
- Main header `Avançar tick` and `Até o fim` advance both live-pair runs
  (`POST /runs/{id}/advance`) and refresh state/checkpoints while the
  WebSocket subscription stays connected; the feed receives each new
  `event`/`maintenance`/`checkpoint`/`dialogue` entry live. Baseline demo runs
  are already complete, so their advance buttons stay disabled with a hint.
- Timeline/legend/heading reflect live progress (`1 checkpoint`, then
  `2 checkpoints`, …), parity chip shows `aguardando par` while one engine is
  ahead, `0 divergências` once both checkpoints match, and the selected tick
  follows the latest tick when the user was at the live edge.
- `engine`, `run`, `tick`, `resident`, `mode` and `lang` survive Lab ↔ Jandaia
  navigation for live runs too; Jandaia loads any run id from the URL and
  shows `ao vivo` with a connected WS dot when carried in live mode. Long live
  run ids are ellipsized in the rail/table with the full id in `title`.
- Captures: `docs/screens/lab-live-1440x900.png` (tick 10 complete),
  `lab-live-tick0-1440x900.png` (fresh run, controls enabled) and
  `lab-live-390x844.png`.
- Verification (2026-12-19): `npm run check` / `lint` / `build` clean after the
  change; `japu verify` on `/` and `/lab` **PASS exit 0** at 1440/768/390
  (49 and 74 requests, no console/JS errors; contrast indeterminate
  52/50/50 and 31/31/31 reported separately). Browser live test (Playwright,
  final build) **PASS exit 0**: prepare baseline → create live pair → WS
  `WebSocket conectado` → advance one tick (legend 2 checkpoints, feed shows
  tick-1 event/maintenance/checkpoint) → advance to end (tick 10, paid
  dialogue, `0 divergências`, 6 runs, feed includes `diálogo`) → Jandaia
  `ao vivo tick 10` → return to Lab preserving the live run/pair → create a
  second live pair (new suffix, tick 0, still 6 runs), zero console/page
  errors. `japu run` is not used for the live step because its HTTP audit
  counts expected WebSocket `101` upgrades as failed resources (same quirk
  noted above).

### Slice 4 — live autoplay + E2E/CI (2026-12-19)

- **Autoplay** in the Lab playback group: play/pause toggle, `1×`/`2×`/`4×`
  speed selector, manual `Avançar tick` / `Até o fim` alongside; the loop stops
  at the end, on advance error, when switching runs or on switching back to
  `replay`. Speed uses a 1600 ms / multiplier interval with a 400 ms floor;
  play/pause and speed expose `aria-pressed` and PT-BR/EN labels.
- **Playwright E2E** in `apps/web/e2e/live.spec.ts` (config
  `apps/web/playwright.config.ts`, `@playwright/test` 1.66.1, Chromium):
  baseline prepare, live pair creation, WS connected, 4× autoplay to tick 10,
  real paid dialogue, `0 divergências`, feed dialogue, Jandaia round trip with
  `ao vivo` WS dot, second live pair, manual tick advance and pause, plus
  console/page error and failed-response assertions.
- **Local orchestration**: `scripts/e2e-web.sh` starts disposable engines
  (`local.py` in its own session), the built `adapter-node`
  web server on `127.0.0.1:3000`, waits for readiness, runs Playwright and
  tears both down (process group INT, 30 s drain, logs on failure).
- **Makefile gate**: `make web-install`, `make web-check` (npm ci, check, lint,
  build), `make web-e2e` (build + web-check + script), `make backend-check`
  (Rust/Python checks and integration suite); `make check` now runs
  `backend-check + web-check`.
- **CI** (`.github/workflows/ci.yml`, public repo; Actions free): `check` job
  runs `make check`; `e2e` job installs Playwright Chromium and runs
  `make web-e2e`. Actions pinned to full commit SHAs checked 2026-12-19:
  `actions/checkout` v7.0.1 (`3d3c42e…`), `actions/setup-python` v7.1.0
  (`6d4fd22…`), `actions/setup-node` v7.2.0 (`8fccf15…`); uv `0.14.0` via pip
  (verified against the locked project locally), Rust `1.100.0` via rustup,
  Node `26.14.0`, Python `3.14`. No third-party actions beyond those three.
- **Validation (2026-12-19)**:
  - `DOCKER_CONTEXT=rootless make check`: exit 0 (backend checks/tests + web
    check/lint/build).
  - `DOCKER_CONTEXT=rootless make web-e2e`: **PASS**, 1 test passed (~6 s),
    disposable engines/compose torn down (verified no containers/ports left).
  - `japu verify` on `/` and `/lab` with seeded engines: **PASS exit 0** at
    1440/768/390; contrast indeterminate 52/50/50 and 31/31/31 reported
    separately.
  - Captures refreshed: `docs/screens/lab-1440x900.png`,
    `lab-390x844.png`, `lab-live-tick0-1440x900.png`,
    `lab-live-1440x900.png`, `lab-live-390x844.png`.

### Slice 5 — lagging engine, stop at event, reconnect E2E (2026-12-19)

- **Pair desync**: each timeline lane shows its engine's current tick badge
  (`t0`, `t1`, …); when one live-pair engine is ahead, the header chip reports
  `{{engine}} atrasado · tick N`, the main advance button becomes
  `Avançar {{engine}}` and advances only the lagging engine; `Até o fim`
  remains available and settles both engines to the last tick. Only ticks
  already reached by a lane draw event dots. Checkpoint parity chip shows
  `aguardando par` until both lanes have the selected checkpoint.
- **Stop at event**: new `Parar no evento` toggle (`aria-pressed`) in the
  playback group. During autoplay, arriving at a tick that contains a run
  event (lend, observation, overdue, message, repay or dialogue) stops
  autoplay after that tick, keeping the selection on it.
- **Advance failure isolation**: `advanceBy` now uses `Promise.allSettled`, so
  a failed engine request does not cancel the other engine; it surfaces the
  error alert, reloads partial state and stops autoplay, making the lagging
  engine explicit for recovery.
- **E2E coverage** (`apps/web/e2e/live.spec.ts`): adds stop-at-event autoplay
  to tick 1, full 4× completion, WebSocket close-and-reconnect via an injected
  socket tracker, forced Rust advance failure (route abort) → `Rust atrasado`
  → `Avançar Rust` → `0 divergências`/digest identical/alert cleared, manual
  pause, and Jandaia round trip. Playwright still asserts zero unexpected
  console/page/HTTP errors.
- **Validation**: `DOCKER_CONTEXT=rootless make web-e2e` **PASS** (1 test,
  ~8.7 s) with disposable engines/containers cleaned; `npm run check` / `lint`
  / `build` clean; `japu verify /` and `/lab` **PASS exit 0** at
  1440/768/390 (contrast indeterminate reported separately); screenshots
  refreshed. CI run for prior commit `76d850a` completed **success** (both
  jobs); this slice triggers a new CI run on push.

### Slice 6 — fork + branch switch (2026-12-19)

- **Branch switch** in the Lab rail (`receipt` / `rumor` segmented control)
  selects the corresponding baseline pair for the current engine; the active
  branch drives the comparison eyebrow, runs table and lane selection.
- **Fork pair**: sidebar `Fork` opens an accessible modal (`role="dialog"`,
  Escape/Cancel, range-validated number input) defaulting to the selected tick
  and bounded to `0..current_tick`. Submitting calls
  `POST /runs/{parent}/fork` for both loaded pair parents, creating a new
  comparable pair `fork-<branch>-<py|rs>-<suffix>` at the chosen tick; both
  fork runs restore the parent checkpoint, model profile and stream prefix.
  The new pair starts at that tick with lineage chip
  `fork de <parent> · tick N`; its advance/autoplay/lagging controls work like
  any other pair, and advancing to a parent tick reproduces the parent digest.
- **Generic pair ids**: client parsing now covers `live-*` and `fork-*`
  (`parsePairRunId`, `pairRunId`, `pairRunSpecs`, `extrasForSelection`,
  `pairSpec`), so URLs/workspace switches reload dynamic fork pairs too.
  Per the engine contract at that time fork kept the parent branch; Slice 9
  adds branch-changing forks and the non-spatial scenario.
- **E2E**: second Playwright test covers invalid/valid fork tick, modal
  close, fork lineage/digest parity with the parent at tick 5, branch
  switching receipt ↔ rumor and selected-run assertions.
- **Validation**: `DOCKER_CONTEXT=rootless make web-e2e`: **2 passed** (~9 s);
  `japu verify /` and `/lab`: **PASS exit 0** at the three widths; screenshots
  added (`docs/screens/lab-fork-1440x900.png`, `lab-fork-modal-1440x900.png`).
  Non-spatial Lab content was added in Slice 9 once the engine contract
  accepted `escrow-relay`.

### Slice 7 — same-origin WebSocket proxy + web container (2026-12-19)

- `apps/web/server.js` is now the production entrypoint (`npm start`): it
  serves the adapter-node build and handles HTTP `upgrade` for
  `/api/ws/{python|rust}/runs/{id}/stream/ws`, forwarding to the loopback
  engines with `Origin` stripped and returning 404/502/503 for invalid or
  unavailable upstreams. Upgraded sockets are tracked and destroyed on
  SIGINT/SIGTERM. The browser client defaults to the same-origin path
  (`ws(s)://<host>/api/ws/<engine>`); `PUBLIC_*_WS_URL` remains an optional
  override. Vite dev proxies the same paths.
- `scripts/e2e-web.sh` and the `make web-e2e` target run through `server.js`,
  so the Playwright live/reconnect tests exercise the real same-origin
  WebSocket proxy end to end.
- Deployment artifacts: `apps/web/Dockerfile` (multi-stage Node 26 build +
  runtime), `apps/web/.dockerignore`, and root `compose.web.yaml`
  (`network_mode: host` on Linux so the proxy reaches host loopback engines;
  env `ANGA_PYTHON_URL`, `ANGA_RUST_URL`, `ORIGIN`, optional WS overrides).
- Validation (2026-12-19): `DOCKER_CONTEXT=rootless make web-e2e` **2 passed**
  (~9.3 s) through the proxy; `docker build -t anga-web:local apps/web`
  **exit 0**; `docker compose -f compose.web.yaml config` valid. No local
  containers/ports left after tests.
- Implementation is covered by Slice 8 below (OIDC login, session cookies,
  participant membership/role checks and restricted views).

### Local checks — 2026-12-19

Engines ran locally with `DOCKER_CONTEXT=rootless make local` and disposable
PostgreSQL/pgvector stores. Seeding the receipt runs produced identical tick-10
state digests on Python and Rust (`9895224d…`).

- `npm run check`: 0 errors, 0 warnings. `npm run lint`: Prettier + ESLint clean.
- `npm run build`: adapter-node build succeeds (only Vite's >500 kB chunk
  warning for the dynamically loaded PixiJS chunk).
- `japu verify http://127.0.0.1:3000` (Jandaia, real data): **PASS, exit 0**
  at 1440×900, 768×1024, 390×844; HTTP 200 (49 requests), no console/JS errors.
  Contrast indeterminate 52/50/50 (glass over scene image), reported
  separately; worst-case panel-over-white ratios remain ≥ 4.5:1 (see contrast
  contract above).
- `japu verify http://127.0.0.1:3000/lab`: **PASS, exit 0** at the same three
  sizes; HTTP 200 (74 requests), no console/JS errors; contrast indeterminate
  31/31/31, reported separately.
- `japu run` flow A (20 steps): **PASS, exit 0** — select João, real tick-5
  memory, open Lab preserving `João · tick 5`, Maria's empty tick-5 state,
  seek tick 10, real dialogue/attribution, switch to the rumor run, Carlos's
  overdue belief/quote.
- `japu run` flow C (13 steps): **PASS, exit 0** — Lab rumor branch → back to
  Jandaia preserving run/tick/resident → switch to EN, real English role and
  `overdue` belief.
- **WebSocket live mode**: clicking `ao vivo` in Lab connects to the engine WS
  and reached `WebSocket conectado` (all 15 functional expects in flow B
  passed, screenshot `lab-live-1440x900.png`). `japu run` exits 1 after those
  steps because its post-run HTTP audit counts the expected WebSocket `101`
  upgrade responses as failed resources; this is a japu monitor limitation,
  reported separately rather than claimed as PASS.

### Slice 8 — server-mode OIDC, roles and restricted participant views (2026-12-19)

- `AUTH_MODE=local` (default) is loopback-only: `server.js` defaults `HOST` to
  `127.0.0.1`, refuses non-loopback binds, and hooks check loopback `Host`
  plus same-origin browser commands. `AUTH_MODE=oidc` adds a SvelteKit BFF:
  `GET /auth/login` (PKCE S256 + state/nonce signed transaction cookie),
  `GET /auth/callback` (code exchange at the discovered token endpoint,
  RS256/JWKS with one unknown-`kid` refresh, `iss`/`aud`/`exp`/`nonce`
  verification), signed HttpOnly SameSite=Lax `anga_session` (8 h, Secure on
  HTTPS), `GET /auth/session`, `POST /auth/logout` and localized
  `/auth/denied`/`/auth/signed-out` pages. Env: `AUTH_MODE`,
  `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`,
  `OIDC_REDIRECT_URI`, `OIDC_SCOPES`, `SESSION_SECRET`,
  `ANGA_MEMBERSHIP_FILE`, `ORIGIN` (see [auth.md](auth.md)).
- `ANGA_MEMBERSHIP_FILE` maps `sub` to `evaluator` (all runs, Lab and
  mutations) or `participant` (bound `agentId` + explicit `runs` allow-list;
  deny by default, re-read on every request/WS upgrade). `server.js` enforces
  session and run access on the WebSocket upgrade too and strips upstream
  cookies/authorization/origin.
- Participants get Jandaia only (`/lab` redirects, Lab link hidden, resident
  selector locked, map hotspots limited to the bound resident; auth chip in
  Jandaia/Lab top bars shows name + role and logout). The engine proxy
  permits only `ready`, `state`, `checkpoints/query` and `stream` for the
  participant's allowed runs and filters responses: own-agent rows only for
  agents/perceptions/memories/evidence/unpins/beliefs/relationships/profiles/
  emotions/reflection_sources, empty `model_profiles`, `state_digest: null`,
  visible events/dialogues only, dialogue model/usage/evidence telemetry
  stripped, stream checkpoint/maintenance entries dropped while preserving
  cursors, and WebSocket frames rewritten live (upstream compression disabled).
  Mutations return `403`; body/path `run_id` mismatch returns `409`;
  unauthenticated pages redirect to login and API/WS return `401`.
- Validation (2026-12-19): `npm test` 12/12 unit tests; `make web-e2e` passes
  local live/hardening tests and OIDC Playwright tests (fake RS256 issuer in
  `e2e/fake-idp.mjs`: login/PKCE/JWKS/nonce, bad nonce rejected, evaluator
  full/Lab, logout, step-up MFA + membership admin, refresh rotation/reuse,
  participant restricted UI/API/WS, commands and forbidden WS run).
  Real local Muira validated
  discovery, authorize→choose-account `from`, real code/token exchange,
  RS256/JWKS verification, membership role switch evaluator→participant,
  filtered checkpoint/state, WS frame filtering and logout; test rows cleaned.
  `AUTH_MODE=local HOST=0.0.0.0 node server.js` and incomplete `AUTH_MODE=oidc`
  startup both fail fast with exit 1. Details in [auth.md](auth.md).

### Slice 9 — non-spatial scenario, branch-changing fork, hardening and deploy runbook (2026-12-19)

- **Engine contract** (Python + Rust parity): scenario files are discovered
  under `packages/scenarios/` by validated ID; `forgotten-debt`
  (`receipt`/`rumor`, 10 ticks) is joined by non-spatial `escrow-relay`
  (`settled`/`delayed`, 8 ticks, agents Ada/Bruno/Cora, tick-8 automatic
  reply from Ada). `POST /runs/{id}/fork` accepts optional `branch`: target
  branch validated (`422`), idempotency/conflict checks include branch,
  fork-tick checkpoint snapshot + digest and its stream checkpoint payload
  are rewritten for the target branch, later ticks use the target schedule;
  earlier copied checkpoints stay parent history. Local suite adds both
  scenarios, retirement/balances/replies and branch-changing forks in both
  directions with canonical Python/Rust parity.
- **Lab**: new-run dialog chooses scenario (Forgotten Debt / Escrow Relay)
  and branch; scenario metadata drives title, seed/ticks/residents, branch
  buttons, dynamic agent tabs/names and Jandaia link visibility. Non-spatial
  runs show "Experimento não espacial", hide Jandaia nav/brand/link, and a
  direct Jandaia URL explains that the run belongs in the Lab. Fork dialog
  adds target-branch selection with live "Troca rumor → receipt no tick N"
  hint; created fork pairs use the target branch IDs. New original pixel
  avatar assets for Ada/Bruno/Cora.
- **Hardening**: mobile ≤920px touch-target contract (interactive controls
  ≥44px; Lab timeline scrolls horizontally at 44px cells; Jandaia timeline
  ticks 44px; auth chip/logout 44px); modal focus trap, initial focus and
  focus return for new-run/fork dialogs, Escape close, `aria-modal`; keyboard
  map/timeline checks; reduced-motion pulse/transition test. New
  `e2e/hardening.spec.ts` runs in `make web-e2e`.
- **CI/containers**: new `make web-container-check` (`compose config` + Docker
  build + remove) runs in the CI `check` job; `astral-sh/setup-uv@v10.4.2`
  cache, `Swatinem/rust-cache@v2.9.3`, npm cache and Playwright Chromium cache
  with pinned SHAs.
- **Runbook**: [`docs/deploy.md`](deploy.md) plus
  `deploy/Caddyfile.example` and `deploy/nginx-anga.conf.example` cover
  topology, secrets/membership files, Muira client registration, systemd web
  service, Caddy/Nginx TLS + WebSocket proxy, container env, smoke checks,
  rotation and rollback, troubleshooting.
- **Validation**: `DOCKER_CONTEXT=rootless make check`; `DOCKER_CONTEXT=rootless
  make web-e2e` → 6 local tests (3 live + 3 hardening) + 4 OIDC tests passed;
  `make web-container-check` passed (image removed); `japu verify` passes
  for `/`, `/lab`, `/auth/signed-out` and `/auth/denied`.

### Slice 10 — auth follow-ups and participant commands (2026-12-19)

- **Membership store/admin**: `ANGA_MEMBERSHIP_DB` (Node `node:sqlite`, table
  `members`) joins the JSON file store; live updates are re-read each request/
  WS upgrade. Evaluator-only `/admin/members` and `/api/admin/members` list,
  upsert and delete members with validation, self-lock protection, atomic
  `0600` file writes and an auth-chip `Membros` link. Admin API/page require
  step-up MFA (`user.mfa=true` from `acr_values=mfa` + `amr` check); the admin
  page shows a gate linking `/auth/step-up`.
- **Refresh tokens/MFA**: callback stores the provider refresh token encrypted
  (AES-256-GCM, HttpOnly SameSite=Lax `anga_refresh`, Path `/`, 30 d);
  `POST /auth/refresh` rotates it, rejects reuse/revocation (clearing cookies),
  verifies the refreshed ID token and preserves `amr`; hooks slide expired
  sessions from the refresh cookie; logout calls the issuer revocation endpoint.
- **Participant commands**: engine contract adds idempotent
  `POST /runs/{id}/commands` (`say`/`transfer`, active ticks `1..last_tick-1`,
  atomic balance validation, event/stream/memories/checkpoint updates) in both
  Python and Rust with parity tests. BFF allows participants only for their own
  `agent_id` (`403 agent_forbidden` otherwise); Jandaia inspector renders the
  participant composer with localized acceptance/rejection feedback and hides
  the Lab link; direct Jandaia links keep the inspector/composer in sync after
  updates.
- **Validation**: unit tests 12/12 (JSON + SQLite stores, refresh crypto, MFA
  session); `make test` (backend parity including commands, scenarios,
  branch-changing forks) passed; `make web-e2e` 6 local + 4 OIDC tests passed.

### Slice 11 — society: jobs, property, slots, interventions and real Muira UI (2026-12-19)

- **Engine contract** (Python + Rust parity): `harbor-works` non-spatial
  economy scenario (`steady`/`layoff`, 8 ticks, Inês/Tomás/Lia) with validated
  `jobs`/`properties`, automatic wage scheduling, `hire`/`fire`/`wage`/
  `sell_property` events, protected property sales and direct memories; new
  tables in `database/society.sql` (`run_jobs`, `run_properties`, `run_slots`,
  intervention columns on `runs`). Snapshot includes `jobs`, `properties` and
  active `slots`. `POST /runs/{id}/slots/claim|release` implements controller
  conflicts, idempotency, completed-run rules, slot events/stream/checkpoint
  updates and fork restore. `POST /runs/{id}/interventions` creates labeled
  fork runs with actor/origin/tick/event provenance, idempotency/conflict/
  validation rules, parent immutability and inherited provenance; fork, slots,
  economy and intervention state persist across restarts.
- **Web**: Lab adds Harbor Works scenario catalog/agents with original pixel
  SVG avatars, a responsive society panel (jobs/properties/slots/provenance,
  scrolling main instead of overlapping cards), and an `Intervir` modal that
  injects one named event into a paired fork with focus trap/Escape handling.
  Jandaia adds the participant slot panel (claim + `Devolver controle` via
  `POST /api/participant/hand-back`), BFF slot routes force `controller` to
  the session `sub` and reject foreign `agent_id`, participant projections
  keep only own slots and hide intervention metadata. Concurrent refresh
  exchanges are single-flighted (`src/lib/server/refresh.js`) so parallel
  requests do not revoke the refresh-token family.
- **Real local Muira UI validation**: disposable DB + ephemeral Muira backend
  on loopback + real Vue frontend + Angá OIDC server were driven through
  `/setup` (super-admin + TOTP enrollment/recovery codes), real client
  registration, login with TOTP/recovery second factor, consent screen,
  `/admin/members` with MFA session, admin CRUD, refresh rotation + reuse
  rejection, step-up, logout and post-logout refresh revocation (ephemeral DB:
  2 refresh tokens, 2 revoked). Cleanup removed ephemeral services/DB; user's
  local Muira service untouched.
- **Validation**: `npm test` 14/14 unit tests; `make check` passed Python/Rust
  fmt/clippy/tests/ty and web check/lint/build including society parity,
  slots, interventions and restart persistence; `make web-e2e` passed 7 local
  tests (3 hardening + 4 live including Harbor Works/intervention) + 4 OIDC
  tests (including slot claim/hand-back); `make web-container-check` passed
  (`runtime ok`); `japu verify` PASS exit 0 for `/`, `/lab`,
  `/auth/signed-out` and `/auth/denied` (contrast indeterminate reported
  separately: 52/50/50, 33/33/33, 4/4/4, 4/4/4); no leftover ports or
  containers.

### Slice 12 — resolve Phase 13–14 limits: slot command gate, market/rent, multi-event interventions and benchmark runner (2026-12-19)

- **Slot command gate**: `POST /runs/{id}/commands` accepts optional
  `controller`; while the target resident has an active slot, a missing or
  mismatched controller returns `403` before mutation (idempotent retries
  still return the original response). The BFF injects the session `sub` for
  both participant commands and slot requests. `run_slots` remains restored
  by forks and persisted.
- **Market, rent and leases**: properties carry `rent`/`rent_every`/
  `rent_started_tick`/`tenant_id`, scenarios may declare `market` goods, and
  the event vocabulary adds `lease`, automatic `rent` (`rent_<property>_<tick>`),
  `price` and `trade`. Tick order is scenario/intervention events → rents →
  wages; sales clear leases. Harbor Works now exercises lease + rent + market
  price change + trade, with updated balances and parity tests; the society
  panel shows rent/tenant and a market column.
- **Multi-event interventions**: `/interventions` accepts `event` or
  `events` (1..20, exactly one field), validates/sorts all events, stores and
  returns `intervention.events` (plus `event` alias for the first event) and
  keeps `intervention_id`. The Lab modal queues multiple events with
  add/remove controls before creating the paired fork.
- **Benchmark exclusion**: `POST /runs/{id}/benchmark` returns an eligible
  run summary or `409` for intervention runs. `scripts/benchmark_pairs.py`
  (`make benchmark`) creates fresh Python/Rust pairs (or takes explicit runs),
  compares per-tick checkpoint digests/snapshots and benchmark fields, and
  reports intervention runs as `excluded` / `intervention_excluded`. The
  local suite invokes both the fresh-pair and intervention-exclusion paths.
- **Validation**: `npm test` 14/14; `DOCKER_CONTEXT=rootless make check`
  passed Rust/Python fmt/clippy/tests/ty and web checks + parity/local suite
  including market/rent, slot command gating, multi-event interventions,
  benchmark runner and restart persistence; `make web-e2e` passed 7 local +
  4 OIDC tests (Harbor Works tick-8 market/rent, multi-event intervention,
  participant slot command via BFF); `make web-container-check` passed
  (`runtime ok`); `japu verify` PASS exit 0 for `/`, `/lab`,
  `/auth/signed-out` and `/auth/denied` (contrast indeterminate reported
  separately: 52/50/50, 33/33/33, 4/4/4, 4/4/4).

### Slice 13 — Phase 12 world map (2026-12-21)

- **Route**: `/world` (theme `jandaia`) with Jandaia/Mundo/Lab navigation;
  the Jandaia home links to it and the Lab links to it for `quay-days`.
- **Map**: `WorldMap.svelte` builds the scene in PixiJS v8 from
  `snapshot.world`: water margin, grass, sand row, roads that follow the
  engines' X-then-Y movement rule, dock planks, buildings by place kind and
  resident sprites. Camera uses integer scales from 2× (quarter steps below,
  for phones), follow mode zooms one step and clamps to the map edges.
  Residents interpolate between ticks with a walk cycle (instant under
  `prefers-reduced-motion`), water animates, evening/night add a shade.
  44 px HTML hotspots over the canvas select residents; if PixiJS fails the
  inspector keeps working with a notice.
- **Inspector**: branch and engine segmented controls, per-tick Python/Rust
  digest check, resident list with avatars, follow toggle, place/goal,
  satiety/energy `role="meter"` bars, scripted move, recent world events
  (need/depart/arrive/move), and a per-resident comparison of both branches
  at the current tick with the first tick where the worlds diverge.
- **Timeline**: previous/play-pause/next and a range slider; on phones the
  clock moves into the timeline bar so it never covers the map.
- **Validation**: `npm test` 22/22 (new `tests/world.test.mjs` for roads,
  events, comparison, fingerprints, interpolation and camera); E2E adds the
  Quay Days journey (needs, map selection, follow, festival, endings, Rust
  parity, EN) and a 44 px target check for `/world` on 390 px; `japu verify`
  PASS for `/`, `/lab` and `/world`.

### Slice 14 — Phase 15 paired view (2026-12-23)

- **Route**: `/lab/paired`, linked from the Lab header and closed to
  participants. Both engines sit side by side at one tick with sync state,
  Pair step, Run to end and Resume for the lagging engine only.
- **Ownership and imbalance**: owner per resident on each engine with Take
  over / Hand back, awaiting and resolved replies, and median, p95, max and
  per-tick timing bars. Details in [paired-runs.md](paired-runs.md).

### Slice 15 — Phase 16 society panels (2026-12-24)

- **Lab**: a panel per declared subsystem with its status, summary, state and
  recent events, plus a toggle per subsystem in the new-run dialog. Family,
  health, disasters, civics, reputation and culture have their own presenters
  in PT-BR and EN.
- **Town Year**: all eight panels at once, checked for horizontal overflow at
  1440, 768 and 390 px.

### Slice 16 — footbridge world and model budgets (2026-12-25)

- **`/world`**: a scenario switch (Quay Days stays the default). Footbridge
  draws the river, the bridge and its barrier from script-generated sprites,
  walks residents along the shortest path and shows hunger memories with their
  evidence and emotion in the inspector.
- **Lab**: a budget panel with calls and tokens used and limits per run and
  per resident. The new-run dialog scrolls when the catalog is taller than the window.

### Slice 17 — memory search (2026-12-25)

- **Lab**: a search box for what the selected resident remembers at the
  selected tick, closest first, with the position the resident would recall
  each one and pinned memories apart. A tag says whether the run searches by
  words or by meaning. Participants do not see it.
- **New run**: an option to search by meaning, enabled only while the optional
  bge-m3 server answers (`GET /api/embeddings`).

## Remaining work

Every roadmap phase and the follow-ups from 2026-12-24 (world obstacles and
paths, needs feeding memory, semantic embeddings, model budgets and policy
snapshots, notification-driven streams) have a local baseline. Known limits:

- **World**: a closed cell cannot reopen and residents do not block each
  other. See [world-paths.md](world-paths.md).
- **Embeddings**: one real model measured, on two small sets. See
  [retrieval-eval](../retrieval-eval/README.md).
- **Budgets**: they cap chat calls, not embedding calls. Estimated cost is in
  the API only; the Lab has no field for prices. See [models.md](models.md).
- **Models**: replies are the only thing a model can generate.
- **Platforms**: only linux-x86_64 is tested. See
  [distribution.md](distribution.md).

The roadmap is in [jandaia.md](jandaia.md).
