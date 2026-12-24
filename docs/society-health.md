# Society subsystem: `health` · Phase 16

A contagious illness that spreads among residents who share a place,
incubates, has a severity, heals with time, rest and care, leaves immunity
and costs sick workers part of their wages. Pure and integer-only, identical
in both engines.

| Piece | Path |
| --- | --- |
| Python | `engines/python/src/anga_python/subsystems/health.py` |
| Rust | `engines/rust/src/subsystems/health.rs` |
| Shared fixture | `packages/fixtures/subsystems/health.json` (20 config, 17 event, 19 trace cases) |
| Scenario | `packages/scenarios/harbor-fever.json` (`rest` / `work`) |
| Integration check | `engines/python/subsystem_checks/health.py` |
| Lab presenter | `apps/web/src/lib/subsystems/presenters/health.ts` |
| E2E journey | `apps/web/e2e/health-disasters.spec.ts` |

## Config

| Key | Default | Range | Meaning |
| --- | --- | --- | --- |
| `places` | `[]` | ≤ 64 of `{id, members}` | shared places (house, boat, market); IDs must not start with `@`; 1..64 unique known members |
| `proximity` | `true` | bool | in world scenarios, residents at the same world place also share a place (`@<place_id>`) |
| `immune` | `[]` | known residents | immune for life from the start |
| `incubation` | 2 | 0..100 | ticks from exposure to the first symptoms |
| `duration` | 6 | 1..1000 | recovery points needed at severity 1; `needed = duration + (severity − 1) × duration ÷ 2` |
| `contagion` | 150 | 0..1000 permille | chance per infectious contact per tick |
| `immunity` | 0 | 0..10000 | ticks of immunity after recovery (0 = for life) |
| `rest_bonus` | 1 | 0..10 | extra recovery points per resting tick |
| `care_bonus` | 2 | 0..100 | recovery points per care visit |
| `care_risk` | 100 | 0..1000 permille | chance a susceptible caregiver catches it |
| `sick_pay` | 0 | 0..1000 permille | share of the wage a sick worker off work keeps |

State: `infections`, `recoveries` and `cases` sorted by agent, each
`{agent, status: exposed|sick|recovered, severity 0..3, since, progress,
needed, source, place, resting_until, immune_until|null, cared,
missed_work}`. A resident is susceptible without a case or once
`immune_until < tick`.

## Events

- `health.infect {agent, severity?}` (1..3, otherwise drawn with
  `health:severity:<agent>`): an outside exposure of an active, susceptible
  resident. No memory: the exposure itself is invisible (choose
  `visible_to` for the scripted text).
- `health.rest {agent, until}` (`tick ≤ until ≤ last_tick`): the resident
  stays home until `until` (stored on their case, if any) and remembers it.
- `health.care {caregiver, patient, fee?}` (0..1e6): if the patient is sick,
  `progress += care_bonus`; the caregiver may be exposed
  (`health:care:<event_id>:<caregiver>` against `care_risk`). Effects:
  memories for both, patient → caregiver relationship (trust +80,
  affection +60), a `gift` emotion (400) and an `up_to` fee transfer with
  report `<event_id>_fee`. Derived `health.cared` (`<event_id>_care`). A
  healthy patient only gets a visit memory. Participants must be in
  `visible_to`.

## Step (every tick)

1. Snapshot the active sick residents (severity, resting flag).
2. Progression of active cases: `exposed` → `sick` after `incubation`;
   `sick` gains `1 + rest_bonus (if resting)`; at `needed` → `recovered`
   with `immune_until`.
3. Contagion: places sorted by ID; every source sick at the start that is
   not resting and did not just recover may expose each active susceptible
   member (`health:spread:<place>:<source>:<target>`), first source wins.
   Derived `health.exposed` (`visible_to: []`, no perceptions): an evaluator
   record of who infected whom.
4. Visible changes: `health.ill` / `health.recovered` are perceived by the
   resident and their active place-mates; the resident gets an episodic
   memory, place-mates a social memory and a belief
   `(<agent>, health) = sick|recovered` (confidence 900). Residents who do not
   share a place with them learn nothing.
5. Work: for each `wage` event of this tick whose employee was sick at the
   start and resting or at severity 3, the employee is off work:
   `wage × (1000 − sick_pay) ÷ 1000` goes back to the employer (`up_to`,
   report `health_docked_<job>_<tick>`), derived `health.absence`, perceptions
   and memories for both, `missed_work + 1`. A wage that was missed
   (`payment_missed`) docks nothing.

Inactive residents are frozen and neither spread nor catch it.

## `harbor-fever`

Tomás comes back from a ship with a fever (tick 2, severity 2, ill at tick
4) and shares a house with Bia and a boat with Cauã and Lara; Lara and Bia
shop at the market where the healer Inês works. Inês visits Tomás at ticks 6
and 8 (fee 10).

| Branch | Ending at tick 24 | Why |
| --- | --- | --- |
| `rest` | 1 infection; Tomás recovers at tick 8 and loses 10 of one wage | resting stops him spreading and speeds recovery, but he is off work |
| `work` | 5 infections (Cauã and Lara on the boat, Bia at home, Inês from Bia at the market); Lara, at severity 3, loses wages at tick 21 | an infectious worker keeps meeting people |
| `work` with `health` disabled | nobody ill, no care, all wages paid | control: only the economy runs |

The check also covers provenance (only place-mates perceive and believe the
illness; nobody perceives exposure), fork digests, an intervention that
makes Tomás rest (1 infection, parent unchanged), seven `422` events and a
`409` rollback (a derived ID already taken), plus restart persistence.
