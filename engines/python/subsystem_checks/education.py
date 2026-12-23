"""Education subsystem on ``evening-school``: branches, disabled control,
forks, namespaced interventions and rollback on a failed effect."""

import json
import subprocess
import sys
from typing import Any

from . import ROOT
from .client import (
    advance,
    balances,
    check,
    checkpoint,
    create,
    event_ids,
    fork,
    intervene,
    memory_ids,
    skill,
    state,
)

SCENARIO = "evening-school"
LAST = 24


def lesson(event_id: str, tick: int, learners: list[str], fee: int = 0, **extra):
    return {
        "tick": tick,
        "id": event_id,
        "kind": "education.lesson",
        "teacher": "noemi",
        "learners": learners,
        "topic": "letters",
        "fee": fee,
        **extra,
    }


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    weekly = create(url, "es-weekly", SCENARIO, "weekly")
    check(weekly["disabled_subsystems"] == [], f"weekly view: {weekly}")
    check(weekly["inactive_agents"] == ["lia"], f"weekly inactive: {weekly}")
    check(create(url, "es-weekly", SCENARIO, "weekly", []) == weekly, "idempotent")
    create(url, "es-weekly", SCENARIO, "weekly", ["education"], 409)
    start = checkpoint(url, "es-weekly", 0)["snapshot"]
    check(
        sorted(start["subsystems"]) == ["education", "residency"]
        and start["subsystems"]["education"]["lessons"] == 0
        and start["agent_status"]
        == [{"agent_id": "lia", "active": False, "since_tick": 0}],
        f"initial subsystem snapshot: {start.get('subsystems')}",
    )
    parity["start"] = start
    advance(url, "es-weekly", LAST)
    create(url, "es-lapsed", SCENARIO, "lapsed")
    advance(url, "es-lapsed", LAST)

    tick3 = checkpoint(url, "es-weekly", 3)["snapshot"]
    check(
        skill(tick3, "davi", "letters") == 400
        and skill(tick3, "rosa", "letters") == 175,
        "first lesson gains (davi +150 capped, rosa distracted +75)",
    )
    progress = next(
        item["payload"]
        for item in tick3["events"]
        if item["event_id"] == "lesson_letters_1_progress"
    )
    check(
        progress["gains"]
        == [
            {"agent": "davi", "before": 250, "after": 400, "distracted": False},
            {"agent": "rosa", "before": 100, "after": 175, "distracted": True},
        ],
        f"progress payload: {progress}",
    )
    ids3 = event_ids(tick3)
    check(
        ids3.index("lesson_letters_1") < ids3.index("lesson_letters_1_progress"),
        "derived event follows its scripted event",
    )
    memories3 = {item["memory_id"]: item for item in tick3["memories"]}
    check(
        memories3["lesson_letters_1_rosa"]["kind"] == "procedural"
        and "lost focus" in memories3["lesson_letters_1_rosa"]["text"]
        and memories3["lesson_letters_1_rosa"]["importance"] == 0.6
        and "lesson_letters_1_noemi" in memories3,
        "lesson memories",
    )
    trust = [
        item
        for item in tick3["relationships"]
        if item["agent_id"] == "rosa" and item["target_id"] == "noemi"
    ]
    check(trust and trust[0]["trust"] == 0.05, f"lesson trust: {trust}")
    check(
        balances(tick3) == {"davi": 590, "lia": 300, "noemi": 520, "rosa": 390},
        f"lesson fees: {balances(tick3)}",
    )
    check(
        "school_notice"
        not in {
            item["event_id"]
            for item in tick3["perceptions"]
            if item["agent_id"] == "lia"
        },
        "inactive lia must not perceive the notice",
    )

    weekly24 = checkpoint(url, "es-weekly", LAST)
    lapsed24 = checkpoint(url, "es-lapsed", LAST)
    ws, ls = weekly24["snapshot"], lapsed24["snapshot"]
    check(ws["subsystems"]["education"]["lessons"] == 6, "weekly lessons")
    check(ls["subsystems"]["education"]["lessons"] == 3, "lapsed lessons")
    for agent in ("rosa", "davi", "lia"):
        check(
            skill(ws, agent, "letters") > skill(ls, agent, "letters"),
            f"weekly {agent} should read better than lapsed",
        )
    check(
        any(item.startswith("education_forgot_") for item in event_ids(ls)),
        "lapsed branch forgets",
    )
    check(weekly24["state_digest"] != lapsed24["state_digest"], "branches diverge")
    lia_status = [item for item in ws["agent_status"] if item["agent_id"] == "lia"]
    check(
        lia_status == [{"agent_id": "lia", "active": True, "since_tick": 9}],
        f"lia arrival status: {lia_status}",
    )
    wages = sorted(item for item in event_ids(ws) if item.startswith("wage_kitchen_"))
    check(
        wages
        == ["wage_kitchen_13", "wage_kitchen_17", "wage_kitchen_21", "wage_kitchen_9"],
        f"kitchen wages only after arrival: {wages}",
    )
    check("inactive_agents" not in state(url, "es-weekly"), "no inactive after arrival")
    parity["weekly24"] = weekly24
    parity["lapsed24"] = lapsed24

    # Disabled control: no state, no step, no events; scripted events skipped.
    noedu = create(url, "es-noedu", SCENARIO, "weekly", ["education"])
    check(noedu["disabled_subsystems"] == ["education"], "disabled view")
    advance(url, "es-noedu", LAST)
    noedu24 = checkpoint(url, "es-noedu", LAST)
    ns = noedu24["snapshot"]
    check(sorted(ns["subsystems"]) == ["residency"], "no education state")
    check(
        not any(item.startswith(("lesson_", "education_")) for item in event_ids(ns)),
        "education events skipped",
    )
    check(not any("lesson" in item for item in memory_ids(ns)), "no lesson memories")
    check(balances(ns)["noemi"] == 500, "no fees without education")
    check("lia_arrives" in event_ids(ns), "residency still runs")
    check(noedu24["state_digest"] != weekly24["state_digest"], "disabled differs")
    none = create(url, "es-none", SCENARIO, "weekly", ["residency", "education"])
    check(none["disabled_subsystems"] == ["education", "residency"], "sorted list")
    advance(url, "es-none", LAST)
    nones = checkpoint(url, "es-none", LAST)["snapshot"]
    check("subsystems" not in nones, "no subsystems key when all disabled")
    check(
        state(url, "es-none")["inactive_agents"] == ["lia"]
        and not any(item.startswith("wage_kitchen_") for item in event_ids(nones)),
        "lia never arrives and is never paid",
    )
    for bad in (["health"], ["education", "education"]):
        create(url, "es-bad", SCENARIO, "weekly", bad, 422)
    create(url, "es-bad", "harbor-works", "steady", ["education"], 422)
    plain = create(url, "es-plain", "harbor-works", "steady", [])
    check(
        "disabled_subsystems" not in plain and "inactive_agents" not in plain,
        "scenarios without subsystems keep their run view",
    )
    check(
        "subsystems" not in checkpoint(url, "es-plain", 0)["snapshot"],
        "no subsystems snapshot key without subsystems",
    )
    parity["noedu24"] = noedu24
    parity["none24"] = nones

    # Forks restore subsystem state, activity and the disabled control.
    fork(url, "es-weekly", "es-weekly-fork", 10)
    check(
        checkpoint(url, "es-weekly-fork", 10)["state_digest"]
        == checkpoint(url, "es-weekly", 10)["state_digest"],
        "fork checkpoint digest",
    )
    advance(url, "es-weekly-fork", LAST)
    check(
        checkpoint(url, "es-weekly-fork", LAST)["state_digest"]
        == weekly24["state_digest"],
        "fork replays to the same digest",
    )
    switched = fork(url, "es-weekly", "es-switch", 12, "lapsed")
    check(switched["disabled_subsystems"] == [], "switch inherits control")
    advance(url, "es-switch", LAST)
    check(
        checkpoint(url, "es-switch", LAST)["state_digest"] == lapsed24["state_digest"],
        "branch-changing fork converges on lapsed",
    )
    child = fork(url, "es-noedu", "es-noedu-fork", 12)
    check(child["disabled_subsystems"] == ["education"], "fork inherits disabled")
    advance(url, "es-noedu-fork", LAST)
    check(
        checkpoint(url, "es-noedu-fork", LAST)["state_digest"]
        == noedu24["state_digest"],
        "disabled fork digest",
    )

    # Interventions accept namespaced events; the parent never changes.
    iv = intervene(url, "es-lapsed", "es-iv", 16, [lesson("iv_lesson", 18, ["rosa"])])
    check(iv["intervention"]["events"][0]["kind"] == "education.lesson", "iv view")
    advance(url, "es-iv", LAST)
    ivs = checkpoint(url, "es-iv", LAST)["snapshot"]
    check(
        "iv_lesson" in event_ids(ivs) and "iv_lesson_progress" in event_ids(ivs),
        "intervention lesson applied",
    )
    check(skill(ivs, "rosa", "letters") > skill(ls, "rosa", "letters"), "iv helps")
    check(
        checkpoint(url, "es-lapsed", LAST)["state_digest"] == lapsed24["state_digest"],
        "parent unchanged",
    )
    intervene(url, "es-noedu", "es-noedu-iv", 16, [lesson("iv_skip", 18, ["rosa"])])
    advance(url, "es-noedu-iv", LAST)
    check(
        "iv_skip" not in event_ids(checkpoint(url, "es-noedu-iv", LAST)["snapshot"]),
        "disabled subsystem intervention skipped",
    )
    for bad in (
        {"tick": 18, "id": "bad", "kind": "health.flu", "agent": "rosa"},
        {"tick": 18, "id": "bad", "kind": "education.exam", "topic": "letters"},
        lesson("bad", 18, ["rosa"], topic="music"),
        lesson("bad", 18, ["noemi", "rosa"]),
        lesson("bad", 18, ["rosa"], visible_to=["noemi"]),
        lesson("bad", 18, ["rosa"], fee=1_000_001),
        lesson("lesson_letters_1", 18, ["rosa"]),
    ):
        intervene(url, "es-lapsed", "es-iv-bad", 16, [bad], 422)
    parity["iv24"] = ivs

    # A failed effect (fee above the learner's balance) rolls the tick back.
    intervene(
        url,
        "es-weekly",
        "es-rollback",
        12,
        [lesson("too_dear", 13, ["rosa"], 1_000_000)],
    )
    before = checkpoint(url, "es-rollback", 12)
    advance(url, "es-rollback", 13, 409)
    advance(url, "es-rollback", LAST, 409)
    check(state(url, "es-rollback")["current_tick"] == 12, "tick rolled back")
    checkpoint(url, "es-rollback", 13, 404)
    rebuilt = checkpoint(url, "es-rollback", 12)
    check(rebuilt == before, "rolled-back checkpoint unchanged")
    # A subsystem conflict (arrival of an active resident) is a 409 as well.
    intervene(
        url,
        "es-weekly",
        "es-conflict",
        9,
        [{"tick": 10, "id": "again", "kind": "residency.arrive", "agent": "lia"}],
    )
    advance(url, "es-conflict", 10, 409)
    check(state(url, "es-conflict")["current_tick"] == 9, "conflict rolled back")
    parity["rollback12"] = rebuilt
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("es-weekly", LAST),
        ("es-lapsed", LAST),
        ("es-noedu", LAST),
        ("es-none", LAST),
        ("es-weekly-fork", LAST),
        ("es-noedu-fork", LAST),
        ("es-iv", LAST),
        ("es-rollback", 12),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result


def verify_pairs(python_url: str, rust_url: str) -> None:
    """The paired benchmark runner forwards the disabled control."""
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/benchmark_pairs.py"),
            "--python-url",
            python_url,
            "--rust-url",
            rust_url,
            "--pair",
            "evening-school:lapsed",
            "--pair",
            "evening-school:weekly:education",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    check(result.returncode == 0, f"benchmark runner: {result.stdout} {result.stderr}")
    report = json.loads(result.stdout)
    check(
        report["summary"]["compared"] == 2
        and report["summary"]["divergent"] == 0
        and [pair.get("disabled_subsystems") for pair in report["pairs"]]
        == [[], ["education"]]
        and all(pair["ticks_compared"] == LAST + 1 for pair in report["pairs"]),
        f"benchmark report: {report}",
    )
