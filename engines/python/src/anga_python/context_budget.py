"""Optional size limit for the memories sent with a model reply.

Without a limit a reply carries every active memory, so its cost grows with
the resident's life. With one, `select` keeps the memories that answer the
question best and fit. Mirrored by engines/rust/src/context_budget.rs; the
pure rules are checked against packages/fixtures/context-budget.json. The
weights come from retrieval-eval/context_budget.py. See docs/models.md,
"Context budget".
"""

from __future__ import annotations

import json
import math
from typing import Any

import anga_python as core

from . import embedding_models
from .embedding import embed, vector_literal

REVISION = "context-v3"
MIN_LIMIT = 1000
MAX_LIMIT = 1_000_000
# No tokenizer is shared by every provider, so size is estimated from UTF-8
# bytes. Two bytes per token overestimates prose and covers compact JSON.
BYTES_PER_TOKEN = 2
# Similarity decides; recency separates memories that are about as similar.
RECENCY_WEIGHT = 0.05


# Pure rules ------------------------------------------------------------------


def estimate_tokens(size: int) -> int:
    return (size + BYTES_PER_TOKEN - 1) // BYTES_PER_TOKEN


def json_size(value: Any) -> int:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return len(text.encode("utf-8"))


def score(distance: float | None, age_ticks: int, ticks_per_day: int) -> float:
    similarity = 0.0 if distance is None else max(0.0, min(1.0, 1.0 - distance / 2.0))
    recency = 2.0 ** (-(age_ticks / float(ticks_per_day)) / 3.0)
    return math.floor((similarity + RECENCY_WEIGHT * recency) * 1e6 + 0.5) / 1e6


def prepare(
    memories: list[dict[str, Any]],
    ranked: dict[str, tuple[float, bool]],
    evidence: str | None,
    prompt: str,
    tick: int,
    ticks_per_day: int,
    outdated: set[str],
) -> list[dict[str, Any]]:
    """Candidates for `select`: dated, without echoes of the question.

    A memory with the text of the question is the question itself, asked now
    or before. It always ranks first and answers nothing, so it is left out
    unless it is pinned or required. `days_ago` counts calendar days, and
    `outdated` marks a memory whose fact was replaced.
    """
    question = prompt.strip()
    today = tick // ticks_per_day
    candidates = []
    for memory in memories:
        value, pinned = ranked.get(memory["memory_id"], (0.0, False))
        required = memory["memory_id"] == evidence
        if memory["text"].strip() == question and not (pinned or required):
            continue
        days_ago = today - memory["created_tick"] // ticks_per_day
        memory = {**memory, "days_ago": days_ago}
        if memory["memory_id"] in outdated:
            memory["outdated"] = True
        candidates.append(
            {
                "memory": memory,
                "score": value,
                "pinned": pinned,
                "required": required,
            }
        )
    return candidates


def select(
    candidates: list[dict[str, Any]], available: int
) -> tuple[list[dict[str, Any]], int]:
    """Memories to send, oldest first, and how many were left out.

    A candidate is `{memory, score, pinned, required}`. Required memories are
    always sent, even above `available` bytes. Pinned ones come next, then the
    rest by score. Repeats of one text (same kind, source and mark) take one place:
    the best-scored entry is sent with `times` and `first_tick`, so "how often"
    can still be answered. An entry that does not fit is skipped, and smaller
    ones after it may still enter.
    """
    ordered = sorted(
        candidates,
        key=lambda item: (
            not item["required"],
            not item["pinned"],
            -item["score"],
            item["memory"]["memory_id"],
        ),
    )
    entries: list[dict[str, Any]] = []
    repeats: dict[tuple[str, str, str, bool], int] = {}
    for item in ordered:
        memory = item["memory"]
        single = item["required"] or item["pinned"]
        key = (
            memory["kind"],
            memory["source"],
            memory["text"],
            "outdated" in memory,
        )
        if not single and key in repeats:
            entry = entries[repeats[key]]
            entry["times"] += 1
            entry["first_tick"] = min(entry["first_tick"], memory["created_tick"])
            continue
        if not single:
            repeats[key] = len(entries)
        entries.append(
            {
                "memory": memory,
                "required": item["required"],
                "times": 1,
                "first_tick": memory["created_tick"],
            }
        )
    sent: list[dict[str, Any]] = []
    covered = 0
    for entry in entries:
        memory = dict(entry["memory"])
        if entry["times"] > 1:
            memory["times"] = entry["times"]
            memory["first_tick"] = entry["first_tick"]
        size = json_size(memory) + 1
        if size > available and not entry["required"]:
            continue
        available -= size
        covered += entry["times"]
        sent.append(memory)
    sent.sort(key=lambda memory: (memory["created_tick"], memory["memory_id"]))
    return sent, len(candidates) - covered


# Database --------------------------------------------------------------------


async def load_limit(conn, run_id: str) -> int | None:
    row = await core.fetch_one(
        conn, "SELECT token_limit FROM run_context_limits WHERE run_id=%s", (run_id,)
    )
    return None if row is None else int(row[0])


async def set_limit(conn, run_id: str, token_limit: int | None) -> None:
    if token_limit is None:
        await conn.execute("DELETE FROM run_context_limits WHERE run_id=%s", (run_id,))
        return
    await conn.execute(
        "INSERT INTO run_context_limits (run_id, token_limit) VALUES (%s,%s) "
        "ON CONFLICT (run_id) DO UPDATE SET token_limit=EXCLUDED.token_limit",
        (run_id, token_limit),
    )


