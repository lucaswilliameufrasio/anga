//! Optional size limit for the memories sent with a model reply.
//!
//! Mirrors `engines/python/src/anga_python/context_budget.py`; the pure rules
//! (`score` and `select`) are checked against
//! `packages/fixtures/context-budget.json`. See docs/models.md, "Context
//! budget".

use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};

use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::postgres::PgConnection;

use crate::embedding::{embed, vector_literal};
use crate::{ModelRespondRequest, embedding_models, model_context_prompt, round6, unavailable};

pub const REVISION: &str = "context-v3";
const MIN_LIMIT: i32 = 1000;
const MAX_LIMIT: i32 = 1_000_000;
/// No tokenizer is shared by every provider, so size is estimated from UTF-8
/// bytes. Two bytes per token overestimates prose and covers compact JSON.
const BYTES_PER_TOKEN: i64 = 2;
/// Similarity decides; recency separates memories that are about as similar.
const RECENCY_WEIGHT: f64 = 0.05;

pub fn valid_limit(value: Option<i32>) -> bool {
    value.is_none_or(|limit| (MIN_LIMIT..=MAX_LIMIT).contains(&limit))
}

// Pure rules -----------------------------------------------------------------

fn estimate_tokens(size: i64) -> i64 {
    (size + BYTES_PER_TOKEN - 1) / BYTES_PER_TOKEN
}

fn score(distance: Option<f64>, age_ticks: i32, ticks_per_day: i32) -> f64 {
    let similarity = distance.map_or(0.0, |value| (1.0 - value / 2.0).clamp(0.0, 1.0));
    let recency = 2.0_f64.powf(-(f64::from(age_ticks) / f64::from(ticks_per_day)) / 3.0);
    round6(similarity + RECENCY_WEIGHT * recency)
}

struct Candidate {
    memory: Value,
    score: f64,
    pinned: bool,
    required: bool,
}

struct Entry {
    memory: Value,
    required: bool,
    times: i64,
    first_tick: i64,
}

fn text<'a>(memory: &'a Value, key: &str) -> &'a str {
    memory[key].as_str().unwrap_or("")
}

fn created(memory: &Value) -> i64 {
    memory["created_tick"].as_i64().unwrap_or(0)
}

/// Candidates for `select`: dated, without echoes of the question. A memory
/// with the text of the question is the question itself, asked now or before:
/// it always ranks first and answers nothing, so it is left out unless it is
/// pinned or required. `days_ago` counts calendar days, and `outdated` marks
/// a memory whose fact was replaced.
fn prepare(
    memories: Vec<Value>,
    ranked: &HashMap<String, (f64, bool)>,
    evidence: &Value,
    prompt: &str,
    tick: i32,
    ticks_per_day: i32,
    outdated: &HashSet<String>,
) -> Vec<Candidate> {
    let question = prompt.trim();
    let per_day = i64::from(ticks_per_day);
    let today = i64::from(tick) / per_day;
    let mut candidates = Vec::new();
    for mut memory in memories {
        let (score, pinned) = ranked
            .get(text(&memory, "memory_id"))
            .copied()
            .unwrap_or((0.0, false));
        let required = memory["memory_id"] == *evidence;
        if text(&memory, "text").trim() == question && !pinned && !required {
            continue;
        }
        memory["days_ago"] = json!(today - created(&memory) / per_day);
        if outdated.contains(text(&memory, "memory_id")) {
            memory["outdated"] = json!(true);
        }
        candidates.push(Candidate {
            memory,
            score,
            pinned,
            required,
        });
    }
    candidates
}

/// Memories to send, oldest first, and how many were left out. Required
/// memories are always sent, even above `available` bytes; pinned ones come
/// next, then the rest by score. Repeats of one text (same kind, source
/// and mark) take one place, with `times` and `first_tick`. An entry that does not fit
/// is skipped, and smaller ones after it may still enter.
fn select(mut candidates: Vec<Candidate>, mut available: i64) -> (Vec<Value>, i64) {
    let total = candidates.len() as i64;
    candidates.sort_by(|left, right| {
        right
            .required
            .cmp(&left.required)
            .then_with(|| right.pinned.cmp(&left.pinned))
            .then_with(|| {
                right
                    .score
                    .partial_cmp(&left.score)
                    .unwrap_or(Ordering::Equal)
            })
            .then_with(|| text(&left.memory, "memory_id").cmp(text(&right.memory, "memory_id")))
    });
    let mut entries: Vec<Entry> = Vec::new();
    let mut repeats: HashMap<(String, String, String, bool), usize> = HashMap::new();
    for item in candidates {
        let tick = created(&item.memory);
        if !item.required && !item.pinned {
            let key = (
                text(&item.memory, "kind").to_string(),
                text(&item.memory, "source").to_string(),
                text(&item.memory, "text").to_string(),
                item.memory.get("outdated").is_some(),
            );
            if let Some(index) = repeats.get(&key) {
                let entry = &mut entries[*index];
                entry.times += 1;
                entry.first_tick = entry.first_tick.min(tick);
                continue;
            }
            repeats.insert(key, entries.len());
        }
        entries.push(Entry {
            memory: item.memory,
            required: item.required,
            times: 1,
            first_tick: tick,
        });
    }
    let mut sent = Vec::new();
    let mut covered = 0;
    for mut entry in entries {
        if entry.times > 1 {
            entry.memory["times"] = json!(entry.times);
            entry.memory["first_tick"] = json!(entry.first_tick);
        }
        let size = entry.memory.to_string().len() as i64 + 1;
        if size > available && !entry.required {
            continue;
        }
        available -= size;
        covered += entry.times;
        sent.push(entry.memory);
    }
    sent.sort_by(|left, right| {
        created(left)
            .cmp(&created(right))
            .then_with(|| text(left, "memory_id").cmp(text(right, "memory_id")))
    });
    (sent, total - covered)
}

