"""Disasters: storms, fires and floods drawn from the run seed.

Integer-only. Every tick each configured hazard strikes with probability
``chance`` permille (``draw(seed, tick, "disasters:<kind>")``), so the same
seed always brings the same disasters and a lookout can foresee them:
``warning`` ticks ahead, an active ``lookout`` reads the signs and warns the
residents in ``warn_to`` (reported perceptions and prospective memories).
A strike has a severity of 1..3 and damages the configured ``sites`` in its
zones (a fire burns one drawn site; storms and floods hit them all): each
damaged property loses ``250 × severity`` condition points (repaired by
``repair_per_tick``) and its owner pays ``cost × severity`` for repairs to
the ``builder`` (halved when the strike was foreseen) with an ``up_to``
transfer. Everybody active sees the strike; owners and tenants of damaged
sites remember it and grieve (unless warned), warned residents take shelter
in the ``shelter`` property, and unaffected neighbours may send automatic
aid (``aid_amount``) to the neediest affected resident (lowest balance).
``disasters.strike`` forces a
strike and ``disasters.aid`` is scripted mutual aid.
Mirrors ``engines/rust/src/subsystems/disasters.rs``.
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
    rng,
    valid_id,
)

KINDS = ("fire", "flood", "storm")
DEFAULTS = {
    "aid_amount": (0, 0, 1_000_000),
    "aid_min_balance": (0, 0, 1_000_000_000),
    "repair_per_tick": (50, 0, 1000),
}
MAX_SITES = 64
MAX_ZONES = 16
MAX_COST = 1_000_000
MAX_AID = 1_000_000
CONDITION = 1000
DAMAGE_PER_SEVERITY = 250


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "aid_given": int(state["aid_given"]),
        "sites": [dict(site) for site in state["sites"]],
        "strikes": [dict(strike) for strike in state["strikes"]],
        "warnings": [dict(warning) for warning in state["warnings"]],
    }


def memory(
    memory_id: str,
    agent: str,
    kind: str,
    text: str,
    event_id: str,
    importance: int,
    affect: int,
    source: str = "direct",
) -> dict[str, Any]:
    return {
        "type": "memory",
        "agent": agent,
        "memory_id": memory_id,
        "kind": kind,
        "text": text,
        "source": source,
        "evidence": [event_id],
        "importance": importance,
        "affect": affect,
        "pinned": False,
    }


def gift(agent: str, target: str, memory_id: str, intensity: int) -> list[dict]:
    return [
        {
            "type": "relationship",
            "agent": agent,
            "target": target,
            "trust": 80,
            "affection": 60,
            "attraction": 0,
            "evidence_memory_id": memory_id,
        },
        {
            "type": "emotion",
            "agent": agent,
            "appraisal": "gift",
            "intensity": intensity,
            "source_memory_id": memory_id,
        },
    ]


def property_of(ctx: Context, property_id: str) -> dict[str, Any] | None:
    for item in ctx.properties:
        if item["property_id"] == property_id:
            return item
    return None


def balance_of(ctx: Context, agent: str) -> int:
    view = ctx.agent(agent)
    return view.balance if view is not None else 0


def hazard_of(config: dict[str, Any], kind: str) -> dict[str, Any]:
    for hazard in config["hazards"]:
        if hazard["kind"] == kind:
            return hazard
    raise SubsystemError("unknown hazard")


def warned_for(state: dict[str, Any], kind: str, tick: int) -> bool:
    return any(
        item["hazard"] == kind and int(item["tick"]) == tick
        for item in state["warnings"]
    )


def listeners(config: dict[str, Any], ctx: Context) -> list[str]:
    """The lookout and the residents they warn, if active (sorted)."""
    lookout = config["lookout"]
    if lookout is None or not ctx.is_active(lookout):
        return []
    return sorted(
        agent for agent in {lookout, *config["warn_to"]} if ctx.is_active(agent)
    )


class Disasters(Subsystem):
    name = "disasters"
    event_kinds = ("strike", "aid")

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(
            raw,
            {"builder", "hazards", "sites", "lookout", "warn_to", "shelter", *DEFAULTS},
        )
        builder = raw.get("builder")
        if not info.known(builder):
            raise SubsystemError("unknown builder")
        sites_raw = raw.get("sites")
        if (
            not isinstance(sites_raw, list)
            or not sites_raw
            or len(sites_raw) > MAX_SITES
        ):
            raise SubsystemError("sites must be a non-empty list")
        sites: list[dict[str, Any]] = []
        for item in sites_raw:
            item = require_object(item)
            only_keys(item, {"property_id", "zone"})
            property_id = item.get("property_id")
            zone = item.get("zone")
            if not valid_id(property_id) or not valid_id(zone):
                raise SubsystemError("invalid site")
            if any(site["property_id"] == property_id for site in sites):
                raise SubsystemError("duplicate site")
            sites.append({"property_id": property_id, "zone": zone})
        hazards_raw = raw.get("hazards")
        if (
            not isinstance(hazards_raw, list)
            or not hazards_raw
            or len(hazards_raw) > len(KINDS)
        ):
            raise SubsystemError("hazards must be a non-empty list")
        hazards: list[dict[str, Any]] = []
        for item in hazards_raw:
            item = require_object(item)
            only_keys(item, {"kind", "chance", "cost", "zones", "warning", "from_tick"})
            kind = item.get("kind")
            if kind not in KINDS or any(hazard["kind"] == kind for hazard in hazards):
                raise SubsystemError("invalid hazard kind")
            zones_raw = item.get("zones")
            zones: list[str] | None = None
            if zones_raw is not None:
                if (
                    not isinstance(zones_raw, list)
                    or not zones_raw
                    or len(zones_raw) > MAX_ZONES
                ):
                    raise SubsystemError("invalid zones")
                zones = []
                for zone in zones_raw:
                    if not valid_id(zone) or zone in zones:
                        raise SubsystemError("invalid zone")
                    zones.append(zone)
                zones.sort()
            hazards.append(
                {
                    "kind": kind,
                    "chance": bounded(item.get("chance"), 0, 1000),
                    "cost": bounded(item.get("cost"), 1, MAX_COST),
                    "zones": zones,
                    "warning": bounded(item.get("warning", 0), 0, 24),
                    "from_tick": bounded(item.get("from_tick", 1), 1, 1_000_000),
                }
            )
        lookout = raw.get("lookout")
        if lookout is not None and not info.known(lookout):
            raise SubsystemError("unknown lookout")
        warn_raw = raw.get("warn_to", [])
        if not isinstance(warn_raw, list):
            raise SubsystemError("warn_to must be a list")
        warn_to: list[str] = []
        for agent in warn_raw:
            if not info.known(agent) or agent in warn_to or agent == lookout:
                raise SubsystemError("invalid warn_to resident")
            warn_to.append(agent)
        if warn_to and lookout is None:
            raise SubsystemError("warn_to needs a lookout")
        shelter = raw.get("shelter")
        if shelter is not None and not valid_id(shelter):
            raise SubsystemError("invalid shelter")
        normalized: dict[str, Any] = {
            "builder": builder,
            "hazards": sorted(hazards, key=lambda item: item["kind"]),
            "sites": sorted(sites, key=lambda item: item["property_id"]),
            "lookout": lookout,
            "warn_to": sorted(warn_to),
            "shelter": shelter,
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {
            "aid_given": 0,
            "sites": [
                {
                    "property_id": site["property_id"],
                    "zone": site["zone"],
                    "condition": CONDITION,
                    "damage_total": 0,
                }
                for site in config["sites"]
            ],
            "strikes": [],
            "warnings": [],
        }

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        if kind == "strike":
            hazard_of(config, str(event.get("hazard")))
            if "severity" in event:
                bounded(event["severity"], 1, 3)
            return
        if kind != "aid":
            raise SubsystemError("unknown event kind")
        giver = event.get("from")
        receiver = event.get("to")
        if not info.known(giver) or not info.known(receiver) or giver == receiver:
            raise SubsystemError("invalid aid parties")
        bounded(event.get("amount"), 1, MAX_AID)
        visible = event.get("visible_to")
        if isinstance(visible, list) and (
            giver not in visible or receiver not in visible
        ):
            raise SubsystemError("participants must see the event")

    def apply_event(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        kind: str,
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        next_state = copy_state(state)
        event_id = str(event["id"])
        if kind == "strike":
            hazard = hazard_of(config, str(event["hazard"]))
            severity = event.get("severity")
            if severity is None:
                severity = 1 + ctx.draw(f"disasters:{event_id}:severity", 3)
            events: list[dict[str, Any]] = []
            effects: list[dict[str, Any]] = []
            self.strike(
                next_state,
                config,
                ctx,
                hazard,
                int(severity),
                f"{event_id}_damage",
                events,
                effects,
            )
            return Outcome(next_state, events, effects)
        if kind == "aid":
            giver = str(event["from"])
            receiver = str(event["to"])
            amount = int(event["amount"])
            if not ctx.is_active(giver) or not ctx.is_active(receiver):
                return Outcome(next_state)
            next_state["aid_given"] = int(next_state["aid_given"]) + amount
            receiver_memory = f"{event_id}_{receiver}"
            effects = [
                {
                    "type": "transfer",
                    "from": giver,
                    "to": receiver,
                    "amount": amount,
                    "up_to": True,
                    "event_id": f"{event_id}_transfer",
                },
                memory(
                    f"{event_id}_{giver}",
                    giver,
                    "episodic",
                    f"I gave {receiver} up to {amount} units to help them recover.",
                    event_id,
                    500,
                    300,
                ),
                memory(
                    receiver_memory,
                    receiver,
                    "episodic",
                    f"{giver} gave me up to {amount} units to help me recover.",
                    event_id,
                    700,
                    500,
                ),
                *gift(receiver, giver, receiver_memory, 400),
            ]
            return Outcome(next_state, [], effects)
        raise SubsystemError("unknown event kind")

    def strike(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        ctx: Context,
        hazard: dict[str, Any],
        severity: int,
        base: str,
        events: list[dict[str, Any]],
        effects: list[dict[str, Any]],
    ) -> None:
        kind = str(hazard["kind"])
        tick = ctx.tick
        zones = hazard["zones"]
        candidates = [
            site
            for site in state["sites"]
            if (zones is None or site["zone"] in zones)
            and property_of(ctx, site["property_id"]) is not None
        ]
        if kind == "fire" and candidates:
            pick = ctx.draw(f"disasters:{base}:site", len(candidates))
            candidates = [candidates[pick]]
        warned = warned_for(state, kind, tick)
        builder = str(config["builder"])
        damage: list[dict[str, Any]] = []
        for site in candidates:
            prop = property_of(ctx, site["property_id"])
            assert prop is not None
            loss = int(hazard["cost"]) * severity
            if warned:
                loss //= 2
            site["condition"] = max(
                0, int(site["condition"]) - DAMAGE_PER_SEVERITY * severity
            )
            site["damage_total"] = int(site["damage_total"]) + loss
            damage.append(
                {
                    "property_id": site["property_id"],
                    "title": prop["title"],
                    "owner": prop["owner_id"],
                    "tenant": prop["tenant_id"],
                    "loss": loss,
                    "condition": site["condition"],
                }
            )
        state["strikes"].append(
            {
                "hazard": kind,
                "tick": tick,
                "severity": severity,
                "warned": warned,
                "sites": [item["property_id"] for item in damage],
            }
        )
        witnesses = [item.agent_id for item in ctx.agents if item.active]
        events.append(
            {
                "id": base,
                "kind": "disasters.struck",
                "tick": tick,
                "hazard": kind,
                "severity": severity,
                "warned": warned,
                "damage": [
                    {key: value for key, value in item.items() if key != "title"}
                    for item in damage
                ],
                "visible_to": witnesses,
            }
        )
        seen = f"A {kind} struck the town (severity {severity}/3)."
        for agent in witnesses:
            effects.append(
                {
                    "type": "perception",
                    "agent": agent,
                    "event_id": base,
                    "source": "direct",
                    "speaker": None,
                    "text": seen,
                }
            )
        repaired = False
        losses: dict[str, int] = {}
        for item in damage:
            owner = str(item["owner"])
            tenant = item["tenant"]
            title = str(item["title"])
            loss = int(item["loss"])
            if ctx.is_active(owner):
                losses[owner] = losses.get(owner, 0) + loss
                if owner != builder and loss > 0:
                    repaired = True
                    effects.append(
                        {
                            "type": "transfer",
                            "from": owner,
                            "to": builder,
                            "amount": loss,
                            "up_to": True,
                            "event_id": f"{base}_repair_{item['property_id']}",
                        }
                    )
                owner_memory = f"{base}_{item['property_id']}_{owner}"
                effects.append(
                    memory(
                        owner_memory,
                        owner,
                        "episodic",
                        f"The {kind} damaged {title}; repairs cost up to {loss} units.",
                        base,
                        600 + 100 * severity,
                        600,
                    )
                )
                if not warned:
                    effects.append(
                        {
                            "type": "emotion",
                            "agent": owner,
                            "appraisal": "grief",
                            "intensity": 150 * severity,
                            "source_memory_id": owner_memory,
                        }
                    )
            if isinstance(tenant, str) and tenant != owner and ctx.is_active(tenant):
                losses.setdefault(tenant, 0)
                tenant_memory = f"{base}_{item['property_id']}_{tenant}"
                effects.append(
                    memory(
                        tenant_memory,
                        tenant,
                        "episodic",
                        f"The {kind} damaged {title}, where I live.",
                        base,
                        500 + 100 * severity,
                        500,
                    )
                )
                if not warned:
                    effects.append(
                        {
                            "type": "emotion",
                            "agent": tenant,
                            "appraisal": "grief",
                            "intensity": 100 * severity,
                            "source_memory_id": tenant_memory,
                        }
                    )
        if repaired and ctx.is_active(builder):
            effects.append(
                memory(
                    f"{base}_{builder}",
                    builder,
                    "episodic",
                    f"I was called to repair the damage of the {kind}.",
                    base,
                    500,
                    200,
                )
            )
        shelter_id = config["shelter"]
        shelter = property_of(ctx, shelter_id) if shelter_id is not None else None
        if warned and shelter is not None:
            host = str(shelter["owner_id"])
            for agent in listeners(config, ctx):
                shelter_memory = f"{base}_{agent}_shelter"
                effects.append(
                    memory(
                        shelter_memory,
                        agent,
                        "episodic",
                        f"I took shelter at {shelter['title']} during the {kind}.",
                        base,
                        600,
                        300,
                    )
                )
                if agent != host:
                    effects.append(
                        {
                            "type": "relationship",
                            "agent": agent,
                            "target": host,
                            "trust": 60,
                            "affection": 40,
                            "attraction": 0,
                            "evidence_memory_id": shelter_memory,
                        }
                    )
        amount = int(config["aid_amount"])
        # Automatic aid goes to the neediest affected resident (lowest
        # balance when the hook was called, then ID).
        needy = sorted(
            losses,
            key=lambda agent: (balance_of(ctx, agent), agent),
        )
        if amount <= 0 or not needy:
            return
        receiver = needy[0]
        for view in ctx.agents:
            giver = view.agent_id
            if (
                not view.active
                or giver in losses
                or view.balance < int(config["aid_min_balance"])
            ):
                continue
            state["aid_given"] = int(state["aid_given"]) + amount
            aid_id = f"{base}_aid_{giver}"
            receiver_memory = f"{aid_id}_{receiver}"
            effects.append(
                {
                    "type": "transfer",
                    "from": giver,
                    "to": receiver,
                    "amount": amount,
                    "up_to": True,
                    "event_id": aid_id,
                }
            )
            effects.append(
                memory(
                    f"{aid_id}_{giver}",
                    giver,
                    "episodic",
                    f"I sent {receiver} up to {amount} units after the {kind}.",
                    base,
                    500,
                    300,
                )
            )
            effects.append(
                memory(
                    receiver_memory,
                    receiver,
                    "episodic",
                    f"{giver} sent me up to {amount} units after the {kind}.",
                    base,
                    700,
                    500,
                )
            )
            effects.extend(gift(receiver, giver, receiver_memory, 300))

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        tick = ctx.tick
        repair = int(config["repair_per_tick"])
        for site in next_state["sites"]:
            site["condition"] = min(CONDITION, int(site["condition"]) + repair)
        events: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []
        heard = listeners(config, ctx)
        lookout = config["lookout"]
        for hazard in config["hazards"]:
            kind = str(hazard["kind"])
            lead = int(hazard["warning"])
            target = tick + lead
            if (
                not heard
                or lead <= 0
                or target < int(hazard["from_tick"])
                or not rng.chance(
                    ctx.seed, target, f"disasters:{kind}", int(hazard["chance"])
                )
            ):
                continue
            next_state["warnings"].append(
                {"hazard": kind, "tick": target, "issued": tick}
            )
            warning_id = f"disasters_warning_{kind}_{target}"
            events.append(
                {
                    "id": warning_id,
                    "kind": "disasters.warning",
                    "tick": tick,
                    "hazard": kind,
                    "at_tick": target,
                    "lookout": lookout,
                    "visible_to": heard,
                }
            )
            for agent in heard:
                if agent == lookout:
                    text = f"I read the signs of a {kind} coming around tick {target}."
                    source, speaker = "direct", None
                else:
                    text = f"{lookout} warned me that a {kind} is coming around tick {target}."
                    source, speaker = "reported", lookout
                effects.append(
                    {
                        "type": "perception",
                        "agent": agent,
                        "event_id": warning_id,
                        "source": source,
                        "speaker": speaker,
                        "text": text,
                    }
                )
                effects.append(
                    memory(
                        f"{warning_id}_{agent}",
                        agent,
                        "prospective",
                        text,
                        warning_id,
                        700,
                        300,
                        source,
                    )
                )
        for hazard in config["hazards"]:
            kind = str(hazard["kind"])
            if tick < int(hazard["from_tick"]) or not ctx.chance(
                f"disasters:{kind}", int(hazard["chance"])
            ):
                continue
            severity = 1 + ctx.draw(f"disasters:{kind}:severity", 3)
            self.strike(
                next_state,
                config,
                ctx,
                hazard,
                severity,
                f"disasters_{kind}_{tick}",
                events,
                effects,
            )
        return Outcome(next_state, events, effects)


SUBSYSTEM = Disasters()
