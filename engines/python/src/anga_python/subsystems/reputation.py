"""Reputation: claims, lies and rumors that spread with provenance.

Integer-only. Every resident holds at most one belief per (subject,
predicate), either ``direct`` (they witnessed it) or ``reported`` (hearsay,
with who told them, the origin, the claim and the number of hops). Telling
something you did not see is a lie. Listeners weigh a claim by the teller's
credibility (and a decay per hop for hearsay); hearsay never replaces a direct
belief, a teller contradicted by a witness loses credibility, and a witness
correction replaces hearsay. Every ``gossip_every`` ticks believers retell
claims to their contacts (seeded chance, optional distortion). Standing per
resident is derived from what others believe about them. Mirrors
``engines/rust/src/subsystems/reputation.rs``; see
``docs/society-reputation.md``.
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
    "base_credibility": (600, 0, 1000),
    "direct_confidence": (900, 1, 1000),
    "gossip_every": (2, 1, 10_000),
    "gossip_chance": (700, 0, 1000),
    "distortion": (200, 0, 1000),
    "believe_threshold": (300, 0, 1000),
    "hop_decay": (150, 0, 1000),
    "penalty": (200, 0, 1000),
}
MAX_CLAIMS = 32
MAX_ITEMS = 1024
MAX_PEOPLE = 16
DISMISS_TRUST = -100
MISLED_TRUST = -60


def short_id(value: Any) -> bool:
    return valid_id(value) and len(value) <= 64


def clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    beliefs = []
    for item in state["beliefs"]:
        record = dict(item)
        record["told"] = list(item["told"])
        beliefs.append(record)
    return {
        "beliefs": beliefs,
        "credibility": [dict(item) for item in state["credibility"]],
        "standing": [dict(item) for item in state["standing"]],
        "claims": [dict(item) for item in state["claims"]],
        "lies": int(state["lies"]),
        "corrections": int(state["corrections"]),
        "dismissals": int(state["dismissals"]),
    }


def find(
    state: dict[str, Any], agent: str, subject: str, predicate: str
) -> dict[str, Any] | None:
    for item in state["beliefs"]:
        if (
            item["agent"] == agent
            and item["subject"] == subject
            and item["predicate"] == predicate
        ):
            return item
    return None


def put(state: dict[str, Any], record: dict[str, Any]) -> None:
    state["beliefs"] = [
        item
        for item in state["beliefs"]
        if (item["agent"], item["subject"], item["predicate"])
        != (record["agent"], record["subject"], record["predicate"])
    ]
    state["beliefs"].append(record)
    state["beliefs"].sort(
        key=lambda item: (item["agent"], item["subject"], item["predicate"])
    )


def credibility(state: dict[str, Any], agent: str) -> int:
    for item in state["credibility"]:
        if item["agent"] == agent:
            return int(item["value"])
    return 0


def lower_credibility(state: dict[str, Any], agent: str | None, amount: int) -> None:
    for item in state["credibility"]:
        if item["agent"] == agent:
            item["value"] = max(0, int(item["value"]) - amount)


def impact(config: dict[str, Any], predicate: str, value: str) -> int:
    for item in config["claims"]:
        if item["predicate"] == predicate and item["value"] == value:
            return int(item["impact"])
    return 0


def weight(config: dict[str, Any], record: dict[str, Any] | None) -> int:
    if record is None:
        return 0
    return (
        impact(config, record["predicate"], record["value"])
        * int(record["confidence"])
        // 1000
    )


def restand(state: dict[str, Any], config: dict[str, Any]) -> None:
    others = max(1, len(state["credibility"]) - 1)
    for item in state["standing"]:
        total = sum(
            weight(config, record)
            for record in state["beliefs"]
            if record["subject"] == item["agent"] and record["agent"] != item["agent"]
        )
        item["value"] = clamp(500 + total // others, 0, 1000)


def neighbours(config: dict[str, Any], agent: str) -> list[str]:
    found: set[str] = set()
    for item in config["contacts"]:
        if item["agent"] == agent:
            found.add(item["target"])
        elif item["target"] == agent:
            found.add(item["agent"])
    return sorted(found)


def active_in(event: dict[str, Any], ctx: Context, people: list[str]) -> list[str]:
    visible = event.get("visible_to")
    return sorted(
        person
        for person in set(people)
        if ctx.is_active(person)
        and (not isinstance(visible, list) or person in visible)
    )


def memory(
    memory_id: str,
    agent: str,
    kind: str,
    text: str,
    source: str,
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
        "source": source,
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
        "trust": clamp(trust, -1000, 1000),
        "affection": clamp(affection, -1000, 1000),
        "attraction": 0,
        "evidence_memory_id": evidence,
    }


def belief(
    agent: str, subject: str, predicate: str, value: str, confidence: int, evidence: str
) -> dict[str, Any]:
    return {
        "type": "belief",
        "agent": agent,
        "subject": subject,
        "predicate": predicate,
        "value": value,
        "confidence": confidence,
        "evidence_memory_id": evidence,
    }


def people(raw: Any, info: ScenarioInfo, exclude: Any = None) -> list[str]:
    if (
        not isinstance(raw, list)
        or not raw
        or len(raw) > MAX_PEOPLE
        or len(set(map(str, raw))) != len(raw)
        or any(not info.known(item) or item == exclude for item in raw)
    ):
        raise SubsystemError("invalid residents")
    return [str(item) for item in raw]


def known_claim(config: dict[str, Any], predicate: Any, value: Any) -> bool:
    return any(
        item["predicate"] == predicate and item["value"] == value
        for item in config["claims"]
    )


class Reputation(Subsystem):
    name = "reputation"
    event_kinds = ("tell", "witness")

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(raw, {"claims", "credibility", "contacts", *DEFAULTS})
        claims_raw = raw.get("claims")
        if (
            not isinstance(claims_raw, list)
            or not claims_raw
            or len(claims_raw) > MAX_CLAIMS
        ):
            raise SubsystemError("claims must be a non-empty list")
        claims: list[dict[str, Any]] = []
        for item in claims_raw:
            item = require_object(item)
            only_keys(item, {"predicate", "value", "impact"})
            predicate = item.get("predicate")
            value = item.get("value")
            if not short_id(predicate) or not short_id(value):
                raise SubsystemError("invalid claim")
            if any(c["predicate"] == predicate and c["value"] == value for c in claims):
                raise SubsystemError("duplicate claim")
            claims.append(
                {
                    "predicate": predicate,
                    "value": value,
                    "impact": bounded(item.get("impact"), -500, 500),
                }
            )
        cred_raw = raw.get("credibility", [])
        if not isinstance(cred_raw, list) or len(cred_raw) > MAX_ITEMS:
            raise SubsystemError("credibility must be a list")
        cred: list[dict[str, Any]] = []
        for item in cred_raw:
            item = require_object(item)
            only_keys(item, {"agent", "value"})
            agent = item.get("agent")
            if not info.known(agent) or any(c["agent"] == agent for c in cred):
                raise SubsystemError("invalid credibility agent")
            cred.append({"agent": agent, "value": bounded(item.get("value"), 0, 1000)})
        contacts_raw = raw.get("contacts", [])
        if not isinstance(contacts_raw, list) or len(contacts_raw) > MAX_ITEMS:
            raise SubsystemError("contacts must be a list")
        contacts: list[dict[str, Any]] = []
        for item in contacts_raw:
            item = require_object(item)
            only_keys(item, {"agent", "target"})
            a = item.get("agent")
            b = item.get("target")
            if not info.known(a) or not info.known(b) or a == b:
                raise SubsystemError("invalid contact")
            assert isinstance(a, str) and isinstance(b, str)
            pair = {"agent": min(a, b), "target": max(a, b)}
            if pair in contacts:
                raise SubsystemError("duplicate contact")
            contacts.append(pair)
        normalized: dict[str, Any] = {
            "claims": sorted(claims, key=lambda c: (c["predicate"], c["value"])),
            "credibility": sorted(cred, key=lambda c: c["agent"]),
            "contacts": sorted(contacts, key=lambda c: (c["agent"], c["target"])),
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        declared = {item["agent"]: item["value"] for item in config["credibility"]}
        return {
            "beliefs": [],
            "credibility": [
                {
                    "agent": agent,
                    "value": declared.get(agent, config["base_credibility"]),
                }
                for agent in sorted(info.agents)
            ],
            "standing": [
                {"agent": agent, "value": 500} for agent in sorted(info.agents)
            ],
            "claims": [],
            "lies": 0,
            "corrections": 0,
            "dismissals": 0,
        }

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        if not info.known(event.get("subject")):
            raise SubsystemError("unknown subject")
        predicate = event.get("predicate")
        if not known_claim(config, predicate, event.get("value")):
            raise SubsystemError("unknown claim")
        if kind == "witness":
            involved = people(event.get("witnesses"), info)
        elif kind == "tell":
            speaker = event.get("speaker")
            if not info.known(speaker):
                raise SubsystemError("unknown speaker")
            involved = [str(speaker), *people(event.get("listeners"), info, speaker)]
            if "distorted_value" in event:
                distorted = event["distorted_value"]
                if distorted == event.get("value") or not known_claim(
                    config, predicate, distorted
                ):
                    raise SubsystemError("invalid distortion")
        else:
            raise SubsystemError("unknown event kind")
        visible = event.get("visible_to")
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
        if kind == "witness":
            outcome = self.witness(next_state, config, event, ctx)
        elif kind == "tell":
            outcome = self.tell(next_state, config, event, ctx)
        else:
            raise SubsystemError("unknown event kind")
        restand(next_state, config)
        return outcome

    def witness(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        event_id = str(event["id"])
        subject = str(event["subject"])
        predicate = str(event["predicate"])
        value = str(event["value"])
        seen = active_in(event, ctx, [str(item) for item in event["witnesses"]])
        effects: list[dict[str, Any]] = []
        for agent in seen:
            old = find(state, agent, subject, predicate)
            record = {
                "agent": agent,
                "subject": subject,
                "predicate": predicate,
                "value": value,
                "confidence": config["direct_confidence"],
                "source": "direct",
                "heard_from": None,
                "origin": None,
                "claim": None,
                "hops": 0,
                "tick": ctx.tick,
                "told": [],
            }
            put(state, record)
            memory_id = f"{event_id}_{agent}"
            effects.append(
                memory(
                    memory_id,
                    agent,
                    "episodic",
                    f"I saw for myself that {subject} {predicate} {value}.",
                    "direct",
                    event_id,
                    700,
                    300,
                )
            )
            effects.append(
                belief(
                    agent,
                    subject,
                    predicate,
                    value,
                    config["direct_confidence"],
                    memory_id,
                )
            )
            delta = weight(config, record) - weight(config, old)
            if agent != subject and delta != 0:
                effects.append(
                    relationship(agent, subject, delta, delta // 2, memory_id)
                )
            if (
                old is not None
                and old["source"] == "reported"
                and old["value"] != value
            ):
                state["corrections"] += 1
                lower_credibility(state, old["origin"], config["penalty"])
                if old["heard_from"] not in (None, agent):
                    effects.append(
                        relationship(
                            agent, old["heard_from"], MISLED_TRUST, 0, memory_id
                        )
                    )
        derived = {
            "id": f"{event_id}_seen",
            "kind": "reputation.witnessed",
            "tick": ctx.tick,
            "subject": subject,
            "predicate": predicate,
            "value": value,
            "witnesses": seen,
            "visible_to": seen,
        }
        return Outcome(state, [derived] if seen else [], effects)

    def tell(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        speaker = str(event["speaker"])
        if not ctx.is_active(speaker):
            return Outcome(state)
        event_id = str(event["id"])
        subject = str(event["subject"])
        predicate = str(event["predicate"])
        value = str(event["value"])
        own = find(state, speaker, subject, predicate)
        lie = own is None or own["value"] != value
        witness = own is not None and not lie and own["source"] == "direct"
        cred = credibility(state, speaker)
        if own is None or lie or witness:
            told = (
                config["direct_confidence"] if own is None or lie else own["confidence"]
            )
            incoming = told * cred // 1000
            hops, origin, claim = 1, speaker, event_id
        else:
            incoming = (
                int(own["confidence"])
                * cred
                // 1000
                * (1000 - config["hop_decay"])
                // 1000
            )
            hops, origin, claim = int(own["hops"]) + 1, own["origin"], own["claim"]
        state["claims"].append(
            {
                "id": event_id,
                "tick": ctx.tick,
                "speaker": speaker,
                "subject": subject,
                "predicate": predicate,
                "value": value,
                "distorted": event.get("distorted_value"),
                "lie": lie,
            }
        )
        if lie:
            state["lies"] += 1
        listeners = [
            item
            for item in active_in(event, ctx, [str(x) for x in event["listeners"]])
            if item != speaker
        ]
        effects: list[dict[str, Any]] = []
        outcomes: list[dict[str, Any]] = []
        if listeners:
            names = ", ".join(listeners)
            if lie:
                text = (
                    f"I told {names} that {subject} {predicate} {value}, "
                    "though I never saw it."
                )
            else:
                text = f"I told {names} that {subject} {predicate} {value}."
            effects.append(
                memory(
                    f"{event_id}_{speaker}",
                    speaker,
                    "social",
                    text,
                    "direct",
                    event_id,
                    400,
                    500 if lie else 200,
                )
            )
        if own is not None:
            own["told"] = sorted(set(own["told"]) | set(listeners))
        for listener in listeners:
            result = self.hear(
                state,
                config,
                listener=listener,
                speaker=speaker,
                subject=subject,
                predicate=predicate,
                value=value,
                incoming=incoming,
                hops=hops,
                origin=origin,
                claim=claim,
                by_witness=witness,
                memory_id=f"{event_id}_{listener}",
                event_id=event_id,
                tick=ctx.tick,
                effects=effects,
            )
            outcomes.append(result)
        derived = {
            "id": f"{event_id}_heard",
            "kind": "reputation.heard",
            "tick": ctx.tick,
            "claim": event_id,
            "speaker": speaker,
            "subject": subject,
            "predicate": predicate,
            "value": value,
            "lie": lie,
            "outcomes": outcomes,
            "visible_to": sorted({speaker, *listeners}),
        }
        return Outcome(state, [derived], effects)

    def hear(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        *,
        listener: str,
        speaker: str,
        subject: str,
        predicate: str,
        value: str,
        incoming: int,
        hops: int,
        origin: str | None,
        claim: str | None,
        by_witness: bool,
        memory_id: str,
        event_id: str,
        tick: int,
        effects: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Apply one hearing; returns ``{agent, outcome, confidence}``."""
        current = find(state, listener, subject, predicate)
        claim_text = f"{subject} {predicate} {value}"
        record = {
            "agent": listener,
            "subject": subject,
            "predicate": predicate,
            "value": value,
            "confidence": incoming,
            "source": "reported",
            "heard_from": speaker,
            "origin": origin,
            "claim": claim,
            "hops": hops,
            "tick": tick,
            "told": [],
        }
        if listener == subject:
            outcome = "denied"
            text = f"{speaker} told me that {claim_text}; I know what I did."
        elif current is not None and current["source"] == "direct":
            if current["value"] == value:
                outcome = "confirmed"
                text = f"{speaker} told me that {claim_text}, as I saw myself."
            else:
                outcome = "dismissed"
                text = f"{speaker} told me that {claim_text}, but I saw otherwise."
        elif current is not None and current["value"] == value:
            outcome = "reinforced"
            text = f"{speaker} also told me that {claim_text}."
        elif current is not None:
            closer = hops < int(current["hops"]) or (
                hops == int(current["hops"]) and incoming > int(current["confidence"])
            )
            if closer and by_witness:
                outcome = "corrected"
                text = (
                    f"{speaker}, who saw it, told me that {claim_text}; I was misled."
                )
            elif closer:
                outcome = "replaced"
                text = f"{speaker} told me that {claim_text}; I now believe it."
            else:
                outcome = "doubted"
                text = f"{speaker} told me that {claim_text}; I do not believe it."
        elif incoming >= config["believe_threshold"]:
            outcome = "adopted"
            text = f"{speaker} told me that {claim_text}; I believe it."
        else:
            outcome = "doubted"
            text = f"{speaker} told me that {claim_text}; I do not believe it."
        effects.append(
            memory(memory_id, listener, "social", text, "reported", event_id, 500, 300)
        )
        adopted = outcome in ("adopted", "replaced", "corrected")
        if outcome == "reinforced":
            assert current is not None
            if incoming > int(current["confidence"]):
                record["told"] = list(current["told"])
                adopted = True
            else:
                record = current
        if adopted:
            put(state, record)
            effects.append(
                belief(listener, subject, predicate, value, incoming, memory_id)
            )
            delta = weight(config, record) - weight(config, current)
            if delta != 0:
                effects.append(
                    relationship(listener, subject, delta, delta // 2, memory_id)
                )
        if outcome == "corrected":
            assert current is not None
            state["corrections"] += 1
            lower_credibility(state, current["origin"], config["penalty"])
            if current["heard_from"] not in (None, speaker, listener):
                effects.append(
                    relationship(
                        listener, current["heard_from"], MISLED_TRUST, 0, memory_id
                    )
                )
        if outcome == "dismissed":
            state["dismissals"] += 1
            lower_credibility(state, speaker, config["penalty"])
            effects.append(relationship(listener, speaker, DISMISS_TRUST, 0, memory_id))
        if outcome == "denied":
            harm = impact(config, predicate, value)
            effects.append(relationship(listener, speaker, DISMISS_TRUST, 0, memory_id))
            if harm < 0:
                effects.append(
                    {
                        "type": "emotion",
                        "agent": listener,
                        "appraisal": "insult",
                        "intensity": min(1000, -harm * 2),
                        "source_memory_id": memory_id,
                    }
                )
        confidence = incoming if adopted else 0
        return {"agent": listener, "outcome": outcome, "confidence": confidence}

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        if ctx.tick <= 0 or ctx.tick % config["gossip_every"] != 0:
            return Outcome(next_state)
        tellers = [
            dict(item)
            for item in next_state["beliefs"]
            if item["source"] == "reported"
            and int(item["confidence"]) >= config["believe_threshold"]
            and ctx.is_active(item["agent"])
        ]
        events: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []
        for teller in tellers:
            speaker = teller["agent"]
            subject = teller["subject"]
            predicate = teller["predicate"]
            for listener in neighbours(config, speaker):
                live = find(next_state, speaker, subject, predicate)
                if (
                    live is None
                    or live["source"] != "reported"
                    or live["value"] != teller["value"]
                ):
                    break
                # Nobody retells a claim to the resident who started it.
                if (
                    not ctx.is_active(listener)
                    or listener in live["told"]
                    or listener == teller["origin"]
                ):
                    continue
                current = find(next_state, listener, subject, predicate)
                if current is not None and current["value"] == teller["value"]:
                    continue
                key = f"reputation:{speaker}:{listener}:{subject}:{predicate}"
                if not ctx.chance(key, config["gossip_chance"]):
                    continue
                value = teller["value"]
                distorted = False
                source_claim = next(
                    (c for c in next_state["claims"] if c["id"] == teller["claim"]),
                    None,
                )
                if (
                    source_claim is not None
                    and source_claim["distorted"] is not None
                    and value == source_claim["value"]
                    and ctx.chance(f"{key}:distort", config["distortion"])
                ):
                    value = source_claim["distorted"]
                    distorted = True
                incoming = (
                    int(teller["confidence"])
                    * credibility(next_state, speaker)
                    // 1000
                    * (1000 - config["hop_decay"])
                    // 1000
                )
                live["told"] = sorted({*live["told"], listener})
                event_id = f"reputation_gossip_{ctx.tick}_{len(events)}"
                effects.append(
                    {
                        "type": "perception",
                        "agent": listener,
                        "event_id": event_id,
                        "source": "reported",
                        "speaker": speaker,
                        "text": f"{speaker} told me that {subject} {predicate} {value}.",
                    }
                )
                result = self.hear(
                    next_state,
                    config,
                    listener=listener,
                    speaker=speaker,
                    subject=subject,
                    predicate=predicate,
                    value=value,
                    incoming=incoming,
                    hops=int(teller["hops"]) + 1,
                    origin=teller["origin"],
                    claim=teller["claim"],
                    by_witness=False,
                    memory_id=f"{event_id}_{listener}",
                    event_id=event_id,
                    tick=ctx.tick,
                    effects=effects,
                )
                events.append(
                    {
                        "id": event_id,
                        "kind": "reputation.gossip",
                        "tick": ctx.tick,
                        "speaker": speaker,
                        "listener": listener,
                        "subject": subject,
                        "predicate": predicate,
                        "value": value,
                        "distorted": distorted,
                        "claim": teller["claim"],
                        "outcome": result["outcome"],
                        "confidence": result["confidence"],
                        "visible_to": sorted({speaker, listener}),
                    }
                )
        restand(next_state, config)
        return Outcome(next_state, events, effects)


SUBSYSTEM = Reputation()
