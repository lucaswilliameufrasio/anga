"""Culture subsystem on ``lantern-tide``: open gatherings spread a faith and
tolerance by contact, closed ones do not; the disabled control, forks,
interventions and a rollback on a derived-event conflict."""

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

SCENARIO = "lantern-tide"
LAST = 20


def resident(snapshot: dict[str, Any], agent: str) -> dict[str, Any]:
    for item in snapshot["subsystems"]["culture"]["residents"]:
        if item["agent"] == agent:
            return item
    raise AssertionError(f"missing resident {agent}")


def gathering(event_id: str, tick: int, attendees: list[str], **extra):
    return {
        "tick": tick,
        "id": event_id,
        "kind": "culture.gathering",
        "host": "davi",
        "tradition": "lantern_walk",
        "attendees": attendees,
        **extra,
    }


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    create(url, "lt-open", SCENARIO, "open-walks")
    advance(url, "lt-open", LAST)
    create(url, "lt-apart", SCENARIO, "kept-apart")
    advance(url, "lt-apart", LAST)
    o20 = checkpoint(url, "lt-open", LAST)
    a20 = checkpoint(url, "lt-apart", LAST)
    os_, as_ = o20["snapshot"], a20["snapshot"]

    culture_open = os_["subsystems"]["culture"]
    check(
        culture_open["adoptions"]
        == [{"agent": "noemi", "faith": "lantern_path", "previous": None, "tick": 14}],
        f"Noemi adopts the Lantern Path after three open walks: {culture_open['adoptions']}",
    )
    check(
        resident(as_, "noemi")["faith"] is None
        and as_["subsystems"]["culture"]["adoptions"] == [],
        "nobody adopts when the faiths keep apart",
    )
    check(
        resident(os_, "lia")["tolerance"] == 550
        and resident(as_, "lia")["tolerance"] == 450,
        "contact raises tolerance",
    )
    faith = [
        item
        for item in os_["beliefs"]
        if item["agent_id"] == "noemi" and item["predicate"] == "faith"
    ]
    check(
        len(faith) == 1
        and faith[0]["value"] == "lantern_path"
        and faith[0]["valid_from_tick"] == 14,
        f"faith belief: {faith}",
    )
    check(
        any(
            item["agent_id"] == "tomas"
            and item["tick"] == 6
            and item["appraisal"] == "insult"
            for item in os_["emotions"]
        ),
        "an intolerant guest feels out of place",
    )
    check(
        any(
            item["agent_id"] == "noemi" and item["target_id"] == "davi"
            for item in os_["relationships"]
        )
        and not any(
            item["agent_id"] == "noemi" and item["target_id"] == "davi"
            for item in as_["relationships"]
        ),
        "only open walks build ties with the guide",
    )
    # Provenance: closed walks are not perceived by outsiders.
    check(
        not any(
            item["agent_id"] == "noemi" and item["event_id"] == "walk_closed_1"
            for item in as_["perceptions"]
        ),
        "a closed walk is private",
    )
    check(
        "culture_faded_16" in event_ids(os_) and "culture_faded_16" in event_ids(as_),
        "idle devotion fades in both branches",
    )
    check(o20["state_digest"] != a20["state_digest"], "branches diverge")
    parity["open20"] = o20
    parity["apart20"] = a20

    off = create(url, "lt-off", SCENARIO, "open-walks", ["culture"])
    check(off["disabled_subsystems"] == ["culture"], "disabled view")
    advance(url, "lt-off", LAST)
    f20 = checkpoint(url, "lt-off", LAST)
    fs = f20["snapshot"]
    check("subsystems" not in fs, "no culture state")
    check(
        not any(
            item.startswith(("walk_", "blessing_", "culture_"))
            for item in event_ids(fs)
        )
        and not any(item["predicate"] == "faith" for item in fs["beliefs"]),
        "gatherings skipped without culture",
    )
    parity["off20"] = f20

    fork(url, "lt-open", "lt-open-fork", 9)
    advance(url, "lt-open-fork", LAST)
    check(
        checkpoint(url, "lt-open-fork", LAST)["state_digest"] == o20["state_digest"],
        "fork replays to the same digest",
    )
    fork(url, "lt-open", "lt-switch", 5, "kept-apart")
    advance(url, "lt-switch", LAST)
    check(
        checkpoint(url, "lt-switch", LAST)["state_digest"] == a20["state_digest"],
        "branch-changing fork converges on kept-apart",
    )

    # Intervention: Davi invites Noemi and Lia while the faiths keep apart.
    intervene(
        url,
        "lt-apart",
        "lt-invite",
        7,
        [
            gathering("invite_1", 8, ["noemi", "lia"]),
            gathering("invite_2", 11, ["noemi", "lia"]),
            gathering("invite_3", 15, ["noemi", "lia"]),
        ],
    )
    advance(url, "lt-invite", LAST)
    vs = checkpoint(url, "lt-invite", LAST)["snapshot"]
    check(
        resident(vs, "noemi")["faith"] == "lantern_path"
        and resident(vs, "lia")["tolerance"] > resident(as_, "lia")["tolerance"],
        f"invitations: {resident(vs, 'noemi')} {resident(vs, 'lia')}",
    )
    check(
        checkpoint(url, "lt-apart", LAST)["state_digest"] == a20["state_digest"],
        "parent unchanged",
    )
    for bad in (
        gathering("bad", 8, ["noemi"], tradition="sun_dance"),
        gathering("bad", 8, ["davi"]),
        gathering("bad", 8, ["noemi"], visible_to=["davi"]),
        gathering("bad", 8, []),
    ):
        intervene(url, "lt-apart", "lt-bad", 7, [bad], 422)
    parity["invite20"] = vs

    intervene(
        url,
        "lt-apart",
        "lt-clash",
        7,
        [
            {
                "tick": 8,
                "id": "clash_walk_attendance",
                "kind": "message",
                "speaker": "davi",
                "text": "Davi lists who will walk tonight.",
                "importance": 0.4,
                "affect": 0.2,
            },
            gathering("clash_walk", 9, ["noemi"]),
        ],
    )
    advance(url, "lt-clash", 8)
    before = checkpoint(url, "lt-clash", 8)
    advance(url, "lt-clash", 9, 409)
    check(state(url, "lt-clash")["current_tick"] == 8, "gathering tick rolled back")
    check(checkpoint(url, "lt-clash", 8) == before, "checkpoint unchanged")
    parity["clash8"] = before
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("lt-open", LAST),
        ("lt-apart", LAST),
        ("lt-off", LAST),
        ("lt-open-fork", LAST),
        ("lt-invite", LAST),
        ("lt-clash", 8),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result
