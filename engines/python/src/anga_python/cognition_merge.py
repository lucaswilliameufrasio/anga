"""Deterministic same-tick composition of runtime cognition rows (Phase 16).

The runtime helpers for beliefs, relationships and emotions write one row per
key and tick. When a second write for the same key arrives in the same tick
(two subsystems, a subsystem and a core event in either order, or two core
events), the helpers call this module instead of inserting a duplicate:

- emotion (agent, tick): the new appraisal starts from the same-tick
  valence/arousal (no decay) with the usual trait modulation and clamping;
- relationship (agent, target, tick): deltas accumulate on the same-tick row
  (values clamped as usual, accumulated deltas clamped to ``[-1, 1]``);
- belief (agent, subject, predicate, tick): the later write replaces value,
  confidence and evidence; ``settles_memory_id`` keeps the earlier one unless
  the later write settles another memory.

The row always carries the latest contribution; every superseded
contribution is kept in ``cognition_merges`` (ordered by ``ordinal``) so
provenance is never lost. Mirrors ``engines/rust/src/cognition_merge.rs``;
see docs/subsystems.md.
"""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

import anga_python as core


async def record(
    conn,
    run_id: str,
    tick: int,
    target: str,
    agent_id: str,
    subject_id: str | None,
    predicate: str | None,
    replaced: dict[str, Any],
) -> None:
    row = await core.fetch_one(
        conn,
        "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM cognition_merges WHERE run_id=%s",
        (run_id,),
    )
    ordinal = int(row[0]) if row else 1
    await conn.execute(
        "INSERT INTO cognition_merges (run_id, ordinal, tick, target, agent_id, "
        "subject_id, predicate, replaced) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            run_id,
            ordinal,
            tick,
            target,
            agent_id,
            subject_id,
            predicate,
            Jsonb(replaced),
        ),
    )


async def belief(
    conn,
    run_id: str,
    agent_id: str,
    subject_id: str,
    predicate: str,
    value: str,
    confidence: float,
    evidence_memory_id: str,
    tick: int,
    settles_memory_id: str | None,
) -> bool:
    row = await core.fetch_one(
        conn,
        "SELECT value, confidence, evidence_memory_id, settles_memory_id "
        "FROM beliefs WHERE run_id=%s AND agent_id=%s AND subject_id=%s "
        "AND predicate=%s AND valid_from_tick=%s",
        (run_id, agent_id, subject_id, predicate, tick),
    )
    if row is None:
        return False
    await record(
        conn,
        run_id,
        tick,
        "belief",
        agent_id,
        subject_id,
        predicate,
        {
            "value": row[0],
            "confidence": float(row[1]),
            "evidence_memory_id": row[2],
            "settles_memory_id": row[3],
        },
    )
    if settles_memory_id is not None:
        await conn.execute(
            "INSERT INTO memory_unpins (run_id, memory_id, agent_id, unpinned_tick) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (run_id, settles_memory_id, agent_id, tick),
        )
    settles = settles_memory_id if settles_memory_id is not None else row[3]
    await conn.execute(
        "UPDATE beliefs SET value=%s, confidence=%s, evidence_memory_id=%s, "
        "settles_memory_id=%s WHERE run_id=%s AND agent_id=%s AND subject_id=%s "
        "AND predicate=%s AND valid_from_tick=%s",
        (
            value,
            confidence,
            evidence_memory_id,
            settles,
            run_id,
            agent_id,
            subject_id,
            predicate,
            tick,
        ),
    )
    return True


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


async def relationship(
    conn,
    run_id: str,
    agent_id: str,
    target_id: str,
    tick: int,
    delta: float,
    affection_delta: float,
    attraction_delta: float,
    evidence_memory_id: str,
) -> bool:
    row = await core.fetch_one(
        conn,
        "SELECT trust, affection, attraction, delta, affection_delta, "
        "attraction_delta, evidence_memory_id FROM relationships "
        "WHERE run_id=%s AND agent_id=%s AND target_id=%s AND valid_from_tick=%s",
        (run_id, agent_id, target_id, tick),
    )
    if row is None:
        return False
    values = [float(item) for item in row[:6]]
    await record(
        conn,
        run_id,
        tick,
        "relationship",
        agent_id,
        target_id,
        None,
        {
            "trust": values[0],
            "affection": values[1],
            "attraction": values[2],
            "delta": values[3],
            "affection_delta": values[4],
            "attraction_delta": values[5],
            "evidence_memory_id": row[6],
        },
    )
    trust = core.round6(clamp(values[0] + delta, -1.0, 1.0))
    affection = core.round6(clamp(values[1] + affection_delta, -1.0, 1.0))
    attraction = core.round6(clamp(values[2] + attraction_delta, 0.0, 1.0))
    total = core.round6(clamp(values[3] + delta, -1.0, 1.0))
    affection_total = core.round6(clamp(values[4] + affection_delta, -1.0, 1.0))
    attraction_total = core.round6(clamp(values[5] + attraction_delta, -1.0, 1.0))
    await conn.execute(
        "UPDATE relationships SET trust=%s, affection=%s, attraction=%s, delta=%s, "
        "affection_delta=%s, attraction_delta=%s, evidence_memory_id=%s "
        "WHERE run_id=%s AND agent_id=%s AND target_id=%s AND valid_from_tick=%s",
        (
            trust,
            affection,
            attraction,
            total,
            affection_total,
            attraction_total,
            evidence_memory_id,
            run_id,
            agent_id,
            target_id,
            tick,
        ),
    )
    return True


async def emotion(
    conn,
    run_id: str,
    agent_id: str,
    tick: int,
    appraisal: str,
    intensity: float,
    source_memory_id: str,
) -> bool:
    row = await core.fetch_emotion_exact(conn, run_id, agent_id, tick)
    if row is None:
        return False
    previous_valence = float(row[5])
    previous_arousal = float(row[6])
    await record(
        conn,
        run_id,
        tick,
        "emotion",
        agent_id,
        None,
        None,
        {
            "appraisal": row[2],
            "intensity": float(row[3]),
            "source_memory_id": row[4],
            "valence": previous_valence,
            "arousal": previous_arousal,
        },
    )
    traits = await core.fetch_traits(conn, run_id, agent_id, tick)
    extraversion = traits[2]
    neuroticism = traits[4]
    base_valence, base_arousal = core.EMOTION_BASE[appraisal]
    valence_mod = 0.75 + 0.5 * (extraversion if base_valence >= 0.0 else neuroticism)
    arousal_mod = 0.75 + 0.5 * neuroticism
    valence = core.round6(
        clamp(previous_valence + base_valence * intensity * valence_mod, -1.0, 1.0)
    )
    arousal = core.round6(
        clamp(previous_arousal + base_arousal * intensity * arousal_mod, 0.0, 1.0)
    )
    await conn.execute(
        "UPDATE emotion_states SET appraisal=%s, intensity=%s, source_memory_id=%s, "
        "valence=%s, arousal=%s WHERE run_id=%s AND agent_id=%s AND tick=%s",
        (
            appraisal,
            intensity,
            source_memory_id,
            valence,
            arousal,
            run_id,
            agent_id,
            tick,
        ),
    )
    return True
