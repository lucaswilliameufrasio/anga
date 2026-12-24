"""Disasters subsystem on ``storm-season``: seeded storms and floods,
warnings with provenance, shelter, repairs, missed wages, mutual aid, the
disabled control, forks, a forced strike intervention, a rollback and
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

SCENARIO = "storm-season"
LAST = 24
TOTAL = 100 + 12 + 300 + 100 + 200


def perceptions(snapshot: dict[str, Any], event_id: str) -> dict[str, Any]:
    return {
        item["agent_id"]: item
        for item in snapshot["perceptions"]
        if item["event_id"] == event_id
    }


def payload(snapshot: dict[str, Any], event_id: str) -> dict[str, Any]:
    for item in snapshot["events"]:
        if item["event_id"] == event_id:
            return item["payload"]
    raise AssertionError(f"missing event {event_id}")


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    alone = create(url, "ss-alone", SCENARIO, "alone")
    check(alone["disabled_subsystems"] == [], f"alone view: {alone}")
    start = checkpoint(url, "ss-alone", 0)["snapshot"]
    check(
        [site["condition"] for site in start["subsystems"]["disasters"]["sites"]]
        == [1000, 1000, 1000],
        f"initial sites: {start['subsystems']}",
    )
    advance(url, "ss-alone", LAST)
    create(url, "ss-neighbours", SCENARIO, "neighbours")
    advance(url, "ss-neighbours", LAST)
    alone24 = checkpoint(url, "ss-alone", LAST)
    help24 = checkpoint(url, "ss-neighbours", LAST)
    als, hes = alone24["snapshot"], help24["snapshot"]

    # The lookout foresees the storm; only the residents he warns know.
    warning = perceptions(als, "disasters_warning_storm_6")
    check(
        sorted(warning) == ["ceci", "naza", "rui", "vito"]
        and warning["vito"]["source"] == "direct"
        and warning["rui"]["source"] == "reported"
        and warning["rui"]["speaker"] == "vito",
        f"warning provenance: {warning}",
    )
    memories = {item["memory_id"]: item for item in als["memories"]}
    check(
        memories["disasters_warning_storm_6_rui"]["kind"] == "prospective"
        and "disasters_warning_storm_6_joao" not in memories,
        "warned residents keep a prospective memory; João was not told",
    )
    storm = payload(als, "disasters_storm_6")
    check(
        storm["warned"] is True
        and storm["severity"] == 2
        and [item["loss"] for item in storm["damage"]] == [30, 30, 30],
        f"a foreseen storm halves the repairs: {storm}",
    )
    check(
        sorted(perceptions(als, "disasters_storm_6"))
        == ["ceci", "joao", "naza", "rui", "vito"],
        "everybody sees the storm",
    )
    check(
        "disasters_storm_6_rui_shelter" in memories
        and any(
            item["agent_id"] == "rui" and item["target_id"] == "vito"
            for item in als["relationships"]
        ),
        "warned residents shelter at the chapel and trust Vito",
    )
    flood = payload(als, "disasters_flood_8")
    check(
        flood["warned"] is False
        and [item["property_id"] for item in flood["damage"]]
        == ["naza_shop", "rui_hut"]
        and [item["loss"] for item in flood["damage"]] == [120, 120],
        f"the flood hits the shore only, unannounced: {flood}",
    )
    griefs = sorted(
        item["agent_id"]
        for item in als["emotions"]
        if item["appraisal"] == "grief" and item["tick"] == 8
    )
    # Rui's grief composes with the gift of automatic aid in the same tick.
    composed = [
        item
        for item in als.get("cognition_merges", [])
        if item["target"] == "emotion"
        and item["agent_id"] == "rui"
        and item["tick"] == 8
        and item["replaced"]["appraisal"] == "grief"
    ]
    check(
        griefs == ["naza"] and len(composed) == 1,
        f"an unforeseen flood brings grief: {griefs} {composed}",
    )
    repair = payload(als, "disasters_flood_8_repair_rui_hut")
    check(
        repair["requested"] == 120 and repair["amount"] == 40,
        f"up_to repairs take only what Rui has: {repair}",
    )
    aid = payload(als, "disasters_flood_8_aid_vito")
    check(aid["to"] == "rui" and aid["amount"] == 10, f"automatic aid: {aid}")

    # Alone, Rui cannot pay Ceci any more; with neighbours he can.
    missed = [item for item in event_ids(als) if item.endswith("_missed")]
    check(
        missed
        == [
            "wage_rui_boat_13_missed",
            "wage_rui_boat_17_missed",
            "wage_rui_boat_21_missed",
        ],
        f"missed wages when alone: {missed}",
    )
    check(
        "wage_rui_boat_13_missed_ceci" in memory_ids(als),
        "Ceci remembers the missed wage",
    )
    check(
        not any(item.endswith("_missed") for item in event_ids(hes))
        and "vito_helps_rui_transfer" in event_ids(hes),
        "neighbours keep the wages flowing",
    )
    for snapshot in (als, hes):
        check(sum(balances(snapshot).values()) == TOTAL, "money is conserved")
    check(
        balances(als)["ceci"] < balances(hes)["ceci"],
        f"Ceci ends poorer alone: {balances(als)} {balances(hes)}",
    )
    check(alone24["state_digest"] != help24["state_digest"], "branches diverge")
    parity["start"] = start
    parity["alone24"] = alone24
    parity["neighbours24"] = help24

    # Disabled control: no strikes, no repairs, scripted aid skipped.
    calm = create(url, "ss-calm", SCENARIO, "neighbours", ["disasters"])
    check(calm["disabled_subsystems"] == ["disasters"], "disabled view")
    advance(url, "ss-calm", LAST)
    calm24 = checkpoint(url, "ss-calm", LAST)
    cs = calm24["snapshot"]
    check("subsystems" not in cs, "no disasters state when disabled")
    check(
        not any(
            item.startswith(("disasters_", "vito_helps", "joao_helps"))
            or item.endswith("_missed")
            for item in event_ids(cs)
        ),
        "no disaster events and every wage paid without disasters",
    )
    check(
        balances(cs) == {"ceci": 42, "joao": 100, "naza": 360, "rui": 10, "vito": 200},
        f"only rent and wages move without disasters: {balances(cs)}",
    )
    parity["calm24"] = calm24

    # Forks replay the seeded disasters; a branch switch converges.
    fork(url, "ss-alone", "ss-alone-fork", 7)
    advance(url, "ss-alone-fork", LAST)
    check(
        checkpoint(url, "ss-alone-fork", LAST)["state_digest"]
        == alone24["state_digest"],
        "fork digest",
    )
    switched = fork(url, "ss-alone", "ss-switch", 8, "neighbours")
    check(switched["disabled_subsystems"] == [], "switch inherits the control")
    advance(url, "ss-switch", LAST)
    check(
        checkpoint(url, "ss-switch", LAST)["state_digest"] == help24["state_digest"],
        "branch-changing fork converges on neighbours",
    )

    # Intervention: a forced fire burns one drawn site.
    intervene(
        url,
        "ss-neighbours",
        "ss-fire",
        10,
        [
            {
                "tick": 11,
                "id": "iv_fire",
                "kind": "disasters.strike",
                "hazard": "fire",
                "severity": 1,
                "text": "Sparks from a forge set a roof alight.",
            }
        ],
    )
    advance(url, "ss-fire", LAST)
    fs = checkpoint(url, "ss-fire", LAST)["snapshot"]
    fire = payload(fs, "iv_fire_damage")
    check(
        fire["hazard"] == "fire" and len(fire["damage"]) == 1,
        f"a fire burns one site: {fire}",
    )
    check(
        checkpoint(url, "ss-neighbours", LAST)["state_digest"]
        == help24["state_digest"],
        "parent unchanged",
    )
    for bad in (
        {"tick": 11, "id": "bad", "kind": "disasters.strike", "hazard": "quake"},
        {
            "tick": 11,
            "id": "bad",
            "kind": "disasters.strike",
            "hazard": "fire",
            "severity": 4,
        },
        {
            "tick": 11,
            "id": "bad",
            "kind": "disasters.aid",
            "from": "rui",
            "to": "rui",
            "amount": 5,
        },
        {
            "tick": 11,
            "id": "bad",
            "kind": "disasters.aid",
            "from": "vito",
            "to": "rui",
            "amount": 0,
        },
        {
            "tick": 11,
            "id": "bad",
            "kind": "disasters.aid",
            "from": "vito",
            "to": "rui",
            "amount": 5,
            "visible_to": ["rui"],
        },
        {"tick": 11, "id": "bad", "kind": "disasters.quake"},
    ):
        intervene(url, "ss-neighbours", "ss-bad", 10, [bad], 422)
    parity["fire24"] = checkpoint(url, "ss-fire", LAST)

    # A derived event whose ID is taken rolls the whole tick back.
    intervene(
        url,
        "ss-alone",
        "ss-rollback",
        10,
        [
            {
                "tick": 11,
                "id": "spark_damage",
                "kind": "message",
                "speaker": "joao",
                "text": "Fire at the shore!",
                "importance": 0.5,
                "affect": 0.2,
            },
            {"tick": 11, "id": "spark", "kind": "disasters.strike", "hazard": "fire"},
        ],
    )
    before = checkpoint(url, "ss-rollback", 10)
    advance(url, "ss-rollback", 11, 409)
    check(state(url, "ss-rollback")["current_tick"] == 10, "tick rolled back")
    check(checkpoint(url, "ss-rollback", 10) == before, "checkpoint unchanged")
    parity["rollback10"] = before
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id, tick in (
        ("ss-alone", LAST),
        ("ss-neighbours", LAST),
        ("ss-calm", LAST),
        ("ss-alone-fork", LAST),
        ("ss-switch", LAST),
        ("ss-fire", LAST),
        ("ss-rollback", 10),
    ):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{tick}"] = checkpoint(url, run_id, tick)
    return result
