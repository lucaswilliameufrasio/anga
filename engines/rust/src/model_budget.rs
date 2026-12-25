//! Model budgets, provider spend, cost accounting and policy snapshots.
//!
//! Mirrors `engines/python/src/anga_python/model_budget.py`; the pure helpers
//! (`budget_view`, `is_exhausted`, `cost_micros`, `sum_costs`,
//! `accounting_view` and `apply_fork_policy`) are checked against
//! `packages/fixtures/model-budget-validation.json`. Everything is integer.
//!
//! `call_with_budget` applies the one exhaustion rule before every provider
//! attempt on a separate autocommit connection: it serializes the run's
//! provider calls under a session advisory lock (released when the connection
//! closes, however that happens) and commits the charge for each attempt,
//! retries included, before calling the provider. An abandoned request or a
//! rolled-back tick stays charged. See docs/models.md.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::env;
use std::time::Duration;

use axum::http::StatusCode;
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::Connection;
use sqlx::postgres::PgConnection;

use crate::unavailable;

pub const POLICY_REVISION: &str = "respond-v1";
pub const MAX_LIMIT: i64 = 9_007_199_254_740_991;
const LOCK_SQL: &str = "SELECT pg_advisory_lock(hashtextextended('anga.model_budget.' || $1, 0))";

pub fn exhausted_output() -> Value {
    json!({
        "action": "wait",
        "text": "",
        "loan_belief": "unknown",
        "evidence_memory_ids": [],
    })
}

