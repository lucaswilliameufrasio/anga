# Angá visual direction · composition C · Costa clara selected · 2026-12-19

## C — Two workspaces, one simulation

The owner selected two dedicated workspaces. **Jandaia** opens on the city
using composition A. **Angá Lab** opens on the experiment using composition B.
Neither is a secondary panel of the other. Lab must also work with experiments
that have no city or spatial data. The extra navigation is justified by giving
each task a full viewport. Palette and typography remain open.

Switching workspaces preserves the run, branch, selected resident, cursor
and live/replay mode. It never pauses, restarts or forks the simulation.
In live mode follow the same stream; in replay keep the exact historical tick.
Carry only authorized context: a participant cannot unlock other residents'
memories by opening Lab. Keep the switch accessible at both viewport sizes.

## Jandaia · A — Follow a resident

The [AI Town screenshot](https://github.com/a16z-infra/ai-town/assets/3489963/a4c91f17-23ed-47ec-8c4e-9f9a8505057d)
shows a map occupying roughly 70% of the play area's width and a conversation
column alongside it. The juxtaposition connects place and speech. Leave out
the decorative frame, masthead and speech-bubble styling.

At 1440×900 give the city about 70% of the width. Select Carlos on the map;
the inspector shows his answer, then the overdue event and Maria's report.
The bottom time scrubber stays visible. Compare opens Angá Lab with
synchronized timelines at the selected tick.

## Angá Lab · B — Find the first divergence

The [MLflow tracking example](https://mlflow.org/docs/latest/ml/tracking/)
places controls on the left, a step-based plot across the other three
quarters and summary values below. Transfer the shared horizontal scale and
aligned detail, not training-specific controls or branding.

At 1440×900 use a 280px resident and branch rail, two equal Python/Rust
tracks, then the selected evidence. Jump to the first mismatch or open
Jandaia at that tick. Omit the city action for non-spatial experiments.

## Comparison task before rollout

Use the same day-10 question and receipt in both engines. A separate
deliberately mislabeled test trace omits the receipt on one side. Can a
tester locate Carlos, identify the missing evidence and return to the same
tick? At 390×844 show one primary view with a persistent cursor and switch
views without losing selection. Provide keyboard stepping, a resident list
equivalent to map selection, text labels for provenance, reduced motion and
explicit empty, paused, disconnected and restricted states. Test both locales.

Verify a round trip from Carlos on day 10 to Lab, back to the payment on
day 9 and into Jandaia again: Carlos and day 9 should remain selected.
Validate with real captures at both widths before expanding to more views.

## Visual direction research · 2026-12-19 (restarted)

### Rejected first round

The first three token proposals (Pátio noturno, Arquivo claro, Dois turnos) and
their boards were rejected by the owner (`os 3 estão horríveis`) and removed
from `docs/visual-directions/`. The toy SVG city, 7–10 px text, two workspaces
crammed into one 1600 px board and a palette-swatch footer made the directions
unreadable and generic. No token from that round is in force.

### References actually inspected

The new screens are grounded in real shipped screenshots inspected on
2026-12-19. They set finish, density and color expectations only; no artwork,
logo, exact palette or layout signature is copied.

| Reference | Role | Transferable traits | Do not take |
|---|---|---|---|
| [Sea of Stars](https://store.steampowered.com/app/1244090/Sea_of_Stars/) official Steam screenshots | Jandaia daylight pixel scene | Saturated turquoise/teal water, coral roofs, deep indigo outlines, strong directional light and cast shadows, dense pixel detail | Characters, map art, logo, exact palette |
| [Eastward](https://store.steampowered.com/app/977880/Eastward/) official Steam screenshots | Jandaia daylight pixel scene | Warm ochre/teal town, dense micro-detail, bright window highlights, calm minimal HUD | Scene composition, sprites, branding |
| [VA-11 Hall-A](https://store.steampowered.com/app/447530/VA-11_Hall-A/) official Steam screenshots | Jandaia neon UI | Near-black indigo framing with hot magenta and cyan accents, blocky pixel display type, high-contrast dialogue panels | Character art, logo, exact palette |
| [Katana ZERO](https://store.steampowered.com/app/460950/Katana_ZERO/) and [Hyper Light Drifter](https://store.steampowered.com/app/257850/Hyper_Light_Drifter/) official Steam screenshots | Jandaia night lighting | Near-black cinematic scenes, electric magenta/cyan light pools, sparse HUD | Scenes, logo, exact colors |
| [Celeste](https://store.steampowered.com/app/504230/Celeste/) official Steam screenshots | Pixel legibility | Limited palette, crisp silhouettes, readable portrait dialogue overlay | Characters, logo, exact palette |
| [Rerun Viewer](https://rerun.io/docs/viewer/ui/overview) docs screenshot | Angá Lab instrument layout | Graphite technical frame: left sources tree, central views, right selection details, bottom time panel with streams; hairline panels, mono readouts, timeline as first-class control | Graphite palette, branding, exact layout |
| [Arize Phoenix](https://phoenix.arize.com/) hero and docs screenshots (compare experiments, CI runs) | Angá Lab dark data accents | Near-black canvas with bright white title, electric magenta/violet and lime data marks, compact chips, trace tables | Branding, exact colors, layout |
| [Sentry Traces](https://docs.sentry.io/product/traces/) docs screenshot and [Weights & Biases runs table](https://docs.wandb.ai/models/runs/customize-run-display) | Angá Lab light data canvas | Cool light canvas, left filter rail, shared horizontal time axis, aligned spans table; white dense table with hairline rows and colored run dots | Branding, typography, exact layout |
| [Marimo](https://marimo.io/) landing posters | Restraint check | Sparse white notebook canvas and calm hierarchy | Notebook layout, colors |

The round-1 [AI Town](https://github.com/a16z-infra/ai-town), Stardew Valley
and MLflow observations above still hold for composition (map beside
conversation; left rail, shared time scale, aligned summary), not for tokens.
Palette and typography remain undecided until the owner chooses one of the
three new directions below. No SvelteKit/PixiJS screen or design token file is
created before that choice.

### Direction 1 — Costa clara (recommended)

Two climates chosen per task: Jandaia is a vivid daylight coastal pixel
diorama; Angá Lab is a graphite scientific instrument with neon data marks.

- **Jandaia tokens**: glass panels `rgba(8,19,34,.84)` over the scene; text
  `#F6F9FC`, muted `#BCC9D5`; action `#FF7A59` with ink `#200C06`;
  info/aqua `#4FD1C5`; success `#9BE564`; radius 16 px glass. Scene: sea
  `#2FB9BC`/`#0F7C8C`, roofs coral `#D85A3A` / teal `#2F8F94`, walls
  `#E86A4A`/`#E8B04C`/`#EDF0E8`/`#E88FA0`/`#4F97C7`, foliage `#2F7449`/
  `#63B86B`, deep indigo ink `#14243B`.
- **Jandaia type**: `Jersey 10` pixel display only (wordmark, tick numerals),
  `Sora` for UI/body, `JetBrains Mono` for IDs, figures and ticks.
- **Angá Lab tokens**: canvas `#0A0C10`, side `#0D1015`, panel `#11151B`,
  raised `#171D25`, border `#222A35`; text `#F2F5F8`, muted `#93A0B1`, faint
  `#8492A3`; data marks magenta `#F45BCB` (Python), lime `#BDEE4B` (Rust),
  cyan `#56CFE1`, orange `#FF8A4C`, success `#8FE388`; radius 12 px.
- **Angá Lab type and structure**: `Inter Tight` for UI/headings, `JetBrains
  Mono` for figures and IDs. Timeline-first instrument: 234 px run/env rail,
  shared tick axis 0–10 with two engine lanes and event band, then dialogue +
  evidence card and runs table + stream feed.
- **Contrast checked**: Jandaia text/panel 17.5:1, muted 10.9:1, ink on coral
  7.3:1, success 12.1:1. Lab text/panel 16.7:1, muted 6.9:1, faint 5.8:1,
  magenta 6.3:1, lime 13.5:1, success 11.8:1. All pass AA normal text.
- **Trade-off**: strongest contrast between the two tasks and the most
  product-like personality; requires maintaining two surface themes and
  re-checking contrast per theme at delivery. Bright Jandaia gives way to a
  calm dark Lab for long sessions.

### Direction 2 — Madrugada neon

Neon night Jandaia paired with a cool, bright Lab. The workspace switch is a
deliberate hard climate cut.

- **Jandaia tokens**: glass panels `rgba(13,8,30,.84)`; text `#FBF7FF`, muted
  `#BFB2DF`; action hot pink `#FF3D9A` with ink `#210A18`; cyan `#2DE2E6`;
  success `#B8F24B`; radius 10 px, sharper panels. Scene: deep indigo
  `#0B0718`/`#2A1546`, warm windows `#FFD166`, neon magenta/cyan/yellow,
  violet `#7B4DFF`, wet-street reflections. `Silkscreen` wordmark in caps
  (19 px), `Space Grotesk` for UI, `JetBrains Mono` for figures.
- **Angá Lab tokens**: canvas `#F2F5FA`, panel `#FFFFFF`, raised `#F4F7FB`,
  border `#DCE3EE`; text `#0F1420`, muted `#586277`, faint `#626D82`; action
  ultramarine `#2F4BFF` with white ink; Rust data orange `#F0641F` (fills and
  dots), warm text `#B8430F`; dialogue magenta `#B92F90`; success `#067A55`;
  radius 12 px. `Archivo` UI/headings, `JetBrains Mono` figures.
- **Contrast checked**: Jandaia text/panel 17.9:1, muted 9.6:1, ink on pink
  5.7:1, cyan 11.9:1, success 14.3:1. Lab text on white 18.4:1, muted 6.1:1,
  faint 5.2:1, ultramarine 5.9:1, warm text 5.5:1, dialogue 5.4:1, success
  5.35:1. All pass AA normal text.
- **Trade-off**: most dramatic Jandaia and cleanest light Lab; the light Lab
  needs strict hairlines and monospace metadata to avoid reading as generic
  SaaS. Wet reflections and rain cost more in PixiJS and need a
  reduced-motion fallback.

### Direction 3 — Cobalto

One cobalt identity at two depths: Jandaia is a hillside town at blue hour;
Angá Lab is a deep cobalt mission-control surface. Cohesive single brand.

- **Jandaia tokens**: glass panels `rgba(6,15,40,.84)`; text `#F4F7FF`, muted
  `#AEC0EB`; action amber `#FFD25A` with ink `#1A1300`; cyan `#59D8FF`;
  success `#6FE3B5`; radius 16 px. Scene: sky `#142A78`→`#3557C4` with coral
  horizon `#FF7A59`, roofs `#1D3D8F`/`#112864`, lit windows `#FFC65C`, river
  `#1C4AA8`/`#5FA8FF`, foliage `#122A5A`/`#3F6FBE`. `Jersey 10` wordmark,
  `Manrope` UI, `JetBrains Mono` figures.
- **Angá Lab tokens**: canvas `#06102A`, side `#081430`, top `#07122D`, panel
  `#0B1B3D`, raised `#10244E`, border `#1F376A`; text `#F4F7FF`, muted
  `#9FB3E0`, faint `#889ED2`; accent amber `#FFD25A` with ink `#1B1400`;
  Python cyan `#59D8FF`; Rust coral `#FF7A59`; success `#6FE3B5`; radius
  16 px. `Manrope` UI/headings, `JetBrains Mono` figures.
- **Contrast checked**: Jandaia text/panel 17.0:1, muted 10.0:1, ink on amber
  12.9:1, cyan 11.0:1, success 11.6:1. Lab text/panel 15.8:1, muted 8.1:1,
  faint 6.4:1, amber 11.8:1, cyan 10.3:1, coral 6.6:1, success 10.8:1. All
  pass AA normal text.
- **Trade-off**: most cohesive single brand and calm dark atmosphere on both
  sides; less contrast between work modes, and a fully dark simulation may
  flatten scene color during long sessions.

### Owner decision — 2026-12-19

Owner selected **Direction 1 — Costa clara**. Tokens, type rules, components,
motion and accessibility contracts live in `docs/design-system.md`. The
original 2026-12-16 composition decision stands.

### Preview screens (reference)

Preview screens (1440×900, one screen per workspace per direction; static
HTML/CSS with original programmatic pixel-art scenes and real fonts, not
implementation):

- Direction 1 — Costa clara: `docs/visual-directions/1-costa-clara-jandaia.png`,
  `docs/visual-directions/1-costa-clara-lab.png`
- Direction 2 — Madrugada neon:
  `docs/visual-directions/2-madrugada-neon-jandaia.png`,
  `docs/visual-directions/2-madrugada-neon-lab.png`
- Direction 3 — Cobalto: `docs/visual-directions/3-cobalto-jandaia.png`,
  `docs/visual-directions/3-cobalto-lab.png`

Owner chose Direction 1 — Costa clara. Tokens/type rules are recorded in
`docs/design-system.md`; next is the SvelteKit scaffold, one representative
screen verified with `japu` at 1440×900 and 390×844, then expansion to both
full workspaces.
