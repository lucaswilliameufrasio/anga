"""Missed automatic payments in scenarios that declare subsystems (Phase 16).

Before Phase 16 an automatic ``rent`` or ``wage`` the payer could not afford
failed the tick with 409, which left the run stuck at the previous tick.
Subsystems (illness, disasters, departures) can now empty a payer's purse
between schedules, so in a scenario that declares at least one subsystem the
core replaces such a payment with a ``payment_missed`` event: nothing moves,
no debt is created, and payer and payee perceive the event and remember it.
Scenarios without subsystems keep the 409 (and their digests).

Mirrors ``engines/rust/src/missed_payments.rs``; see docs/composition.md.
"""

from __future__ import annotations

from typing import Any

import anga_python as core

KIND = "payment_missed"


def declares_subsystems(scenario: dict[str, Any]) -> bool:
    raw = scenario.get("subsystems")
    return isinstance(raw, dict) and bool(raw)


async def screen(
    conn, run_id: str, scenario: dict[str, Any], event: dict[str, Any]
) -> dict[str, Any]:
    """Return the scheduled payment, or its ``payment_missed`` replacement."""
    if not declares_subsystems(scenario):
        return event
    row = await core.fetch_one(
        conn,
        "SELECT balance FROM run_agents WHERE run_id=%s AND agent_id=%s",
        (run_id, event["from"]),
    )
    if row is None:
        return event
    balance = int(row[0])
    amount = int(event["amount"])
    if balance >= amount:
        return event
    missed: dict[str, Any] = {
        "id": f"{event['id']}_missed",
        "kind": KIND,
        "tick": event["tick"],
        "payment": event["kind"],
    }
    for key in ("property_id", "job_id"):
        if key in event:
            missed[key] = event[key]
    missed.update(
        {
            "from": event["from"],
            "to": event["to"],
            "amount": amount,
            "available": balance,
            "visible_to": list(event["visible_to"]),
        }
    )
    return missed


def memory_texts(event: dict[str, Any]) -> tuple[str, str]:
    payer = event["from"]
    payee = event["to"]
    amount = int(event["amount"])
    if event["payment"] == "rent":
        what = f"{amount} units rent for {event['property_id']}"
    else:
        what = f"{amount} units of wages ({event['job_id']})"
    return (
        f"I could not pay {payee} {what}; I had only {int(event['available'])}.",
        f"{payer} could not pay me {what}.",
    )


async def remember(conn, run_id: str, event: dict[str, Any], visible: list) -> None:
    """Episodic memories for the payer and payee who perceived the event."""
    payer_text, payee_text = memory_texts(event)
    tick = int(event["tick"])
    for agent_id, text, importance, affect in (
        (event["from"], payer_text, 0.8, 0.4),
        (event["to"], payee_text, 0.7, 0.3),
    ):
        if agent_id not in visible:
            continue
        await core.runtime_create_memory(
            conn,
            run_id,
            f"{event['id']}_{agent_id}",
            agent_id,
            "episodic",
            text,
            "direct",
            [event["id"]],
            importance,
            affect,
            tick,
            False,
        )
