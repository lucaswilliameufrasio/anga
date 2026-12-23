"""Discoverable integration checks for society subsystems (Phase 16).

Every module in this package other than ``client`` is a check file and must
define:

- ``verify(url) -> dict``: run the scenario against one engine and return
  payloads that must be canonically identical between Python and Rust;
- ``persisted(url) -> dict``: re-read durable state; compared before and after
  the engines restart;
- optionally ``verify_pairs(python_url, rust_url)`` for checks that need both
  engines at once (for example the paired benchmark runner).

``local.py`` calls :func:`verify_all` and :func:`verify_after_restart`, so a
new subsystem adds a file here instead of editing ``local.py``. The shared
pure-function fixtures in ``packages/fixtures/subsystems/<name>.json`` are
verified for every registered subsystem by :func:`verify_fixtures`.
"""

import copy
import importlib
import json
import pkgutil
from pathlib import Path
from types import ModuleType
from typing import Any

from anga_python.subsystems import (
    REGISTRY,
    ScenarioInfo,
    SubsystemError,
    context_from_json,
    outcome_json,
    rng,
)

from .client import canonical

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "packages/fixtures"


def check_modules() -> list[ModuleType]:
    modules = []
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda item: item.name):
        if info.name == "client":
            continue
        modules.append(importlib.import_module(f"{__name__}.{info.name}"))
    return modules


def apply_path(target: Any, path: list[Any], value: Any, remove: bool = False) -> None:
    cursor = target
    for key in path[:-1]:
        cursor = cursor[key]
    if remove:
        del cursor[path[-1]]
    else:
        cursor[path[-1]] = value


def scenario_info(raw: dict[str, Any]) -> ScenarioInfo:
    return ScenarioInfo(
        agents=tuple(sorted(raw["agents"])),
        ticks_per_day=int(raw["ticks_per_day"]),
        seed=int(raw["seed"]),
        last_tick=int(raw["last_tick"]),
        has_world=bool(raw.get("has_world", False)),
    )


def verify_fixture(name: str) -> int:
    path = FIXTURES / "subsystems" / f"{name}.json"
    if not path.exists():
        raise AssertionError(f"missing shared fixture {path}")
    doc = json.loads(path.read_text())
    subsystem = REGISTRY[name]
    info = scenario_info(doc["scenario"])
    config = subsystem.validate_config(doc["config"], info)
    if canonical(config) != canonical(doc["normalized"]):
        raise AssertionError(f"{name}: normalized config mismatch")
    count = 0
    for case in doc["config_cases"]:
        raw = copy.deepcopy(doc["config"])
        for item in case.get("set", []):
            apply_path(raw, item["path"], item["value"])
        for item in case.get("remove", []):
            apply_path(raw, item, None, remove=True)
        if "replace" in case:
            raw = case["replace"]
        try:
            subsystem.validate_config(raw, info)
            valid = True
        except SubsystemError:
            valid = False
        if valid != case["valid"]:
            raise AssertionError(f"{name}: config case {case['name']}")
        count += 1
    for case in doc["event_cases"]:
        event = case["event"]
        short = str(event["kind"]).split(".", 1)[1]
        try:
            if short not in subsystem.event_kinds:
                raise SubsystemError("unknown kind")
            subsystem.validate_event(short, event, config, info)
            valid = True
        except SubsystemError:
            valid = False
        if valid != case["valid"]:
            raise AssertionError(f"{name}: event case {case['name']}")
        count += 1
    for trace in doc["traces"]:
        state = trace.get("state")
        if state is None:
            state = subsystem.initial_state(config, info)
        ctx = context_from_json(trace["ctx"])
        try:
            if "event" in trace:
                event = trace["event"]
                short = str(event["kind"]).split(".", 1)[1]
                outcome = subsystem.apply_event(
                    copy.deepcopy(state), config, short, event, ctx
                )
            else:
                outcome = subsystem.step(copy.deepcopy(state), config, ctx)
            actual: Any = outcome_json(outcome)
        except SubsystemError:
            actual = "error"
        expected = "error" if trace.get("error") else trace["expect"]
        if canonical(actual) != canonical(expected):
            raise AssertionError(
                f"{name}: trace {trace['name']}: {canonical(actual)} "
                f"!= {canonical(expected)}"
            )
        count += 1
    return count


def verify_fixtures() -> None:
    doc = json.loads((FIXTURES / "subsystem-rng.json").read_text())
    for case in doc["cases"]:
        value = rng.draw(case["seed"], case["tick"], case["key"], case["bound"])
        if value != case["value"]:
            raise AssertionError(f"rng fixture mismatch: {case}")
    for bound in doc["invalid_bounds"]:
        try:
            rng.draw(1, 1, "k", bound)
        except rng.RngError:
            continue
        raise AssertionError(f"rng accepted bound {bound}")
    for name in REGISTRY:
        count = verify_fixture(name)
        print(f"python: {name} subsystem fixture OK ({count} cases)")
    print(f"python: subsystem rng fixture OK ({len(doc['cases'])} cases)")


def verify_all(instances: dict[str, tuple[str, str]]) -> dict[str, dict[str, Any]]:
    verify_fixtures()
    persisted: dict[str, dict[str, Any]] = {}
    for module in check_modules():
        label = module.__name__.rsplit(".", 1)[1]
        parities = {}
        for engine, (url, _) in instances.items():
            parities[engine] = module.verify(url)
            persisted.setdefault(engine, {})[label] = module.persisted(url)
            print(f"{engine}: subsystem check {label} OK")
        for key in parities["python"]:
            left = canonical(parities["python"][key])
            right = canonical(parities["rust"][key])
            if left != right:
                raise AssertionError(
                    f"subsystem {label} parity mismatch in {key}: "
                    f"python={left} rust={right}"
                )
        if canonical(persisted["python"][label]) != canonical(persisted["rust"][label]):
            raise AssertionError(f"subsystem {label} persisted parity mismatch")
        pairs = getattr(module, "verify_pairs", None)
        if pairs is not None:
            pairs(instances["python"][0], instances["rust"][0])
            print(f"paired: subsystem check {label} OK")
    return persisted


def verify_after_restart(
    instances: dict[str, tuple[str, str]], persisted: dict[str, dict[str, Any]]
) -> None:
    for module in check_modules():
        label = module.__name__.rsplit(".", 1)[1]
        for engine, (url, _) in instances.items():
            current = module.persisted(url)
            if canonical(current) != canonical(persisted[engine][label]):
                raise AssertionError(
                    f"{engine}: subsystem {label} lost state on restart"
                )
            print(f"{engine}: subsystem {label} state survived restart")
