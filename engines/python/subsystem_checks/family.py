"""Family subsystem on ``tide-house``: wedding vs single branches, the
disabled control, natural death and estate settlement (money conserved),
births of pre-declared residents, provenance of grief, forks, namespaced
interventions and rollback on conflicts."""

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
    state,
)

SCENARIO = "tide-house"
LAST = 24
TOTAL = 974


def total(snapshot: dict[str, Any]) -> int:
    return sum(balances(snapshot).values())


def family(snapshot: dict[str, Any]) -> dict[str, Any]:
    return snapshot["subsystems"]["family"]


def status(snapshot: dict[str, Any]) -> dict[str, tuple[bool, int]]:
    return {
        item["agent_id"]: (item["active"], item["since_tick"])
        for item in snapshot.get("agent_status", [])
    }


def owner(snapshot: dict[str, Any], property_id: str) -> tuple[Any, Any]:
    for item in snapshot["properties"]:
        if item["property_id"] == property_id:
            return item["owner_id"], item["tenant_id"]
    raise AssertionError(f"missing property {property_id}")


def perceived(snapshot: dict[str, Any], agent: str, event_id: str) -> bool:
    return any(
        item["agent_id"] == agent and item["event_id"] == event_id
        for item in snapshot["perceptions"]
    )


def emotions(snapshot: dict[str, Any], tick: int) -> dict[str, str]:
    return {
        item["agent_id"]: item["appraisal"]
        for item in snapshot["emotions"]
        if item["tick"] == tick
    }


