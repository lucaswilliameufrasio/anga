"""Civics subsystem on ``harbor-vote``: campaigns, an election, laws, taxes and
fines, the disabled control, forks, interventions, ``up_to`` fines and a
rollback on a derived-event conflict."""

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

SCENARIO = "harbor-vote"
LAST = 20
TOTAL = 2800


def payload(snapshot: dict[str, Any], event_id: str) -> dict[str, Any]:
    for item in snapshot["events"]:
        if item["event_id"] == event_id:
            return item["payload"]
    raise AssertionError(f"missing event {event_id}")


def civics(snapshot: dict[str, Any]) -> dict[str, Any]:
    return snapshot["subsystems"]["civics"]


def law(event_id: str, tick: int, proposer: str, rule: str, value: int, **extra):
    return {
        "tick": tick,
        "id": event_id,
        "kind": "civics.law",
        "proposer": proposer,
        "rule": rule,
        "value": value,
        **extra,
    }


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    pier = create(url, "hv-pier", SCENARIO, "pier-rally")
    check(pier["disabled_subsystems"] == [], f"pier view: {pier}")
    start = checkpoint(url, "hv-pier", 0)["snapshot"]
    check(
        civics(start)["holder"] is None
        and civics(start)["rules"] == {"tax_rate": 50, "fine": 15},
        f"initial civics state: {civics(start)}",
    )
    advance(url, "hv-pier", LAST)
    create(url, "hv-market", SCENARIO, "market-talk")
    advance(url, "hv-market", LAST)

    tick3 = checkpoint(url, "hv-pier", 3)["snapshot"]
    support = [
        item
        for item in tick3["beliefs"]
        if item["agent_id"] == "ada"
        and item["subject_id"] == "tomas"
        and item["predicate"] == "fit_for_warden"
    ]
    check(
        len(support) == 1
        and support[0]["value"] == "yes"
        and support[0]["confidence"] == 0.54,
        f"campaign belief: {support}",
    )
    trust = [
        item
        for item in tick3["relationships"]
        if item["agent_id"] == "ada" and item["target_id"] == "tomas"
    ]
    check(trust and trust[0]["trust"] == 0.02, f"campaign trust: {trust}")
    # Provenance: only the audience of a campaign perceives and remembers it.
    seen = {
        item["agent_id"]
        for item in tick3["perceptions"]
        if item["event_id"] == "tomas_dock_talk"
    }
    check(seen == {"ada", "cora", "tomas"}, f"campaign perceivers: {seen}")
    check("tomas_dock_talk_lia" not in memory_ids(tick3), "lia never heard the talk")

    p24 = checkpoint(url, "hv-pier", LAST)
    m24 = checkpoint(url, "hv-market", LAST)
    ps, ms = p24["snapshot"], m24["snapshot"]
    pier_result = payload(ps, "warden_vote_result")
    market_result = payload(ms, "warden_vote_result")
    check(
        pier_result["winner"] == "tomas"
        and pier_result["tally"]
        == [{"candidate": "lia", "votes": 2}, {"candidate": "tomas", "votes": 4}]
        and pier_result["enacted"] == {"rule": "tax_rate", "value": 120, "previous": 50}
        and not pier_result["tie_break"],
        f"pier election: {pier_result}",
    )
    check(
        market_result["winner"] == "lia"
        and market_result["enacted"] == {"rule": "fine", "value": 60, "previous": 15},
        f"market election: {market_result}",
    )
    check(
        civics(ps)["holder"] == "tomas"
        and civics(ps)["rules"] == {"tax_rate": 120, "fine": 15}
        and civics(ms)["holder"] == "lia"
        and civics(ms)["rules"] == {"tax_rate": 50, "fine": 60},
        "laws follow the winner's platform",
    )
    pb, mb = balances(ps), balances(ms)
    check(sum(pb.values()) == TOTAL and sum(mb.values()) == TOTAL, "money conserved")
    check(
        pb["ines"] > mb["ines"] and pb["ada"] < mb["ada"],
        f"the pier levy fills the chest: {pb} vs {mb}",
    )
    check(
        payload(ms, "bruno_dumps_2_fine")["amount"] == 60
        and payload(ps, "bruno_dumps_2_fine")["amount"] == 15,
        "the fine follows the law in force",
    )
    votes = {item["memory_id"]: item["text"] for item in ps["memories"]}
    check(
        votes["warden_vote_ada"] == "I voted for tomas for warden; tomas won."
        and votes["warden_vote_bruno"] == "I voted for lia for warden; tomas won.",
        "ballots are remembered by the voter",
    )
    check(
        any(
            item["agent_id"] == "tomas"
            and item["tick"] == 10
            and item["appraisal"] == "gift"
            for item in ps["emotions"]
        ),
        "the winner is pleased",
    )
    check(p24["state_digest"] != m24["state_digest"], "branches diverge")
    parity["pier20"] = p24
    parity["market20"] = m24

    # Disabled control: no elections, taxes or fines.
    off = create(url, "hv-off", SCENARIO, "pier-rally", ["civics"])
    check(off["disabled_subsystems"] == ["civics"], "disabled view")
    advance(url, "hv-off", LAST)
    o24 = checkpoint(url, "hv-off", LAST)
    os_ = o24["snapshot"]
    check("subsystems" not in os_, "no civics state")
    check(
        balances(os_)
        == {
            "ada": 600,
            "bruno": 350,
            "cora": 500,
            "ines": 400,
            "lia": 450,
            "tomas": 500,
        },
        f"no levies without civics: {balances(os_)}",
    )
    check(not any(item.startswith("civics_") for item in event_ids(os_)), "no tax")
    check("warden_vote" not in event_ids(os_), "election skipped")
    parity["off20"] = o24

    # Forks restore the state; a branch switch before tick 7 converges.
    fork(url, "hv-pier", "hv-pier-fork", 8)
    advance(url, "hv-pier-fork", LAST)
    check(
        checkpoint(url, "hv-pier-fork", LAST)["state_digest"] == p24["state_digest"],
        "fork replays to the same digest",
    )
    fork(url, "hv-pier", "hv-switch", 6, "market-talk")
    advance(url, "hv-switch", LAST)
    check(
        checkpoint(url, "hv-switch", LAST)["state_digest"] == m24["state_digest"],
        "branch-changing fork converges on market-talk",
    )

    # Interventions: the holder repeals the levy, a non-holder law fails.
    intervene(
        url,
        "hv-pier",
        "hv-repeal",
        11,
        [
            law("repeal_levy", 12, "tomas", "tax_rate", 0),
            law("lia_fine", 12, "lia", "fine", 0),
        ],
    )
    advance(url, "hv-repeal", LAST)
    rs = checkpoint(url, "hv-repeal", LAST)["snapshot"]
    check(
        civics(rs)["rules"] == {"tax_rate": 0, "fine": 15}
        and [item["passed"] for item in civics(rs)["laws"][-2:]] == [True, False],
        f"repeal: {civics(rs)['laws']}",
    )
    check(
        not any(item.startswith("civics_tax_12") for item in event_ids(rs))
        and balances(rs)["ines"] < pb["ines"],
        "no levy after the repeal",
    )
    check(
        payload(rs, "lia_fine_result")["passed"] is False,
        "a law by a non-holder fails",
    )
    check(
        checkpoint(url, "hv-pier", LAST)["state_digest"] == p24["state_digest"],
        "parent unchanged",
    )
    # A crushing fine is paid with up_to: Bruno pays what he has, no stuck run.
    intervene(
        url,
        "hv-market",
        "hv-ruin",
        11,
        [law("crushing_fine", 12, "lia", "fine", 1_000_000)],
    )
    advance(url, "hv-ruin", LAST)
    us = checkpoint(url, "hv-ruin", LAST)["snapshot"]
    ruin = payload(us, "bruno_dumps_2_fine")
    check(
        ruin["requested"] == 1_000_000 and 0 < ruin["amount"] < 1_000_000,
        f"partial fine: {ruin}",
    )
    check(
        payload(us, "bruno_dumps_3_fine")["amount"] == 0
        and balances(us)["bruno"] == 0
        and sum(balances(us).values()) == TOTAL,
        "an empty purse pays nothing and the run continues",
    )
    for bad in (
        {"tick": 12, "id": "bad", "kind": "civics.election", "visible_to": ["ines"]},
        law("bad", 12, "lia", "curfew", 1),
        law("bad", 12, "lia", "tax_rate", 501),
        {
            "tick": 12,
            "id": "bad",
            "kind": "civics.campaign",
            "candidate": "lia",
            "audience": ["lia"],
        },
        {
            "tick": 12,
            "id": "bad",
            "kind": "civics.candidacy",
            "agent": "ada",
            "value": 1,
        },
        {"tick": 12, "id": "bad", "kind": "civics.offense", "agent": "ghost"},
    ):
        intervene(url, "hv-market", "hv-bad", 11, [bad], 422)
    parity["repeal20"] = rs
    parity["ruin20"] = us

    # A derived result whose ID is already taken rolls the tick back (409).
    intervene(
        url,
        "hv-pier",
        "hv-clash",
        8,
        [
            {
                "tick": 9,
                "id": "snap_vote_result",
                "kind": "message",
                "speaker": "ines",
                "text": "Inês pins a fake result to the board.",
                "importance": 0.5,
                "affect": 0.2,
            },
            {"tick": 10, "id": "snap_vote", "kind": "civics.election"},
        ],
    )
    advance(url, "hv-clash", 9)
    before = checkpoint(url, "hv-clash", 9)
    advance(url, "hv-clash", 10, 409)
    check(state(url, "hv-clash")["current_tick"] == 9, "election tick rolled back")
    checkpoint(url, "hv-clash", 10, 404)
    check(checkpoint(url, "hv-clash", 9) == before, "checkpoint unchanged")
    parity["clash9"] = before
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("hv-pier", LAST),
        ("hv-market", LAST),
        ("hv-off", LAST),
        ("hv-pier-fork", LAST),
        ("hv-repeal", LAST),
        ("hv-ruin", LAST),
        ("hv-clash", 9),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result
