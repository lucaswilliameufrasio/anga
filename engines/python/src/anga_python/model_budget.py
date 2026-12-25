"""Model budgets, provider spend, cost accounting and policy snapshots.

Mirrored by ``engines/rust/src/model_budget.rs``; the pure helpers
(``budget_view``, ``is_exhausted``, ``cost_micros``, ``sum_costs``,
``accounting_view`` and ``apply_fork_policy``) are checked against
``packages/fixtures/model-budget-validation.json``. Everything is integer.

One rule decides whether a provider may be called (``is_exhausted``), and one
function (``call_with_budget``) applies it before every provider attempt on a
separate autocommit connection: it serializes the run's provider calls under
a session advisory lock (released when the connection closes, however that
happens) and commits the charge for each attempt, retries included, before
calling the provider. An abandoned request or a rolled-back tick stays charged. See docs/models.md, "Budgets, cost accounting and policy snapshots".
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Awaitable, Callable
from typing import Any

import psycopg

POLICY_REVISION = "respond-v1"
MAX_LIMIT = 9_007_199_254_740_991
MAX_COST = 9_223_372_036_854_775_807
EXHAUSTED_OUTPUT = {
    "action": "wait",
    "text": "",
    "loan_belief": "unknown",
    "evidence_memory_ids": [],
}
LOCK_SQL = "SELECT pg_advisory_lock(hashtextextended('anga.model_budget.' || %s, 0))"
OK = "ok"
EXHAUSTED = "exhausted"
FAILED = "failed"


# Pure helpers --------------------------------------------------------------


def budget_view(
    call_limit: int | None, token_limit: int | None, calls_used: int, tokens_used: int
) -> dict[str, Any]:
    return {
        "call_limit": call_limit,
        "token_limit": token_limit,
        "calls_used": calls_used,
        "tokens_used": tokens_used,
        "calls_remaining": None
        if call_limit is None
        else max(call_limit - calls_used, 0),
        "tokens_remaining": None
        if token_limit is None
        else max(token_limit - tokens_used, 0),
        "exhausted": (call_limit is not None and calls_used >= call_limit)
        or (token_limit is not None and tokens_used >= token_limit),
    }


def is_exhausted(views: list[dict[str, Any]]) -> bool:
    """A provider call is refused when any applicable budget is exhausted."""
    return any(view["exhausted"] for view in views)


def cost_micros(input_tokens: int, output_tokens: int, price: dict[str, Any] | None):
    if price is None:
        return None
    total = (
        input_tokens * price["input_micros_per_million"]
        + output_tokens * price["output_micros_per_million"]
    ) // 1_000_000
    return min(total, MAX_COST)


def sum_costs(costs: list[int | None]) -> int | None:
    if any(cost is None for cost in costs):
        return None
    return min(sum(cost for cost in costs if cost is not None), MAX_COST)


def accounting_view(
    run_id: str,
    tick: int,
    agent_ids: list[str],
    profiles: dict[str, dict[str, Any]],
    run_limits: dict[str, Any] | None,
    agent_limits: dict[str, dict[str, Any]],
    spend: list[dict[str, Any]],
    prices: list[dict[str, Any]],
) -> dict[str, Any]:
    price_of = {(item["provider"], item["model"]): item for item in prices}
    usage = []
    for row in sorted(spend, key=lambda r: (r["agent_id"], r["provider"], r["model"])):
        usage.append(
            {
                **{
                    key: row[key]
                    for key in (
                        "agent_id",
                        "provider",
                        "model",
                        "calls",
                        "input_tokens",
                        "output_tokens",
                    )
                },
                "cost_micros": cost_micros(
                    row["input_tokens"],
                    row["output_tokens"],
                    price_of.get((row["provider"], row["model"])),
                ),
            }
        )

    def totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "calls": sum(row["calls"] for row in rows),
            "input_tokens": sum(row["input_tokens"] for row in rows),
            "output_tokens": sum(row["output_tokens"] for row in rows),
            "cost_micros": sum_costs([row["cost_micros"] for row in rows]),
        }

    def limited(limits: dict[str, Any] | None, rows: list[dict[str, Any]]):
        summary = totals(rows)
        return budget_view(
            None if limits is None else limits["call_limit"],
            None if limits is None else limits["token_limit"],
            summary["calls"],
            summary["input_tokens"] + summary["output_tokens"],
        )

    agents = []
    for agent_id in sorted(agent_ids):
        rows = [row for row in usage if row["agent_id"] == agent_id]
        agents.append(
            {
                "agent_id": agent_id,
                "profile": profiles.get(agent_id),
                "budget": limited(agent_limits.get(agent_id), rows),
                **totals(rows),
            }
        )
    models = []
    for key in sorted({(row["provider"], row["model"]) for row in usage}):
        rows = [row for row in usage if (row["provider"], row["model"]) == key]
        models.append({"provider": key[0], "model": key[1], **totals(rows)})
    return {
        "version": 1,
        "run_id": run_id,
        "tick": tick,
        "revision": POLICY_REVISION,
        "budget": limited(run_limits, usage),
        "agents": agents,
        "usage": usage,
        "models": models,
        "total": totals(usage),
    }


def policy_view(snapshot: dict[str, Any]) -> dict[str, Any]:
    """The policy part of a checkpoint snapshot (compared on fork retries)."""
    return {
        "model_profiles": snapshot.get("model_profiles", []),
        "model_policy": snapshot.get("model_policy"),
    }


def apply_fork_policy(
    snapshot: dict[str, Any], policy: dict[str, Any], tick: int
) -> tuple[int, dict[str, Any]]:
    """Return ``(status, snapshot)`` with a fork's explicit policy switch applied.

    ``status`` is 0 on success, 404 for an unknown resident and 409 for limits
    on a resident without a model profile. The input snapshot is not changed.
    """
    result = copy.deepcopy(snapshot)
    known = {agent["agent_id"] for agent in result["agents"]}
    profiles = {item["agent_id"]: item for item in result.get("model_profiles", [])}
    for item in policy["profiles"]:
        if item["agent_id"] not in known:
            return 404, snapshot
        profiles[item["agent_id"]] = {
            "agent_id": item["agent_id"],
            "provider": item["provider"],
            "model": item["model"],
            "mode": item["mode"],
            "cassette_id": item["cassette_id"],
            "updated_tick": tick,
        }
    current = result.get("model_policy")
    run_limits = None if current is None else current["run_limits"]
    agent_limits = (
        {}
        if current is None
        else {item["agent_id"]: item for item in current["agent_limits"]}
    )
    for item in policy["budgets"]:
        limits = {"call_limit": item["call_limit"], "token_limit": item["token_limit"]}
        cleared = item["call_limit"] is None and item["token_limit"] is None
        agent_id = item["agent_id"]
        if agent_id is None:
            run_limits = None if cleared else limits
            continue
        if agent_id not in known:
            return 404, snapshot
        if agent_id not in profiles:
            return 409, snapshot
        if cleared:
            agent_limits.pop(agent_id, None)
        else:
            agent_limits[agent_id] = {"agent_id": agent_id, **limits}
    result["model_profiles"] = [profiles[key] for key in sorted(profiles)]
    result.pop("model_policy", None)
    if run_limits is not None or agent_limits:
        result["model_policy"] = {
            "revision": POLICY_REVISION,
            "run_limits": run_limits,
            "agent_limits": [agent_limits[key] for key in sorted(agent_limits)],
        }
    return 0, result


# Database helpers ------------------------------------------------------------


async def _one(conn, query: str, params=()):
    cursor = await conn.execute(query, params)
    return await cursor.fetchone()


async def _all(conn, query: str, params=()):
    cursor = await conn.execute(query, params)
    return await cursor.fetchall()


async def budget_views(conn, run_id: str, agent_id: str) -> list[dict[str, Any]]:
    row = await _one(
        conn,
        "SELECT r.call_limit, r.token_limit, a.call_limit, a.token_limit, "
        "COALESCE((SELECT SUM(calls) FROM model_spend WHERE run_id=%(run)s), 0)::bigint, "
        "COALESCE((SELECT SUM(input_tokens + output_tokens) FROM model_spend "
        "WHERE run_id=%(run)s), 0)::bigint, "
        "COALESCE((SELECT SUM(calls) FROM model_spend "
        "WHERE run_id=%(run)s AND agent_id=%(agent)s), 0)::bigint, "
        "COALESCE((SELECT SUM(input_tokens + output_tokens) FROM model_spend "
        "WHERE run_id=%(run)s AND agent_id=%(agent)s), 0)::bigint "
        "FROM (SELECT 1) AS one "
        "LEFT JOIN run_model_budgets r ON r.run_id=%(run)s "
        "LEFT JOIN agent_model_budgets a ON a.run_id=%(run)s AND a.agent_id=%(agent)s",
        {"run": run_id, "agent": agent_id},
    )
    if row is None:
        raise RuntimeError("budget query returned no row")
    return [
        budget_view(row[0], row[1], int(row[4]), int(row[5])),
        budget_view(row[2], row[3], int(row[6]), int(row[7])),
    ]


async def call_with_budget(
    db_url: str,
    run_id: str,
    agent_id: str,
    provider: str,
    model: str,
    attempts: int,
    attempt: Callable[[], Awaitable[tuple[str, dict[str, int]] | None]],
) -> tuple[str, tuple[str, dict[str, int]] | None]:
    """Call the provider under the run's budgets.

    Returns ``(EXHAUSTED, None)`` when a budget is exhausted before the first
    attempt (the provider is never called), ``(FAILED, None)`` when every
    allowed attempt failed or the budget ran out before a retry, and
    ``(OK, (text, usage))`` otherwise. Spend is committed in every case.
    """
    outcome: tuple[str, tuple[str, dict[str, int]] | None] = (FAILED, None)
    conn = await psycopg.AsyncConnection.connect(db_url, autocommit=True)
    async with conn:
        await conn.execute(LOCK_SQL, (run_id,))
        key = (run_id, agent_id, provider, model)
        for index in range(attempts):
            if is_exhausted(await budget_views(conn, run_id, agent_id)):
                if index == 0:
                    outcome = (EXHAUSTED, None)
                break
            await conn.execute(
                "INSERT INTO model_spend (run_id, agent_id, provider, model, calls) "
                "VALUES (%s,%s,%s,%s,1) ON CONFLICT (run_id, agent_id, provider, "
                "model) DO UPDATE SET calls = model_spend.calls + 1",
                key,
            )
            result = await attempt()
            if result is not None:
                await conn.execute(
                    "UPDATE model_spend SET "
                    "input_tokens = input_tokens + %s, "
                    "output_tokens = output_tokens + %s "
                    "WHERE run_id=%s AND agent_id=%s AND provider=%s AND model=%s",
                    (
                        result[1]["input_tokens"],
                        result[1]["output_tokens"],
                        *key,
                    ),
                )
                outcome = (OK, result)
                break
            if index + 1 < attempts:
                await asyncio.sleep(0.05)
    return outcome


async def load_limits(conn, run_id: str):
    row = await _one(
        conn,
        "SELECT call_limit, token_limit FROM run_model_budgets WHERE run_id=%s",
        (run_id,),
    )
    run_limits = None if row is None else {"call_limit": row[0], "token_limit": row[1]}
    agent_limits = {
        item[0]: {"agent_id": item[0], "call_limit": item[1], "token_limit": item[2]}
        for item in await _all(
            conn,
            "SELECT agent_id, call_limit, token_limit FROM agent_model_budgets "
            "WHERE run_id=%s ORDER BY agent_id",
            (run_id,),
        )
    }
    return run_limits, agent_limits


async def extend_snapshot(conn, run_id: str, snapshot: dict[str, Any]) -> None:
    """Add ``model_policy`` only for runs that set a limit (old digests hold)."""
    run_limits, agent_limits = await load_limits(conn, run_id)
    if run_limits is None and not agent_limits:
        return
    snapshot["model_policy"] = {
        "revision": POLICY_REVISION,
        "run_limits": run_limits,
        "agent_limits": [agent_limits[key] for key in sorted(agent_limits)],
    }


async def restore_fork(conn, fork_id: str, snapshot: dict[str, Any]) -> None:
    """Restore limits from a checkpoint; model profiles must already exist."""
    policy = snapshot.get("model_policy")
    if not isinstance(policy, dict):
        return
    limits = policy.get("run_limits")
    if isinstance(limits, dict):
        await conn.execute(
            "INSERT INTO run_model_budgets (run_id, call_limit, token_limit) "
            "VALUES (%s,%s,%s)",
            (fork_id, limits["call_limit"], limits["token_limit"]),
        )
    for item in policy.get("agent_limits", []):
        await conn.execute(
            "INSERT INTO agent_model_budgets (run_id, agent_id, call_limit, "
            "token_limit) VALUES (%s,%s,%s,%s)",
            (fork_id, item["agent_id"], item["call_limit"], item["token_limit"]),
        )


async def set_budget(
    conn,
    run_id: str,
    agent_id: str | None,
    call_limit: int | None,
    token_limit: int | None,
) -> int:
    """Store or clear limits. Returns 0, 404 (unknown agent) or 409 (no profile)."""
    cleared = call_limit is None and token_limit is None
    if agent_id is None:
        if cleared:
            await conn.execute(
                "DELETE FROM run_model_budgets WHERE run_id=%s", (run_id,)
            )
        else:
            await conn.execute(
                "INSERT INTO run_model_budgets (run_id, call_limit, token_limit) "
                "VALUES (%s,%s,%s) ON CONFLICT (run_id) DO UPDATE SET "
                "call_limit=EXCLUDED.call_limit, token_limit=EXCLUDED.token_limit",
                (run_id, call_limit, token_limit),
            )
        return 0
    if (
        await _one(
            conn,
            "SELECT 1 FROM run_agents WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
        is None
    ):
        return 404
    if (
        await _one(
            conn,
            "SELECT 1 FROM agent_model_profiles WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
        is None
    ):
        return 409
    if cleared:
        await conn.execute(
            "DELETE FROM agent_model_budgets WHERE run_id=%s AND agent_id=%s",
            (run_id, agent_id),
        )
    else:
        await conn.execute(
            "INSERT INTO agent_model_budgets (run_id, agent_id, call_limit, "
            "token_limit) VALUES (%s,%s,%s,%s) ON CONFLICT (run_id, agent_id) DO "
            "UPDATE SET call_limit=EXCLUDED.call_limit, "
            "token_limit=EXCLUDED.token_limit",
            (run_id, agent_id, call_limit, token_limit),
        )
    return 0


async def accounting(
    conn, run_id: str, tick: int, prices: list[dict[str, Any]]
) -> dict[str, Any]:
    agent_ids = [
        row[0]
        for row in await _all(
            conn,
            "SELECT agent_id FROM run_agents WHERE run_id=%s ORDER BY agent_id",
            (run_id,),
        )
    ]
    profiles = {
        row[0]: {
            "provider": row[1],
            "model": row[2],
            "mode": row[3],
            "cassette_id": row[4],
            "updated_tick": row[5],
        }
        for row in await _all(
            conn,
            "SELECT agent_id, provider, model, mode, cassette_id, updated_tick "
            "FROM agent_model_profiles WHERE run_id=%s ORDER BY agent_id",
            (run_id,),
        )
    }
    run_limits, agent_limits = await load_limits(conn, run_id)
    spend = [
        {
            "agent_id": row[0],
            "provider": row[1],
            "model": row[2],
            "calls": int(row[3]),
            "input_tokens": int(row[4]),
            "output_tokens": int(row[5]),
        }
        for row in await _all(
            conn,
            "SELECT agent_id, provider, model, calls, input_tokens, output_tokens "
            "FROM model_spend WHERE run_id=%s ORDER BY agent_id, provider, model",
            (run_id,),
        )
    ]
    return accounting_view(
        run_id, tick, agent_ids, profiles, run_limits, agent_limits, spend, prices
    )