// Database -------------------------------------------------------------------

pub async fn load_limit(conn: &mut PgConnection, run_id: &str) -> Result<Option<i32>, sqlx::Error> {
    sqlx::query_scalar("SELECT token_limit FROM run_context_limits WHERE run_id=$1")
        .bind(run_id)
        .fetch_optional(&mut *conn)
        .await
}

pub async fn set_limit(
    conn: &mut PgConnection,
    run_id: &str,
    token_limit: Option<i32>,
) -> Result<(), sqlx::Error> {
    let query = if token_limit.is_none() {
        sqlx::query("DELETE FROM run_context_limits WHERE run_id=$1").bind(run_id)
    } else {
        sqlx::query(
            "INSERT INTO run_context_limits (run_id, token_limit) VALUES ($1,$2) ON CONFLICT (run_id) DO UPDATE SET token_limit=EXCLUDED.token_limit",
        )
        .bind(run_id)
        .bind(token_limit)
    };
    query.execute(&mut *conn).await?;
    Ok(())
}

/// Add `model_context` only for runs with a limit (old digests hold).
pub async fn extend_snapshot(
    conn: &mut PgConnection,
    run_id: &str,
    snapshot: &mut Value,
) -> Result<(), sqlx::Error> {
    if let Some(limit) = load_limit(conn, run_id).await? {
        snapshot["model_context"] = json!({"revision": REVISION, "token_limit": limit});
    }
    Ok(())
}

pub async fn restore_fork(
    conn: &mut PgConnection,
    fork_id: &str,
    snapshot: &Value,
) -> Result<(), StatusCode> {
    let limit = snapshot
        .get("model_context")
        .and_then(|context| context["token_limit"].as_i64())
        .and_then(|limit| i32::try_from(limit).ok());
    if limit.is_some() {
        set_limit(conn, fork_id, limit).await.map_err(unavailable)?;
    }
    Ok(())
}

