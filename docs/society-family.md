# Family subsystem · Phase 16

`family` covers partnership, kinship, households that share expenses,
births, aging, death and inheritance. It follows the subsystem contract in
[subsystems.md](subsystems.md) and the composition rules in
[composition.md](composition.md). Behaviour is integer-only and identical in
both engines.

| Piece | Path |
| --- | --- |
| Python | `engines/python/src/anga_python/subsystems/family.py` |
| Rust | `engines/rust/src/subsystems/family.rs` |
| Shared fixture | `packages/fixtures/subsystems/family.json` (23 config, 23 event and 21 trace cases) |
| Scenario | `packages/scenarios/tide-house.json` |
| Integration check | `engines/python/subsystem_checks/family.py` |
| Lab presenter | `apps/web/src/lib/subsystems/presenters/family.ts` (+ `tests/family.test.mjs`) |
| E2E journey | `apps/web/e2e/family.spec.ts` |
| Population benchmark | `scripts/family_population.py` |

## Population is bounded

A birth can only activate a resident who is already in the scenario with
`"active": false`. The subsystem cannot create residents, and the config
lists are capped (512 couples, 4096 kin links, 1024 ages, 256 households of
at most 64 members). The population can never grow past the scenario's
agent list.

## Configuration

```json
"family": {
  "partners": [{"a": "davi", "b": "rosa"}],
  "kin": [{"parent": "benedita", "child": "rosa"}],
  "ages": [{"agent": "benedita", "age": 76}],
  "households": [{"id": "casa_rosa", "members": ["davi", "rosa"], "payee": "noemi",
                  "expense": 6, "per_member": 3, "every": 4}],
  "year_ticks": 4, "adult_age": 16, "frail_age": 78, "mortality": 150
}
```

- `partners`: each resident in at most one couple, no self-partnering.
  Normalized as `a < b`.
- `kin`: unique `parent → child` links (no self-links).
- `ages`: `0..150`. Residents without an age never age, never die of old
  age and count as adults.
- `households`: unique ID, 1..64 unique members, and a `payee` who is not a
  member. A resident belongs to at most one household. `expense` and
  `per_member` are `0..1e6` (default 0); `every` is `1..10000` (default 1).
- `year_ticks` (8, `1..10000`), `adult_age` (16), `frail_age` (70),
  `mortality` (0 permille, so nobody dies of old age by default, `0..1000`).

State: `people [{agent, age|null, born_tick|null, died_tick|null}]`,
`partners [{a, b, since}]`, `kin`, `households [{id, members, paid,
shortfall}]`, `births`, `deaths`, `estates [...]`. Lists are sorted.

## Scripted events

Every family event ID must be at most 96 characters, because derived IDs
add a suffix to it. If `visible_to` is given, it must include the
participants (the partners, or the parents of a birth): their memories cite
the event as evidence.

| Kind | Fields | Effect (`409` on conflict) |
| --- | --- | --- |
| `family.partner` | `a`, `b`, `household?` | Both must be active and single. Both move into `household` if one is given (it cannot be one where they are the payee). Each partner gets a social memory, a relationship (+100 trust, +300 affection, +200 attraction) and a belief `partner = other`. Other perceivers get a social memory. |
| `family.separate` | `a`, `b` | They must be partners. Each active partner gets a memory, a relationship (−100/−300/−200) and a belief `partner = none`. Witnesses get a memory. Households are unchanged. |
| `family.birth` | `child`, `parents` (1–2), `household?` | The child must be inactive, never born and never dead, and at least one parent must be active. The child is activated with age 0 and kin links, and joins the given household or the first parent's household. Each active parent gets an emotional memory, `gift` emotion 700, a relationship toward the child and a belief `child_of`. Witnesses get a social memory. |
| `family.death` | `agent` | The resident must be active. Their estate is settled (below). |

## Aging and natural death (step)

At every tick divisible by `year_ticks`, each active person with an age
gets one year older. Anyone at or over `frail_age` dies when
`chance("family:death:<agent>", min(1000, (age − frail_age + 1) ×
mortality))` succeeds. The draw is keyed by resident and tick, so comparable
branches die at the same tick. For each death the step emits
`family.death {agent, age, cause: "age"}` (ID
`family_death_<agent>_<tick>`). It gives `direct` perceptions only to the
witnesses: active members of the deceased's household and active kin
(partner, parents, children, siblings). Nobody else learns of it.

