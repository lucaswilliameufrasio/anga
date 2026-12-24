"""Civics: candidates, campaigns, elections and laws that change simple rules.

Integer-only. Each voter keeps a ``support`` score per candidate (``0..1000``,
mirrored as the belief ``fit_for_<office>``) and a ``trust`` score per
resident (``-1000..1000``, mirrored as relationship deltas). Campaigns raise
support (more for trusted candidates); an election derives every ballot from
``support + trust × trust_weight ÷ 1000``; seeded lots break ties. The
winner's platform becomes law; the holder may enact further laws. Laws change
the ``tax_rate`` (levied every ``tax_every`` ticks into the treasury, ``up_to``)
and the ``fine`` charged for an offense (``up_to``). Mirrors
``engines/rust/src/subsystems/civics.rs``; see ``docs/society-civics.md``.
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
    "tax_rate": (0, 0, 500),
    "tax_every": (4, 1, 10_000),
    "fine": (0, 0, 1_000_000),
    "campaign_gain": (120, 1, 1000),
    "trust_weight": (500, 0, 1000),
    "turnout_min": (100, 0, 2000),
}
RULES = {"tax_rate": (0, 500), "fine": (0, 1_000_000)}
MAX_AUDIENCE = 16
MAX_ITEMS = 1024
MAX_AMOUNT = 1_000_000_000
CAMPAIGN_TRUST = 20


def clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "holder": state["holder"],
        "rules": dict(state["rules"]),
        "candidates": [dict(item) for item in state["candidates"]],
        "support": [dict(item) for item in state["support"]],
        "trust": [dict(item) for item in state["trust"]],
        "elections": [dict(item) for item in state["elections"]],
        "laws": [dict(item) for item in state["laws"]],
        "offenses": int(state["offenses"]),
        "levies": int(state["levies"]),
    }


def lookup(items: list[dict[str, Any]], left: str, right: str, a: str, b: str) -> int:
    for item in items:
        if item[left] == a and item[right] == b:
            return int(item["value"])
    return 0


def store(
    items: list[dict[str, Any]], left: str, right: str, a: str, b: str, value: int
) -> None:
    for item in items:
        if item[left] == a and item[right] == b:
            item["value"] = value
            return
    items.append({left: a, right: b, "value": value})
    items.sort(key=lambda item: (item[left], item[right]))


def perceivers(event: dict[str, Any], ctx: Context) -> list[str]:
    visible = event.get("visible_to")
    return sorted(
        item.agent_id
        for item in ctx.agents
        if item.active and (not isinstance(visible, list) or item.agent_id in visible)
    )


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


def relationship(
    agent: str, target: str, trust: int, affection: int, evidence: str
) -> dict[str, Any]:
    return {
        "type": "relationship",
        "agent": agent,
        "target": target,
        "trust": trust,
        "affection": affection,
        "attraction": 0,
        "evidence_memory_id": evidence,
    }


def promise(rule: Any, value: Any) -> str:
    return f", promising {rule} = {value}" if rule is not None else ""


def pairs(
    raw: Any, info: ScenarioInfo, left: str, right: str, key: str, low: int
) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_ITEMS:
        raise SubsystemError("expected a list")
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        item = require_object(item)
        only_keys(item, {left, right, key})
        a = item.get(left)
        b = item.get(right)
        if not info.known(a) or not info.known(b) or a == b:
            raise SubsystemError("unknown or repeated resident")
        assert isinstance(a, str) and isinstance(b, str)
        if (a, b) in seen:
            raise SubsystemError("duplicate pair")
        seen.add((a, b))
        result.append({left: a, right: b, "value": bounded(item.get(key), low, 1000)})
    return sorted(result, key=lambda item: (item[left], item[right]))


class Civics(Subsystem):
    name = "civics"
    event_kinds = ("campaign", "candidacy", "election", "law", "offense")

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(raw, {"office", "treasury", "holder", "leanings", "ties", *DEFAULTS})
        office = raw.get("office", "warden")
        if not valid_id(office) or len(office) > 64:
            raise SubsystemError("invalid office")
        treasury = raw.get("treasury")
        if not info.known(treasury):
            raise SubsystemError("unknown treasury")
        holder = raw.get("holder")
        if holder is not None and not info.known(holder):
            raise SubsystemError("unknown holder")
        normalized: dict[str, Any] = {
            "office": office,
            "treasury": treasury,
            "holder": holder,
            "leanings": pairs(
                raw.get("leanings", []), info, "voter", "candidate", "support", 0
            ),
            "ties": pairs(raw.get("ties", []), info, "agent", "target", "trust", -1000),
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {
            "holder": config["holder"],
            "rules": {"tax_rate": config["tax_rate"], "fine": config["fine"]},
            "candidates": [],
            "support": [dict(item) for item in config["leanings"]],
            "trust": [dict(item) for item in config["ties"]],
            "elections": [],
            "laws": [],
            "offenses": 0,
            "levies": 0,
        }

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        visible = event.get("visible_to")
        if kind == "candidacy":
            agent = event.get("agent")
            if not info.known(agent):
                raise SubsystemError("unknown agent")
            if "rule" in event:
                rule_value(event)
            elif "value" in event:
                raise SubsystemError("value without rule")
            involved = [agent]
        elif kind == "campaign":
            candidate = event.get("candidate")
            audience = event.get("audience")
            if not info.known(candidate):
                raise SubsystemError("unknown candidate")
            if (
                not isinstance(audience, list)
                or not audience
                or len(audience) > MAX_AUDIENCE
                or len(set(map(str, audience))) != len(audience)
                or any(not info.known(item) or item == candidate for item in audience)
            ):
                raise SubsystemError("invalid audience")
            involved = [candidate, *audience]
        elif kind == "election":
            if visible is not None:
                raise SubsystemError("elections are public")
            involved = []
        elif kind == "law":
            if not info.known(event.get("proposer")):
                raise SubsystemError("unknown proposer")
            rule_value(event)
            involved = [event.get("proposer")]
        elif kind == "offense":
            if not info.known(event.get("agent")):
                raise SubsystemError("unknown agent")
            involved = [event.get("agent")]
        else:
            raise SubsystemError("unknown event kind")
        # Memories cite the event, so every participant must perceive it.
        if isinstance(visible, list) and any(item not in visible for item in involved):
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
        if kind == "candidacy":
            return self.candidacy(next_state, config, event, ctx)
        if kind == "campaign":
            return self.campaign(next_state, config, event, ctx)
        if kind == "election":
            return self.election(next_state, config, event, ctx)
        if kind == "law":
            return self.law(next_state, event, ctx)
        if kind == "offense":
            return self.offense(next_state, config, event, ctx)
        raise SubsystemError("unknown event kind")

    def candidacy(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        agent = str(event["agent"])
        if not ctx.is_active(agent):
            return Outcome(state)
        event_id = str(event["id"])
        rule = event.get("rule")
        value = int(event["value"]) if rule is not None else None
        state["candidates"] = [
            item for item in state["candidates"] if item["agent"] != agent
        ]
        state["candidates"].append(
            {"agent": agent, "rule": rule, "value": value, "tick": ctx.tick}
        )
        state["candidates"].sort(key=lambda item: item["agent"])
        office = config["office"]
        effects = [
            memory(
                f"{event_id}_{agent}",
                agent,
                "episodic",
                f"I declared my candidacy for {office}{promise(rule, value)}.",
                event_id,
                600,
                300,
            )
        ]
        for other in perceivers(event, ctx):
            if other != agent:
                effects.append(
                    memory(
                        f"{event_id}_{other}",
                        other,
                        "social",
                        f"{agent} is running for {office}{promise(rule, value)}.",
                        event_id,
                        300,
                        100,
                    )
                )
        return Outcome(state, [], effects)

    def campaign(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        candidate = str(event["candidate"])
        registered = any(item["agent"] == candidate for item in state["candidates"])
        if not registered or not ctx.is_active(candidate):
            return Outcome(state)
        event_id = str(event["id"])
        office = config["office"]
        seen = perceivers(event, ctx)
        listeners = sorted(str(item) for item in event["audience"] if item in seen)
        effects: list[dict[str, Any]] = []
        gains: list[dict[str, Any]] = []
        if listeners:
            effects.append(
                memory(
                    f"{event_id}_{candidate}",
                    candidate,
                    "episodic",
                    f"I campaigned for {office} with {', '.join(listeners)}.",
                    event_id,
                    500,
                    300,
                )
            )
        for listener in listeners:
            trust = lookup(state["trust"], "agent", "target", listener, candidate)
            gain = config["campaign_gain"] * (1000 + trust) // 1000
            before = lookup(state["support"], "voter", "candidate", listener, candidate)
            after = min(1000, before + gain)
            store(state["support"], "voter", "candidate", listener, candidate, after)
            store(
                state["trust"],
                "agent",
                "target",
                listener,
                candidate,
                clamp(trust + CAMPAIGN_TRUST, -1000, 1000),
            )
            gains.append({"agent": listener, "before": before, "after": after})
            memory_id = f"{event_id}_{listener}"
            effects.append(
                memory(
                    memory_id,
                    listener,
                    "social",
                    f"{candidate} asked for my vote for {office}; "
                    f"my support is {after}/1000.",
                    event_id,
                    400,
                    200,
                )
            )
            effects.append(
                {
                    "type": "belief",
                    "agent": listener,
                    "subject": candidate,
                    "predicate": f"fit_for_{office}",
                    "value": "yes" if after >= 500 else "no",
                    "confidence": after if after >= 500 else 1000 - after,
                    "evidence_memory_id": memory_id,
                }
            )
            effects.append(
                relationship(listener, candidate, CAMPAIGN_TRUST, 10, memory_id)
            )
        derived = {
            "id": f"{event_id}_reach",
            "kind": "civics.reach",
            "tick": ctx.tick,
            "campaign": event_id,
            "candidate": candidate,
            "gains": gains,
            "visible_to": sorted({candidate, *listeners}),
        }
        return Outcome(state, [derived], effects)

    def election(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        event_id = str(event["id"])
        office = config["office"]
        candidates = [
            item for item in state["candidates"] if ctx.is_active(item["agent"])
        ]
        names = [item["agent"] for item in candidates]
        voters = sorted(item.agent_id for item in ctx.agents if item.active)
        tally = {name: 0 for name in names}
        choices: dict[str, str | None] = {}
        abstained = 0
        for voter in voters:
            choice: str | None = None
            if voter in tally:
                choice = voter
            elif names:
                scores = [
                    (
                        name,
                        lookup(state["support"], "voter", "candidate", voter, name)
                        + lookup(state["trust"], "agent", "target", voter, name)
                        * config["trust_weight"]
                        // 1000,
                    )
                    for name in names
                ]
                best = max(score for _, score in scores)
                if best >= config["turnout_min"]:
                    tied = [name for name, score in scores if score == best]
                    choice = tied[0]
                    if len(tied) > 1:
                        choice = tied[ctx.draw(f"civics:{event_id}:{voter}", len(tied))]
            choices[voter] = choice
            if choice is None:
                abstained += 1
            else:
                tally[choice] += 1
        winner: str | None = None
        tie_break = False
        top = max(tally.values(), default=0)
        if top > 0:
            leaders = [name for name in names if tally[name] == top]
            winner = leaders[0]
            if len(leaders) > 1:
                tie_break = True
                winner = leaders[ctx.draw(f"civics:{event_id}:tie", len(leaders))]
        enacted: dict[str, Any] | None = None
        if winner is not None:
            state["holder"] = winner
            platform = next(item for item in candidates if item["agent"] == winner)
            if platform["rule"] is not None:
                rule = str(platform["rule"])
                value = int(platform["value"])
                previous = int(state["rules"][rule])
                state["rules"][rule] = value
                state["laws"].append(
                    {
                        "id": f"{event_id}_platform",
                        "tick": ctx.tick,
                        "proposer": winner,
                        "rule": rule,
                        "value": value,
                        "previous": previous,
                        "passed": True,
                    }
                )
                enacted = {"rule": rule, "value": value, "previous": previous}
        tally_list = [{"candidate": name, "votes": tally[name]} for name in names]
        state["elections"].append(
            {
                "id": event_id,
                "tick": ctx.tick,
                "winner": winner,
                "tally": tally_list,
                "abstained": abstained,
                "tie_break": tie_break,
            }
        )
        state["candidates"] = []
        outcome = f"{winner} won." if winner is not None else "nobody was elected."
        effects: list[dict[str, Any]] = []
        for voter in perceivers(event, ctx):
            choice = choices.get(voter)
            if choice is None:
                text = f"I did not vote for {office}; {outcome}"
            else:
                text = f"I voted for {choice} for {office}; {outcome}"
            memory_id = f"{event_id}_{voter}"
            effects.append(
                memory(memory_id, voter, "episodic", text, event_id, 600, 300)
            )
            if winner is None:
                continue
            if voter == winner:
                effects.append(
                    {
                        "type": "emotion",
                        "agent": voter,
                        "appraisal": "gift",
                        "intensity": 400,
                        "source_memory_id": memory_id,
                    }
                )
            elif choice == winner:
                effects.append(relationship(voter, winner, 10, 20, memory_id))
        derived = {
            "id": f"{event_id}_result",
            "kind": "civics.result",
            "tick": ctx.tick,
            "election": event_id,
            "office": office,
            "winner": winner,
            "tally": tally_list,
            "abstained": abstained,
            "tie_break": tie_break,
            "enacted": enacted,
            "visible_to": voters,
        }
        return Outcome(state, [derived], effects)

    def law(
        self, state: dict[str, Any], event: dict[str, Any], ctx: Context
    ) -> Outcome:
        event_id = str(event["id"])
        proposer = str(event["proposer"])
        rule = str(event["rule"])
        value = int(event["value"])
        previous = int(state["rules"][rule])
        passed = ctx.is_active(proposer) and state["holder"] == proposer
        if passed:
            state["rules"][rule] = value
        state["laws"].append(
            {
                "id": event_id,
                "tick": ctx.tick,
                "proposer": proposer,
                "rule": rule,
                "value": value,
                "previous": previous,
                "passed": passed,
            }
        )
        verdict = "passed" if passed else "failed"
        effects = [
            memory(
                f"{event_id}_{agent}",
                agent,
                "social",
                f"{proposer} proposed {rule} = {value} (was {previous}); it {verdict}.",
                event_id,
                400,
                200,
            )
            for agent in perceivers(event, ctx)
        ]
        derived = {
            "id": f"{event_id}_result",
            "kind": "civics.law_result",
            "tick": ctx.tick,
            "law": event_id,
            "proposer": proposer,
            "rule": rule,
            "value": value,
            "previous": previous,
            "passed": passed,
        }
        return Outcome(state, [derived], effects)

    def offense(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        agent = str(event["agent"])
        if not ctx.is_active(agent):
            return Outcome(state)
        event_id = str(event["id"])
        state["offenses"] += 1
        fine = int(state["rules"]["fine"])
        treasury = config["treasury"]
        charged = fine > 0 and agent != treasury
        effects: list[dict[str, Any]] = []
        if charged:
            effects.append(
                {
                    "type": "transfer",
                    "from": agent,
                    "to": treasury,
                    "amount": fine,
                    "up_to": True,
                    "event_id": f"{event_id}_fine",
                }
            )
        own = f"{event_id}_{agent}"
        effects.append(
            memory(
                own,
                agent,
                "episodic",
                f"I broke a rule and was fined {fine}."
                if charged
                else "I broke a rule; no fine applies.",
                event_id,
                500,
                400,
            )
        )
        holder = state["holder"]
        if charged and holder is not None and holder != agent:
            effects.append(relationship(agent, holder, -40, -20, own))
        for other in perceivers(event, ctx):
            if other != agent:
                effects.append(
                    memory(
                        f"{event_id}_{other}",
                        other,
                        "social",
                        f"{agent} broke a rule (fine {fine if charged else 0}).",
                        event_id,
                        300,
                        100,
                    )
                )
        return Outcome(state, [], effects)

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        rate = int(next_state["rules"]["tax_rate"])
        treasury = config["treasury"]
        if (
            rate <= 0
            or ctx.tick <= 0
            or ctx.tick % config["tax_every"] != 0
            or not ctx.is_active(treasury)
        ):
            return Outcome(next_state)
        levied: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []
        for item in ctx.agents:
            if not item.active or item.agent_id == treasury or item.balance <= 0:
                continue
            amount = min(item.balance * rate // 1000, MAX_AMOUNT)
            if amount < 1:
                continue
            effects.append(
                {
                    "type": "transfer",
                    "from": item.agent_id,
                    "to": treasury,
                    "amount": amount,
                    "up_to": True,
                    "event_id": f"civics_tax_{ctx.tick}_{len(levied)}",
                }
            )
            levied.append({"agent": item.agent_id, "amount": amount})
        if not levied:
            return Outcome(next_state)
        next_state["levies"] += 1
        derived = {
            "id": f"civics_tax_{ctx.tick}",
            "kind": "civics.tax",
            "tick": ctx.tick,
            "rate": rate,
            "treasury": treasury,
            "levied": levied,
            "visible_to": sorted({treasury, *(item["agent"] for item in levied)}),
        }
        return Outcome(next_state, [derived], effects)


def rule_value(event: dict[str, Any]) -> None:
    rule = event.get("rule")
    if rule not in RULES:
        raise SubsystemError("unknown rule")
    minimum, maximum = RULES[rule]
    bounded(event.get("value"), minimum, maximum)


SUBSYSTEM = Civics()
