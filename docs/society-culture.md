# Culture · invented faiths, traditions and gatherings (Phase 16)

`culture` models faiths, traditions and gatherings, with adoption by contact
and tolerance. Faiths and traditions are invented by each scenario (no real
religions); the UI localizes their names through optional
`subsystem_culture_faith_<id>` / `subsystem_culture_tradition_<id>` keys.
Python (`subsystems/culture.py`) and Rust (`subsystems/culture.rs`) are
mirrored and pinned by
[`packages/fixtures/subsystems/culture.json`](../packages/fixtures/subsystems/culture.json).
Scenario: [`lantern-tide`](../packages/scenarios/lantern-tide.json).

## Config

`faiths` (1..8 IDs, `none` reserved), `traditions` (1..16 `{id, faith}`),
`members` (`{agent, faith, devotion 1..1000}`), `tolerance`
(`{agent, value}`), and `base_tolerance` 500, `open_at` 500, `reinforce` 80,
`exposure_gain` 200, `adopt_at` 400, `initial_devotion` 300,
`tolerance_gain` 50, `fade_every` 8, `fade_amount` 30.

State: `residents [{agent, faith|null, devotion, tolerance, last_tick,
exposure [{faith, value}]}]` for every resident, `gatherings`, `adoptions`,
`lapses`.

## Rules

- `culture.gathering {host, tradition, attendees[1..16]}`: cancelled (derived
  event with `cancelled: true`, nothing else) unless the host is active and
  belongs to the tradition's faith. The host's devotion grows by
  `reinforce`. For each active attendee who perceives it:
  - member → `renewed` (+`reinforce`, affection toward the host);
  - tolerant guest (`tolerance ≥ open_at`) → +`tolerance_gain` and exposure
    `+ exposure_gain × host_devotion ÷ 1000`; at `adopt_at` (plus their own
    devotion if they already have a faith) they `adopt`/`convert`
    (`initial_devotion`, belief `(self, faith, <faith>)`), else `welcomed`;
  - intolerant guest → `uneasy`: insult emotion, less trust/affection toward
    the host, and still +`tolerance_gain ÷ 2` (contact softens slowly).
  Derived `culture.attendance` with every outcome.
- `step`: a member idle for a multiple of `fade_every` ticks loses
  `fade_amount`; at zero they lapse (belief `(self, faith, none)`, memory and
  perception of `culture_faded_<tick>`).

## Scenario `lantern-tide`

Rosa leads the Tide Keepers, Davi the Lantern Path; Noemi and Lia have no
faith. In `open-walks` Davi invites everyone: Noemi (tolerant) adopts the
Lantern Path at tick 14, Lia's tolerance climbs from 450 to 550 until she is
welcomed, and wary Tomás feels out of place. In `kept-apart` each faith
gathers alone: nobody adopts and tolerance never moves. With `culture`
disabled no gathering happens at all.
