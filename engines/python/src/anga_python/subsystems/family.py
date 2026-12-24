"""Family: partnership, kinship, households, births, aging, death and estates.

Integer-only. Population stays bounded: a birth only activates a resident
pre-declared in the scenario with ``"active": false``. A death deactivates
the resident (the core ends their jobs and vacates their slot) and settles
the estate so that money is conserved: open debts are paid to living
lenders with ``up_to`` transfers and closed, claims the deceased held are
cancelled, rented homes are vacated, owned properties go to the first heir
and the remaining balance is split between the heirs. Residents only learn
of a birth or death they perceived. See ``docs/society-family.md``; mirrors
``engines/rust/src/subsystems/family.rs``.
"""

from __future__ import annotations

from typing import Any

from . import (
    Context,
    Outcome,
    ScenarioInfo,
    Subsystem,
    SubsystemError,
    bounded,
    only_keys,
    require_object,
    valid_id,
)

DEFAULTS = {
    "year_ticks": (8, 1, 10_000),
    "adult_age": (16, 0, 150),
    "frail_age": (70, 0, 150),
    "mortality": (0, 0, 1000),
}
MAX_PARTNERS = 512
MAX_KIN = 4096
MAX_AGES = 1024
MAX_HOUSEHOLDS = 256
MAX_MEMBERS = 64
MAX_MONEY = 1_000_000
MAX_EVENT_ID = 96
GRIEF = {"partner": 900, "child": 800, "parent": 800, "sibling": 600}
RELATION_TEXT = {
    "partner": "my partner",
    "child": "my child",
    "parent": "my parent",
    "sibling": "my sibling",
}


def pair(a: str, b: str) -> dict[str, str]:
    return {"a": a, "b": b} if a < b else {"a": b, "b": a}


def memory(
    memory_id: str,
    agent: str,
    kind: str,
    text: str,
    event_id: str,
    importance: int,
    affect: int,
) -> dict[str, Any]:
    return {
        "type": "memory",
        "agent": agent,
        "memory_id": memory_id,
        "kind": kind,
        "text": text,
        "source": "direct",
        "evidence": [event_id],
        "importance": importance,
        "affect": affect,
        "pinned": False,
    }


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "people": [dict(item) for item in state["people"]],
        "partners": [dict(item) for item in state["partners"]],
        "kin": [dict(item) for item in state["kin"]],
        "households": [
            {**item, "members": list(item["members"])} for item in state["households"]
        ],
        "births": int(state["births"]),
        "deaths": int(state["deaths"]),
        "estates": [dict(item) for item in state["estates"]],
    }


def person(state: dict[str, Any], agent: str) -> dict[str, Any] | None:
    for item in state["people"]:
        if item["agent"] == agent:
            return item
    return None


def ensure_person(state: dict[str, Any], agent: str) -> dict[str, Any]:
    record = person(state, agent)
    if record is None:
        record = {"agent": agent, "age": None, "born_tick": None, "died_tick": None}
        state["people"].append(record)
        state["people"].sort(key=lambda item: item["agent"])
    return record


def partner_of(state: dict[str, Any], agent: str) -> str | None:
    for item in state["partners"]:
        if item["a"] == agent:
            return str(item["b"])
        if item["b"] == agent:
            return str(item["a"])
    return None


def parents_of(state: dict[str, Any], agent: str) -> list[str]:
    return sorted(
        str(item["parent"]) for item in state["kin"] if item["child"] == agent
    )


def children_of(state: dict[str, Any], agent: str) -> list[str]:
    return sorted(
        str(item["child"]) for item in state["kin"] if item["parent"] == agent
    )


def siblings_of(state: dict[str, Any], agent: str) -> list[str]:
    parents = set(parents_of(state, agent))
    found = {
        str(item["child"])
        for item in state["kin"]
        if item["parent"] in parents and item["child"] != agent
    }
    return sorted(found)


def relation(state: dict[str, Any], agent: str, other: str) -> str | None:
    """How ``other`` relates to ``agent`` from ``agent``'s point of view."""
    if partner_of(state, agent) == other:
        return "partner"
    if other in children_of(state, agent):
        return "child"
    if other in parents_of(state, agent):
        return "parent"
    if other in siblings_of(state, agent):
        return "sibling"
    return None


