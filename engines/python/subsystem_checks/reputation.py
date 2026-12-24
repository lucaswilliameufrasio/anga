"""Reputation subsystem on ``net-rumor``: a lie spreads with provenance and
distortion, a witness corrects it, hearsay never overwrites a direct belief,
the disabled control, forks, interventions and a rollback on a conflict."""

from typing import Any

from .client import (
    advance,
    check,
    checkpoint,
    create,
    event_ids,
    fork,
    intervene,
    state,
)

SCENARIO = "net-rumor"
LAST = 16


def reputation(snapshot: dict[str, Any]) -> dict[str, Any]:
    return snapshot["subsystems"]["reputation"]


def score(snapshot: dict[str, Any], key: str, agent: str) -> int:
    for item in reputation(snapshot)[key]:
        if item["agent"] == agent:
            return int(item["value"])
    raise AssertionError(f"missing {key} for {agent}")


def nets(snapshot: dict[str, Any], agent: str) -> list[dict[str, Any]]:
    return sorted(
        (
            item
            for item in snapshot["beliefs"]
            if item["agent_id"] == agent
            and item["subject_id"] == "bruno"
            and item["predicate"] == "nets"
        ),
        key=lambda item: item["valid_from_tick"],
    )


def gossip(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item["payload"]
        for item in snapshot["events"]
        if item["kind"] == "reputation.gossip"
    ]