async def extend_snapshot(conn, run_id: str, snapshot: dict[str, Any]) -> None:
    """Add `model_context` only for runs with a limit (old digests hold)."""
    limit = await load_limit(conn, run_id)
    if limit is not None:
        snapshot["model_context"] = {"revision": REVISION, "token_limit": limit}


async def restore_fork(conn, fork_id: str, snapshot: dict[str, Any]) -> None:
    context = snapshot.get("model_context")
    if isinstance(context, dict):
        await set_limit(conn, fork_id, context["token_limit"])


async def rank(
    conn, run_id: str, agent_id: str, tick: int, ticks_per_day: int, prompt: str
) -> dict[str, tuple[float, bool]]:
    """Score and effective pin of every active memory, by memory ID."""
    config = await embedding_models.run_config(conn, run_id)
    query = None
    if embedding_models.is_lexical(config):
        # A question with no indexable word falls back to recency.
        vector = embed(prompt)
        query = None if vector is None else vector_literal(vector)
    else:
        # Memories of the current tick get their vectors at its end otherwise.
        await embedding_models.flush_pending(conn, run_id)
        vectors = await embedding_models.embed_texts(conn, config, [prompt])
        query = vector_literal(vectors[0])
    model = embedding_models.model_key(config)
    rows = await core.fetch_all(
        conn,
        "SELECT m.memory_id, m.created_tick, m.pinned AND NOT EXISTS ("
        "SELECT 1 FROM memory_unpins AS u WHERE u.run_id=m.run_id "
        "AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id "
        "AND u.unpinned_tick <= %(tick)s), "
        "COALESCE(e.embedding, CASE WHEN m.embedding_model=%(model)s "
        "THEN m.embedding END) <=> %(query)s::vector "
        "FROM memories AS m LEFT JOIN memory_embeddings AS e "
        "ON e.run_id=m.run_id AND e.memory_id=m.memory_id "
        "AND e.embedding_model=%(model)s "
        "WHERE m.run_id=%(run)s AND m.agent_id=%(agent)s "
        "AND m.created_tick <= %(tick)s "
        "AND (m.retired_tick IS NULL OR m.retired_tick > %(tick)s)",
        {
            "run": run_id,
            "agent": agent_id,
            "tick": tick,
            "model": model,
            "query": query,
        },
    )
    return {
        row[0]: (
            score(
                None if row[3] is None else float(row[3]),
                tick - int(row[1]),
                ticks_per_day,
            ),
            bool(row[2]),
        )
        for row in rows
    }


async def outdated_memories(conn, run_id: str, agent_id: str, tick: int) -> set[str]:
    """Memories behind beliefs that are no longer held with that value.

    One belief still held with the same value keeps its memory current. Loan
    memories tell what happened, which stays true whatever the loan's status.
    """
    rows = await core.fetch_all(
        conn,
        "SELECT b.evidence_memory_id FROM beliefs AS b LEFT JOIN beliefs AS h "
        "ON h.run_id=b.run_id AND h.agent_id=b.agent_id "
        "AND h.subject_id=b.subject_id AND h.predicate=b.predicate "
        "AND h.value=b.value AND h.valid_from_tick <= %(tick)s "
        "AND (h.valid_until_tick IS NULL OR h.valid_until_tick > %(tick)s) "
        "WHERE b.run_id=%(run)s AND b.agent_id=%(agent)s "
        "AND b.valid_from_tick <= %(tick)s AND b.predicate <> 'loan_status' "
        "GROUP BY b.evidence_memory_id HAVING count(h.value) = 0",
        {"run": run_id, "agent": agent_id, "tick": tick},
    )
    return {row[0] for row in rows}


async def apply(
    conn, data, context: dict[str, Any], ticks_per_day: int
) -> dict[str, Any] | None:
    """Trim `context["memories"]` to the run's limit; None without a limit."""
    limit = await load_limit(conn, data.run_id)
    if limit is None:
        return None
    ranked = await rank(
        conn, data.run_id, data.agent_id, data.tick, ticks_per_day, data.prompt
    )
    outdated = await outdated_memories(conn, data.run_id, data.agent_id, data.tick)
    memories = context["memories"]
    belief = context["loan_belief"]
    evidence = None if belief is None else belief["evidence_memory_id"]
    context["memories"] = []
    context["memories_omitted"] = len(memories)
    system_text, user_text = core.model_context_prompt(data, context)
    fixed = len(system_text.encode("utf-8")) + len(user_text.encode("utf-8"))
    candidates = prepare(
        memories,
        ranked,
        evidence,
        data.prompt,
        data.tick,
        ticks_per_day,
        outdated,
    )
    sent, omitted = select(candidates, limit * BYTES_PER_TOKEN - fixed)
    omitted += len(memories) - len(candidates)
    context["memories"] = sent
    context["memories_omitted"] = omitted
    system_text, user_text = core.model_context_prompt(data, context)
    return {
        "token_limit": limit,
        "estimated_tokens": estimate_tokens(
            len(system_text.encode("utf-8")) + len(user_text.encode("utf-8"))
        ),
        "memories_sent": len(sent),
        "memories_omitted": omitted,
    }