def household(snapshot: dict[str, Any], household_id: str) -> dict[str, Any]:
    for item in family(snapshot)["households"]:
        if item["id"] == household_id:
            return item
    raise AssertionError(f"missing household {household_id}")


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    wedding = create(url, "th-wedding", SCENARIO, "wedding")
    check(wedding["disabled_subsystems"] == [], f"wedding view: {wedding}")
    check(wedding["inactive_agents"] == ["iara"], f"unborn iara: {wedding}")
    start = checkpoint(url, "th-wedding", 0)["snapshot"]
    check(
        family(start)["partners"] == [{"a": "davi", "b": "rosa", "since": 0}]
        and family(start)["births"] == 0
        and status(start) == {"iara": (False, 0)},
        f"initial family snapshot: {start.get('subsystems')}",
    )
    parity["start"] = start
    advance(url, "th-wedding", LAST)
    create(url, "th-single", SCENARIO, "single")
    advance(url, "th-single", LAST)

    # Birth of a pre-declared resident joins the parents' household.
    born = checkpoint(url, "th-wedding", 10)["snapshot"]
    check(status(born)["iara"] == (True, 10), f"iara born: {status(born)}")
    check(
        household(born, "casa_rosa")["members"] == ["davi", "iara", "rosa"]
        and {"parent": "rosa", "child": "iara"} in family(born)["kin"],
        f"birth kin and household: {family(born)}",
    )
    check(
        emotions(born, 10) == {"davi": "gift", "rosa": "gift"}
        and {"iara_born_rosa", "iara_born_noemi"} <= memory_ids(born),
        "parents rejoice, witnesses remember",
    )

    w24 = checkpoint(url, "th-wedding", LAST)
    s24 = checkpoint(url, "th-single", LAST)
    ws, ss = w24["snapshot"], s24["snapshot"]
    for snapshot in (ws, ss):
        check(total(snapshot) == TOTAL, f"money conserved: {balances(snapshot)}")
        check(
            status(snapshot)["benedita"] == (False, 16),
            f"natural death at tick 16: {status(snapshot)}",
        )
        check(
            snapshot["loan_closures"]
            == [
                {
                    "loan_id": "loan_mare",
                    "status": "settled",
                    "tick": 16,
                    "subsystem": "family",
                }
            ],
            f"estate settles the loan: {snapshot.get('loan_closures')}",
        )
        job = next(item for item in snapshot["jobs"] if item["job_id"] == "net_mending")
        check(
            job["status"] == "ended" and job["ended_tick"] == 16,
            f"death ends the job: {job}",
        )
        check(
            not any(item == "wage_net_mending_17" for item in event_ids(snapshot)),
            "no wage after the employer died",
        )
        check(
            "loan_mare_repaid" in event_ids(snapshot)
            and not perceived(snapshot, "benedita", "loan_mare_repaid"),
            "the late repay of a closed loan is recorded, unseen by the dead",
        )
        check(
            "family_death_benedita_16_davi" not in memory_ids(snapshot)
            and not perceived(snapshot, "davi", "family_death_benedita_16"),
            "davi (not kin, other household) does not learn of the death",
        )
    # Wedding: Tomás is partner and first heir; he keeps Rosa's rent.
    wes = family(ws)["estates"][0]
    check(
        wes["heirs"]
        == [{"agent": "tomas", "amount": 118}, {"agent": "rosa", "amount": 118}]
        and wes["properties"] == [{"property_id": "casa_mare", "to": "tomas"}]
        and wes["debts"]
        == [
            {
                "loan_id": "loan_mare",
                "lender": "noemi",
                "paid": 120,
                "status": "settled",
            }
        ],
        f"wedding estate: {wes}",
    )
    check(owner(ws, "casa_mare") == ("tomas", "rosa"), "tomas owns, rosa rents")
    check(emotions(ws, 16) == {"rosa": "grief", "tomas": "grief"}, "both grieve")
    check(household(ws, "quarto_tomas")["shortfall"] == 0, "married tomas never short")
    # Single: Rosa inherits everything, stops paying rent; Tomás falls short
    # and never learns of the death.
    ses = family(ss)["estates"][0]
    check(
        ses["heirs"] == [{"agent": "rosa", "amount": 234}]
        and ses["properties"] == [{"property_id": "casa_mare", "to": "rosa"}],
        f"single estate: {ses}",
    )
    check(owner(ss, "casa_mare") == ("rosa", None), "rosa owns her home")
    check(emotions(ss, 16) == {"rosa": "grief"}, "only rosa grieves")
    check(
        not perceived(ss, "tomas", "family_death_benedita_16")
        and "family_death_benedita_16_tomas" not in memory_ids(ss),
        "single tomas has no way to know",
    )
    check(
        household(ss, "quarto_tomas")["shortfall"] == 34
        and balances(ss)["tomas"] == 0
        and "family_shortfall_quarto_tomas_24" in event_ids(ss),
        "tomas alone runs short (up_to never blocks the run)",
    )
    rosa_belief = [
        item
        for item in ss["beliefs"]
        if item["agent_id"] == "rosa" and item["subject_id"] == "casa_mare"
    ]
    check(
        rosa_belief and rosa_belief[0]["value"] == "rosa",
        f"rosa believes she owns the house: {rosa_belief}",
    )
    check(
        balances(ws)["tomas"] == 120
        and balances(ss)["tomas"] == 0
        and balances(ss)["rosa"] - balances(ws)["rosa"] == 136,
        f"endings: wedding {balances(ws)} single {balances(ss)}",
    )
    check(w24["state_digest"] != s24["state_digest"], "branches diverge")
    parity["wedding24"] = w24
    parity["single24"] = s24

    # Disabled control: no births, deaths, households or inheritance.
    off = create(url, "th-off", SCENARIO, "wedding", ["family"])
    check(off["disabled_subsystems"] == ["family"], f"disabled view: {off}")
    advance(url, "th-off", LAST)
    o24 = checkpoint(url, "th-off", LAST)
    os_ = o24["snapshot"]
    check("subsystems" not in os_, "no family state when disabled")
    check(status(os_) == {"iara": (False, 0)}, "iara never born, benedita alive")
    check(
        not any(
            item.startswith(("family_", "wedding", "iara_born"))
            for item in event_ids(os_)
        ),
        "family events skipped",
    )
    check(
        "loan_closures" not in os_
        and owner(os_, "casa_mare") == ("benedita", "rosa")
        and balances(os_)["benedita"] == 248
        and total(os_) == TOTAL,
        f"benedita repays herself and keeps the house: {balances(os_)}",
    )
    check(o24["state_digest"] != w24["state_digest"], "control differs")
    parity["off24"] = o24

    # Forks restore family state and activity; a branch switch converges.
    fork(url, "th-wedding", "th-wedding-fork", 12)
    check(
        checkpoint(url, "th-wedding-fork", 12)["state_digest"]
        == checkpoint(url, "th-wedding", 12)["state_digest"],
        "fork checkpoint digest",
    )
    advance(url, "th-wedding-fork", LAST)
    check(
        checkpoint(url, "th-wedding-fork", LAST)["state_digest"] == w24["state_digest"],
        "fork replays to the same digest",
    )
    switched = fork(url, "th-wedding", "th-switch", 5, "single")
    advance(url, "th-switch", LAST)
    check(
        switched["disabled_subsystems"] == []
        and checkpoint(url, "th-switch", LAST)["state_digest"] == s24["state_digest"],
        "branch-changing fork converges on single",
    )
    child = fork(url, "th-off", "th-off-fork", 12)
    advance(url, "th-off-fork", LAST)
    check(
        child["disabled_subsystems"] == ["family"]
        and checkpoint(url, "th-off-fork", LAST)["state_digest"] == o24["state_digest"],
        "disabled fork digest",
    )

    # Intervention: an earlier scripted death (seen by everyone) on the
    # single branch; the estate pays the loan and Davi now knows.
    death = {
        "tick": 13,
        "id": "iv_death",
        "kind": "family.death",
        "agent": "benedita",
        "text": "Benedita dies in her sleep at the tide house.",
    }
    iv = intervene(url, "th-single", "th-iv", 12, [death])
    check(iv["intervention"]["events"][0]["kind"] == "family.death", "iv view")
    advance(url, "th-iv", LAST)
    ivs = checkpoint(url, "th-iv", LAST)["snapshot"]
    check(
        status(ivs)["benedita"] == (False, 13)
        and "iv_death_estate" in event_ids(ivs)
        and "family_death_benedita_16" not in event_ids(ivs)
        and total(ivs) == TOTAL,
        "scripted death settles at tick 13",
    )
    check(
        {"iv_death_davi", "iv_death_tomas", "iv_death_rosa"} <= memory_ids(ivs)
        and emotions(ivs, 13) == {"rosa": "grief"},
        "witnesses remember; only kin grieve",
    )
    check(
        checkpoint(url, "th-single", LAST)["state_digest"] == s24["state_digest"],
        "parent unchanged",
    )
    intervene(url, "th-off", "th-off-iv", 12, [death])
    advance(url, "th-off-iv", LAST)
    check(
        "iv_death" not in event_ids(checkpoint(url, "th-off-iv", LAST)["snapshot"]),
        "disabled subsystem intervention skipped",
    )
    for bad in (
        {**death, "agent": "ghost"},
        {**death, "id": "d" * 97},
        {"tick": 13, "id": "bad", "kind": "family.adopt", "agent": "iara"},
        {
            "tick": 13,
            "id": "bad",
            "kind": "family.birth",
            "child": "iara",
            "parents": [],
        },
        {
            "tick": 13,
            "id": "bad",
            "kind": "family.partner",
            "a": "tomas",
            "b": "noemi",
            "household": "casa_rosa",
        },
        {
            "tick": 13,
            "id": "bad",
            "kind": "family.partner",
            "a": "tomas",
            "b": "noemi",
            "household": "nowhere",
        },
    ):
        intervene(url, "th-single", "th-iv-bad", 12, [bad], 422)
    parity["iv24"] = ivs

    # Conflicts roll the tick back: a second birth, a second death.
    rebirth = {
        "tick": 14,
        "id": "rebirth",
        "kind": "family.birth",
        "child": "iara",
        "parents": ["rosa"],
    }
    intervene(url, "th-wedding", "th-rollback", 13, [rebirth])
    before = checkpoint(url, "th-rollback", 13)
    advance(url, "th-rollback", 14, 409)
    advance(url, "th-rollback", LAST, 409)
    check(state(url, "th-rollback")["current_tick"] == 13, "birth conflict rolled back")
    checkpoint(url, "th-rollback", 14, 404)
    rebuilt = checkpoint(url, "th-rollback", 13)
    check(rebuilt == before, "rolled-back checkpoint unchanged")
    redeath = {**death, "tick": 18, "id": "redeath"}
    intervene(url, "th-wedding", "th-redeath", 17, [redeath])
    advance(url, "th-redeath", 18, 409)
    check(state(url, "th-redeath")["current_tick"] == 17, "death conflict rolled back")
    parity["rollback13"] = rebuilt
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("th-wedding", LAST),
        ("th-single", LAST),
        ("th-off", LAST),
        ("th-wedding-fork", LAST),
        ("th-switch", LAST),
        ("th-iv", LAST),
        ("th-rollback", 13),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result


def verify_pairs(python_url: str, rust_url: str) -> None:
    """Both branches and the disabled control agree in the paired runner."""
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/benchmark_pairs.py"),
            "--python-url",
            python_url,
            "--rust-url",
            rust_url,
            "--pair",
            "tide-house:wedding",
            "--pair",
            "tide-house:single",
            "--pair",
            "tide-house:wedding:family",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    check(result.returncode == 0, f"benchmark runner: {result.stdout} {result.stderr}")
    report = json.loads(result.stdout)
    check(
        report["summary"]["compared"] == 3
        and report["summary"]["divergent"] == 0
        and [pair.get("disabled_subsystems") for pair in report["pairs"]]
        == [[], [], ["family"]],
        f"benchmark report: {report['summary']}",
    )
