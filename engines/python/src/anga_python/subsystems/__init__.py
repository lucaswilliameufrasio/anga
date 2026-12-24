"""Society subsystem contract and registry (Phase 16).

A subsystem is a pure, integer-only module. The core engine owns every
database write: it calls the hooks below with JSON-compatible values and a
read-only :class:`Context`, then validates and applies the returned
:class:`Outcome` (next state, derived events and generic effects) inside the
tick transaction. See ``docs/subsystems.md`` for the full contract; the Rust
engine mirrors it in ``engines/rust/src/subsystems/mod.rs``.
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, TypeGuard

from . import rng
from .registry import NAMES

MAX_I32 = 2_147_483_647


class SubsystemError(ValueError):
    """Invalid configuration, event or state (mapped to HTTP 422)."""


def is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def valid_id(value: Any) -> TypeGuard[str]:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and all("!" <= char <= "~" for char in value)
    )


def bounded(value: Any, minimum: int, maximum: int) -> int:
    if not is_int(value) or value < minimum or value > maximum:
        raise SubsystemError("integer out of range")
    return int(value)


def only_keys(item: Mapping[str, Any], allowed: set[str]) -> None:
    if not set(item).issubset(allowed):
        raise SubsystemError("unknown key")


def require_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SubsystemError("expected an object")
    return value


def text(value: Any, maximum: int = 1000) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise SubsystemError("invalid text")
    return value


@dataclass(frozen=True)
class ScenarioInfo:
    """Static scenario facts available to config and event validation."""

    agents: tuple[str, ...]
    ticks_per_day: int
    seed: int
    last_tick: int
    has_world: bool = False

    def known(self, agent_id: Any) -> bool:
        return isinstance(agent_id, str) and agent_id in self.agents


@dataclass(frozen=True)
class AgentView:
    agent_id: str
    balance: int
    active: bool


@dataclass(frozen=True)
class Context:
    """Read-only facts for one hook call.

    ``events`` are the payloads already recorded at this tick (in order),
    ``others`` the states of the other enabled subsystems and ``world`` the
    world state (without clock) or ``None``. ``jobs``, ``properties`` and
    ``loans`` (open loans only) are sorted by ID. Hooks must not mutate them.
    """

    tick: int
    ticks_per_day: int
    seed: int
    agents: tuple[AgentView, ...]
    events: tuple[dict[str, Any], ...] = ()
    others: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    world: dict[str, Any] | None = None
    jobs: tuple[dict[str, Any], ...] = ()
    properties: tuple[dict[str, Any], ...] = ()
    loans: tuple[dict[str, Any], ...] = ()

    def agent(self, agent_id: str) -> AgentView | None:
        for item in self.agents:
            if item.agent_id == agent_id:
                return item
        return None

    def is_active(self, agent_id: str) -> bool:
        item = self.agent(agent_id)
        return item is not None and item.active

    def draw(self, key: str, bound: int) -> int:
        return rng.draw(self.seed, self.tick, key, bound)

    def chance(self, key: str, permille: int) -> bool:
        return rng.chance(self.seed, self.tick, key, permille)


@dataclass
class Outcome:
    state: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)
    effects: list[dict[str, Any]] = field(default_factory=list)


class Subsystem:
    """Base class; override the hooks a subsystem needs.

    ``event_kinds`` lists the scripted kinds without the namespace: a
    scenario uses ``"<name>.<kind>"``.
    """

    name: str = ""
    event_kinds: tuple[str, ...] = ()

    def validate_config(self, config: Any, info: ScenarioInfo) -> dict[str, Any]:
        raise NotImplementedError

    def initial_state(self, config: dict[str, Any], info: ScenarioInfo) -> dict:
        raise NotImplementedError

    def validate_event(
        self,
        kind: str,
        event: dict[str, Any],
        config: dict[str, Any],
        info: ScenarioInfo,
    ) -> None:
        raise SubsystemError("unknown event kind")

    def apply_event(
        self,
        state: dict[str, Any],
        config: dict[str, Any],
        kind: str,
        event: dict[str, Any],
        ctx: Context,
    ) -> Outcome:
        raise SubsystemError("unknown event kind")

    def step(
        self, state: dict[str, Any], config: dict[str, Any], ctx: Context
    ) -> Outcome:
        return Outcome(state)


def _load() -> dict[str, Subsystem]:
    loaded: dict[str, Subsystem] = {}
    for name in NAMES:
        module = importlib.import_module(f"{__name__}.{name}")
        subsystem = module.SUBSYSTEM
        if not isinstance(subsystem, Subsystem) or subsystem.name != name:
            raise RuntimeError(f"invalid subsystem registration: {name}")
        loaded[name] = subsystem
    return dict(sorted(loaded.items()))


REGISTRY: dict[str, Subsystem] = _load()

# Test-only subsystem (``probe``), resolvable only when the engine runs with
# ANGA_TEST_SUBSYSTEMS=1 (the local integration harness). Never registered.
TEST_ENV = "ANGA_TEST_SUBSYSTEMS"


def find(name: str) -> Subsystem | None:
    found = REGISTRY.get(name)
    if found is None and name == "probe" and os.environ.get(TEST_ENV) == "1":
        from .probe import SUBSYSTEM

        return SUBSYSTEM
    return found


def split_kind(kind: str) -> tuple[str, str] | None:
    """Split ``"<subsystem>.<kind>"``; None for core (non-namespaced) kinds."""
    if "." not in kind:
        return None
    name, _, short = kind.partition(".")
    return name, short


def context_from_json(value: dict[str, Any]) -> Context:
    """Build a context from the fixture/JSON representation."""
    return Context(
        tick=int(value["tick"]),
        ticks_per_day=int(value.get("ticks_per_day", 1)),
        seed=int(value.get("seed", 0)),
        agents=tuple(
            AgentView(item["agent_id"], int(item["balance"]), bool(item["active"]))
            for item in value.get("agents", [])
        ),
        events=tuple(value.get("events", [])),
        others=MappingProxyType(dict(value.get("others", {}))),
        world=value.get("world"),
        jobs=tuple(value.get("jobs", [])),
        properties=tuple(value.get("properties", [])),
        loans=tuple(value.get("loans", [])),
    )


def outcome_json(outcome: Outcome) -> dict[str, Any]:
    return {
        "state": outcome.state,
        "events": outcome.events,
        "effects": outcome.effects,
    }
