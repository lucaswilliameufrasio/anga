"""Residency: residents arrive in or depart from town.

Exercises the central activity status: ``residency.arrive`` activates a
resident pre-declared in the scenario with ``"active": false`` (population
stays bounded by the scenario agent list) and ``residency.depart``
deactivates one, optionally passing their whole balance to an heir first.
Mirrors ``engines/rust/src/subsystems/residency.rs``.
"""

from __future__ import annotations

from typing import Any

from . import (
    Context,
    Outcome,
    ScenarioInfo,
    Subsystem,
    SubsystemError,
    only_keys,
    require_object,
)


class Residency(Subsystem):
    name = "residency"
    event_kinds = ("arrive", "depart")

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        only_keys(require_object(config), set())
        return {}

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        return {"arrivals": [], "departures": []}

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        agent = event.get("agent")
        if not info.known(agent):
            raise SubsystemError("unknown agent")
        if kind == "arrive":
            return
        if kind != "depart":
            raise SubsystemError("unknown event kind")
        heir = event.get("heir")
        if heir is not None and (not info.known(heir) or heir == agent):
            raise SubsystemError("invalid heir")

    def apply_event(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        kind: str,
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        agent = str(event["agent"])
        event_id = str(event["id"])
        resident = ctx.agent(agent)
        if resident is None:
            raise SubsystemError("unknown agent")
        arrivals = [dict(item) for item in state["arrivals"]]
        departures = [dict(item) for item in state["departures"]]
        effects: list[dict[str, Any]] = []
        if kind == "arrive":
            if resident.active:
                raise SubsystemError("resident already active")
            arrivals.append({"agent": agent, "tick": ctx.tick})
            effects.append({"type": "activity", "agent": agent, "active": True})
            # The resident was inactive when the event was perceived, so the
            # arrival memory needs its own perception.
            effects.append(
                {
                    "type": "perception",
                    "agent": agent,
                    "event_id": event_id,
                    "source": "direct",
                    "speaker": None,
                    "text": f"I arrived in town on tick {ctx.tick}.",
                }
            )
            effects.append(
                {
                    "type": "memory",
                    "agent": agent,
                    "memory_id": f"{event_id}_{agent}",
                    "kind": "episodic",
                    "text": f"I arrived in town on tick {ctx.tick}.",
                    "source": "direct",
                    "evidence": [event_id],
                    "importance": 700,
                    "affect": 400,
                    "pinned": False,
                }
            )
        elif kind == "depart":
            if not resident.active:
                raise SubsystemError("resident already inactive")
            heir = event.get("heir")
            amount = 0
            if isinstance(heir, str):
                if not ctx.is_active(heir):
                    raise SubsystemError("heir is not active")
                amount = resident.balance
                if amount > 0:
                    effects.append(
                        {
                            "type": "transfer",
                            "from": agent,
                            "to": heir,
                            "amount": amount,
                        }
                    )
            departures.append(
                {
                    "agent": agent,
                    "tick": ctx.tick,
                    "heir": heir if isinstance(heir, str) else None,
                    "amount": amount,
                }
            )
            effects.append({"type": "activity", "agent": agent, "active": False})
        else:
            raise SubsystemError("unknown event kind")
        return Outcome({"arrivals": arrivals, "departures": departures}, [], effects)


SUBSYSTEM = Residency()
