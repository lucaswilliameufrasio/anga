"""Central resident activity (residency subsystem on ``evening-school``):
inactive residents take no part in perceptions, wages, commands or slots;
departure passes money to an heir, ends jobs and vacates the slot."""

import json
from typing import Any

from anga_python import world as world_model

from . import ROOT
from .client import (
    advance,
    balances,
    check,
    checkpoint,
    command,
    create,
    event_ids,
    intervene,
    slot,
    state,
)

SCENARIO = "evening-school"


def verify_world_freeze() -> None:
    """Pure check: the world step leaves inactive residents untouched."""
    scenario = json.loads((ROOT / "packages/scenarios/quay-days.json").read_text())
    config = world_model.validate_world(scenario)
    assert config is not None
    initial = world_model.initial_state(config)
    moved, _ = world_model.step(initial, config, 1)
    frozen, events = world_model.step(initial, config, 1, {"davi"})
    davi = [item for item in frozen["residents"] if item["agent_id"] == "davi"]
    check(
        davi == [r for r in initial["residents"] if r["agent_id"] == "davi"], "frozen"
    )
    check(all(event.get("agent") != "davi" for event in events), "no davi events")
    check(moved != frozen, "other residents still move")


def verify(url: str) -> dict[str, Any]:
    verify_world_freeze()
    parity: dict[str, Any] = {}
    create(url, "act", SCENARIO, "weekly")
    advance(url, "act", 8)
    command(url, "act", "to_lia", "rosa", "lia", "Welcome!", 409)
    command(url, "act", "from_lia", "lia", "rosa", "Hello.", 409)
    slot(url, "claim", "act", "lia", "tester", 409)
    snapshot8 = checkpoint(url, "act", 8)["snapshot"]
    check(
        not any(item["agent_id"] == "lia" for item in snapshot8["perceptions"]),
        "inactive lia perceives nothing",
    )
    check(balances(snapshot8)["lia"] == 300, "inactive lia is not paid")
    advance(url, "act", 9)
    command(url, "act", "to_lia", "rosa", "lia", "Welcome!")
    snapshot9 = checkpoint(url, "act", 9)["snapshot"]
    check(
        "lia_arrives_lia" in {item["memory_id"] for item in snapshot9["memories"]},
        "arrival memory",
    )
    check(balances(snapshot9)["lia"] == 320, "first wage after arrival")
    parity["act9"] = snapshot9

    # Departure with an heir: money moves, jobs end, slot is vacated.
    depart = {
        "tick": 10,
        "id": "davi_leaves",
        "kind": "residency.depart",
        "agent": "davi",
        "heir": "noemi",
        "text": "Davi sails north to cook on a trading ship.",
    }
    intervene(url, "act", "act-depart", 9, [depart])
    slot(url, "claim", "act-depart", "davi", "tester")
    advance(url, "act-depart", 14)
    view = state(url, "act-depart")
    check(view["inactive_agents"] == ["davi"], f"inactive davi: {view}")
    snap = checkpoint(url, "act-depart", 14)["snapshot"]
    before = balances(snapshot9)
    after10 = balances(checkpoint(url, "act-depart", 10)["snapshot"])
    check(
        after10["davi"] == 0 and after10["noemi"] == before["noemi"] + before["davi"],
        f"inheritance: {before} -> {after10}",
    )
    kitchen = [item for item in snap["jobs"] if item["job_id"] == "kitchen"]
    check(
        kitchen and kitchen[0]["status"] == "ended" and kitchen[0]["ended_tick"] == 10,
        f"job ended at departure: {kitchen}",
    )
    check("wage_kitchen_13" not in event_ids(snap), "no wage after departure")
    check(not any(item["agent_id"] == "davi" for item in snap["slots"]), "slot vacated")
    progress = next(
        item["payload"]
        for item in snap["events"]
        if item["event_id"] == "lesson_letters_2_progress"
    )
    check(progress["skipped"] == ["davi"], f"departed learner skipped: {progress}")
    check(
        not any(
            item["agent_id"] == "davi" and item["event_id"] == "lesson_letters_2"
            for item in snap["perceptions"]
        ),
        "departed resident perceives nothing",
    )
    command(url, "act-depart", "from_davi", "davi", "rosa", "Goodbye.", 409)
    slot(url, "claim", "act-depart", "davi", "tester", 409)
    check(
        snap["agent_status"]
        == [
            {"agent_id": "davi", "active": False, "since_tick": 10},
            {"agent_id": "lia", "active": True, "since_tick": 9},
        ],
        f"agent_status: {snap['agent_status']}",
    )
    parity["depart14"] = snap
    return parity


def persisted(url: str) -> dict[str, Any]:
    return {
        "act:state": state(url, "act"),
        "act:9": checkpoint(url, "act", 9),
        "act-depart:state": state(url, "act-depart"),
        "act-depart:14": checkpoint(url, "act-depart", 14),
    }
