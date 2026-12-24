"""Health: contagious illness with incubation, severity, recovery and immunity.

Integer-only. Residents who share a place (configured ``places`` and, in
world scenarios with ``proximity``, the same world place) may infect each
other every tick with probability ``contagion`` permille per infectious
contact. An exposed resident falls ill after ``incubation`` ticks with a
severity of 1..3, recovers after ``duration + (severity - 1) * duration // 2``
progress points (one per tick, plus ``rest_bonus`` while resting and
``care_bonus`` per care visit) and is then immune for ``immunity`` ticks
(0 = for life). A resting resident does not spread the illness; a sick
employee who rests (or is severely ill) is off work and keeps only
``sick_pay`` permille of the wage. Exposure is invisible: residents only
learn about an illness when they fall ill or see a place-mate fall ill.
Mirrors ``engines/rust/src/subsystems/health.rs``.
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
    "incubation": (2, 0, 100),
    "duration": (6, 1, 1000),
    "contagion": (150, 0, 1000),
    "immunity": (0, 0, 10_000),
    "rest_bonus": (1, 0, 10),
    "care_bonus": (2, 0, 100),
    "care_risk": (100, 0, 1000),
    "sick_pay": (0, 0, 1000),
}
MAX_PLACES = 64
MAX_MEMBERS = 64
MAX_FEE = 1_000_000


def needed(config: dict[str, Any], severity: int) -> int:
    duration = int(config["duration"])
    return duration + (severity - 1) * duration // 2


def copy_state(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "infections": int(state["infections"]),
        "recoveries": int(state["recoveries"]),
        "cases": [dict(case) for case in state["cases"]],
    }


def find_case(state: dict[str, Any], agent: str) -> dict[str, Any] | None:
    for case in state["cases"]:
        if case["agent"] == agent:
            return case
    return None


def susceptible(state: dict[str, Any], agent: str, tick: int) -> bool:
    case = find_case(state, agent)
    if case is None:
        return True
    return (
        case["status"] == "recovered"
        and case["immune_until"] is not None
        and int(case["immune_until"]) < tick
    )


def expose(
    state: dict[str, Any],
    config: dict[str, Any],
    ctx: Context,
    agent: str,
    severity: int,
    source: str | None,
    place: str | None,
) -> None:
    previous = find_case(state, agent)
    missed = int(previous["missed_work"]) if previous else 0
    state["cases"] = [case for case in state["cases"] if case["agent"] != agent]
    state["cases"].append(
        {
            "agent": agent,
            "status": "exposed",
            "severity": severity,
            "since": ctx.tick,
            "progress": 0,
            "needed": needed(config, severity),
            "source": source,
            "place": place,
            "resting_until": 0,
            "immune_until": None,
            "cared": 0,
            "missed_work": missed,
        }
    )
    state["cases"].sort(key=lambda case: case["agent"])
    state["infections"] = int(state["infections"]) + 1


def draw_severity(ctx: Context, agent: str) -> int:
    return 1 + ctx.draw(f"health:severity:{agent}", 3)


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


def perception(agent: str, event_id: str, text: str) -> dict[str, Any]:
    return {
        "type": "perception",
        "agent": agent,
        "event_id": event_id,
        "source": "direct",
        "speaker": None,
        "text": text,
    }


def groups(config: dict[str, Any], ctx: Context) -> list[tuple[str, list[str]]]:
    """Shared places (configured and, optionally, world places), sorted by ID."""
    result = [(place["id"], list(place["members"])) for place in config["places"]]
    if config["proximity"] and isinstance(ctx.world, dict):
        located: dict[str, list[str]] = {}
        for resident in ctx.world.get("residents", []):
            place_id = resident.get("place_id")
            if isinstance(place_id, str):
                located.setdefault(f"@{place_id}", []).append(str(resident["agent_id"]))
        result.extend((key, sorted(members)) for key, members in located.items())
    return sorted(result, key=lambda item: item[0])


def place_mates(
    places: list[tuple[str, list[str]]], agent: str, ctx: Context
) -> list[str]:
    mates: set[str] = set()
    for _, members in places:
        if agent in members:
            mates.update(item for item in members if item != agent)
    return sorted(item for item in mates if ctx.is_active(item))


class Health(Subsystem):
    name = "health"
    event_kinds = ("infect", "rest", "care")

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        only_keys(raw, {"places", "immune", "proximity", *DEFAULTS})
        places_raw = raw.get("places", [])
        if not isinstance(places_raw, list) or len(places_raw) > MAX_PLACES:
            raise SubsystemError("places must be a list")
        places: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in places_raw:
            item = require_object(item)
            only_keys(item, {"id", "members"})
            place_id = item.get("id")
            if not valid_id(place_id) or place_id.startswith("@") or place_id in seen:
                raise SubsystemError("invalid place id")
            seen.add(place_id)
            members = item.get("members")
            if (
                not isinstance(members, list)
                or not members
                or len(members) > MAX_MEMBERS
            ):
                raise SubsystemError("invalid members")
            unique: list[str] = []
            for member in members:
                if not info.known(member) or member in unique:
                    raise SubsystemError("invalid member")
                unique.append(member)
            places.append({"id": place_id, "members": sorted(unique)})
        immune_raw = raw.get("immune", [])
        if not isinstance(immune_raw, list):
            raise SubsystemError("immune must be a list")
        immune: list[str] = []
        for agent in immune_raw:
            if not info.known(agent) or agent in immune:
                raise SubsystemError("invalid immune resident")
            immune.append(agent)
        proximity = raw.get("proximity", True)
        if not isinstance(proximity, bool):
            raise SubsystemError("proximity must be a boolean")
        normalized: dict[str, Any] = {
            "places": sorted(places, key=lambda item: item["id"]),
            "immune": sorted(immune),
            "proximity": proximity,
        }
        for key, (default, minimum, maximum) in DEFAULTS.items():
            normalized[key] = bounded(raw.get(key, default), minimum, maximum)
        return normalized

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {
            "infections": 0,
            "recoveries": 0,
            "cases": [
                {
                    "agent": agent,
                    "status": "recovered",
                    "severity": 0,
                    "since": 0,
                    "progress": 0,
                    "needed": 0,
                    "source": None,
                    "place": None,
                    "resting_until": 0,
                    "immune_until": None,
                    "cared": 0,
                    "missed_work": 0,
                }
                for agent in config["immune"]
            ],
        }

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        visible = event.get("visible_to")
        if kind == "infect":
            if not info.known(event.get("agent")):
                raise SubsystemError("unknown agent")
            if "severity" in event:
                bounded(event["severity"], 1, 3)
            return
        if kind == "rest":
            agent = event.get("agent")
            if not info.known(agent):
                raise SubsystemError("unknown agent")
            until = bounded(event.get("until"), 1, info.last_tick)
            tick = event.get("tick")
            if not isinstance(tick, int) or until < tick:
                raise SubsystemError("rest must end at or after its tick")
            involved = [agent]
        elif kind == "care":
            caregiver = event.get("caregiver")
            patient = event.get("patient")
            if (
                not info.known(caregiver)
                or not info.known(patient)
                or caregiver == patient
            ):
                raise SubsystemError("invalid caregiver or patient")
            if "fee" in event:
                bounded(event["fee"], 0, MAX_FEE)
            involved = [caregiver, patient]
        else:
            raise SubsystemError("unknown event kind")
        # Memories cite the event, so the residents involved must perceive it.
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
        event_id = str(event["id"])
        if kind == "infect":
            agent = str(event["agent"])
            if ctx.is_active(agent) and susceptible(next_state, agent, ctx.tick):
                severity = event.get("severity")
                if severity is None:
                    severity = draw_severity(ctx, agent)
                expose(next_state, config, ctx, agent, int(severity), None, None)
            return Outcome(next_state)
        if kind == "rest":
            agent = str(event["agent"])
            if not ctx.is_active(agent):
                return Outcome(next_state)
            until = int(event["until"])
            case = find_case(next_state, agent)
            if case is not None:
                case["resting_until"] = until
            effect = memory(
                f"{event_id}_{agent}",
                agent,
                "episodic",
                f"I stayed home to rest until tick {until}.",
                event_id,
                400,
                200,
            )
            return Outcome(next_state, [], [effect])
        if kind == "care":
            return self.care(next_state, config, event, ctx)
        raise SubsystemError("unknown event kind")

    def care(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        event_id = str(event["id"])
        caregiver = str(event["caregiver"])
        patient = str(event["patient"])
        fee = int(event.get("fee", 0))
        if not ctx.is_active(caregiver) or not ctx.is_active(patient):
            return Outcome(state)
        case = find_case(state, patient)
        caregiver_memory = f"{event_id}_{caregiver}"
        patient_memory = f"{event_id}_{patient}"
        if case is None or case["status"] != "sick":
            effects = [
                memory(
                    caregiver_memory,
                    caregiver,
                    "episodic",
                    f"I visited {patient}, who was not ill.",
                    event_id,
                    300,
                    100,
                ),
                memory(
                    patient_memory,
                    patient,
                    "episodic",
                    f"{caregiver} came to check on me.",
                    event_id,
                    300,
                    200,
                ),
            ]
            return Outcome(state, [], effects)
        case["progress"] = int(case["progress"]) + int(config["care_bonus"])
        case["cared"] = int(case["cared"]) + 1
        caught = False
        if susceptible(state, caregiver, ctx.tick):
            caught = ctx.chance(
                f"health:care:{event_id}:{caregiver}", int(config["care_risk"])
            )
            if caught:
                expose(
                    state,
                    config,
                    ctx,
                    caregiver,
                    draw_severity(ctx, caregiver),
                    patient,
                    "care",
                )
        effects: list[dict[str, Any]] = [
            memory(
                caregiver_memory,
                caregiver,
                "episodic",
                f"I cared for {patient}, who is ill.",
                event_id,
                500,
                200,
            ),
            memory(
                patient_memory,
                patient,
                "episodic",
                f"{caregiver} cared for me while I was ill.",
                event_id,
                700,
                500,
            ),
            {
                "type": "relationship",
                "agent": patient,
                "target": caregiver,
                "trust": 80,
                "affection": 60,
                "attraction": 0,
                "evidence_memory_id": patient_memory,
            },
            {
                "type": "emotion",
                "agent": patient,
                "appraisal": "gift",
                "intensity": 400,
                "source_memory_id": patient_memory,
            },
        ]
        if fee > 0:
            effects.append(
                {
                    "type": "transfer",
                    "from": patient,
                    "to": caregiver,
                    "amount": fee,
                    "up_to": True,
                    "event_id": f"{event_id}_fee",
                }
            )
        derived = {
            "id": f"{event_id}_care",
            "kind": "health.cared",
            "tick": ctx.tick,
            "care_id": event_id,
            "caregiver": caregiver,
            "patient": patient,
            "progress": int(case["progress"]),
            "needed": int(case["needed"]),
            "caregiver_exposed": caught,
            "visible_to": sorted([caregiver, patient]),
        }
        return Outcome(state, [derived], effects)

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        next_state = copy_state(state)
        tick = ctx.tick
        infectious = {
            case["agent"]: case
            for case in next_state["cases"]
            if case["status"] == "sick" and ctx.is_active(case["agent"])
        }
        sick_at_start = {
            agent: (int(case["severity"]), int(case["resting_until"]) >= tick)
            for agent, case in infectious.items()
        }
        onsets: list[str] = []
        recovered: list[str] = []
        for case in next_state["cases"]:
            agent = case["agent"]
            if not ctx.is_active(agent):
                continue
            if case["status"] == "exposed":
                if tick - int(case["since"]) >= int(config["incubation"]):
                    case["status"] = "sick"
                    case["since"] = tick
                    onsets.append(agent)
            elif case["status"] == "sick":
                gain = 1
                if int(case["resting_until"]) >= tick:
                    gain += int(config["rest_bonus"])
                case["progress"] = int(case["progress"]) + gain
                if int(case["progress"]) >= int(case["needed"]):
                    case["status"] = "recovered"
                    case["since"] = tick
                    case["resting_until"] = 0
                    case["immune_until"] = (
                        None
                        if int(config["immunity"]) == 0
                        else tick + int(config["immunity"])
                    )
                    next_state["recoveries"] = int(next_state["recoveries"]) + 1
                    recovered.append(agent)
        places = groups(config, ctx)
        exposures: list[dict[str, Any]] = []
        exposed_now: set[str] = set()
        for place_id, members in places:
            for source in members:
                if (
                    source not in infectious
                    or source in recovered
                    or sick_at_start[source][1]
                ):
                    continue
                for target in members:
                    if (
                        target == source
                        or target in exposed_now
                        or not ctx.is_active(target)
                        or not susceptible(next_state, target, tick)
                    ):
                        continue
                    if not ctx.chance(
                        f"health:spread:{place_id}:{source}:{target}",
                        int(config["contagion"]),
                    ):
                        continue
                    expose(
                        next_state,
                        config,
                        ctx,
                        target,
                        draw_severity(ctx, target),
                        source,
                        place_id,
                    )
                    exposed_now.add(target)
                    exposures.append(
                        {"agent": target, "source": source, "place": place_id}
                    )
        events: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []
        if exposures:
            # Exposure is invisible: nobody perceives this evaluator record.
            events.append(
                {
                    "id": f"health_exposed_{tick}",
                    "kind": "health.exposed",
                    "tick": tick,
                    "exposures": exposures,
                    "visible_to": [],
                }
            )
        for agent in onsets:
            case = find_case(next_state, agent)
            assert case is not None
            severity = int(case["severity"])
            self.announce(
                events,
                effects,
                places,
                ctx,
                agent,
                f"health_ill_{agent}_{tick}",
                "health.ill",
                {"severity": severity},
                f"I fell ill with fever and cough (severity {severity}/3).",
                f"I saw {agent} fall ill with fever.",
                "sick",
                500 + 100 * severity,
            )
        for agent in recovered:
            case = find_case(next_state, agent)
            assert case is not None
            self.announce(
                events,
                effects,
                places,
                ctx,
                agent,
                f"health_recovered_{agent}_{tick}",
                "health.recovered",
                {"cared": int(case["cared"])},
                "I recovered from the fever.",
                f"I saw {agent} recover from the fever.",
                "recovered",
                500,
            )
        for event in ctx.events:
            if event.get("kind") != "wage":
                continue
            employee = str(event.get("to"))
            employer = str(event.get("from"))
            if employee not in sick_at_start:
                continue
            severity, resting = sick_at_start[employee]
            if not resting and severity < 3:
                continue
            job_id = str(event.get("job_id"))
            dock = (
                int(event.get("amount", 0)) * (1000 - int(config["sick_pay"])) // 1000
            )
            case = find_case(next_state, employee)
            assert case is not None
            case["missed_work"] = int(case["missed_work"]) + 1
            absence_id = f"health_absence_{job_id}_{tick}"
            events.append(
                {
                    "id": absence_id,
                    "kind": "health.absence",
                    "tick": tick,
                    "job_id": job_id,
                    "employee": employee,
                    "employer": employer,
                    "docked": dock,
                    "visible_to": sorted([employee, employer]),
                }
            )
            for agent in sorted([employee, employer]):
                if not ctx.is_active(agent):
                    continue
                effects.append(perception(agent, absence_id, "Off work, ill."))
            if dock > 0:
                effects.append(
                    {
                        "type": "transfer",
                        "from": employee,
                        "to": employer,
                        "amount": dock,
                        "up_to": True,
                        "event_id": f"health_docked_{job_id}_{tick}",
                    }
                )
            if ctx.is_active(employee):
                effects.append(
                    memory(
                        f"{absence_id}_{employee}",
                        employee,
                        "episodic",
                        f"I was too ill to work for {employer}; "
                        f"{dock} units of my wage were held back.",
                        absence_id,
                        600,
                        300,
                    )
                )
            if ctx.is_active(employer):
                effects.append(
                    memory(
                        f"{absence_id}_{employer}",
                        employer,
                        "episodic",
                        f"{employee} was too ill to work; "
                        f"I held back {dock} units of the wage.",
                        absence_id,
                        500,
                        200,
                    )
                )
        return Outcome(next_state, events, effects)

    def announce(
        self,
        events: list[dict[str, Any]],
        effects: list[dict[str, Any]],
        places: list[tuple[str, list[str]]],
        ctx: Context,
        agent: str,
        event_id: str,
        kind: str,
        extra: dict[str, Any],
        own_text: str,
        seen_text: str,
        value: str,
        importance: int,
    ) -> None:
        """A visible change of health: the resident and active place-mates see it."""
        mates = place_mates(places, agent, ctx)
        witnesses = sorted([agent, *mates])
        events.append(
            {
                "id": event_id,
                "kind": kind,
                "tick": ctx.tick,
                "agent": agent,
                **extra,
                "visible_to": witnesses,
            }
        )
        for witness in witnesses:
            text = own_text if witness == agent else seen_text
            effects.append(perception(witness, event_id, text))
        effects.append(
            memory(
                f"{event_id}_{agent}",
                agent,
                "episodic",
                own_text,
                event_id,
                importance,
                400,
            )
        )
        for mate in mates:
            mate_memory = f"{event_id}_{mate}"
            effects.append(
                memory(mate_memory, mate, "social", seen_text, event_id, 400, 200)
            )
            effects.append(
                {
                    "type": "belief",
                    "agent": mate,
                    "subject": agent,
                    "predicate": "health",
                    "value": value,
                    "confidence": 900,
                    "evidence_memory_id": mate_memory,
                }
            )


SUBSYSTEM = Health()
