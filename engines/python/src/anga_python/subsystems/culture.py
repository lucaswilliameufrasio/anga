"""Culture: invented faiths, traditions and gatherings with adoption by contact.

Integer-only. Every resident has an optional faith with a devotion
(``0..1000``), a tolerance (``0..1000``) and an exposure score per foreign
faith. A gathering of a tradition, hosted by a member of its faith, renews
the devotion of members; a tolerant guest (``tolerance >= open_at``) gains
exposure in proportion to the host's devotion and adopts the faith once the
exposure reaches ``adopt_at`` plus their current devotion; an intolerant guest
feels out of place. Contact raises tolerance either way (half for intolerant
guests). Unattended devotion fades every ``fade_every`` idle ticks and a
resident whose devotion reaches zero lapses. Faiths and traditions are
declared by the scenario (invented names). Mirrors
``engines/rust/src/subsystems/culture.rs``; see ``docs/society-culture.md``.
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
    "base_tolerance": (500, 0, 1000),
    "open_at": (500, 0, 1000),
    "reinforce": (80, 0, 1000),
    "exposure_gain": (200, 0, 1000),
    "adopt_at": (400, 1, 10_000),
    "initial_devotion": (300, 1, 1000),
    "tolerance_gain": (50, 0, 1000),
    "fade_every": (8, 1, 10_000),
    "fade_amount": (30, 0, 1000),
}
MAX_FAITHS = 8
MAX_TRADITIONS = 16
MAX_ITEMS = 1024
MAX_ATTENDEES = 16
NO_FAITH = "none"


def short_id(value: Any) -> bool:
    return valid_id(value) and len(value) <= 64


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    residents = []
    for item in state["residents"]:
        record = dict(item)
        record["exposure"] = [dict(entry) for entry in item["exposure"]]
        residents.append(record)
    return {
        "residents": residents,
        "gatherings": int(state["gatherings"]),
        "adoptions": [dict(item) for item in state["adoptions"]],
        "lapses": [dict(item) for item in state["lapses"]],
    }


def resident(state: dict[str, Any], agent: str) -> dict[str, Any]:
    for item in state["residents"]:
        if item["agent"] == agent:
            return item
    raise SubsystemError("unknown resident")


def exposure(record: dict[str, Any], faith: str) -> int:
    for entry in record["exposure"]:
        if entry["faith"] == faith:
            return int(entry["value"])
    return 0


def set_exposure(record: dict[str, Any], faith: str, value: int) -> None:
    record["exposure"] = [e for e in record["exposure"] if e["faith"] != faith]
    if value > 0:
        record["exposure"].append({"faith": faith, "value": value})
        record["exposure"].sort(key=lambda entry: entry["faith"])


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


def faith_belief(agent: str, faith: str, evidence: str) -> dict[str, Any]:
    return {
        "type": "belief",
        "agent": agent,
        "subject": agent,
        "predicate": "faith",
        "value": faith,
        "confidence": 1000,
        "evidence_memory_id": evidence,
    }


def tradition_faith(config: dict[str, Any], tradition: Any) -> str | None:
    for item in config["traditions"]:
        if item["id"] == tradition:
            return str(item["faith"])
    return None


def entries(raw: Any, maximum: int) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > maximum:
        raise SubsystemError("expected a list")
    return [require_object(item) for item in raw]


class Culture(Subsystem):
    name = "culture"
    event_kinds = ("gathering",)

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(raw, {"faiths", "traditions", "members", "tolerance", *DEFAULTS})
        faiths_raw = raw.get("faiths")
        if not isinstance(faiths_raw, list) or not faiths_raw:
            raise SubsystemError("faiths must be a non-empty list")
        if len(faiths_raw) > MAX_FAITHS:
            raise SubsystemError("too many faiths")
        faiths: list[str] = []
        for faith in faiths_raw:
            if not short_id(faith) or faith == NO_FAITH or faith in faiths:
                raise SubsystemError("invalid faith")
            faiths.append(faith)
        traditions: list[dict[str, Any]] = []
        traditions_raw = entries(raw.get("traditions"), MAX_TRADITIONS)
        if not traditions_raw:
            raise SubsystemError("traditions must be a non-empty list")
        for item in traditions_raw:
            only_keys(item, {"id", "faith"})
            tradition = item.get("id")
            if (
                not short_id(tradition)
                or item.get("faith") not in faiths
                or any(t["id"] == tradition for t in traditions)
            ):
                raise SubsystemError("invalid tradition")
            traditions.append({"id": tradition, "faith": item["faith"]})
        members: list[dict[str, Any]] = []
        for item in entries(raw.get("members", []), MAX_ITEMS):
            only_keys(item, {"agent", "faith", "devotion"})
            agent = item.get("agent")
            if (
                not info.known(agent)
                or item.get("faith") not in faiths
                or any(m["agent"] == agent for m in members)
            ):
                raise SubsystemError("invalid member")
            members.append(
                {
                    "agent": agent,
                    "faith": item["faith"],
                    "devotion": bounded(item.get("devotion"), 1, 1000),
                }
            )
        tolerance: list[dict[str, Any]] = []
        for item in entries(raw.get("tolerance", []), MAX_ITEMS):
            only_keys(item, {"agent", "value"})
            agent = item.get("agent")
            if not info.known(agent) or any(t["agent"] == agent for t in tolerance):
                raise SubsystemError("invalid tolerance")
            tolerance.append(
                {"agent": agent, "value": bounded(item.get("value"), 0, 1000)}
            )
        normalized: dict[str, Any] = {
            "faiths": sorted(faiths),
            "traditions": sorted(traditions, key=lambda t: t["id"]),
            "members": sorted(members, key=lambda m: m["agent"]),
            "tolerance": sorted(tolerance, key=lambda t: t["agent"]),
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        members = {item["agent"]: item for item in config["members"]}
        tolerance = {item["agent"]: item["value"] for item in config["tolerance"]}
        residents = []
        for agent in sorted(info.agents):
            member = members.get(agent)
            residents.append(
                {
                    "agent": agent,
                    "faith": member["faith"] if member else None,
                    "devotion": member["devotion"] if member else 0,
                    "tolerance": tolerance.get(agent, config["base_tolerance"]),
                    "last_tick": 0,
                    "exposure": [],
                }
            )
        return {"residents": residents, "gatherings": 0, "adoptions": [], "lapses": []}

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        if kind != "gathering":
            raise SubsystemError("unknown event kind")
        host = event.get("host")
        if not info.known(host):
            raise SubsystemError("unknown host")
        if tradition_faith(config, event.get("tradition")) is None:
            raise SubsystemError("unknown tradition")
        attendees = event.get("attendees")
        if (
            not isinstance(attendees, list)
            or not attendees
            or len(attendees) > MAX_ATTENDEES
            or len(set(map(str, attendees))) != len(attendees)
            or any(not info.known(item) or item == host for item in attendees)
        ):
            raise SubsystemError("invalid attendees")
        visible = event.get("visible_to")
        involved = [host, *attendees]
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
        if kind != "gathering":
            raise SubsystemError("unknown event kind")
        next_state = copy_state(state)
        event_id = str(event["id"])
        host = str(event["host"])
        tradition = str(event["tradition"])
        faith = tradition_faith(config, tradition)
        if faith is None:
            raise SubsystemError("unknown tradition")
        visible = event.get("visible_to")
        attending = sorted(
            str(item)
            for item in event["attendees"]
            if ctx.is_active(str(item))
            and (not isinstance(visible, list) or item in visible)
        )
        host_record = resident(next_state, host)
        derived: dict[str, Any] = {
            "id": f"{event_id}_attendance",
            "kind": "culture.attendance",
            "tick": ctx.tick,
            "gathering": event_id,
            "tradition": tradition,
            "faith": faith,
            "host": host,
            "cancelled": True,
            "outcomes": [],
            "visible_to": sorted({host, *attending}),
        }
        if not ctx.is_active(host) or host_record["faith"] != faith:
            return Outcome(next_state, [derived], [])
        host_devotion = int(host_record["devotion"])
        host_record["devotion"] = min(1000, host_devotion + config["reinforce"])
        host_record["last_tick"] = ctx.tick
        next_state["gatherings"] += 1
        company = f" with {', '.join(attending)}." if attending else " alone."
        effects = [
            memory(
                f"{event_id}_{host}",
                host,
                "episodic",
                f"I hosted the {tradition} of the {faith}{company}",
                event_id,
                500,
                300,
            )
        ]
        outcomes: list[dict[str, Any]] = []
        for agent in attending:
            record = resident(next_state, agent)
            memory_id = f"{event_id}_{agent}"
            if record["faith"] == faith:
                record["devotion"] = min(
                    1000, int(record["devotion"]) + config["reinforce"]
                )
                record["last_tick"] = ctx.tick
                outcome = "renewed"
                effects.append(
                    memory(
                        memory_id,
                        agent,
                        "episodic",
                        f"I joined the {tradition} of the {faith} with {host}.",
                        event_id,
                        500,
                        300,
                    )
                )
                effects.append(relationship(agent, host, 20, 40, memory_id))
            elif int(record["tolerance"]) >= config["open_at"]:
                record["tolerance"] = min(
                    1000, int(record["tolerance"]) + config["tolerance_gain"]
                )
                previous = record["faith"]
                gained = (
                    exposure(record, faith)
                    + config["exposure_gain"] * host_devotion // 1000
                )
                needed = config["adopt_at"] + (
                    int(record["devotion"]) if previous is not None else 0
                )
                if gained >= needed:
                    record["faith"] = faith
                    record["devotion"] = config["initial_devotion"]
                    record["last_tick"] = ctx.tick
                    set_exposure(record, faith, 0)
                    next_state["adoptions"].append(
                        {
                            "agent": agent,
                            "faith": faith,
                            "previous": previous,
                            "tick": ctx.tick,
                        }
                    )
                    outcome = "adopted" if previous is None else "converted"
                    leaving = (
                        f", leaving the {previous}." if previous is not None else "."
                    )
                    effects.append(
                        memory(
                            memory_id,
                            agent,
                            "reflective",
                            f"After the {tradition} I took up the {faith}{leaving}",
                            event_id,
                            800,
                            500,
                        )
                    )
                    effects.append(faith_belief(agent, faith, memory_id))
                    effects.append(relationship(agent, host, 30, 50, memory_id))
                else:
                    set_exposure(record, faith, gained)
                    outcome = "welcomed"
                    effects.append(
                        memory(
                            memory_id,
                            agent,
                            "episodic",
                            f"{host} welcomed me to the {tradition} of the {faith}.",
                            event_id,
                            400,
                            300,
                        )
                    )
                    effects.append(relationship(agent, host, 10, 30, memory_id))
            else:
                record["tolerance"] = min(
                    1000, int(record["tolerance"]) + config["tolerance_gain"] // 2
                )
                outcome = "uneasy"
                effects.append(
                    memory(
                        memory_id,
                        agent,
                        "episodic",
                        f"I felt out of place at the {tradition} of the {faith}.",
                        event_id,
                        400,
                        500,
                    )
                )
                effects.append(relationship(agent, host, -10, -30, memory_id))
                effects.append(
                    {
                        "type": "emotion",
                        "agent": agent,
                        "appraisal": "insult",
                        "intensity": 200,
                        "source_memory_id": memory_id,
                    }
                )
            outcomes.append(
                {
                    "agent": agent,
                    "outcome": outcome,
                    "faith": record["faith"],
                    "devotion": int(record["devotion"]),
                    "tolerance": int(record["tolerance"]),
                }
            )
        derived["cancelled"] = False
        derived["outcomes"] = outcomes
        return Outcome(next_state, [derived], effects)

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        if config["fade_amount"] <= 0:
            return Outcome(next_state)
        changes: list[dict[str, Any]] = []
        lapsed: list[tuple[str, str]] = []
        for record in next_state["residents"]:
            if (
                record["faith"] is None
                or int(record["devotion"]) <= 0
                or not ctx.is_active(record["agent"])
            ):
                continue
            idle = ctx.tick - int(record["last_tick"])
            if idle <= 0 or idle % config["fade_every"] != 0:
                continue
            before = int(record["devotion"])
            record["devotion"] = max(0, before - config["fade_amount"])
            faith = str(record["faith"])
            changes.append(
                {
                    "agent": record["agent"],
                    "faith": faith,
                    "before": before,
                    "after": record["devotion"],
                }
            )
            if record["devotion"] == 0:
                record["faith"] = None
                next_state["lapses"].append(
                    {"agent": record["agent"], "faith": faith, "tick": ctx.tick}
                )
                lapsed.append((str(record["agent"]), faith))
        if not changes:
            return Outcome(next_state)
        event_id = f"culture_faded_{ctx.tick}"
        derived = {
            "id": event_id,
            "kind": "culture.faded",
            "tick": ctx.tick,
            "changes": changes,
            "visible_to": sorted({item["agent"] for item in changes}),
        }
        effects: list[dict[str, Any]] = []
        for agent, faith in lapsed:
            text = f"My devotion to the {faith} faded away."
            memory_id = f"{event_id}_{agent}"
            effects.append(
                {
                    "type": "perception",
                    "agent": agent,
                    "event_id": event_id,
                    "source": "direct",
                    "speaker": None,
                    "text": text,
                }
            )
            effects.append(
                memory(memory_id, agent, "reflective", text, event_id, 600, 400)
            )
            effects.append(faith_belief(agent, NO_FAITH, memory_id))
        return Outcome(next_state, [derived], effects)


SUBSYSTEM = Culture()
