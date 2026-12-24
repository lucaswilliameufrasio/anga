"""Test-only ``probe`` subsystem: returns scripted effects verbatim.

Never registered in ``NAMES``; :func:`anga_python.subsystems.find` resolves it
only when the engine runs with ``ANGA_TEST_SUBSYSTEMS=1`` (set by the local
integration harness). It lets integration checks drive every generic effect,
same-tick composition and malformed outcomes through the real runtime.

- config ``{"steps": [{"tick", "effects", "events"?, "capture"?}]}``: the
  step hook returns the effects/events of the entries for the current tick;
- ``probe.apply`` (``effects`` list, optional ``events`` list, ``capture``
  bool, ``fail`` bool and a raw ``state`` override): returns them as the
  outcome; ``fail`` raises (409); ``capture`` stores the context view
  (jobs, properties, loans, balances) in the state.

Mirrors ``engines/rust/src/subsystems/probe.rs``.
"""

from __future__ import annotations

import copy
from typing import Any

from . import (
    Context,
    Outcome,
    ScenarioInfo,
    Subsystem,
    SubsystemError,
    bounded,
    require_object,
)


def view(ctx: Context) -> dict[str, Any]:
    return {
        "tick": ctx.tick,
        "jobs": list(ctx.jobs),
        "properties": list(ctx.properties),
        "loans": list(ctx.loans),
        "balances": [
            {"agent_id": item.agent_id, "balance": item.balance} for item in ctx.agents
        ],
    }


def entry_list(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise SubsystemError("expected a list")
    return value


class Probe(Subsystem):
    name = "probe"
    event_kinds = ("apply",)

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raw = require_object(config)
        steps = []
        for item in entry_list(raw.get("steps", [])):
            entry = require_object(item)
            normalized = {
                "tick": bounded(entry.get("tick"), 1, info.last_tick),
                "effects": entry_list(entry.get("effects", [])),
                "events": entry_list(entry.get("events", [])),
                "capture": entry.get("capture", False) is True,
            }
            steps.append(normalized)
        return {"steps": steps}

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {"applied": 0, "stepped": 0, "seen": None}

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        entry_list(event.get("effects"))
        entry_list(event.get("events", []))

    def apply_event(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        kind: str,
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        if event.get("fail") is True:
            raise SubsystemError("scripted failure")
        next_state = copy.deepcopy(state)
        next_state["applied"] = int(next_state["applied"]) + 1
        if event.get("capture") is True:
            next_state["seen"] = view(ctx)
        if "state" in event:
            next_state = event["state"]
        return Outcome(
            next_state,
            copy.deepcopy(list(event.get("events", []))),
            copy.deepcopy(list(event["effects"])),
        )

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        entries = [item for item in config["steps"] if item["tick"] == ctx.tick]
        if not entries:
            return Outcome(state)
        next_state = copy.deepcopy(state)
        next_state["stepped"] = int(next_state["stepped"]) + 1
        events: list[Any] = []
        effects: list[Any] = []
        for item in entries:
            events.extend(copy.deepcopy(item["events"]))
            effects.extend(copy.deepcopy(item["effects"]))
            if item["capture"]:
                next_state["seen"] = view(ctx)
        return Outcome(next_state, events, effects)


SUBSYSTEM = Probe()
