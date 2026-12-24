"""Society view and economic effects for subsystems (Phase 16).

- ``society_view``: read-only jobs, properties and open loans for
  :class:`Context` (sorted, integers and IDs only).
- Effects ``transfer`` (optionally ``up_to`` with a report event),
  ``property_owner``, ``property_tenant`` and ``loan_close``.
- Persistence of ``loan_closures`` and ``cognition_merges`` (see
  ``cognition_merge.py``) in snapshots and forks; both keys appear only when
  rows exist, so other runs keep their digests.

A loan is the scripted ``lend`` event (loan ID = event ID). It is open while
no ``repay`` event for it was recorded and no subsystem closed it. Scripted
``repay``/``overdue`` events of a closed loan are recorded and perceived but
have no other effect. Mirrors ``engines/rust/src/society_effects.rs``.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from psycopg.types.json import Jsonb

import anga_python as core

EFFECTS = frozenset({"transfer", "property_owner", "property_tenant", "loan_close"})
LOAN_STATUSES = ["cancelled", "settled"]
MAX_AMOUNT = 1_000_000_000


# Context view ----------------------------------------------------------------


async def society_view(conn, run_id: str) -> dict[str, tuple[dict[str, Any], ...]]:
    jobs = tuple(
        {
            "job_id": row[0],
            "employer_id": row[1],
            "employee_id": row[2],
            "wage": int(row[3]),
            "pay_every": int(row[4]),
            "started_tick": int(row[5]),
            "ended_tick": None if row[6] is None else int(row[6]),
            "status": row[7],
        }
        for row in await core.fetch_all(
            conn,
            "SELECT job_id, employer_id, employee_id, wage, pay_every, "
            "started_tick, ended_tick, status FROM run_jobs WHERE run_id=%s "
            "ORDER BY job_id",
            (run_id,),
        )
    )
    properties = tuple(
        {
            "property_id": row[0],
            "title": row[1],
            "owner_id": row[2],
            "tenant_id": row[3],
            "rent": int(row[4]),
            "rent_every": int(row[5]),
            "rent_started_tick": int(row[6]),
        }
        for row in await core.fetch_all(
            conn,
            "SELECT property_id, title, owner_id, tenant_id, rent, rent_every, "
            "rent_started_tick FROM run_properties WHERE run_id=%s "
            "ORDER BY property_id",
            (run_id,),
        )
    )
    loans = tuple(
        {
            "loan_id": row[0],
            "lender_id": row[1],
            "borrower_id": row[2],
            "amount": int(row[3]),
            "due_tick": int(row[4]),
            "lent_tick": int(row[5]),
            "overdue": bool(row[6]),
        }
        for row in await core.fetch_all(
            conn,
            "SELECT e.event_id, e.payload->>'from', e.payload->>'to', "
            "(e.payload->>'amount')::bigint, (e.payload->>'due_tick')::bigint, "
            "e.tick, EXISTS (SELECT 1 FROM run_events AS o WHERE o.run_id=e.run_id "
            "AND o.kind='overdue' AND o.payload->>'loan_id'=e.event_id) "
            "FROM run_events AS e WHERE e.run_id=%s AND e.kind='lend' "
            "AND NOT EXISTS (SELECT 1 FROM run_events AS r WHERE r.run_id=e.run_id "
            "AND r.kind='repay' AND r.payload->>'loan_id'=e.event_id) "
            "AND NOT EXISTS (SELECT 1 FROM run_loan_closures AS c "
            "WHERE c.run_id=e.run_id AND c.loan_id=e.event_id) ORDER BY e.event_id",
            (run_id,),
        )
    )
    return {"jobs": jobs, "properties": properties, "loans": loans}


async def loan_closed(conn, run_id: str, loan_id: str) -> bool:
    row = await core.fetch_one(
        conn,
        "SELECT 1 FROM run_loan_closures WHERE run_id=%s AND loan_id=%s",
        (run_id, loan_id),
    )
    return row is not None


# Effects ---------------------------------------------------------------------


async def apply(
    conn, run_id: str, name: str, tick: int, agent_ids: set[str], effect: dict
) -> None:
    from . import subsystem_runtime as runtime

    kind = effect["type"]
    if kind == "transfer":
        runtime.only(
            effect,
            {"type", "from", "to", "amount"},
            frozenset({"up_to", "event_id"}),
        )
        sender = runtime.need_agent(effect, "from", agent_ids)
        receiver = runtime.need_agent(effect, "to", agent_ids)
        amount = runtime.need_int(effect, "amount", 1, MAX_AMOUNT)
        up_to = effect.get("up_to", False)
        event_id = effect.get("event_id")
        if (
            sender == receiver
            or not isinstance(up_to, bool)
            or (event_id is not None and not runtime.valid(event_id))
        ):
            raise HTTPException(503)
        moved = amount
        if up_to:
            row = await core.fetch_one(
                conn,
                "SELECT balance FROM run_agents WHERE run_id=%s AND agent_id=%s",
                (run_id, sender),
            )
            balance = int(row[0]) if row else 0
            moved = max(0, min(amount, balance))
        if moved > 0:
            await core.transfer_balance(conn, run_id, sender, receiver, moved)
        if event_id is not None:
            clash = await core.fetch_one(
                conn,
                "SELECT 1 FROM run_events WHERE run_id=%s AND event_id=%s",
                (run_id, event_id),
            )
            if clash is not None:
                raise HTTPException(409)
            await core.record_derived_event(
                conn,
                run_id,
                tick,
                {
                    "id": event_id,
                    "tick": tick,
                    "kind": f"{name}.transfer",
                    "from": sender,
                    "to": receiver,
                    "requested": amount,
                    "amount": moved,
                },
            )
    elif kind == "property_owner":
        runtime.only(effect, {"type", "property_id", "owner"})
        property_id = runtime.need_id(effect, "property_id")
        owner = runtime.need_agent(effect, "owner", agent_ids)
        row = await core.fetch_one(
            conn,
            "SELECT owner_id FROM run_properties WHERE run_id=%s AND property_id=%s",
            (run_id, property_id),
        )
        if row is None:
            raise HTTPException(409)
        if row[0] == owner:
            return
        await conn.execute(
            "UPDATE run_properties SET owner_id=%s, tenant_id=CASE WHEN "
            "tenant_id=%s THEN NULL ELSE tenant_id END "
            "WHERE run_id=%s AND property_id=%s",
            (owner, owner, run_id, property_id),
        )
    elif kind == "property_tenant":
        runtime.only(effect, {"type", "property_id", "tenant"})
        property_id = runtime.need_id(effect, "property_id")
        tenant = None
        if effect["tenant"] is not None:
            tenant = runtime.need_agent(effect, "tenant", agent_ids)
        row = await core.fetch_one(
            conn,
            "SELECT owner_id, tenant_id FROM run_properties "
            "WHERE run_id=%s AND property_id=%s",
            (run_id, property_id),
        )
        if row is None or (tenant is not None and tenant == row[0]):
            raise HTTPException(409)
        if row[1] == tenant:
            return
        if tenant is None:
            await conn.execute(
                "UPDATE run_properties SET tenant_id=NULL "
                "WHERE run_id=%s AND property_id=%s",
                (run_id, property_id),
            )
        else:
            await conn.execute(
                "UPDATE run_properties SET tenant_id=%s, rent_started_tick=%s "
                "WHERE run_id=%s AND property_id=%s",
                (tenant, tick, run_id, property_id),
            )
    else:  # loan_close
        runtime.only(effect, {"type", "loan_id", "status"})
        loan_id = runtime.need_id(effect, "loan_id")
        status = effect["status"]
        if status not in LOAN_STATUSES:
            raise HTTPException(503)
        lent = await core.fetch_one(
            conn,
            "SELECT 1 FROM run_events WHERE run_id=%s AND kind='lend' AND event_id=%s",
            (run_id, loan_id),
        )
        if lent is None:
            raise HTTPException(409)
        closed = await core.fetch_one(
            conn,
            "SELECT 1 FROM run_events WHERE run_id=%s AND kind='repay' "
            "AND payload->>'loan_id'=%s UNION ALL SELECT 1 FROM run_loan_closures "
            "WHERE run_id=%s AND loan_id=%s",
            (run_id, loan_id, run_id, loan_id),
        )
        if closed is not None:
            return
        await conn.execute(
            "INSERT INTO run_loan_closures (run_id, loan_id, status, tick, subsystem) "
            "VALUES (%s,%s,%s,%s,%s)",
            (run_id, loan_id, status, tick, name),
        )


# Snapshots and forks -----------------------------------------------------------


async def extend_snapshot(conn, run_id: str, snapshot: dict[str, Any]) -> None:
    closures = await core.fetch_all(
        conn,
        "SELECT loan_id, status, tick, subsystem FROM run_loan_closures "
        "WHERE run_id=%s ORDER BY loan_id",
        (run_id,),
    )
    if closures:
        snapshot["loan_closures"] = [
            {
                "loan_id": row[0],
                "status": row[1],
                "tick": int(row[2]),
                "subsystem": row[3],
            }
            for row in closures
        ]
    merges = await core.fetch_all(
        conn,
        "SELECT ordinal, tick, target, agent_id, subject_id, predicate, replaced "
        "FROM cognition_merges WHERE run_id=%s ORDER BY ordinal",
        (run_id,),
    )
    if merges:
        snapshot["cognition_merges"] = [
            {
                "ordinal": int(row[0]),
                "tick": int(row[1]),
                "target": row[2],
                "agent_id": row[3],
                "subject_id": row[4],
                "predicate": row[5],
                "replaced": row[6],
            }
            for row in merges
        ]


async def restore_fork(conn, fork_id: str, snapshot: dict[str, Any]) -> None:
    for item in snapshot.get("loan_closures", []):
        await conn.execute(
            "INSERT INTO run_loan_closures (run_id, loan_id, status, tick, subsystem) "
            "VALUES (%s,%s,%s,%s,%s)",
            (
                fork_id,
                item["loan_id"],
                item["status"],
                int(item["tick"]),
                item["subsystem"],
            ),
        )
    for item in snapshot.get("cognition_merges", []):
        await conn.execute(
            "INSERT INTO cognition_merges (run_id, ordinal, tick, target, agent_id, "
            "subject_id, predicate, replaced) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fork_id,
                int(item["ordinal"]),
                int(item["tick"]),
                item["target"],
                item["agent_id"],
                item["subject_id"],
                item["predicate"],
                Jsonb(item["replaced"]),
            ),
        )