def tell(
    event_id: str, tick: int, speaker: str, listeners: list[str], value: str, **extra
):
    return {
        "tick": tick,
        "id": event_id,
        "kind": "reputation.tell",
        "speaker": speaker,
        "listeners": listeners,
        "subject": "bruno",
        "predicate": "nets",
        "value": value,
        **extra,
    }


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    create(url, "nr-fix", SCENARIO, "corrected")
    advance(url, "nr-fix", LAST)
    create(url, "nr-loose", SCENARIO, "unchecked")
    advance(url, "nr-loose", LAST)
    f24 = checkpoint(url, "nr-fix", LAST)
    l24 = checkpoint(url, "nr-loose", LAST)
    fs, ls = f24["snapshot"], l24["snapshot"]

    for snapshot in (fs, ls):
        # Hearsay never overwrites a direct belief: Noemi keeps what she saw.
        noemi = nets(snapshot, "noemi")
        check(
            len(noemi) == 1
            and noemi[0]["value"] == "returned"
            and noemi[0]["valid_until_tick"] is None,
            f"direct belief kept: {noemi}",
        )
        check(
            any(
                item["listener"] == "noemi" and item["outcome"] == "dismissed"
                for item in gossip(snapshot)
            ),
            "the rumor reached Noemi and was dismissed",
        )
        check(score(snapshot, "credibility", "rosa") < 700, "teller lost credibility")
        # Provenance: Ada never perceived the private tale on the ferry.
        check(
            not any(
                item["agent_id"] == "ada" and item["event_id"] == "cora_tale"
                for item in snapshot["perceptions"]
            ),
            "private tell stays private",
        )
        hearsay = [
            item
            for item in snapshot["perceptions"]
            if item["event_id"].startswith("reputation_gossip_")
        ]
        check(
            hearsay
            and all(
                item["source"] == "reported" and item["speaker"] for item in hearsay
            ),
            "gossip is perceived as reported speech",
        )
        tale = next(
            item
            for item in snapshot["memories"]
            if item["memory_id"] == "cora_tale_rosa"
        )
        check(tale["source"] == "reported", f"hearsay memory source: {tale}")
    check(
        any(
            item["agent_id"] == "bruno" and item["appraisal"] == "insult"
            for item in ls["emotions"]
        ),
        "Bruno is insulted when the rumor reaches him",
    )

    rosa = nets(fs, "rosa")
    check(
        [item["value"] for item in rosa] == ["stole", "returned"]
        and rosa[0]["valid_until_tick"] == 5,
        f"witness correction replaces hearsay: {rosa}",
    )
    check(
        [item["value"] for item in nets(ls, "rosa")] == ["stole"],
        "without the witness Rosa keeps the rumor",
    )
    check(
        score(fs, "standing", "bruno") > 500 > score(ls, "standing", "bruno"),
        "standing recovers only with the correction",
    )
    check(
        score(fs, "credibility", "cora") < score(ls, "credibility", "cora"),
        "the liar loses credibility when corrected",
    )
    check(
        reputation(fs)["corrections"] >= 2 and reputation(ls)["corrections"] == 0,
        "corrections counted",
    )
    check(
        reputation(ls)["lies"] == 2 and any(item["distorted"] for item in gossip(ls)),
        "the retold rumor is distorted",
    )
    check(f24["state_digest"] != l24["state_digest"], "branches diverge")
    parity["fix16"] = f24
    parity["loose16"] = l24

    # Disabled control: nobody forms beliefs about the nets.
    off = create(url, "nr-off", SCENARIO, "unchecked", ["reputation"])
    check(off["disabled_subsystems"] == ["reputation"], "disabled view")
    advance(url, "nr-off", LAST)
    o24 = checkpoint(url, "nr-off", LAST)
    os_ = o24["snapshot"]
    check("subsystems" not in os_, "no reputation state")
    check(
        not any(item["predicate"] == "nets" for item in os_["beliefs"]),
        "no beliefs without reputation",
    )
    check(
        not any(
            item.startswith(("reputation_", "cora_tale")) for item in event_ids(os_)
        ),
        "reputation events skipped",
    )
    parity["off16"] = o24

    fork(url, "nr-loose", "nr-loose-fork", 4)
    advance(url, "nr-loose-fork", LAST)
    check(
        checkpoint(url, "nr-loose-fork", LAST)["state_digest"] == l24["state_digest"],
        "fork replays to the same digest",
    )
    fork(url, "nr-loose", "nr-switch", 3, "corrected")
    advance(url, "nr-switch", LAST)
    check(
        checkpoint(url, "nr-switch", LAST)["state_digest"] == f24["state_digest"],
        "branch-changing fork converges on corrected",
    )

    # Intervention: Noemi speaks up late in the unchecked branch.
    intervene(
        url,
        "nr-loose",
        "nr-late",
        6,
        [tell("late_truth", 7, "noemi", ["rosa", "davi", "ada"], "returned")],
    )
    advance(url, "nr-late", LAST)
    vs = checkpoint(url, "nr-late", LAST)["snapshot"]
    heard = next(
        item["payload"]
        for item in vs["events"]
        if item["event_id"] == "late_truth_heard"
    )
    check(
        {item["outcome"] for item in heard["outcomes"]} == {"corrected"},
        f"late correction: {heard}",
    )
    check(
        score(vs, "standing", "bruno") > score(ls, "standing", "bruno"),
        "late correction helps Bruno",
    )
    for bad in (
        tell("bad", 7, "noemi", ["rosa"], "burned"),
        tell("bad", 7, "noemi", ["noemi"], "returned"),
        tell("bad", 7, "cora", ["rosa"], "stole", distorted_value="stole"),
        tell("bad", 7, "cora", ["rosa"], "stole", visible_to=["cora"]),
        {
            "tick": 7,
            "id": "bad",
            "kind": "reputation.witness",
            "witnesses": [],
            "subject": "bruno",
            "predicate": "nets",
            "value": "returned",
        },
    ):
        intervene(url, "nr-loose", "nr-bad", 6, [bad], 422)
    parity["late16"] = vs

    # A derived ID that is already taken rolls the tick back.
    intervene(
        url,
        "nr-loose",
        "nr-clash",
        6,
        [
            {
                "tick": 7,
                "id": "late_lie_heard",
                "kind": "message",
                "speaker": "cora",
                "text": "Cora shouts across the quay.",
                "importance": 0.4,
                "affect": 0.3,
            },
            tell("late_lie", 8, "cora", ["rosa"], "sold"),
        ],
    )
    advance(url, "nr-clash", 7)
    before = checkpoint(url, "nr-clash", 7)
    advance(url, "nr-clash", 8, 409)
    check(state(url, "nr-clash")["current_tick"] == 7, "tell tick rolled back")
    check(checkpoint(url, "nr-clash", 7) == before, "checkpoint unchanged")
    parity["clash7"] = before
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("nr-fix", LAST),
        ("nr-loose", LAST),
        ("nr-off", LAST),
        ("nr-loose-fork", LAST),
        ("nr-late", LAST),
        ("nr-clash", 7),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result
