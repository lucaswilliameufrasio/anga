"""Phase 15: retry-safe advance, mixed ownership and worker timing telemetry.

The pure helpers (``advance_decision``, ``timing_summary``, ``awaiting_event``
and ``outcome_event``) are mirrored by ``engines/rust/src/paired.rs`` and
checked against ``packages/fixtures/paired-validation.json``. The async
helpers only use ``conn.execute`` so this module never imports the package
root. Timings are wall-clock telemetry: they never enter snapshots, digests
or the canonical stream.
"""

from __future__ import annotations

from typing import Any

ENGINE = "python"
REPLAY = "replay"
CONFLICT = "conflict"
STALE = "stale"
OUT_OF_RANGE = "out_of_range"
NOOP = "noop"
ADVANCE = "advance"


def advance_decision(
    stored: tuple[int, int | None] | None,
    until_tick: int,
    expected_tick: int | None,
    current_tick: int,
    last_tick: int,
) -> str:
    """Classify an advance request under the run-row lock.

    ``stored`` is the ``(until_tick, expected_tick)`` of an earlier request
    with the same ``request_id``. A stored request wins over every other rule
    so a retry returns the original result even after the run moved on.
    """
    if stored is not None:
        if stored[0] == until_tick and stored[1] == expected_tick:
            return REPLAY
        return CONFLICT
    if expected_tick is not None and expected_tick != current_tick:
        return STALE
    if until_tick < current_tick or until_tick > last_tick:
        return OUT_OF_RANGE
    if until_tick == current_tick:
        return NOOP
    return ADVANCE


def advance_receipt(
    request_id: str | None, expected_tick: int | None, from_tick: int, until_tick: int
) -> dict[str, Any]:
    return {
        "request_id": request_id,
        "expected_tick": expected_tick,
        "from_tick": from_tick,
        "until_tick": until_tick,
    }


def nearest_rank(ordered: list[int], percent: int) -> int:
    """Nearest-rank percentile on an ascending list (integer arithmetic)."""
    rank = (percent * len(ordered) + 99) // 100
    return ordered[max(rank, 1) - 1]


def timing_summary(durations: list[int]) -> dict[str, Any]:
    ordered = sorted(durations)
    if not ordered:
        return {
            "count": 0,
            "total_us": 0,
            "median_us": None,
            "p95_us": None,
            "max_us": None,
        }
    return {
        "count": len(ordered),
        "total_us": sum(ordered),
        "median_us": nearest_rank(ordered, 50),
        "p95_us": nearest_rank(ordered, 95),
        "max_us": ordered[-1],
    }


def awaiting_event(
    message_id: str, tick: int, responder: str, asker: str, subject_id: str
) -> dict[str, Any]:
    """Deterministic record replacing a model reply for a human-owned resident."""
    return {
        "id": f"await_{message_id}_{responder}",
        "kind": "reply_awaiting",
        "tick": tick,
        "message_id": message_id,
        "responder": responder,
        "asker": asker,
        "subject_id": subject_id,
        "owner": "human",
        "outcome": "awaiting",
        "visible_to": [responder, asker],
    }


def outcome_event(
    awaiting: dict[str, Any], tick: int, answer_id: str | None
) -> dict[str, Any]:
    return {
        "id": f"outcome_{awaiting['message_id']}_{awaiting['responder']}",
        "kind": "reply_outcome",
        "tick": tick,
        "message_id": awaiting["message_id"],
        "responder": awaiting["responder"],
        "asker": awaiting["asker"],
        "subject_id": awaiting["subject_id"],
        "outcome": "unanswered" if answer_id is None else "answered",
        "answer_id": answer_id,
        "visible_to": [awaiting["responder"], awaiting["asker"]],
    }


async def _one(conn, sql: str, params=()):
    cursor = await conn.execute(sql, params)
    return await cursor.fetchone()


async def _all(conn, sql: str, params=()):
    cursor = await conn.execute(sql, params)
    return await cursor.fetchall()


async def load_advance_request(conn, run_id: str, request_id: str):
    """Return ``((until_tick, expected_tick), response)`` or ``None``."""
    row = await _one(
        conn,
        "SELECT until_tick, expected_tick, response FROM run_advance_requests "
        "WHERE run_id=%s AND request_id=%s",
        (run_id, request_id),
    )
    if row is None:
        return None
    return (int(row[0]), None if row[1] is None else int(row[1])), row[2]


