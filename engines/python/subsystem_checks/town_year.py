"""Every subsystem enabled at once: ``town-year`` (no run may get stuck)."""

import json
from pathlib import Path
from typing import Any

from .client import (
    advance,
    balances,
    check,
    checkpoint,
    create,
    fork,
    intervene,
)

SCENARIO = "town-year"
LAST_TICK = 24
BRANCHES = ("neighbours", "strangers")
ROOT = Path(__file__).resolve().parents[3]
DECLARED = json.loads(
    (ROOT / f"packages/scenarios/{SCENARIO}.json").read_text(encoding="utf-8")
)
NAMES = sorted(DECLARED["subsystems"])
TOTAL = sum(agent["balance"] for agent in DECLARED["agents"])


def finish(url: str, run_id: str, label: str) -> dict[str, Any]:
    advance(url, run_id, LAST_TICK)
    final = checkpoint(url, run_id, LAST_TICK)
    held = balances(final["snapshot"])
    check(sum(held.values()) == TOTAL, f"{label}: money not conserved {held}")
    check(min(held.values()) >= 0, f"{label}: negative balance {held}")
    return final


def verify(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    finals = {}
    for branch in BRANCHES:
        run_id = f"ty-{branch}"
        create(url, run_id, SCENARIO, branch)
        finals[branch] = finish(url, run_id, branch)
        snapshot = finals[branch]["snapshot"]
        check(sorted(snapshot["subsystems"]) == NAMES, f"{branch}: missing subsystem")
        kinds = {item["kind"].split(".")[0] for item in snapshot["events"]}
        check(set(NAMES) <= kinds, f"{branch}: silent subsystem {kinds}")
        result[branch] = {
            tick: checkpoint(url, run_id, tick)["state_digest"]
            for tick in range(LAST_TICK + 1)
        }
        result[f"{branch}-final"] = snapshot
        # Replaying from any day must land on the same digest.
        for tick in (0, 7, 8, 16, 23):
            fork_id = f"ty-{branch}-f{tick}"
            fork(url, run_id, fork_id, tick)
            again = finish(url, fork_id, fork_id)
            check(
                again["state_digest"] == finals[branch]["state_digest"],
                f"{fork_id}: fork diverged",
            )
    check(
        finals["neighbours"]["state_digest"] != finals["strangers"]["state_digest"],
        "branches must end differently",
    )
    # Each subsystem is optional even when the others keep running.
    for disabled in [[name] for name in NAMES] + [NAMES]:
        run_id = f"ty-no-{disabled[0] if len(disabled) == 1 else 'all'}"
        create(url, run_id, SCENARIO, "strangers", disabled)
        snapshot = finish(url, run_id, run_id)["snapshot"]
        left = sorted(set(NAMES) - set(disabled))
        check(sorted(snapshot.get("subsystems", {})) == left, f"{run_id}: wrong state")
        result[run_id] = checkpoint(url, run_id, LAST_TICK)["state_digest"]
    # One tick with a strike, an infection, an offense and a death.
    everything = [
        {"id": "iv_storm", "kind": "disasters.strike", "hazard": "storm"},
        {"id": "iv_cough", "kind": "health.infect", "agent": "rosa", "severity": 3},
        {"id": "iv_fine", "kind": "civics.offense", "agent": "davi"},
        {"id": "iv_death", "kind": "family.death", "agent": "davi"},
    ]
    intervene(
        url,
        "ty-strangers",
        "ty-crisis",
        10,
        [{**event, "tick": 12} for event in everything],
    )
    crisis = finish(url, "ty-crisis", "crisis")
    check(
        any(
            item["target"] == "emotion"
            for item in crisis["snapshot"]["cognition_merges"]
        ),
        "crisis: emotions of one tick were not composed",
    )
    result["crisis"] = crisis
    return result


def persisted(url: str) -> dict[str, Any]:
    return {
        run_id: checkpoint(url, run_id, LAST_TICK)
        for run_id in ("ty-neighbours", "ty-strangers", "ty-crisis")
    }