/// Score and effective pin of every active memory, by memory ID.
async fn rank(
    conn: &mut PgConnection,
    data: &ModelRespondRequest,
    ticks_per_day: i32,
) -> Result<HashMap<String, (f64, bool)>, StatusCode> {
    let config = embedding_models::run_config(conn, &data.run_id).await?;
    let query = if embedding_models::is_lexical(&config) {
        // A question with no indexable word falls back to recency.
        embed(&data.prompt).map(|vector| vector_literal(&vector))
    } else {
        // Memories of the current tick get their vectors at its end otherwise.
        embedding_models::flush_pending(conn, &data.run_id).await?;
        let vectors =
            embedding_models::embed_texts(conn, &config, std::slice::from_ref(&data.prompt))
                .await?;
        Some(embedding_models::integer_literal(&vectors[0]))
    };
    let rows: Vec<(String, i32, bool, Option<f64>)> = sqlx::query_as(
        "SELECT m.memory_id, m.created_tick, m.pinned AND NOT EXISTS (SELECT 1 FROM memory_unpins AS u WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id AND u.unpinned_tick <= $3), COALESCE(e.embedding, CASE WHEN m.embedding_model=$4 THEN m.embedding END) <=> $5::vector FROM memories AS m LEFT JOIN memory_embeddings AS e ON e.run_id=m.run_id AND e.memory_id=m.memory_id AND e.embedding_model=$4 WHERE m.run_id=$1 AND m.agent_id=$2 AND m.created_tick <= $3 AND (m.retired_tick IS NULL OR m.retired_tick > $3)",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(data.tick)
    .bind(embedding_models::model_key(&config))
    .bind(query)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(rows
        .into_iter()
        .map(|(memory_id, tick, pinned, distance)| {
            let value = score(distance, data.tick - tick, ticks_per_day);
            (memory_id, (value, pinned))
        })
        .collect())
}

/// Memories behind beliefs that are no longer held with that value. One belief
/// still held with the same value keeps its memory current. Loan memories tell
/// what happened, which stays true whatever the loan's status.
async fn outdated_memories(
    conn: &mut PgConnection,
    data: &ModelRespondRequest,
) -> Result<HashSet<String>, StatusCode> {
    let rows: Vec<String> = sqlx::query_scalar(
        "SELECT b.evidence_memory_id FROM beliefs AS b LEFT JOIN beliefs AS h ON h.run_id=b.run_id AND h.agent_id=b.agent_id AND h.subject_id=b.subject_id AND h.predicate=b.predicate AND h.value=b.value AND h.valid_from_tick <= $3 AND (h.valid_until_tick IS NULL OR h.valid_until_tick > $3) WHERE b.run_id=$1 AND b.agent_id=$2 AND b.valid_from_tick <= $3 AND b.predicate <> 'loan_status' GROUP BY b.evidence_memory_id HAVING count(h.value) = 0",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(data.tick)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(rows.into_iter().collect())
}

fn prompt_size(data: &ModelRespondRequest, context: &Value) -> Result<i64, StatusCode> {
    let (system_text, user_text) = model_context_prompt(data, context)?;
    Ok((system_text.len() + user_text.len()) as i64)
}

/// Trim `context["memories"]` to the run's limit; `None` without a limit.
pub async fn apply(
    conn: &mut PgConnection,
    data: &ModelRespondRequest,
    context: &mut Value,
    ticks_per_day: i32,
) -> Result<Option<Value>, StatusCode> {
    let Some(limit) = load_limit(conn, &data.run_id).await.map_err(unavailable)? else {
        return Ok(None);
    };
    let ranked = rank(conn, data, ticks_per_day).await?;
    let outdated = outdated_memories(conn, data).await?;
    let evidence = context["loan_belief"]["evidence_memory_id"].clone();
    let Value::Array(memories) = context["memories"].take() else {
        return Err(StatusCode::INTERNAL_SERVER_ERROR);
    };
    context["memories"] = json!([]);
    context["memories_omitted"] = json!(memories.len());
    let fixed = prompt_size(data, context)?;
    let total = memories.len();
    let candidates = prepare(
        memories,
        &ranked,
        &evidence,
        &data.prompt,
        data.tick,
        ticks_per_day,
        &outdated,
    );
    let echoes = (total - candidates.len()) as i64;
    let (sent, omitted) = select(candidates, i64::from(limit) * BYTES_PER_TOKEN - fixed);
    let omitted = omitted + echoes;
    let count = sent.len();
    context["memories"] = Value::Array(sent);
    context["memories_omitted"] = json!(omitted);
    Ok(Some(json!({
        "token_limit": limit,
        "estimated_tokens": estimate_tokens(prompt_size(data, context)?),
        "memories_sent": count,
        "memories_omitted": omitted,
    })))
}

/// Report what was sent; runs without a limit keep the earlier envelope.
pub fn with_use(mut envelope: Value, context_use: Option<Value>) -> Value {
    if let Some(value) = context_use {
        envelope["context"] = value;
    }
    envelope
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURE: &str = include_str!("../../../packages/fixtures/context-budget.json");

    #[test]
    fn matches_shared_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).unwrap();
        for case in fixture["score"].as_array().unwrap() {
            let value = score(
                case["distance"].as_f64(),
                case["age_ticks"].as_i64().unwrap() as i32,
                case["ticks_per_day"].as_i64().unwrap() as i32,
            );
            assert_eq!(value, case["expected"].as_f64().unwrap(), "{case}");
        }
        for case in fixture["prepare"].as_array().unwrap() {
            let ranked = case["ranked"]
                .as_object()
                .unwrap()
                .iter()
                .map(|(key, item)| {
                    let score = item[0].as_f64().unwrap();
                    (key.clone(), (score, item[1] == json!(true)))
                })
                .collect();
            let candidates: Vec<Value> = prepare(
                case["memories"].as_array().unwrap().clone(),
                &ranked,
                &case["evidence"],
                case["prompt"].as_str().unwrap(),
                case["tick"].as_i64().unwrap() as i32,
                case["ticks_per_day"].as_i64().unwrap() as i32,
                &serde_json::from_value(case["outdated"].clone()).unwrap(),
            )
            .into_iter()
            .map(|item| {
                json!({
                    "memory": item.memory, "score": item.score,
                    "pinned": item.pinned, "required": item.required,
                })
            })
            .collect();
            assert_eq!(json!(candidates), case["expected"]);
        }
        for case in fixture["select"].as_array().unwrap() {
            let candidates = case["candidates"]
                .as_array()
                .unwrap()
                .iter()
                .map(|item| Candidate {
                    memory: item["memory"].clone(),
                    score: item["score"].as_f64().unwrap(),
                    pinned: item["pinned"] == json!(true),
                    required: item["required"] == json!(true),
                })
                .collect();
            let (sent, omitted) = select(candidates, case["available"].as_i64().unwrap());
            assert_eq!(json!(sent), case["expected"]["sent"], "{}", case["name"]);
            assert_eq!(json!(omitted), case["expected"]["omitted"]);
        }
    }
}
