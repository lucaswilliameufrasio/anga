"""Missed automatic payments on ``missed-payments`` (core, Phase 16).

In a scenario that declares subsystems, a rent or wage the payer cannot
afford becomes a ``payment_missed`` event: nothing moves, both parties
perceive and remember it, and the run carries on. Covers both branches,
fork, an intervention that funds the tenant, and restart persistence.
"""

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

SCENARIO = "missed-payments"
LAST = 6


def payload(snapshot: dict[str, Any], event_id: str) -> dict[str, Any]:
    for item in snapshot["events"]:
        if item["event_id"] == event_id:
            return item["payload"]
    raise AssertionError(f"missing event {event_id}")


def verify(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    create(url, "mp-short", SCENARIO, "short")
    advance(url, "mp-short", LAST)
    short = checkpoint(url, "mp-short", LAST)
    ss = short["snapshot"]
    ids = event_ids(ss)
    check(
        "rent_loft_1" in ids
        and "wage_deck_1" in ids
        and "rent_loft_3" not in ids
        and "wage_deck_3" not in ids,
        f"paid then missed: {ids}",
    )
    for missed in (
        "rent_loft_3_missed",
        "rent_loft_5_missed",
        "wage_deck_3_missed",
        "wage_deck_5_missed",
    ):
        check(missed in ids, f"missing {missed}")
    rent3 = payload(ss, "rent_loft_3_missed")
    check(
        rent3
        == {
            "id": "rent_loft_3_missed",
            "kind": "payment_missed",
            "tick": 3,
            "payment": "rent",
            "property_id": "loft",
            "from": "tito",
            "to": "olga",
            "amount": 20,
            "available": 5,
            "visible_to": ["tito", "olga"],
        },
        f"missed rent payload: {rent3}",
    )
    wage3 = payload(ss, "wage_deck_3_missed")
    check(
        wage3["payment"] == "wage"
        and wage3["job_id"] == "deck"
        and wage3["available"] == 5
        and "property_id" not in wage3,
        f"missed wage payload: {wage3}",
    )
    check(
        balances(ss) == {"edu": 5, "olga": 120, "tito": 5, "vera": 10},
        f"nothing moves on a missed payment: {balances(ss)}",
    )
    memories = {item["memory_id"]: item for item in ss["memories"]}
    check(
        memories["rent_loft_3_missed_tito"]["text"]
        == "I could not pay olga 20 units rent for loft; I had only 5."
        and memories["rent_loft_3_missed_olga"]["text"]
        == "tito could not pay me 20 units rent for loft."
        and memories["wage_deck_3_missed_vera"]["text"]
        == "edu could not pay me 10 units of wages (deck)."
        and {
            "memory_id": "wage_deck_3_missed_edu",
            "agent_id": "edu",
            "event_id": "wage_deck_3_missed",
        }
        in ss["memory_evidence"],
        "both parties remember the missed payment",
    )
    perceived = {(item["agent_id"], item["event_id"]) for item in ss["perceptions"]}
    check(
        ("olga", "rent_loft_3_missed") in perceived
        and ("tito", "rent_loft_3_missed") in perceived
        and ("vera", "rent_loft_3_missed") not in perceived,
        "only the parties perceive the missed rent",
    )
    check(
        not any(item["payload"]["kind"] == "lend" for item in ss["events"]),
        "no debt is invented",
    )
    parity["short6"] = short

    create(url, "mp-relief", SCENARIO, "relief")
    advance(url, "mp-relief", LAST)
    relief = checkpoint(url, "mp-relief", LAST)
    rs = relief["snapshot"]
    check(
        "rent_loft_3" in event_ids(rs)
        and "rent_loft_3_missed" not in event_ids(rs)
        and "rent_loft_5_missed" in event_ids(rs),
        "the loan covers one rent, not two",
    )
    check(relief["state_digest"] != short["state_digest"], "branches differ")
    parity["relief6"] = relief

    # Forks replay the missed payments to the same digest.
    fork(url, "mp-short", "mp-fork", 2)
    advance(url, "mp-fork", LAST)
    check(
        checkpoint(url, "mp-fork", LAST)["state_digest"] == short["state_digest"],
        "fork digest",
    )
    # An intervention that funds the tenant before the rent turns it paid.
    intervene(
        url,
        "mp-short",
        "mp-iv",
        2,
        [
            {
                "tick": 3,
                "id": "iv_lend",
                "kind": "lend",
                "from": "olga",
                "to": "tito",
                "amount": 40,
                "due_tick": 6,
            }
        ],
    )
    advance(url, "mp-iv", LAST)
    ivs = checkpoint(url, "mp-iv", LAST)["snapshot"]
    check(
        "rent_loft_3" in event_ids(ivs)
        and "rent_loft_5" in event_ids(ivs)
        and "wage_deck_3_missed" in event_ids(ivs),
        f"intervention pays rent: {event_ids(ivs)}",
    )
    check("rent_loft_3_missed_tito" not in memory_ids(ivs), "no missed memory")
    check(state(url, "mp-iv")["current_tick"] == LAST, "intervention finishes")
    parity["iv6"] = checkpoint(url, "mp-iv", LAST)
    return parity


def persisted(url: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for run_id in ("mp-short", "mp-relief", "mp-fork", "mp-iv"):
        result[f"{run_id}:state"] = state(url, run_id)
        result[f"{run_id}:{LAST}"] = checkpoint(url, run_id, LAST)
    return result