def household_of(state: dict[str, Any], agent: str) -> dict[str, Any] | None:
    for item in state["households"]:
        if agent in item["members"]:
            return item
    return None


def move_to_household(state: dict[str, Any], agent: str, household_id: str) -> None:
    for item in state["households"]:
        if agent in item["members"]:
            item["members"].remove(agent)
    for item in state["households"]:
        if item["id"] == household_id:
            item["members"] = sorted([*item["members"], agent])


def perceivers(event: dict[str, Any], ctx: Context) -> list[str]:
    visible = event.get("visible_to")
    if not isinstance(visible, list):
        visible = [item.agent_id for item in ctx.agents]
    return sorted(str(item) for item in visible if ctx.is_active(str(item)))


def household_config(config: dict[str, Any], household_id: str) -> dict[str, Any]:
    for item in config["households"]:
        if item["id"] == household_id:
            return item
    raise SubsystemError("unknown household")


class Family(Subsystem):
    name = "family"
    event_kinds = ("birth", "death", "partner", "separate")

    # Configuration -----------------------------------------------------

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(raw, {"partners", "kin", "ages", "households", *DEFAULTS})
        partners_raw = raw.get("partners", [])
        if not isinstance(partners_raw, list) or len(partners_raw) > MAX_PARTNERS:
            raise SubsystemError("partners must be a list")
        partners: list[dict[str, str]] = []
        partnered: set[str] = set()
        for item in partners_raw:
            item = require_object(item)
            only_keys(item, {"a", "b"})
            a, b = item.get("a"), item.get("b")
            if not info.known(a) or not info.known(b) or a == b:
                raise SubsystemError("invalid partners")
            assert isinstance(a, str) and isinstance(b, str)
            if a in partnered or b in partnered:
                raise SubsystemError("resident already partnered")
            partnered.update((a, b))
            partners.append(pair(a, b))
        kin_raw = raw.get("kin", [])
        if not isinstance(kin_raw, list) or len(kin_raw) > MAX_KIN:
            raise SubsystemError("kin must be a list")
        kin: list[dict[str, str]] = []
        for item in kin_raw:
            item = require_object(item)
            only_keys(item, {"parent", "child"})
            parent, child = item.get("parent"), item.get("child")
            if not info.known(parent) or not info.known(child) or parent == child:
                raise SubsystemError("invalid kin")
            entry = {"parent": str(parent), "child": str(child)}
            if entry in kin:
                raise SubsystemError("duplicate kin")
            kin.append(entry)
        ages_raw = raw.get("ages", [])
        if not isinstance(ages_raw, list) or len(ages_raw) > MAX_AGES:
            raise SubsystemError("ages must be a list")
        ages: list[dict[str, Any]] = []
        aged: set[str] = set()
        for item in ages_raw:
            item = require_object(item)
            only_keys(item, {"agent", "age"})
            agent = item.get("agent")
            if not info.known(agent) or agent in aged:
                raise SubsystemError("invalid age entry")
            assert isinstance(agent, str)
            aged.add(agent)
            ages.append({"agent": agent, "age": bounded(item.get("age"), 0, 150)})
        households_raw = raw.get("households", [])
        if not isinstance(households_raw, list) or len(households_raw) > MAX_HOUSEHOLDS:
            raise SubsystemError("households must be a list")
        households: list[dict[str, Any]] = []
        housed: set[str] = set()
        for item in households_raw:
            item = require_object(item)
            only_keys(
                item, {"id", "members", "payee", "expense", "per_member", "every"}
            )
            household_id = item.get("id")
            if not valid_id(household_id) or any(
                other["id"] == household_id for other in households
            ):
                raise SubsystemError("invalid household id")
            members = item.get("members")
            if (
                not isinstance(members, list)
                or not members
                or len(members) > MAX_MEMBERS
                or len(set(map(str, members))) != len(members)
                or any(not info.known(member) for member in members)
            ):
                raise SubsystemError("invalid household members")
            payee = item.get("payee")
            if not info.known(payee) or payee in members:
                raise SubsystemError("invalid household payee")
            if housed.intersection(members):
                raise SubsystemError("resident in two households")
            housed.update(members)
            households.append(
                {
                    "id": household_id,
                    "members": sorted(members),
                    "payee": payee,
                    "expense": bounded(item.get("expense", 0), 0, MAX_MONEY),
                    "per_member": bounded(item.get("per_member", 0), 0, MAX_MONEY),
                    "every": bounded(item.get("every", 1), 1, 10_000),
                }
            )
        normalized: dict[str, Any] = {
            "partners": sorted(partners, key=lambda item: (item["a"], item["b"])),
            "kin": sorted(kin, key=lambda item: (item["parent"], item["child"])),
            "ages": sorted(ages, key=lambda item: item["agent"]),
            "households": sorted(households, key=lambda item: item["id"]),
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {
            "people": [
                {
                    "agent": item["agent"],
                    "age": item["age"],
                    "born_tick": None,
                    "died_tick": None,
                }
                for item in config["ages"]
            ],
            "partners": [
                {"a": item["a"], "b": item["b"], "since": 0}
                for item in config["partners"]
            ],
            "kin": [dict(item) for item in config["kin"]],
            "households": [
                {
                    "id": item["id"],
                    "members": list(item["members"]),
                    "paid": 0,
                    "shortfall": 0,
                }
                for item in config["households"]
            ],
            "births": 0,
            "deaths": 0,
            "estates": [],
        }

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        event_id = event.get("id")
        if not isinstance(event_id, str) or len(event_id) > MAX_EVENT_ID:
            raise SubsystemError("event id too long for derived IDs")
        involved: list[Any]
        household = event.get("household")
        if kind in ("partner", "separate"):
            a, b = event.get("a"), event.get("b")
            if not info.known(a) or not info.known(b) or a == b:
                raise SubsystemError("invalid pair")
            involved = [a, b]
            if kind == "separate" and household is not None:
                raise SubsystemError("separate takes no household")
        elif kind == "birth":
            child = event.get("child")
            parents = event.get("parents")
            if not info.known(child):
                raise SubsystemError("unknown child")
            if (
                not isinstance(parents, list)
                or not 1 <= len(parents) <= 2
                or len(set(map(str, parents))) != len(parents)
                or any(not info.known(item) or item == child for item in parents)
            ):
                raise SubsystemError("invalid parents")
            involved = list(parents)
        elif kind == "death":
            if not info.known(event.get("agent")):
                raise SubsystemError("unknown agent")
            involved = []
        else:
            raise SubsystemError("unknown event kind")
        if household is not None:
            if not isinstance(household, str):
                raise SubsystemError("invalid household")
            target = household_config(config, household)
            if any(item == target["payee"] for item in [*involved, event.get("child")]):
                raise SubsystemError("payee cannot join its own household")
        visible = event.get("visible_to")
        if isinstance(visible, list) and any(item not in visible for item in involved):
            raise SubsystemError("participants must see the event")

    # Scripted events ---------------------------------------------------

    def apply_event(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        kind: str,
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        next_state = copy_state(state)
        if kind == "partner":
            return self.partner(next_state, config, event, ctx)
        if kind == "separate":
            return self.separate(next_state, event, ctx)
        if kind == "birth":
            return self.birth(next_state, config, event, ctx)
        if kind == "death":
            agent = str(event["agent"])
            if not ctx.is_active(agent):
                raise SubsystemError("resident is not alive")
            events: list[dict[str, Any]] = []
            effects: list[dict[str, Any]] = []
            self.settle(
                next_state,
                agent,
                str(event["id"]),
                perceivers(event, ctx),
                {agent},
                set(),
                {},
                ctx,
                events,
                effects,
            )
            return Outcome(next_state, events, effects)
        raise SubsystemError("unknown event kind")

    def partner(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        a, b = sorted((str(event["a"]), str(event["b"])))
        event_id = str(event["id"])
        if not ctx.is_active(a) or not ctx.is_active(b):
            raise SubsystemError("partners must be active")
        if partner_of(state, a) is not None or partner_of(state, b) is not None:
            raise SubsystemError("resident already partnered")
        state["partners"].append({**pair(a, b), "since": ctx.tick})
        state["partners"].sort(key=lambda item: (item["a"], item["b"]))
        household = event.get("household")
        if isinstance(household, str):
            household_config(config, household)
            move_to_household(state, a, household)
            move_to_household(state, b, household)
        effects: list[dict[str, Any]] = []
        for agent, other in ((a, b), (b, a)):
            memory_id = f"{event_id}_{agent}"
            effects.append(
                memory(
                    memory_id,
                    agent,
                    "social",
                    f"I became partners with {other}.",
                    event_id,
                    800,
                    800,
                )
            )
            effects.append(
                {
                    "type": "relationship",
                    "agent": agent,
                    "target": other,
                    "trust": 100,
                    "affection": 300,
                    "attraction": 200,
                    "evidence_memory_id": memory_id,
                }
            )
            effects.append(
                {
                    "type": "belief",
                    "agent": agent,
                    "subject": agent,
                    "predicate": "partner",
                    "value": other,
                    "confidence": 1000,
                    "evidence_memory_id": memory_id,
                }
            )
        for witness in perceivers(event, ctx):
            if witness in (a, b):
                continue
            effects.append(
                memory(
                    f"{event_id}_{witness}",
                    witness,
                    "social",
                    f"{a} and {b} became partners.",
                    event_id,
                    300,
                    200,
                )
            )
        return Outcome(state, [], effects)

    def separate(
        self, state: dict[str, Any], event: dict[str, Any], ctx: Context
    ) -> Outcome:
        a, b = sorted((str(event["a"]), str(event["b"])))
        event_id = str(event["id"])
        if partner_of(state, a) != b:
            raise SubsystemError("not partners")
        state["partners"] = [
            item for item in state["partners"] if item["a"] != a or item["b"] != b
        ]
        effects: list[dict[str, Any]] = []
        for agent, other in ((a, b), (b, a)):
            if not ctx.is_active(agent):
                continue
            memory_id = f"{event_id}_{agent}"
            effects.append(
                memory(
                    memory_id,
                    agent,
                    "social",
                    f"{other} and I are no longer partners.",
                    event_id,
                    700,
                    700,
                )
            )
            effects.append(
                {
                    "type": "relationship",
                    "agent": agent,
                    "target": other,
                    "trust": -100,
                    "affection": -300,
                    "attraction": -200,
                    "evidence_memory_id": memory_id,
                }
            )
            effects.append(
                {
                    "type": "belief",
                    "agent": agent,
                    "subject": agent,
                    "predicate": "partner",
                    "value": "none",
                    "confidence": 1000,
                    "evidence_memory_id": memory_id,
                }
            )
        for witness in perceivers(event, ctx):
            if witness in (a, b):
                continue
            effects.append(
                memory(
                    f"{event_id}_{witness}",
                    witness,
                    "social",
                    f"{a} and {b} separated.",
                    event_id,
                    300,
                    300,
                )
            )
        return Outcome(state, [], effects)

    def birth(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        child = str(event["child"])
        parents = sorted(str(item) for item in event["parents"])
        event_id = str(event["id"])
        record = person(state, child)
        if (
            ctx.is_active(child)
            or ctx.agent(child) is None
            or (record is not None and record["died_tick"] is not None)
            or (record is not None and record["born_tick"] is not None)
        ):
            raise SubsystemError("child must be an unborn pre-declared resident")
        present = [item for item in parents if ctx.is_active(item)]
        if not present:
            raise SubsystemError("no living parent")
        record = ensure_person(state, child)
        record["age"] = 0
        record["born_tick"] = ctx.tick
        for parent in parents:
            entry = {"parent": parent, "child": child}
            if entry not in state["kin"]:
                state["kin"].append(entry)
        state["kin"].sort(key=lambda item: (item["parent"], item["child"]))
        state["births"] += 1
        household = event.get("household")
        if isinstance(household, str):
            household_config(config, household)
            move_to_household(state, child, household)
        else:
            for parent in parents:
                home = household_of(state, parent)
                if home is not None:
                    move_to_household(state, child, str(home["id"]))
                    break
        effects: list[dict[str, Any]] = [
            {"type": "activity", "agent": child, "active": True}
        ]
        for parent in present:
            memory_id = f"{event_id}_{parent}"
            effects.append(
                memory(
                    memory_id,
                    parent,
                    "emotional",
                    f"My child {child} was born.",
                    event_id,
                    900,
                    900,
                )
            )
            effects.append(
                {
                    "type": "emotion",
                    "agent": parent,
                    "appraisal": "gift",
                    "intensity": 700,
                    "source_memory_id": memory_id,
                }
            )
            effects.append(
                {
                    "type": "relationship",
                    "agent": parent,
                    "target": child,
                    "trust": 200,
                    "affection": 500,
                    "attraction": 0,
                    "evidence_memory_id": memory_id,
                }
            )
            effects.append(
                {
                    "type": "belief",
                    "agent": parent,
                    "subject": child,
                    "predicate": "child_of",
                    "value": parent,
                    "confidence": 1000,
                    "evidence_memory_id": memory_id,
                }
            )
        names = " and ".join(parents)
        for witness in perceivers(event, ctx):
            if witness in parents:
                continue
            effects.append(
                memory(
                    f"{event_id}_{witness}",
                    witness,
                    "social",
                    f"{child} was born to {names}.",
                    event_id,
                    300,
                    300,
                )
            )
        return Outcome(state, [], effects)

    # Death and estate --------------------------------------------------

    def heirs(
        self, state: dict[str, Any], agent: str, excluded: set[str], ctx: Context
    ):
        def alive(items: list[str]) -> list[str]:
            return [
                item for item in items if ctx.is_active(item) and item not in excluded
            ]

        partner = partner_of(state, agent)
        first = alive([partner] if partner is not None else []) + alive(
            children_of(state, agent)
        )
        if first:
            return first
        parents = alive(parents_of(state, agent))
        if parents:
            return parents
        return alive(siblings_of(state, agent))

    def settle(
        self,
        state: dict[str, Any],
        agent: str,
        base: str,
        witnesses: list[str],
        dying: set[str],
        closed: set[str],
        received: dict[str, int],
        ctx: Context,
        events: list[dict[str, Any]],
        effects: list[dict[str, Any]],
    ) -> None:
        """Deactivate ``agent`` and settle the estate (money is conserved).

        ``received`` accumulates what living residents get from this estate so
        later household expenses in the same step can count it.
        """
        resident = ctx.agent(agent)
        balance = resident.balance if resident is not None else 0
        remaining = max(balance, 0)
        heirs = self.heirs(state, agent, dying, ctx)
        debts: list[dict[str, Any]] = []
        forgiven: list[str] = []
        for loan in ctx.loans:
            loan_id = str(loan["loan_id"])
            if loan_id in closed:
                continue
            if loan["borrower_id"] == agent:
                lender = str(loan["lender_id"])
                amount = int(loan["amount"])
                pay = 0
                if ctx.is_active(lender) and lender not in dying:
                    pay = min(amount, remaining)
                if pay > 0:
                    effects.append(
                        {
                            "type": "transfer",
                            "from": agent,
                            "to": lender,
                            "amount": pay,
                            "up_to": True,
                            "event_id": f"{base}_debt_{len(debts)}",
                        }
                    )
                status = "settled" if pay == amount else "cancelled"
                remaining -= pay
                received[lender] = received.get(lender, 0) + pay
                effects.append(
                    {"type": "loan_close", "loan_id": loan_id, "status": status}
                )
                debts.append(
                    {
                        "loan_id": loan_id,
                        "lender": lender,
                        "paid": pay,
                        "status": status,
                    }
                )
                closed.add(loan_id)
            elif loan["lender_id"] == agent:
                effects.append(
                    {"type": "loan_close", "loan_id": loan_id, "status": "cancelled"}
                )
                forgiven.append(loan_id)
                closed.add(loan_id)
        vacated: list[str] = []
        inherited: list[dict[str, str]] = []
        for item in ctx.properties:
            property_id = str(item["property_id"])
            if item["tenant_id"] == agent:
                effects.append(
                    {
                        "type": "property_tenant",
                        "property_id": property_id,
                        "tenant": None,
                    }
                )
                vacated.append(property_id)
        for item in ctx.properties:
            property_id = str(item["property_id"])
            if item["owner_id"] == agent and heirs:
                effects.append(
                    {
                        "type": "property_owner",
                        "property_id": property_id,
                        "owner": heirs[0],
                    }
                )
                inherited.append({"property_id": property_id, "to": heirs[0]})
        shares: list[dict[str, Any]] = []
        if heirs:
            share, extra = divmod(remaining, len(heirs))
            for index, heir in enumerate(heirs):
                amount = share + (1 if index < extra else 0)
                shares.append({"agent": heir, "amount": amount})
                received[heir] = received.get(heir, 0) + amount
                if amount > 0:
                    effects.append(
                        {
                            "type": "transfer",
                            "from": agent,
                            "to": heir,
                            "amount": amount,
                            "up_to": True,
                            "event_id": f"{base}_heir_{index}",
                        }
                    )
        unclaimed = 0 if heirs else remaining
        effects.append({"type": "activity", "agent": agent, "active": False})
        for witness in witnesses:
            if witness == agent or witness in dying:
                continue
            memory_id = f"{base}_{witness}"
            kind = relation(state, witness, agent)
            if kind is None:
                effects.append(
                    memory(
                        memory_id, witness, "episodic", f"{agent} died.", base, 400, 300
                    )
                )
                continue
            text = f"{agent}, {RELATION_TEXT[kind]}, died."
            for item in shares:
                if item["agent"] == witness and item["amount"] > 0:
                    text += f" I inherit {item['amount']} units."
            owned = [item["property_id"] for item in inherited if item["to"] == witness]
            if owned:
                text += f" I inherit {', '.join(owned)}."
            effects.append(
                memory(memory_id, witness, "emotional", text, base, 900, 900)
            )
            effects.append(
                {
                    "type": "emotion",
                    "agent": witness,
                    "appraisal": "grief",
                    "intensity": GRIEF[kind],
                    "source_memory_id": memory_id,
                }
            )
            for property_id in owned:
                effects.append(
                    {
                        "type": "belief",
                        "agent": witness,
                        "subject": property_id,
                        "predicate": "owner",
                        "value": witness,
                        "confidence": 1000,
                        "evidence_memory_id": memory_id,
                    }
                )
        record = ensure_person(state, agent)
        record["died_tick"] = ctx.tick
        state["deaths"] += 1
        state["partners"] = [
            item for item in state["partners"] if agent not in (item["a"], item["b"])
        ]
        for item in state["households"]:
            if agent in item["members"]:
                item["members"].remove(agent)
        estate = {
            "agent": agent,
            "tick": ctx.tick,
            "estate": balance,
            "debts": debts,
            "forgiven": forgiven,
            "heirs": shares,
            "properties": inherited,
            "vacated": vacated,
            "unclaimed": unclaimed,
        }
        state["estates"].append(estate)
        derived: dict[str, Any] = {
            "id": f"{base}_estate",
            "kind": "family.estate",
            "tick": ctx.tick,
            **estate,
        }
        if heirs:
            derived["visible_to"] = sorted(heirs)
        events.append(derived)

    # Step: aging, natural deaths, household expenses ---------------------

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        events: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []
        dying: list[str] = []
        if ctx.tick > 0 and ctx.tick % config["year_ticks"] == 0:
            for record in next_state["people"]:
                if (
                    record["age"] is None
                    or record["died_tick"] is not None
                    or not ctx.is_active(record["agent"])
                ):
                    continue
                record["age"] = int(record["age"]) + 1
                if config["mortality"] <= 0 or record["age"] < config["frail_age"]:
                    continue
                risk = min(
                    1000,
                    (record["age"] - config["frail_age"] + 1) * config["mortality"],
                )
                if ctx.chance(f"family:death:{record['agent']}", risk):
                    dying.append(str(record["agent"]))
        dying_set = set(dying)
        closed: set[str] = set()
        received: dict[str, int] = {}
        for agent in dying:
            base = f"family_death_{agent}_{ctx.tick}"
            witnesses: set[str] = set()
            home = household_of(next_state, agent)
            if home is not None:
                witnesses.update(home["members"])
            for other in (
                [partner_of(next_state, agent)]
                + parents_of(next_state, agent)
                + children_of(next_state, agent)
                + siblings_of(next_state, agent)
            ):
                if other is not None:
                    witnesses.add(other)
            seen = sorted(
                item
                for item in witnesses
                if item != agent and item not in dying_set and ctx.is_active(item)
            )
            record = person(next_state, agent)
            age = record["age"] if record is not None else None
            death: dict[str, Any] = {
                "id": base,
                "kind": "family.death",
                "tick": ctx.tick,
                "agent": agent,
                "age": age,
                "cause": "age",
            }
            if seen:
                death["visible_to"] = seen
            events.append(death)
            text = f"{agent} died of old age at {age}."
            for witness in seen:
                effects.append(
                    {
                        "type": "perception",
                        "agent": witness,
                        "event_id": base,
                        "source": "direct",
                        "speaker": None,
                        "text": text,
                    }
                )
            self.settle(
                next_state,
                agent,
                base,
                seen,
                dying_set,
                closed,
                received,
                ctx,
                events,
                effects,
            )
        self.expenses(next_state, config, ctx, dying_set, received, events, effects)
        return Outcome(next_state, events, effects)

    def expenses(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        ctx: Context,
        dying: set[str],
        received: dict[str, int],
        events: list[dict[str, Any]],
        effects: list[dict[str, Any]],
    ) -> None:
        if ctx.tick <= 0:
            return
        ages = {item["agent"]: item["age"] for item in state["people"]}
        for home in state["households"]:
            settings = household_config(config, str(home["id"]))
            payee = str(settings["payee"])
            if ctx.tick % settings["every"] != 0:
                continue
            if not ctx.is_active(payee) or payee in dying:
                continue
            members = [
                item
                for item in home["members"]
                if ctx.is_active(item) and item not in dying
            ]
            if not members:
                continue
            cost = settings["expense"] + settings["per_member"] * len(members)
            if cost <= 0:
                continue
            adults = [
                item
                for item in members
                if ages.get(item) is None or ages[item] >= config["adult_age"]
            ]
            owed: list[int] = []
            available: list[int] = []
            if adults:
                share, extra = divmod(cost, len(adults))
                for index, adult in enumerate(adults):
                    resident = ctx.agent(adult)
                    owed.append(share + (1 if index < extra else 0))
                    balance = resident.balance if resident else 0
                    available.append(max(balance + received.get(adult, 0), 0))
            paying = [min(owe, have) for owe, have in zip(owed, available, strict=True)]
            short = cost - sum(paying)
            for index in range(len(adults)):
                extra_pay = min(short, available[index] - paying[index])
                paying[index] += extra_pay
                short -= extra_pay
            hid = str(home["id"])
            for adult, amount in zip(adults, paying, strict=True):
                if amount > 0:
                    effects.append(
                        {
                            "type": "transfer",
                            "from": adult,
                            "to": payee,
                            "amount": amount,
                            "up_to": True,
                            "event_id": f"family_expense_{hid}_{adult}_{ctx.tick}",
                        }
                    )
            home["paid"] = int(home["paid"]) + sum(paying)
            if short <= 0:
                continue
            home["shortfall"] = int(home["shortfall"]) + short
            event_id = f"family_shortfall_{hid}_{ctx.tick}"
            events.append(
                {
                    "id": event_id,
                    "kind": "family.shortfall",
                    "tick": ctx.tick,
                    "household": hid,
                    "cost": cost,
                    "paid": sum(paying),
                    "shortfall": short,
                    "visible_to": members,
                }
            )
            text = f"Household {hid} could not cover {short} of {cost} in expenses."
            for member in members:
                effects.append(
                    {
                        "type": "perception",
                        "agent": member,
                        "event_id": event_id,
                        "source": "direct",
                        "speaker": None,
                        "text": text,
                    }
                )
                effects.append(
                    memory(
                        f"{event_id}_{member}",
                        member,
                        "episodic",
                        text,
                        event_id,
                        500,
                        600,
                    )
                )


SUBSYSTEM = Family()
