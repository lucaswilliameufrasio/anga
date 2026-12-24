# Civics · elections, laws, taxes and fines (Phase 16)

`civics` lets residents run for one office, campaign, vote and live under
laws that change two simple rules: a periodic **tax** and a **fine** for
offenses. Pure and integer-only; Python
(`engines/python/src/anga_python/subsystems/civics.py`) and Rust
(`engines/rust/src/subsystems/civics.rs`) are mirrored and pinned by
[`packages/fixtures/subsystems/civics.json`](../packages/fixtures/subsystems/civics.json).
Scenario: [`harbor-vote`](../packages/scenarios/harbor-vote.json). Contract
and checklist: [subsystems.md](subsystems.md).

## Config

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `office` | `warden` | ID, ≤ 64 chars | office name (belief predicate `fit_for_<office>`) |
| `treasury` | required | resident | receives taxes and fines |
| `holder` | `null` | resident or `null` | initial office holder |
| `tax_rate` | 0 | 0..500 ‰ | share of each balance levied |
| `tax_every` | 4 | 1..10000 | ticks between levies |
| `fine` | 0 | 0..1e6 | amount charged per offense |
| `campaign_gain` | 120 | 1..1000 | support gained per campaign (at trust 0) |
| `trust_weight` | 500 | 0..1000 ‰ | weight of trust in a ballot |
| `turnout_min` | 100 | 0..2000 | minimum score to vote (else abstain) |
| `leanings` | `[]` | `{voter, candidate, support 0..1000}` | initial support |
| `ties` | `[]` | `{agent, target, trust -1000..1000}` | initial trust |

State: `holder`, `rules {tax_rate, fine}`, `candidates [{agent, rule, value,
tick}]`, `support [{voter, candidate, value}]`, `trust [{agent, target,
value}]`, `elections [{id, tick, winner, tally, abstained, tie_break}]`,
`laws [{id, tick, proposer, rule, value, previous, passed}]`, `offenses`,
`levies`.

## Events

- `civics.candidacy {agent, rule?, value?}`: registers (or updates) a
  candidate with an optional platform (`tax_rate` 0..500 or `fine` 0..1e6).
  Memories for the candidate and everyone who perceives it.
- `civics.campaign {candidate, audience[1..16]}`: only a registered, active
  candidate. Each listener who perceives it gains
  `campaign_gain × (1000 + trust) ÷ 1000` support (capped at 1000) and +20
  trust; effects: social memory, belief `(candidate, fit_for_<office>,
  yes|no)` with confidence = support (or 1000 − support), relationship
  (trust +20, affection +10). Derived `civics.reach`.
- `civics.election {}` (must be public: no `visible_to`): every active
  resident votes; a candidate votes for themselves; others score each active
  candidate `support + trust × trust_weight ÷ 1000` (floor) and abstain below
  `turnout_min`. Ties between a voter's top candidates and between leading
  candidates are drawn with `draw("civics:<id>:<voter>")` and
  `draw("civics:<id>:tie")`. The winner becomes holder and their platform is
  enacted as law `<id>_platform`. Ballots are secret: each voter only
  remembers their own vote; supporters of the winner gain affection, the
  winner feels `gift`. Derived `civics.result {winner, tally, abstained,
  tie_break, enacted}`; candidates are cleared.
- `civics.law {proposer, rule, value}`: passes only when the proposer is the
  active holder. Derived `civics.law_result`.
- `civics.offense {agent}`: charges the current fine to the treasury with an
  `up_to` transfer reported as `<id>_fine` (an empty purse pays what it has,
  possibly 0, and the run continues); the offender's trust in the holder
  drops; witnesses remember it.
- `step`: every `tax_every` ticks, while `tax_rate > 0` and the treasury is
  active, each other active resident with money pays
  `balance × tax_rate ÷ 1000` (`up_to`, reported as `civics_tax_<tick>_<n>`).
  Derived `civics.tax`.

## Scenario `harbor-vote`

Tomás (pier levy, 12%) and Lia (fine of 60 for dumping) run for warden; Inês
keeps the chest; Bruno keeps dumping nets. Both branches share the
candidacies, two campaigns, the election at tick 10 and three offenses.
`pier-rally` adds Tomás's rally to Inês, Bruno and Cora → Tomás wins 4–2 and
the levy rises from 5% to 12% (Inês ends with 1350). `market-talk` adds Lia's
talk to Inês and Ada → Lia wins 4–2, the levy stays at 5% and Bruno pays 60
per offense (Inês ends with 1056). With `civics` disabled nobody pays
anything and balances never move.