async def store_advance_request(
    conn,
    run_id: str,
    request_id: str,
    until_tick: int,
    expected_tick: int | None,
    from_tick: int,
    response: dict[str, Any],
    jsonb,
) -> None:
    # The run row is locked, so a concurrent duplicate waits and then replays.
    await conn.execute(
        "INSERT INTO run_advance_requests (run_id, request_id, until_tick, "
        "expected_tick, from_tick, response) VALUES (%s,%s,%s,%s,%s,%s)",
        (run_id, request_id, until_tick, expected_tick, from_tick, jsonb(response)),
    )


async def record_tick_timing(conn, run_id: str, tick: int, duration_us: int) -> None:
    await conn.execute(
        "INSERT INTO run_tick_timings (run_id, tick, engine, duration_us) "
        "VALUES (%s,%s,%s,%s) ON CONFLICT (run_id, tick) DO UPDATE "
        "SET engine=EXCLUDED.engine, duration_us=EXCLUDED.duration_us",
        (run_id, tick, ENGINE, max(0, duration_us)),
    )


async def timings_view(conn, run_id: str) -> dict[str, Any]:
    rows = await _all(
        conn,
        "SELECT tick, duration_us FROM run_tick_timings WHERE run_id=%s ORDER BY tick",
        (run_id,),
    )
    ticks = [{"tick": int(row[0]), "duration_us": int(row[1])} for row in rows]
    return {
        "version": 1,
        "run_id": run_id,
        "engine": ENGINE,
        "unit": "us",
        "ticks": ticks,
        "summary": timing_summary([item["duration_us"] for item in ticks]),
    }


async def active_controller(conn, run_id: str, agent_id: str) -> str | None:
    row = await _one(
        conn,
        "SELECT controller FROM run_slots WHERE run_id=%s AND agent_id=%s",
        (run_id, agent_id),
    )
    return None if row is None else str(row[0])


async def ownership_view(conn, run_id: str, tick: int) -> dict[str, Any]:
    """Per-resident owner derived from slots (human) and model profiles."""
    rows = await _all(
        conn,
        "SELECT a.agent_id, s.controller, s.claimed_tick, p.provider, p.model, p.mode "
        "FROM run_agents a "
        "LEFT JOIN run_slots s ON s.run_id=a.run_id AND s.agent_id=a.agent_id "
        "LEFT JOIN agent_model_profiles p "
        "ON p.run_id=a.run_id AND p.agent_id=a.agent_id "
        "WHERE a.run_id=%s ORDER BY a.agent_id",
        (run_id,),
    )
    residents = []
    counts = {"human": 0, "model": 0, "policy": 0}
    for row in rows:
        if row[1] is not None:
            owner = "human"
        elif row[3] is not None:
            owner = "model"
        else:
            owner = "policy"
        counts[owner] += 1
        residents.append(
            {
                "agent_id": row[0],
                "owner": owner,
                "controller": row[1],
                "claimed_tick": row[2],
                "provider": row[3],
                "model": row[4],
                "mode": row[5],
            }
        )
    return {
        "version": 1,
        "run_id": run_id,
        "tick": tick,
        "residents": residents,
        "counts": counts,
    }


async def reply_outcome_events(conn, run_id: str, tick: int) -> list[dict[str, Any]]:
    """Resolve the previous tick's awaiting replies at this tick boundary.

    A reply counts as answered when the responder sent a participant ``say``
    command to the asker during the awaiting tick (the earliest one by seq).
    """
    previous = tick - 1
    if previous < 1:
        return []
    events = []
    for row in await _all(
        conn,
        "SELECT payload FROM run_events WHERE run_id=%s AND tick=%s "
        "AND kind='reply_awaiting' ORDER BY seq",
        (run_id, previous),
    ):
        awaiting = row[0]
        answer = await _one(
            conn,
            "SELECT event_id FROM run_events WHERE run_id=%s AND tick=%s "
            "AND kind='dialogue' AND payload->>'source'='participant' "
            "AND payload->>'speaker'=%s AND payload->>'to'=%s ORDER BY seq LIMIT 1",
            (run_id, previous, awaiting["responder"], awaiting["asker"]),
        )
        events.append(
            outcome_event(awaiting, tick, None if answer is None else answer[0])
        )
    return events