pub enum Outcome {
    Ok(String, (i64, i64)),
    Exhausted,
    Failed,
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct ForkProfileSpec {
    pub agent_id: String,
    pub provider: String,
    pub model: String,
    pub mode: String,
    #[serde(default)]
    pub cassette_id: Option<String>,
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct ForkBudgetSpec {
    #[serde(default)]
    pub agent_id: Option<String>,
    #[serde(default)]
    pub call_limit: Option<i64>,
    #[serde(default)]
    pub token_limit: Option<i64>,
}

#[derive(Deserialize, Clone, Default)]
#[serde(deny_unknown_fields)]
pub struct ForkPolicy {
    #[serde(default)]
    pub profiles: Vec<ForkProfileSpec>,
    #[serde(default)]
    pub budgets: Vec<ForkBudgetSpec>,
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct ModelPrice {
    pub provider: String,
    pub model: String,
    pub input_micros_per_million: i64,
    pub output_micros_per_million: i64,
}

pub fn valid_limit(value: Option<i64>) -> bool {
    value.is_none_or(|limit| (0..=MAX_LIMIT).contains(&limit))
}

/// Shape checks Python performs while parsing the fork request (422).
pub fn fork_policy_shape_ok(policy: &ForkPolicy) -> bool {
    policy.profiles.len() <= 256
        && policy.budgets.len() <= 257
        && policy.profiles.iter().all(|item| {
            crate::valid_id(&item.agent_id)
                && crate::valid_id(&item.model)
                && crate::one_of(
                    &item.provider,
                    &["local-policy-v1", "openai-compatible", "ollama"],
                )
                && crate::one_of(&item.mode, &["live", "record", "replay"])
                && item.cassette_id.as_deref().is_none_or(crate::valid_id)
        })
        && policy.budgets.iter().all(|item| {
            item.agent_id.as_deref().is_none_or(crate::valid_id)
                && valid_limit(item.call_limit)
                && valid_limit(item.token_limit)
        })
}

// Pure helpers ---------------------------------------------------------------

pub fn budget_view(
    call_limit: Option<i64>,
    token_limit: Option<i64>,
    calls_used: i64,
    tokens_used: i64,
) -> Value {
    json!({
        "call_limit": call_limit,
        "token_limit": token_limit,
        "calls_used": calls_used,
        "tokens_used": tokens_used,
        "calls_remaining": call_limit.map(|limit| (limit - calls_used).max(0)),
        "tokens_remaining": token_limit.map(|limit| (limit - tokens_used).max(0)),
        "exhausted": call_limit.is_some_and(|limit| calls_used >= limit)
            || token_limit.is_some_and(|limit| tokens_used >= limit),
    })
}

/// A provider call is refused when any applicable budget is exhausted.
pub fn is_exhausted(views: &[Value]) -> bool {
    views.iter().any(|view| view["exhausted"] == json!(true))
}

pub fn cost_micros(
    input_tokens: i64,
    output_tokens: i64,
    price: Option<&ModelPrice>,
) -> Option<i64> {
    let price = price?;
    let total = (i128::from(input_tokens) * i128::from(price.input_micros_per_million)
        + i128::from(output_tokens) * i128::from(price.output_micros_per_million))
        / 1_000_000;
    Some(i64::try_from(total).unwrap_or(i64::MAX))
}

pub fn sum_costs(costs: &[Option<i64>]) -> Option<i64> {
    let mut total: i128 = 0;
    for cost in costs {
        total += i128::from((*cost)?);
    }
    Some(i64::try_from(total).unwrap_or(i64::MAX))
}

pub type Limits = (Option<i64>, Option<i64>);

pub struct SpendRow {
    pub agent_id: String,
    pub provider: String,
    pub model: String,
    pub calls: i64,
    pub input_tokens: i64,
    pub output_tokens: i64,
}

fn totals(rows: &[&Value]) -> Value {
    let field = |key: &str| {
        rows.iter()
            .map(|row| row[key].as_i64().unwrap_or(0))
            .sum::<i64>()
    };
    let costs: Vec<Option<i64>> = rows.iter().map(|row| row["cost_micros"].as_i64()).collect();
    json!({
        "calls": field("calls"),
        "input_tokens": field("input_tokens"),
        "output_tokens": field("output_tokens"),
        "cost_micros": sum_costs(&costs),
    })
}

fn limited(limits: Option<&Limits>, rows: &[&Value]) -> Value {
    let summary = totals(rows);
    let (call_limit, token_limit) = limits.copied().unwrap_or((None, None));
    budget_view(
        call_limit,
        token_limit,
        summary["calls"].as_i64().unwrap_or(0),
        summary["input_tokens"].as_i64().unwrap_or(0)
            + summary["output_tokens"].as_i64().unwrap_or(0),
    )
}

#[allow(clippy::too_many_arguments)]
pub fn accounting_view(
    run_id: &str,
    tick: i32,
    agent_ids: &[String],
    profiles: &HashMap<String, Value>,
    run_limits: Option<Limits>,
    agent_limits: &BTreeMap<String, Limits>,
    spend: &[SpendRow],
    prices: &[ModelPrice],
) -> Value {
    let mut ordered: Vec<&SpendRow> = spend.iter().collect();
    ordered.sort_by(|a, b| {
        (&a.agent_id, &a.provider, &a.model).cmp(&(&b.agent_id, &b.provider, &b.model))
    });
    let usage: Vec<Value> = ordered
        .iter()
        .map(|row| {
            let price = prices
                .iter()
                .rev()
                .find(|item| item.provider == row.provider && item.model == row.model);
            json!({
                "agent_id": row.agent_id,
                "provider": row.provider,
                "model": row.model,
                "calls": row.calls,
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
                "cost_micros": cost_micros(row.input_tokens, row.output_tokens, price),
            })
        })
        .collect();
    let mut sorted_agents: Vec<&String> = agent_ids.iter().collect();
    sorted_agents.sort();
    let agents: Vec<Value> = sorted_agents
        .into_iter()
        .map(|agent_id| {
            let rows: Vec<&Value> = usage
                .iter()
                .filter(|row| row["agent_id"] == json!(agent_id))
                .collect();
            let mut entry = totals(&rows);
            entry["agent_id"] = json!(agent_id);
            entry["profile"] = profiles.get(agent_id).cloned().unwrap_or(Value::Null);
            entry["budget"] = limited(agent_limits.get(agent_id), &rows);
            entry
        })
        .collect();
    let keys: BTreeSet<(String, String)> = usage
        .iter()
        .map(|row| {
            (
                row["provider"].as_str().unwrap_or("").to_string(),
                row["model"].as_str().unwrap_or("").to_string(),
            )
        })
        .collect();
    let models: Vec<Value> = keys
        .into_iter()
        .map(|(provider, model)| {
            let rows: Vec<&Value> = usage
                .iter()
                .filter(|row| row["provider"] == json!(provider) && row["model"] == json!(model))
                .collect();
            let mut entry = totals(&rows);
            entry["provider"] = json!(provider);
            entry["model"] = json!(model);
            entry
        })
        .collect();
    let all: Vec<&Value> = usage.iter().collect();
    json!({
        "version": 1,
        "run_id": run_id,
        "tick": tick,
        "revision": POLICY_REVISION,
        "budget": limited(run_limits.as_ref(), &all),
        "agents": agents,
        "usage": usage,
        "models": models,
        "total": totals(&all),
    })
}

/// The policy part of a checkpoint snapshot (compared on fork retries).
pub fn policy_view(snapshot: &Value) -> Value {
    json!({
        "model_profiles": snapshot.get("model_profiles").cloned().unwrap_or_else(|| json!([])),
        "model_policy": snapshot.get("model_policy").cloned().unwrap_or(Value::Null),
    })
}

fn limits_value(
    agent_id: Option<&str>,
    call_limit: Option<i64>,
    token_limit: Option<i64>,
) -> Value {
    let mut value = json!({"call_limit": call_limit, "token_limit": token_limit});
    if let Some(agent_id) = agent_id {
        value["agent_id"] = json!(agent_id);
    }
    value
}

/// Return the snapshot with a fork's explicit policy switch applied, or the
/// status: 404 for an unknown resident, 409 for limits on a resident without
/// a model profile.
pub fn apply_fork_policy(
    snapshot: &Value,
    policy: &ForkPolicy,
    tick: i32,
) -> Result<Value, StatusCode> {
    let mut result = snapshot.clone();
    let known: BTreeSet<String> = snapshot["agents"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|agent| agent["agent_id"].as_str().map(str::to_string))
        .collect();
    let mut profiles: BTreeMap<String, Value> = snapshot
        .get("model_profiles")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .map(|item| {
            (
                item["agent_id"].as_str().unwrap_or("").to_string(),
                item.clone(),
            )
        })
        .collect();
    for item in &policy.profiles {
        if !known.contains(&item.agent_id) {
            return Err(StatusCode::NOT_FOUND);
        }
        profiles.insert(
            item.agent_id.clone(),
            json!({
                "agent_id": item.agent_id,
                "provider": item.provider,
                "model": item.model,
                "mode": item.mode,
                "cassette_id": item.cassette_id,
                "updated_tick": tick,
            }),
        );
    }
    let current = snapshot
        .get("model_policy")
        .filter(|value| value.is_object());
    let mut run_limits = current
        .and_then(|value| value.get("run_limits"))
        .filter(|value| value.is_object())
        .cloned();
    let mut agent_limits: BTreeMap<String, Value> = current
        .and_then(|value| value.get("agent_limits"))
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .map(|item| {
            (
                item["agent_id"].as_str().unwrap_or("").to_string(),
                item.clone(),
            )
        })
        .collect();
    for item in &policy.budgets {
        let cleared = item.call_limit.is_none() && item.token_limit.is_none();
        let Some(agent_id) = item.agent_id.as_deref() else {
            run_limits = (!cleared).then(|| limits_value(None, item.call_limit, item.token_limit));
            continue;
        };
        if !known.contains(agent_id) {
            return Err(StatusCode::NOT_FOUND);
        }
        if !profiles.contains_key(agent_id) {
            return Err(StatusCode::CONFLICT);
        }
        if cleared {
            agent_limits.remove(agent_id);
        } else {
            agent_limits.insert(
                agent_id.to_string(),
                limits_value(Some(agent_id), item.call_limit, item.token_limit),
            );
        }
    }
    let Some(object) = result.as_object_mut() else {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    };
    object.insert(
        "model_profiles".to_string(),
        Value::Array(profiles.into_values().collect()),
    );
    object.remove("model_policy");
    if run_limits.is_some() || !agent_limits.is_empty() {
        object.insert(
            "model_policy".to_string(),
            json!({
                "revision": POLICY_REVISION,
                "run_limits": run_limits,
                "agent_limits": agent_limits.into_values().collect::<Vec<_>>(),
            }),
        );
    }
    Ok(result)
}

// Database helpers -----------------------------------------------------------

type BudgetRow = (
    Option<i64>,
    Option<i64>,
    Option<i64>,
    Option<i64>,
    i64,
    i64,
    i64,
    i64,
);

async fn budget_views(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
) -> Result<Vec<Value>, sqlx::Error> {
    let row: BudgetRow = sqlx::query_as(
        "SELECT r.call_limit, r.token_limit, a.call_limit, a.token_limit, \
         COALESCE((SELECT SUM(calls) FROM model_spend WHERE run_id=$1), 0)::bigint, \
         COALESCE((SELECT SUM(input_tokens + output_tokens) FROM model_spend WHERE run_id=$1), 0)::bigint, \
         COALESCE((SELECT SUM(calls) FROM model_spend WHERE run_id=$1 AND agent_id=$2), 0)::bigint, \
         COALESCE((SELECT SUM(input_tokens + output_tokens) FROM model_spend WHERE run_id=$1 AND agent_id=$2), 0)::bigint \
         FROM (SELECT 1) AS one \
         LEFT JOIN run_model_budgets r ON r.run_id=$1 \
         LEFT JOIN agent_model_budgets a ON a.run_id=$1 AND a.agent_id=$2",
    )
    .bind(run_id)
    .bind(agent_id)
    .fetch_one(&mut *conn)
    .await?;
    Ok(vec![
        budget_view(row.0, row.1, row.4, row.5),
        budget_view(row.2, row.3, row.6, row.7),
    ])
}

/// Call the provider under the run's budgets. `Exhausted` means a budget was
/// exhausted before the first attempt and the provider was never called;
/// `Failed` means every allowed attempt failed or the budget ran out before a
/// retry. Spend is committed in every case.
pub async fn call_with_budget(
    run_id: &str,
    agent_id: &str,
    provider: &str,
    model: &str,
    attempts: i32,
    system_text: &str,
    user_text: &str,
) -> Result<Outcome, StatusCode> {
    let url = env::var("ANGA_DB_URL").map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut conn = PgConnection::connect(&url).await.map_err(unavailable)?;
    sqlx::query(LOCK_SQL)
        .bind(run_id)
        .execute(&mut conn)
        .await
        .map_err(unavailable)?;
    let mut outcome = Outcome::Failed;
    for index in 0..attempts {
        let views = budget_views(&mut conn, run_id, agent_id)
            .await
            .map_err(unavailable)?;
        if is_exhausted(&views) {
            if index == 0 {
                outcome = Outcome::Exhausted;
            }
            break;
        }
        sqlx::query(
            "INSERT INTO model_spend (run_id, agent_id, provider, model, calls) VALUES ($1,$2,$3,$4,1) ON CONFLICT (run_id, agent_id, provider, model) DO UPDATE SET calls = model_spend.calls + 1",
        )
        .bind(run_id)
        .bind(agent_id)
        .bind(provider)
        .bind(model)
        .execute(&mut conn)
        .await
        .map_err(unavailable)?;
        if let Some((text, (input_tokens, output_tokens))) =
            crate::call_rig_once(provider, model, system_text, user_text).await?
        {
            sqlx::query(
                "UPDATE model_spend SET input_tokens = input_tokens + $1, output_tokens = output_tokens + $2 WHERE run_id=$3 AND agent_id=$4 AND provider=$5 AND model=$6",
            )
            .bind(input_tokens)
            .bind(output_tokens)
            .bind(run_id)
            .bind(agent_id)
            .bind(provider)
            .bind(model)
            .execute(&mut conn)
            .await
            .map_err(unavailable)?;
            outcome = Outcome::Ok(text, (input_tokens, output_tokens));
            break;
        }
        if index + 1 < attempts {
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }
    conn.close().await.map_err(unavailable)?;
    Ok(outcome)
}

async fn load_limits(
    conn: &mut PgConnection,
    run_id: &str,
) -> Result<(Option<Limits>, BTreeMap<String, Limits>), sqlx::Error> {
    let run_limits: Option<Limits> =
        sqlx::query_as("SELECT call_limit, token_limit FROM run_model_budgets WHERE run_id=$1")
            .bind(run_id)
            .fetch_optional(&mut *conn)
            .await?;
    let rows: Vec<(String, Option<i64>, Option<i64>)> = sqlx::query_as(
        "SELECT agent_id, call_limit, token_limit FROM agent_model_budgets WHERE run_id=$1 ORDER BY agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let agent_limits = rows
        .into_iter()
        .map(|(agent_id, call_limit, token_limit)| (agent_id, (call_limit, token_limit)))
        .collect();
    Ok((run_limits, agent_limits))
}

/// Add `model_policy` only for runs that set a limit (old digests hold).
pub async fn extend_snapshot(
    conn: &mut PgConnection,
    run_id: &str,
    snapshot: &mut Value,
) -> Result<(), sqlx::Error> {
    let (run_limits, agent_limits) = load_limits(conn, run_id).await?;
    if run_limits.is_none() && agent_limits.is_empty() {
        return Ok(());
    }
    snapshot["model_policy"] = json!({
        "revision": POLICY_REVISION,
        "run_limits": run_limits.map(|(call_limit, token_limit)| limits_value(None, call_limit, token_limit)),
        "agent_limits": agent_limits
            .iter()
            .map(|(agent_id, (call_limit, token_limit))| limits_value(Some(agent_id), *call_limit, *token_limit))
            .collect::<Vec<_>>(),
    });
    Ok(())
}

/// Restore limits from a checkpoint; model profiles must already exist.
pub async fn restore_fork(
    conn: &mut PgConnection,
    fork_id: &str,
    snapshot: &Value,
) -> Result<(), StatusCode> {
    let Some(policy) = snapshot
        .get("model_policy")
        .filter(|value| value.is_object())
    else {
        return Ok(());
    };
    if let Some(limits) = policy.get("run_limits").filter(|value| value.is_object()) {
        sqlx::query(
            "INSERT INTO run_model_budgets (run_id, call_limit, token_limit) VALUES ($1,$2,$3)",
        )
        .bind(fork_id)
        .bind(limits["call_limit"].as_i64())
        .bind(limits["token_limit"].as_i64())
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    for item in policy
        .get("agent_limits")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        sqlx::query(
            "INSERT INTO agent_model_budgets (run_id, agent_id, call_limit, token_limit) VALUES ($1,$2,$3,$4)",
        )
        .bind(fork_id)
        .bind(item["agent_id"].as_str().unwrap_or(""))
        .bind(item["call_limit"].as_i64())
        .bind(item["token_limit"].as_i64())
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    Ok(())
}

/// Store or clear limits. 404 for an unknown resident, 409 without a profile.
pub async fn set_budget(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: Option<&str>,
    call_limit: Option<i64>,
    token_limit: Option<i64>,
) -> Result<(), StatusCode> {
    let cleared = call_limit.is_none() && token_limit.is_none();
    let Some(agent_id) = agent_id else {
        if cleared {
            sqlx::query("DELETE FROM run_model_budgets WHERE run_id=$1")
                .bind(run_id)
                .execute(&mut *conn)
                .await
                .map_err(unavailable)?;
        } else {
            sqlx::query(
                "INSERT INTO run_model_budgets (run_id, call_limit, token_limit) VALUES ($1,$2,$3) ON CONFLICT (run_id) DO UPDATE SET call_limit=EXCLUDED.call_limit, token_limit=EXCLUDED.token_limit",
            )
            .bind(run_id)
            .bind(call_limit)
            .bind(token_limit)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
        return Ok(());
    };
    let agent: Option<(i32,)> =
        sqlx::query_as("SELECT 1 FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(agent_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if agent.is_none() {
        return Err(StatusCode::NOT_FOUND);
    }
    let profile: Option<(i32,)> =
        sqlx::query_as("SELECT 1 FROM agent_model_profiles WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(agent_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if profile.is_none() {
        return Err(StatusCode::CONFLICT);
    }
    if cleared {
        sqlx::query("DELETE FROM agent_model_budgets WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(agent_id)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
    } else {
        sqlx::query(
            "INSERT INTO agent_model_budgets (run_id, agent_id, call_limit, token_limit) VALUES ($1,$2,$3,$4) ON CONFLICT (run_id, agent_id) DO UPDATE SET call_limit=EXCLUDED.call_limit, token_limit=EXCLUDED.token_limit",
        )
        .bind(run_id)
        .bind(agent_id)
        .bind(call_limit)
        .bind(token_limit)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    Ok(())
}

type ProfileRow = (String, String, String, String, Option<String>, i32);
type SpendTuple = (String, String, String, i64, i64, i64);

pub async fn accounting(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    prices: &[ModelPrice],
) -> Result<Value, StatusCode> {
    let agent_ids: Vec<String> =
        sqlx::query_scalar("SELECT agent_id FROM run_agents WHERE run_id=$1 ORDER BY agent_id")
            .bind(run_id)
            .fetch_all(&mut *conn)
            .await
            .map_err(unavailable)?;
    let profile_rows: Vec<ProfileRow> = sqlx::query_as(
        "SELECT agent_id, provider, model, mode, cassette_id, updated_tick FROM agent_model_profiles WHERE run_id=$1 ORDER BY agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let profiles: HashMap<String, Value> = profile_rows
        .into_iter()
        .map(|row| {
            (
                row.0,
                json!({
                    "provider": row.1,
                    "model": row.2,
                    "mode": row.3,
                    "cassette_id": row.4,
                    "updated_tick": row.5,
                }),
            )
        })
        .collect();
    let (run_limits, agent_limits) = load_limits(conn, run_id).await.map_err(unavailable)?;
    let spend_rows: Vec<SpendTuple> = sqlx::query_as(
        "SELECT agent_id, provider, model, calls, input_tokens, output_tokens FROM model_spend WHERE run_id=$1 ORDER BY agent_id, provider, model",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let spend: Vec<SpendRow> = spend_rows
        .into_iter()
        .map(|row| SpendRow {
            agent_id: row.0,
            provider: row.1,
            model: row.2,
            calls: row.3,
            input_tokens: row.4,
            output_tokens: row.5,
        })
        .collect();
    Ok(accounting_view(
        run_id,
        tick,
        &agent_ids,
        &profiles,
        run_limits,
        &agent_limits,
        &spend,
        prices,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURE: &str = include_str!("../../../packages/fixtures/model-budget-validation.json");

    fn opt(value: &Value) -> Option<i64> {
        value.as_i64()
    }

    fn price(value: &Value) -> Option<ModelPrice> {
        serde_json::from_value(value.clone()).ok()
    }

    #[test]
    fn matches_shared_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).unwrap();
        for case in fixture["budget_view"].as_array().unwrap() {
            let args = case["args"].as_array().unwrap();
            let view = budget_view(
                opt(&args[0]),
                opt(&args[1]),
                args[2].as_i64().unwrap(),
                args[3].as_i64().unwrap(),
            );
            assert_eq!(view, case["expected"]);
            assert_eq!(
                is_exhausted(&[view]),
                case["expected"]["exhausted"] == json!(true)
            );
        }
        for case in fixture["cost_micros"].as_array().unwrap() {
            let price = price(&case["price"]);
            let cost = cost_micros(
                case["input_tokens"].as_i64().unwrap(),
                case["output_tokens"].as_i64().unwrap(),
                price.as_ref(),
            );
            assert_eq!(json!(cost), case["expected"]);
        }
        for case in fixture["sum_costs"].as_array().unwrap() {
            let costs: Vec<Option<i64>> =
                case["costs"].as_array().unwrap().iter().map(opt).collect();
            assert_eq!(json!(sum_costs(&costs)), case["expected"]);
        }
        let input = &fixture["accounting"]["input"];
        let agent_ids: Vec<String> = serde_json::from_value(input["agent_ids"].clone()).unwrap();
        let profiles: HashMap<String, Value> =
            serde_json::from_value(input["profiles"].clone()).unwrap();
        let run_limits = input["run_limits"]
            .as_object()
            .map(|limits| (opt(&limits["call_limit"]), opt(&limits["token_limit"])));
        let agent_limits: BTreeMap<String, Limits> = input["agent_limits"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(key, item)| {
                (
                    key.clone(),
                    (opt(&item["call_limit"]), opt(&item["token_limit"])),
                )
            })
            .collect();
        let spend: Vec<SpendRow> = input["spend"]
            .as_array()
            .unwrap()
            .iter()
            .map(|row| SpendRow {
                agent_id: row["agent_id"].as_str().unwrap().to_string(),
                provider: row["provider"].as_str().unwrap().to_string(),
                model: row["model"].as_str().unwrap().to_string(),
                calls: row["calls"].as_i64().unwrap(),
                input_tokens: row["input_tokens"].as_i64().unwrap(),
                output_tokens: row["output_tokens"].as_i64().unwrap(),
            })
            .collect();
        let prices: Vec<ModelPrice> = serde_json::from_value(input["prices"].clone()).unwrap();
        let view = accounting_view(
            input["run_id"].as_str().unwrap(),
            input["tick"].as_i64().unwrap() as i32,
            &agent_ids,
            &profiles,
            run_limits,
            &agent_limits,
            &spend,
            &prices,
        );
        assert_eq!(view, fixture["accounting"]["expected"]);
        for case in fixture["apply_fork_policy"].as_array().unwrap() {
            let policy: ForkPolicy = serde_json::from_value(case["policy"].clone()).unwrap();
            let tick = case["tick"].as_i64().unwrap() as i32;
            match apply_fork_policy(&case["snapshot"], &policy, tick) {
                Ok(result) => {
                    assert_eq!(case["status"], json!(0));
                    assert_eq!(policy_view(&result), case["expected"]);
                }
                Err(status) => assert_eq!(case["status"], json!(status.as_u16())),
            }
        }
    }
}
