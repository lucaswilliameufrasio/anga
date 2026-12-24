# Reputation · rumors, lies, provenance and correction (Phase 16)

`reputation` tracks what residents believe about each other, where each
belief came from and how claims travel. Pure and integer-only; Python
(`subsystems/reputation.py`) and Rust (`subsystems/reputation.rs`) are
mirrored and pinned by
[`packages/fixtures/subsystems/reputation.json`](../packages/fixtures/subsystems/reputation.json).
Scenario: [`net-rumor`](../packages/scenarios/net-rumor.json).

## Config

`claims` (required, 1..32 `{predicate, value, impact -500..500}`; the
catalog of things that can be said and how much each hurts or helps the
subject), `credibility` (`{agent, value}` overrides), `contacts` (undirected
pairs used for gossip), and `base_credibility` 600, `direct_confidence` 900,
`gossip_every` 2, `gossip_chance` 700 ‰, `distortion` 200 ‰,
`believe_threshold` 300, `hop_decay` 150 ‰, `penalty` 200.

State: `beliefs [{agent, subject, predicate, value, confidence, source
direct|reported, heard_from, origin, claim, hops, tick, told}]` (one per
agent/subject/predicate), `credibility` and `standing` per resident,
`claims` (every tell), `lies`, `corrections`, `dismissals`.

## Rules

- `reputation.witness {witnesses, subject, predicate, value}`: each active
  witness who perceives the event gets a **direct** belief
  (`direct_confidence`), an episodic memory and a belief effect. If they
  held different hearsay, its origin loses `penalty` credibility and they
  trust the teller less.
- `reputation.tell {speaker, listeners, subject, predicate, value,
  distorted_value?}`: a **lie** when the speaker holds no belief or a
  different one. A witness or a liar speaks first-hand (`hops = 1`,
  confidence `told × credibility ÷ 1000`); a hearsay holder passes it on with
  `hop_decay`. Each listener (sorted) then:
  - is the subject → `denied` (insult emotion for a harmful claim, less trust
    in the speaker); a subject never adopts hearsay about themselves;
  - holds a **direct** belief → `confirmed` or `dismissed`; **hearsay never
    overwrites a direct belief**, and a dismissed speaker loses credibility;
  - holds the same hearsay → `reinforced` (confidence only goes up);
  - holds other hearsay → replaced only when the new claim is closer to the
    source (fewer hops, or same hops and more confidence): `corrected` when
    the speaker is a witness (the false claim's origin loses credibility),
    else `replaced`; otherwise `doubted`;
  - holds nothing → `adopted` when the confidence reaches
    `believe_threshold`, else `doubted`.
  Every hearing leaves a `reported` memory; adoptions emit a belief and a
  relationship delta toward the subject equal to the change in
  `impact × confidence ÷ 1000`. Derived `reputation.heard`.
- `step` (gossip): every `gossip_every` ticks, each active believer of
  hearsay (confidence ≥ threshold) tells each contact once
  (`chance("reputation:<speaker>:<listener>:<subject>:<predicate>")`),
  never the claim's origin and never someone who already holds that value.
  With `distortion` chance an original claim becomes its `distorted_value`.
  Each retelling is a derived `reputation.gossip` with a `reported`
  perception (speaker set), so provenance is visible in the snapshot.
- `standing` = `500 + Σ(impact × confidence ÷ 1000) ÷ (residents − 1)` over
  what others believe about each resident, clamped to 0..1000.

## Scenario `net-rumor`

Noemi sees Bruno return Rosa's nets; Cora tells Rosa he stole them. In
`corrected` Noemi tells Rosa and Davi (tick 5) and Ada (tick 9): both are
corrected, Cora's credibility falls to 200 and Bruno's standing ends at 570.
In `unchecked` Cora repeats the lie to Davi and Ada, a retelling distorts it
to "sold", Bruno is insulted and his standing ends at 388. In both branches
the rumor reaches Noemi and is dismissed: her direct belief never changes.
