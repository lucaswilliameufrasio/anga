"""Health subsystem on ``harbor-fever``: rest vs work branches, disabled
control, provenance of illness news, fork, intervention, a rollback and
restart persistence."""

from typing import Any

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

SCENARIO = "harbor-fever"
LAST = 24


def cases(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["agent"]: item for item in snapshot["subsystems"]["health"]["cases"]}


def perceived(snapshot: dict[str, Any], event_id: str) -> list[str]:
    return sorted(
        item["agent_id"]
        for item in snapshot["perceptions"]
        if item["event_id"] == event_id
    )


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    rest = create(url, "hf-rest", SCENARIO, "rest")
    check(rest["disabled_subsystems"] == [], f"rest view: {rest}")
    start = checkpoint(url, "hf-rest", 0)["snapshot"]
    check(
        start["subsystems"]["health"]
        == {"infections": 0, "recoveries": 0, "cases": []},
        f"initial health state: {start['subsystems']}",
    )
    advance(url, "hf-rest", LAST)
    create(url, "hf-work", SCENARIO, "work")
    advance(url, "hf-work", LAST)
    rest24 = checkpoint(url, "hf-rest", LAST)
    work24 = checkpoint(url, "hf-work", LAST)
    rs, ws = rest24["snapshot"], work24["snapshot"]

    # Incubation: exposed at tick 2, ill at tick 4, seen only by place-mates.
    tick3 = checkpoint(url, "hf-rest", 3)["snapshot"]
    check(cases(tick3)["tomas"]["status"] == "exposed", "incubating at tick 3")
    check(
        perceived(rs, "health_ill_tomas_4") == ["bia", "caua", "lara", "tomas"],
        f"illness witnesses: {perceived(rs, 'health_ill_tomas_4')}",
    )
    beliefs = {
        (item["agent_id"], item["subject_id"]): item["value"]
        for item in checkpoint(url, "hf-rest", 4)["snapshot"]["beliefs"]
        if item["predicate"] == "health"
    }
    check(
        beliefs
        == {
            ("bia", "tomas"): "sick",
            ("caua", "tomas"): "sick",
            ("lara", "tomas"): "sick",
        },
        f"place-mates believe Tomás is sick, Inês does not know: {beliefs}",
    )
    check("health_ill_tomas_4_ines" not in memory_ids(rs), "no hearsay memory")

    # Rest branch: Tomás stays home, loses half a wage, nobody else falls ill.
    rc = cases(rs)
    check(
        sorted(rc) == ["tomas"]
        and rc["tomas"]["status"] == "recovered"
        and rc["tomas"]["missed_work"] == 1
        and rc["tomas"]["cared"] == 2
        and rs["subsystems"]["health"]["infections"] == 1,
        f"rest branch contains the fever: {rc}",
    )
    check(
        "health_recovered_tomas_8" in event_ids(rs)
        and "health_docked_boat_tomas_5" in event_ids(rs),
        "rest speeds recovery and docks the wage",
    )
    absence = next(
        item["payload"]
        for item in rs["events"]
        if item["event_id"] == "health_absence_boat_tomas_5"
    )
    check(
        absence["docked"] == 10 and absence["employer"] == "caua",
        f"absence: {absence}",
    )
    care = [
        item
        for item in rs["relationships"]
        if item["agent_id"] == "tomas" and item["target_id"] == "ines"
    ]
    check(care and care[0]["trust"] == 0.08, f"care builds trust: {care}")
    check(
        any(
            item["agent_id"] == "tomas" and item["appraisal"] == "gift"
            for item in rs["emotions"]
        ),
        "care is appraised as a gift",
    )

    # Work branch: Tomás keeps working and the fever spreads.
    wc = cases(ws)
    check(
        ws["subsystems"]["health"]["infections"] == 5
        and wc["caua"]["source"] == "tomas"
        and wc["caua"]["place"] == "boat"
        and wc["ines"]["source"] == "bia"
        and wc["ines"]["place"] == "market"
        and wc["tomas"]["missed_work"] == 0,
        f"work branch spreads the fever: {wc}",
    )
    check(
        perceived(ws, "health_exposed_5") == [],
        "exposure is invisible to residents",
    )
    check(
        "health_docked_boat_lara_21" in event_ids(ws),
        "a severely ill deckhand is off work",
    )
    check(rest24["state_digest"] != work24["state_digest"], "branches diverge")
    check(
        balances(rs)
        == {"bia": 150, "caua": 170, "ines": 270, "lara": 240, "tomas": 290}
        and balances(ws)
        == {"bia": 150, "caua": 170, "ines": 270, "lara": 230, "tomas": 300},
        f"balances: {balances(rs)} {balances(ws)}",
    )
    parity["start"] = start
    parity["rest24"] = rest24
    parity["work24"] = work24

    # Disabled control: no illness, no care, no docked wages.
    off = create(url, "hf-off", SCENARIO, "work", ["health"])
    check(off["disabled_subsystems"] == ["health"], "disabled view")
    advance(url, "hf-off", LAST)
    off24 = checkpoint(url, "hf-off", LAST)
    os_ = off24["snapshot"]
    check("subsystems" not in os_, "no health state when disabled")
    check(
        not any(
            item.startswith(("health_", "tomas_", "ines_")) for item in event_ids(os_)
        ),
        "health events skipped",
    )
    check(
        balances(os_)
        == {"bia": 150, "caua": 160, "ines": 250, "lara": 240, "tomas": 320},
        f"only wages move without health: {balances(os_)}",
    )
    check(off24["state_digest"] != work24["state_digest"], "control differs")
    parity["off24"] = off24

    # Forks restore the health state mid-outbreak.
    fork(url, "hf-work", "hf-work-fork", 10)
    check(
        checkpoint(url, "hf-work-fork", 10)["state_digest"]
        == checkpoint(url, "hf-work", 10)["state_digest"],
        "fork checkpoint digest",
    )
    advance(url, "hf-work-fork", LAST)
    check(
        checkpoint(url, "hf-work-fork", LAST)["state_digest"] == work24["state_digest"],
        "fork replays to the same digest",
    )

    # Intervention: Tomás rests after all, so the outbreak never starts.
    intervene(
        url,
        "hf-work",
        "hf-iv",
        4,
        [
            {
                "tick": 5,
                "id": "iv_rest",
                "kind": "health.rest",
                "agent": "tomas",
                "until": 12,
                "visible_to": ["tomas"],
            }
        ],
    )
    advance(url, "hf-iv", LAST)
    ivs = checkpoint(url, "hf-iv", LAST)["snapshot"]
    check(
        ivs["subsystems"]["health"]["infections"] == 1
        and "iv_rest_tomas" in memory_ids(ivs),
        f"intervention contains the outbreak: {ivs['subsystems']['health']}",
    )
    check(
        checkpoint(url, "hf-work", LAST)["state_digest"] == work24["state_digest"],
        "parent unchanged",
    )
    for bad in (
        {"tick": 5, "id": "bad", "kind": "health.rest", "agent": "tomas", "until": 3},
        {"tick": 5, "id": "bad", "kind": "health.rest", "agent": "tomas", "until": 99},
        {
            "tick": 5,
            "id": "bad",
            "kind": "health.care",
            "caregiver": "ines",
            "patient": "ines",
        },
        {
            "tick": 5,
            "id": "bad",
            "kind": "health.care",
            "caregiver": "ines",
            "patient": "tomas",
            "visible_to": ["ines"],
        },
        {"tick": 5, "id": "bad", "kind": "health.infect", "agent": "ghost"},
        {
            "tick": 5,
            "id": "bad",
            "kind": "health.infect",
            "agent": "bia",
            "severity": 4,
        },
        {"tick": 5, "id": "bad", "kind": "health.vaccinate", "agent": "bia"},
    ):
        intervene(url, "hf-work", "hf-iv-bad", 4, [bad], 422)
    parity["iv24"] = checkpoint(url, "hf-iv", LAST)

    # A derived event whose ID is already taken rolls the whole tick back.
    intervene(
        url,
        "hf-work",
        "hf-rollback",
        6,
        [
            {
                "tick": 7,
                "id": "visit_care",
                "kind": "message",
                "speaker": "bia",
                "text": "Inês is coming.",
                "importance": 0.4,
                "affect": 0.1,
            },
            {
                "tick": 7,
                "id": "visit",
                "kind": "health.care",
                "caregiver": "ines",
                "patient": "tomas",
            },
        ],
    )
    before = checkpoint(url, "hf-rollback", 6)
    advance(url, "hf-rollback", 7, 409)
    check(state(url, "hf-rollback")["current_tick"] == 6, "tick rolled back")
    check(checkpoint(url, "hf-rollback", 6) == before, "checkpoint unchanged")
    parity["rollback6"] = before
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("hf-rest", LAST),
        ("hf-work", LAST),
        ("hf-off", LAST),
        ("hf-work-fork", LAST),
        ("hf-iv", LAST),
        ("hf-rollback", 6),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result
