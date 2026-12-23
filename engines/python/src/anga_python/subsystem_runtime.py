"""Core glue between the tick runtime and the pure society subsystems.

This module owns every database write a subsystem causes: run_subsystems
state, derived events and generic effects applied through the existing
runtime helpers (memory, perception, transfer, belief revision, relationship
update, emotion appraisal) plus central resident activity. Everything runs
inside the caller's transaction, so any failure rolls the tick back.
Mirrors ``engines/rust/src/subsystem_runtime.rs``; see docs/subsystems.md.
"""

from __future__ import annotations

import copy
from types import MappingProxyType
from typing import Any

from fastapi import HTTPException
from psycopg.types.json import Jsonb

import anga_python as core

from .subsystems import (
    REGISTRY,
    AgentView,
    Context,
    Outcome,
    ScenarioInfo,
    SubsystemError,
    split_kind,
)

MEMORY_KINDS = {
    "episodic",
    "semantic",
    "social",
    "procedural",
    "emotional",
    "reflective",
    "prospective",
    "working",
}
SOURCES = {"direct", "reported", "inferred"}
# Lists compare unhashable JSON values safely (``[] in set`` raises).
SOURCES_LIST = sorted(SOURCES)
MEMORY_KINDS_LIST = sorted(MEMORY_KINDS)
MAX_AMOUNT = 1_000_000_000

# Extra run-row columns appended to RUN_COLUMNS (indices 13 and 14).
RUN_EXTRA_COLUMNS = (
    ", (SELECT s.disabled FROM run_subsystem_settings AS s "
    "WHERE s.run_id = runs.run_id) AS disabled_subsystems"
    ", (SELECT jsonb_agg(a.agent_id ORDER BY a.agent_id) FROM run_agent_status AS a "
    "WHERE a.run_id = runs.run_id AND NOT a.active) AS inactive_agents"
)


# Scenario validation -------------------------------------------------------


def scenario_info(scenario: dict[str, Any]) -> ScenarioInfo:
    return ScenarioInfo(
        agents=tuple(sorted(str(agent["id"]) for agent in scenario["agents"])),
        ticks_per_day=int(scenario.get("ticks_per_day", 1)),
        seed=int(scenario.get("seed", 0)),
        last_tick=int(scenario.get("last_tick", 1)),
        has_world=scenario.get("world") is not None,
    )