## Estate settlement (money is conserved)

The estate is the deceased's balance as seen by the context. In order:

1. **Debts**: for each open loan where they are the borrower, the estate
   pays `min(amount, remaining)` to a living lender with an `up_to` transfer
   (`event_id <base>_debt_<n>`), then closes the loan with `loan_close`:
   `settled` if paid in full, otherwise `cancelled`. A debt to a dead or
   dying lender is cancelled with nothing paid.
2. **Claims**: loans the deceased had lent out are closed as `cancelled`.
   There is no effect that changes a loan's lender, so a claim dies with its
   holder; the borrower keeps the money.
3. **Homes**: properties they rented get `property_tenant null`. Properties
   they owned go to the first heir with `property_owner`. If that heir was
   the tenant, the core clears the tenancy.
4. **Heirs**: the active partner, then active children (sorted by ID). If
   there are none, active parents; if none, active siblings. People dying in
   the same tick are excluded. The remaining balance is split equally, and
   the integer remainder goes to the first heirs one unit each, with `up_to`
   transfers (`<base>_heir_<n>`). With no heirs the balance stays with the
   deceased (`unclaimed`), so money is still conserved.
5. `activity false`. The core ends their jobs (as employer or employee) and
   vacates their slot.
6. **Provenance**: each perceiver who is kin gets an emotional memory ("X,
   my parent, died. I inherit N units. I inherit casa_mare."), a `grief`
   emotion (partner 900, parent or child 800, sibling 600) and, for each
   inherited property, a belief `<property> owner = self`. Perceivers who
   are not kin get an episodic memory. Heirs who did not perceive the death
   still receive the money but do not know why.

A derived `family.estate` event (`<base>_estate`) and the state's `estates`
list record `estate`, `debts`, `forgiven`, `heirs`, `properties`,
`vacated` and `unclaimed`. `<base>` is the scripted event ID or the
natural-death ID.

## Household expenses (step)

At each tick divisible by a household's `every`, the household owes
`expense + per_member × active members` to its `payee`. It is skipped if the
payee is inactive or dying, or if the household has no active members. The
cost is split equally between adult members (age ≥ `adult_age`, or no
age). Each adult pays what they can; adults with money left then cover the
gap in ID order. All payments are `up_to` transfers
(`family_expense_<household>_<agent>_<tick>`). Available money is the
context balance plus anything received from an estate settled earlier in the
same step, so a widow who has just inherited can pay. Any shortfall adds to
`shortfall`, emits `family.shortfall` and gives the active members a
perception and a memory. A household that cannot pay never blocks the run.

## Scenario `tide-house`

Benedita (76, net maker) owns `casa_mare`, which her daughter Rosa rents for
10 every 4 ticks. Benedita employs Rosa's partner Davi, and at tick 2 she
borrows 120 from Noemi, the grocer and payee of all three households. Iara,
Rosa and Davi's daughter, is pre-declared inactive and is born at tick 10.
Tomás (68) has 14 units and his own room. Seed 13 makes Benedita die of old
age at tick 16 (age 80) in both branches. The loan's scripted `repay` at
tick 20 is then a no-op.

| Tick 24 | `wedding` (Benedita marries Tomás at tick 6; he joins her household) | `single` (Tomás keeps his room) | `family` disabled |
| --- | --- | --- | --- |
| Heirs | Tomás 118 and Rosa 118; house to Tomás | Rosa 234 and the house | nobody dies |
| `casa_mare` | owner Tomás, Rosa still pays rent | owner Rosa, no tenant | owner Benedita, tenant Rosa |
| Who grieves | Rosa (800), Tomás (900) | Rosa only; Tomás never perceives the death | — |
| Tomás | 120, never short | 0, `quarto_tomas` short by 34 in total | 14 |
| Rosa | 178 | 314 | 100 |
| Other | Davi's job ends at 16, loan settled by the estate, Iara born | same | Iara never born, Benedita repays the loan herself, no expenses |

The endings differ for one reason. Partnership makes Tomás the first heir
and a household member, so he inherits the house and half the savings, sees
the death and grieves. Single, he is neither kin nor housemate: Rosa gets
everything, stops paying rent, and Tomás keeps running short alone. All runs
keep total money at 974.

The integration check covers: both branches; the disabled control; money
conservation; job, loan and rent consequences; provenance (Davi and the
single Tomás learn nothing); a fork that replays to the same digest; a
branch-switching fork that converges on `single`; an intervention with a
scripted `family.death` at tick 13; 422 for invalid family events;
rollbacks on a second birth and a second death (409, run stays at the
previous tick); Python/Rust parity; the paired runner; and restart
persistence.

## Population cost (evidence for a future limit)

Measured with `scripts/family_population.py --sizes 16,64,256,1024 --ticks
16 --rust-binary engines/rust/target/release/anga-rust` on 2026-12-24.
Hardware: AMD Ryzen 9 7900 (12 cores/24 threads), 61 GiB RAM, CachyOS
(Linux 7.3.4), rootless Docker 29.4.1, PostgreSQL 19 with pgvector from
`compose.yaml`. The Rust engine was the release build and Python was
CPython 3.14. The machine was shared with other agents' builds and tests, so
the numbers are indicative, not controlled. Each synthetic scenario has one
grocer plus N/4 households: a frail elder, a couple, and an unborn child
born at tick 2. Elders die from tick 4 onward (63 of 64 by tick 16 at
N=256). The milliseconds are per `advance` of one tick (HTTP round trip,
including the checkpoint and digest). Python and Rust digests matched at
every size, both enabled and disabled.

| Residents | Python enabled median / p95 / max | Python disabled median | Rust enabled median / p95 / max | Rust disabled median | Memories / events at tick 16 |
| ---: | --- | ---: | --- | ---: | --- |
| 17 | 21 / 35 / 77 | 10 | 13 / 22 / 49 | 7 | 24 / 96 |
| 65 | 49 / 110 / 207 | 13 | 31 / 69 / 136 | 10 | 96 / 368 |
| 257 | 232 / 491 / 1049 | 88 | 137 / 317 / 712 | 56 | 381 / 1442 |
| 1025 | 3788 / 4895 / 13292 | 3336 | 2087 / 3008 / 29974 | 1711 | 1527 / 5724 |

Readings:

- Up to about 250 residents a tick costs well under a second in both
  engines. The family overhead (enabled minus disabled) is roughly 2–3× the
  core cost. Most of it is spent on memory creation (embeddings) and on the
  per-effect database writes from births, deaths and expense transfers.
- At about 1000 residents the core alone already costs 1.7 s (Rust) to
  3.3 s (Python) per tick, growing faster than linearly; snapshot and
  digest work grows with the number of rows. The worst ticks are mass-event
  ticks: 256 births at tick 2, or about 150 deaths with estate settlement at
  tick 4. Those reached 13 s (Python) and 30 s (Rust) on the shared machine.
- Four later runs with 1025 residents and 5 ticks, without the other agents,
  did not reproduce the 30 s Rust tick: its worst tick was 8.1–11.6 s, against
  13.7–16.6 s for Python. Contention is the likely cause of the outlier, not a
  proven one. Sampling `pg_stat_activity` in one of those runs rarely caught
  an active statement and never a long one, which points to engine work and
  many short round trips rather than one slow query. No CPU profile exists.
- Suggested starting point for a future cap: about 256 residents per run
  for interactive Lab use, and no more than a few dozen births or deaths in
  one tick. This was not enforced here; the config caps above are only
  structural bounds.

## Decisions

- Claims held by the deceased are cancelled (no effect can reassign a
  lender). A debt to a dead creditor is cancelled as well.
- The first heir takes every property (no co-ownership in the core); money
  is split equally.
- No heirs: the balance stays with the inactive resident (`unclaimed`)
  instead of going to an arbitrary resident.
- Natural-death witnesses are the household and kin. A scripted death uses
  the core's perception of `visible_to`.
- Infants who perceive an event get memories like any other resident (the
  memory system has no age gating).
- Context balances are stale within a phase, so every transfer uses
  `up_to`. Estate inflows are counted for same-step expenses.
- No registry change was needed. The existing effects (`activity`,
  `transfer` with `up_to`, `loan_close`, `property_owner`,
  `property_tenant`, `grief`) were enough.
