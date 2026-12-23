#!/usr/bin/env python3
"""Fill or check the expectations of a shared subsystem fixture.

Usage (from the repository root):

    uv run --project engines/python scripts/subsystem_fixture.py \\
        packages/fixtures/subsystems/<name>.json [--check]

Without ``--check`` it recomputes ``normalized`` and every trace ``expect`` /
``error`` from the Python implementation and rewrites the file; review the
diff by hand before committing, then ``cargo test`` proves the Rust engine
matches. With ``--check`` it only verifies the file (exit 1 on mismatch).
Validation cases are always checked against their declared ``valid`` flag.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

from anga_python.subsystems import (
    REGISTRY,
    ScenarioInfo,
    SubsystemError,
    context_from_json,
    outcome_json,
)


def apply_path(target: Any, path: list[Any], value: Any, remove: bool) -> None:
    cursor = target
    for key in path[:-1]:
        cursor = cursor[key]
    if remove:
        del cursor[path[-1]]
    else:
        cursor[path[-1]] = value


def build(doc: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    subsystem = REGISTRY[doc["subsystem"]]
    raw = doc["scenario"]
    info = ScenarioInfo(
        tuple(sorted(raw["agents"])),
        int(raw["ticks_per_day"]),
        int(raw["seed"]),
        int(raw["last_tick"]),
        bool(raw.get("has_world", False)),
    )
    config = subsystem.validate_config(doc["config"], info)
    doc["normalized"] = config
    for case in doc["config_cases"]:
        candidate = copy.deepcopy(doc["config"])
        for item in case.get("set", []):
            apply_path(candidate, item["path"], item["value"], False)
        for path in case.get("remove", []):
            apply_path(candidate, path, None, True)
        if "replace" in case:
            candidate = case["replace"]
        try:
            subsystem.validate_config(candidate, info)
            valid = True
        except SubsystemError:
            valid = False
        if valid != case["valid"]:
            problems.append(f"config case {case['name']!r}: valid={valid}")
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
            problems.append(f"event case {case['name']!r}: valid={valid}")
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
            trace["expect"] = outcome_json(outcome)
            trace.pop("error", None)
        except SubsystemError:
            trace["error"] = True
            trace.pop("expect", None)
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    original = json.loads(args.fixture.read_text())
    doc = copy.deepcopy(original)
    problems = build(doc)
    for problem in problems:
        print(problem, file=sys.stderr)
    if args.check:
        if doc != original:
            print("expectations differ from the Python implementation", file=sys.stderr)
            return 1
        return 1 if problems else 0
    args.fixture.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