def configs(scenario: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Validated configuration of every declared subsystem, sorted by name."""
    raw = scenario.get("subsystems")
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > len(REGISTRY):
        raise HTTPException(422)
    info = scenario_info(scenario)
    result: dict[str, dict[str, Any]] = {}
    for name in sorted(raw):
        subsystem = REGISTRY.get(name)
        if subsystem is None:
            raise HTTPException(422)
        try:
            result[name] = subsystem.validate_config(raw[name], info)
        except SubsystemError:
            raise HTTPException(422) from None
    return result


def validate_scenario(scenario: dict[str, Any]) -> None:
    """Validate agent activity flags, subsystem configs and scripted events."""
    for agent in scenario["agents"]:
        active = agent.get("active")
        if active is not None and not isinstance(active, bool):
            raise HTTPException(422)
    declared = configs(scenario)
    branches = scenario["branches"]
    every = list(scenario["events"]) + [
        event for name in sorted(branches) for event in branches[name]
    ]
    last_tick = scenario.get("last_tick")
    if not core.is_json_int(last_tick):
        raise HTTPException(422)
    for event in every:
        kind = event.get("kind") if isinstance(event, dict) else None
        if isinstance(kind, str) and split_kind(kind) is not None:
            if not declared:
                raise HTTPException(422)
            core.validate_scenario_event(event, scenario, 1, int(last_tick))


def validate_event(event: dict[str, Any], scenario: dict[str, Any]) -> None:
    """Subsystem part of event validation (generic fields already checked)."""
    parts = split_kind(str(event["kind"]))
    if parts is None:
        raise HTTPException(422)
    name, short = parts
    declared = configs(scenario)
    subsystem = REGISTRY.get(name)
    if subsystem is None or name not in declared or short not in subsystem.event_kinds:
        raise HTTPException(422)
    try:
        subsystem.validate_event(short, event, declared[name], scenario_info(scenario))
    except SubsystemError:
        raise HTTPException(422) from None


def normalize_disabled(
    scenario: dict[str, Any], requested: list[str] | None
) -> list[str] | None:
    """Sorted disabled list, or None when the scenario declares no subsystem."""
    declared = configs(scenario)
    names = list(requested or [])
    if len(set(names)) != len(names) or any(name not in declared for name in names):
        raise HTTPException(422)
    if not declared:
        return None
    return sorted(names)


def same_disabled(run_row, disabled: list[str] | None) -> bool:
    return run_row[13] == disabled


def run_view_extras(run_row) -> dict[str, Any]:
    extras: dict[str, Any] = {}
    if run_row[13] is not None:
        extras["disabled_subsystems"] = list(run_row[13])
    if run_row[14] is not None:
        extras["inactive_agents"] = list(run_row[14])
    return extras


# Persistence ---------------------------------------------------------------


async def disabled_set(conn, run_id: str) -> set[str]:
    row = await core.fetch_one(
        conn, "SELECT disabled FROM run_subsystem_settings WHERE run_id=%s", (run_id,)
    )
    return set(row[0]) if row else set()


async def load_states(conn, run_id: str) -> dict[str, Any]:
    rows = await core.fetch_all(
        conn,
        "SELECT subsystem, state FROM run_subsystems WHERE run_id=%s "
        "ORDER BY subsystem",
        (run_id,),
    )
    return {row[0]: row[1] for row in rows}


async def save_state(conn, run_id: str, name: str, state: Any) -> None:
    if not isinstance(state, dict):
        raise HTTPException(503)
    await conn.execute(
        "INSERT INTO run_subsystems (run_id, subsystem, state) VALUES (%s,%s,%s) "
        "ON CONFLICT (run_id, subsystem) DO UPDATE SET state=EXCLUDED.state",
        (run_id, name, Jsonb(state)),
    )


async def initialize_run(
    conn, run_id: str, scenario: dict[str, Any], disabled: list[str] | None
) -> None:
    for agent in scenario["agents"]:
        if agent.get("active") is False:
            await conn.execute(
                "INSERT INTO run_agent_status (run_id, agent_id, active, since_tick) "
                "VALUES (%s,%s,false,0)",
                (run_id, agent["id"]),
            )
    if disabled is None:
        return
    await conn.execute(
        "INSERT INTO run_subsystem_settings (run_id, disabled) VALUES (%s,%s)",
        (run_id, Jsonb(disabled)),
    )
    info = scenario_info(scenario)
    for name, config in configs(scenario).items():
        if name in disabled:
            continue
        try:
            state = REGISTRY[name].initial_state(config, info)
        except SubsystemError:
            raise HTTPException(422) from None
        await save_state(conn, run_id, name, state)


async def extend_snapshot(conn, run_id: str, snapshot: dict[str, Any]) -> None:
    states = await load_states(conn, run_id)
    if states:
        snapshot["subsystems"] = states
    rows = await core.fetch_all(
        conn,
        "SELECT agent_id, active, since_tick FROM run_agent_status "
        "WHERE run_id=%s ORDER BY agent_id",
        (run_id,),
    )
    if rows:
        snapshot["agent_status"] = [
            {"agent_id": row[0], "active": bool(row[1]), "since_tick": int(row[2])}
            for row in rows
        ]


async def restore_fork(
    conn, parent_id: str, fork_id: str, snapshot: dict[str, Any]
) -> None:
    """Inherit the disabled control and restore states/activity from a checkpoint."""
    await conn.execute(
        "INSERT INTO run_subsystem_settings (run_id, disabled) "
        "SELECT %s, disabled FROM run_subsystem_settings WHERE run_id=%s",
        (fork_id, parent_id),
    )
    states = snapshot.get("subsystems")
    if isinstance(states, dict):
        for name in sorted(states):
            await save_state(conn, fork_id, name, states[name])
    for item in snapshot.get("agent_status", []):
        await conn.execute(
            "INSERT INTO run_agent_status (run_id, agent_id, active, since_tick) "
            "VALUES (%s,%s,%s,%s)",
            (fork_id, item["agent_id"], bool(item["active"]), int(item["since_tick"])),
        )


# Activity ------------------------------------------------------------------


async def inactive_set(conn, run_id: str) -> set[str]:
    rows = await core.fetch_all(
        conn,
        "SELECT agent_id FROM run_agent_status WHERE run_id=%s AND NOT active",
        (run_id,),
    )
    return {row[0] for row in rows}


async def active_only(conn, run_id: str, agent_ids: list[str]) -> list[str]:
    inactive = await inactive_set(conn, run_id)
    return [agent for agent in agent_ids if agent not in inactive]


async def ensure_active(conn, run_id: str, agent_ids: list[str]) -> None:
    inactive = await inactive_set(conn, run_id)
    if any(agent in inactive for agent in agent_ids):
        raise HTTPException(409)


async def agent_views(conn, run_id: str) -> tuple[AgentView, ...]:
    rows = await core.fetch_all(
        conn,
        "SELECT a.agent_id, a.balance, COALESCE(s.active, true) FROM run_agents AS a "
        "LEFT JOIN run_agent_status AS s ON s.run_id=a.run_id "
        "AND s.agent_id=a.agent_id WHERE a.run_id=%s ORDER BY a.agent_id",
        (run_id,),
    )
    return tuple(AgentView(row[0], int(row[1]), bool(row[2])) for row in rows)


# Context -------------------------------------------------------------------


async def build_context(
    conn,
    run_row,
    tick: int,
    name: str,
    states: dict[str, Any],
    agents: tuple[AgentView, ...] | None = None,
    events: tuple[dict[str, Any], ...] | None = None,
) -> Context:
    run_id = run_row[0]
    if agents is None:
        agents = await agent_views(conn, run_id)
    if events is None:
        rows = await core.fetch_all(
            conn,
            "SELECT payload FROM run_events WHERE run_id=%s AND tick=%s ORDER BY seq",
            (run_id, tick),
        )
        events = tuple(row[0] for row in rows)
    world = await core.load_world_state(conn, run_id)
    others = {key: value for key, value in states.items() if key != name}
    return Context(
        tick=tick,
        ticks_per_day=int(run_row[4]),
        seed=int(run_row[3]),
        agents=agents,
        events=copy.deepcopy(events),
        others=MappingProxyType(copy.deepcopy(others)),
        world=copy.deepcopy(world),
    )


# Tick hooks ----------------------------------------------------------------


async def handle_event(
    conn, run_id: str, scenario: dict[str, Any], tick: int, event: dict[str, Any]
) -> bool:
    """Apply a namespaced scripted event; False for core event kinds.

    Events of disabled subsystems are skipped: nothing is recorded.
    """
    parts = split_kind(str(event.get("kind", "")))
    if parts is None:
        return False
    name, short = parts
    if name in await disabled_set(conn, run_id):
        return True
    declared = configs(scenario)
    subsystem = REGISTRY.get(name)
    if subsystem is None or name not in declared:
        raise HTTPException(422)
    run_row = await core.get_run_row(conn, run_id)
    if run_row is None:
        raise HTTPException(503)
    states = await load_states(conn, run_id)
    if name not in states:
        raise HTTPException(503)
    ctx = await build_context(conn, run_row, tick, name, states)
    event_id = str(event["id"])
    visible = event.get("visible_to", sorted(a["id"] for a in scenario["agents"]))
    for agent_id in await active_only(conn, run_id, list(visible)):
        await conn.execute(
            "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, "
            "speaker, text) VALUES (%s,%s,%s,%s,'direct',NULL,%s)",
            (run_id, agent_id, event_id, tick, event.get("text")),
        )
    try:
        outcome = subsystem.apply_event(
            copy.deepcopy(states[name]), declared[name], short, event, ctx
        )
    except SubsystemError:
        raise HTTPException(409) from None
    await core.record_derived_event(conn, run_id, tick, event)
    await apply_outcome(conn, run_row, name, tick, outcome)
    return True


async def step_all(conn, run_row, scenario: dict[str, Any], tick: int) -> None:
    """Run every enabled subsystem step, in name order, after the world step."""
    run_id = run_row[0]
    states = await load_states(conn, run_id)
    if not states:
        return
    declared = configs(scenario)
    agents = await agent_views(conn, run_id)
    rows = await core.fetch_all(
        conn,
        "SELECT payload FROM run_events WHERE run_id=%s AND tick=%s ORDER BY seq",
        (run_id, tick),
    )
    events = tuple(row[0] for row in rows)
    for name in sorted(states):
        if name not in declared:
            raise HTTPException(503)
        ctx = await build_context(conn, run_row, tick, name, states, agents, events)
        try:
            outcome = REGISTRY[name].step(
                copy.deepcopy(states[name]), declared[name], ctx
            )
        except SubsystemError:
            raise HTTPException(409) from None
        await apply_outcome(conn, run_row, name, tick, outcome)


async def apply_outcome(conn, run_row, name: str, tick: int, outcome: Outcome) -> None:
    run_id = run_row[0]
    if not isinstance(outcome, Outcome):
        raise HTTPException(503)
    await save_state(conn, run_id, name, outcome.state)
    agent_ids = {item.agent_id for item in await agent_views(conn, run_id)}
    for event in outcome.events:
        if (
            not isinstance(event, dict)
            or not core.is_json_int(event.get("tick"))
            or event["tick"] != tick
            or not isinstance(event.get("kind"), str)
            or not str(event["kind"]).startswith(f"{name}.")
            or not valid(event.get("id"))
        ):
            raise HTTPException(503)
        visible = event.get("visible_to")
        if visible is not None and (
            not isinstance(visible, list)
            or any(item not in agent_ids for item in visible)
        ):
            raise HTTPException(503)
        clash = await core.fetch_one(
            conn,
            "SELECT 1 FROM run_events WHERE run_id=%s AND event_id=%s",
            (run_id, event["id"]),
        )
        if clash is not None:
            raise HTTPException(409)
        await core.record_derived_event(conn, run_id, tick, event)
    for effect in outcome.effects:
        await apply_effect(conn, run_row, tick, agent_ids, effect)


# Effects -------------------------------------------------------------------


def valid(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and all("!" <= char <= "~" for char in value)
    )


def need(effect: dict[str, Any], key: str) -> Any:
    if key not in effect:
        raise HTTPException(503)
    return effect[key]


def need_id(effect: dict[str, Any], key: str) -> str:
    value = need(effect, key)
    if not valid(value):
        raise HTTPException(503)
    return value


def need_int(effect: dict[str, Any], key: str, minimum: int, maximum: int) -> int:
    value = need(effect, key)
    if not core.is_json_int(value) or value < minimum or value > maximum:
        raise HTTPException(503)
    return int(value)


def need_text(effect: dict[str, Any], key: str) -> str:
    value = need(effect, key)
    if not isinstance(value, str) or not value.strip() or len(value) > core.MAX_TEXT:
        raise HTTPException(503)
    return value


def need_agent(effect: dict[str, Any], key: str, agent_ids: set[str]) -> str:
    value = need_id(effect, key)
    if value not in agent_ids:
        raise HTTPException(409)
    return value


def only(
    effect: dict[str, Any], keys: set[str], optional: frozenset[str] = frozenset()
) -> None:
    present = set(effect)
    if not keys.issubset(present) or not present.issubset(keys | optional):
        raise HTTPException(503)


async def owned_memory(conn, run_id: str, memory_id: str, agent_id: str) -> None:
    row = await core.fetch_one(
        conn,
        "SELECT agent_id FROM memories WHERE run_id=%s AND memory_id=%s",
        (run_id, memory_id),
    )
    if row is None or row[0] != agent_id:
        raise HTTPException(409)


async def apply_effect(
    conn, run_row, tick: int, agent_ids: set[str], effect: Any
) -> None:
    run_id = run_row[0]
    if not isinstance(effect, dict):
        raise HTTPException(503)
    kind = effect.get("type")
    if kind == "perception":
        only(
            effect,
            {"type", "agent", "event_id", "source"},
            frozenset({"speaker", "text"}),
        )
        agent = need_agent(effect, "agent", agent_ids)
        event_id = need_id(effect, "event_id")
        source = need(effect, "source")
        speaker = effect.get("speaker")
        text_value = effect.get("text")
        if source not in SOURCES_LIST or (speaker is not None and not valid(speaker)):
            raise HTTPException(503)
        if text_value is not None:
            text_value = need_text(effect, "text")
        exists = await core.fetch_one(
            conn,
            "SELECT 1 FROM perceptions WHERE run_id=%s AND agent_id=%s AND event_id=%s",
            (run_id, agent, event_id),
        )
        if exists is not None:
            raise HTTPException(409)
        await conn.execute(
            "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, "
            "speaker, text) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (run_id, agent, event_id, tick, source, speaker, text_value),
        )
    elif kind == "memory":
        only(
            effect,
            {
                "type",
                "agent",
                "memory_id",
                "kind",
                "text",
                "source",
                "evidence",
                "importance",
                "affect",
                "pinned",
            },
        )
        agent = need_agent(effect, "agent", agent_ids)
        memory_id = need_id(effect, "memory_id")
        memory_kind = need(effect, "kind")
        body = need_text(effect, "text")
        source = need(effect, "source")
        evidence = need(effect, "evidence")
        importance = need_int(effect, "importance", 0, 1000)
        affect = need_int(effect, "affect", 0, 1000)
        pinned = need(effect, "pinned")
        if (
            memory_kind not in MEMORY_KINDS_LIST
            or source not in SOURCES_LIST
            or not isinstance(pinned, bool)
            or not isinstance(evidence, list)
            or not 1 <= len(evidence) <= 100
            or len(set(map(str, evidence))) != len(evidence)
            or any(not valid(item) for item in evidence)
        ):
            raise HTTPException(503)
        exists = await core.fetch_one(
            conn,
            "SELECT 1 FROM memories WHERE run_id=%s AND memory_id=%s",
            (run_id, memory_id),
        )
        if exists is not None:
            raise HTTPException(409)
        for event_id in evidence:
            seen = await core.fetch_one(
                conn,
                "SELECT 1 FROM perceptions WHERE run_id=%s AND agent_id=%s "
                "AND event_id=%s",
                (run_id, agent, event_id),
            )
            if seen is None:
                raise HTTPException(409)
        if core.embed(body) is None:
            raise HTTPException(503)
        await core.runtime_create_memory(
            conn,
            run_id,
            memory_id,
            agent,
            memory_kind,
            body,
            source,
            list(evidence),
            importance / 1000,
            affect / 1000,
            tick,
            pinned,
        )
    elif kind == "transfer":
        only(effect, {"type", "from", "to", "amount"})
        sender = need_agent(effect, "from", agent_ids)
        receiver = need_agent(effect, "to", agent_ids)
        amount = need_int(effect, "amount", 1, MAX_AMOUNT)
        if sender == receiver:
            raise HTTPException(503)
        await core.transfer_balance(conn, run_id, sender, receiver, amount)
    elif kind == "belief":
        only(
            effect,
            {
                "type",
                "agent",
                "subject",
                "predicate",
                "value",
                "confidence",
                "evidence_memory_id",
            },
            frozenset({"settles_memory_id"}),
        )
        agent = need_agent(effect, "agent", agent_ids)
        subject = need_id(effect, "subject")
        predicate = need_id(effect, "predicate")
        value = need_id(effect, "value")
        confidence = need_int(effect, "confidence", 0, 1000)
        evidence_id = need_id(effect, "evidence_memory_id")
        settles = effect.get("settles_memory_id")
        if settles is not None and not valid(settles):
            raise HTTPException(503)
        await owned_memory(conn, run_id, evidence_id, agent)
        if settles is not None:
            await owned_memory(conn, run_id, settles, agent)
        same_tick = await core.fetch_one(
            conn,
            "SELECT 1 FROM beliefs WHERE run_id=%s AND agent_id=%s AND subject_id=%s "
            "AND predicate=%s AND valid_from_tick=%s",
            (run_id, agent, subject, predicate, tick),
        )
        if same_tick is not None:
            raise HTTPException(409)
        await core.runtime_belief_revise(
            conn,
            run_id,
            agent,
            subject,
            predicate,
            value,
            confidence / 1000,
            evidence_id,
            tick,
            settles,
        )
    elif kind == "relationship":
        only(
            effect,
            {
                "type",
                "agent",
                "target",
                "trust",
                "affection",
                "attraction",
                "evidence_memory_id",
            },
        )
        agent = need_agent(effect, "agent", agent_ids)
        target = need_agent(effect, "target", agent_ids)
        trust = need_int(effect, "trust", -1000, 1000)
        affection = need_int(effect, "affection", -1000, 1000)
        attraction = need_int(effect, "attraction", -1000, 1000)
        evidence_id = need_id(effect, "evidence_memory_id")
        if agent == target:
            raise HTTPException(503)
        await owned_memory(conn, run_id, evidence_id, agent)
        same_tick = await core.fetch_one(
            conn,
            "SELECT 1 FROM relationships WHERE run_id=%s AND agent_id=%s "
            "AND target_id=%s AND valid_from_tick=%s",
            (run_id, agent, target, tick),
        )
        if same_tick is not None:
            raise HTTPException(409)
        await core.runtime_relationship_update(
            conn,
            run_id,
            agent,
            target,
            tick,
            trust / 1000,
            affection / 1000,
            attraction / 1000,
            evidence_id,
        )
    elif kind == "emotion":
        only(effect, {"type", "agent", "appraisal", "intensity", "source_memory_id"})
        agent = need_agent(effect, "agent", agent_ids)
        appraisal = need(effect, "appraisal")
        intensity = need_int(effect, "intensity", 0, 1000)
        source_id = need_id(effect, "source_memory_id")
        if appraisal not in list(core.EMOTION_BASE):
            raise HTTPException(503)
        await owned_memory(conn, run_id, source_id, agent)
        same_tick = await core.fetch_one(
            conn,
            "SELECT 1 FROM emotion_states WHERE run_id=%s AND agent_id=%s AND tick=%s",
            (run_id, agent, tick),
        )
        if same_tick is not None:
            raise HTTPException(409)
        await core.runtime_emotion_appraise(
            conn,
            run_id,
            agent,
            tick,
            appraisal,
            intensity / 1000,
            source_id,
            int(run_row[4]),
        )
    elif kind == "activity":
        only(effect, {"type", "agent", "active"})
        agent = need_agent(effect, "agent", agent_ids)
        active = need(effect, "active")
        if not isinstance(active, bool):
            raise HTTPException(503)
        await set_activity(conn, run_id, agent, active, tick)
    else:
        raise HTTPException(503)


async def set_activity(conn, run_id: str, agent: str, active: bool, tick: int) -> None:
    current = await core.fetch_one(
        conn,
        "SELECT active FROM run_agent_status WHERE run_id=%s AND agent_id=%s",
        (run_id, agent),
    )
    currently_active = True if current is None else bool(current[0])
    if currently_active == active:
        raise HTTPException(409)
    await conn.execute(
        "INSERT INTO run_agent_status (run_id, agent_id, active, since_tick) "
        "VALUES (%s,%s,%s,%s) ON CONFLICT (run_id, agent_id) "
        "DO UPDATE SET active=EXCLUDED.active, since_tick=EXCLUDED.since_tick",
        (run_id, agent, active, tick),
    )
    if active:
        return
    # An inactive resident neither works nor employs: end their jobs at this
    # tick and vacate their slot. In the event phase this tick's rents and
    # wages are then skipped; in the step phase they were already settled.
    await conn.execute(
        "UPDATE run_jobs SET status='ended', ended_tick=GREATEST(started_tick, %s) "
        "WHERE run_id=%s AND status='active' AND (employer_id=%s OR employee_id=%s)",
        (tick, run_id, agent, agent),
    )
    await conn.execute(
        "DELETE FROM run_slots WHERE run_id=%s AND agent_id=%s", (run_id, agent)
    )
