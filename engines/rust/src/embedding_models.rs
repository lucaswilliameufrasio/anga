//! Optional semantic embedding models beside `local-hash-v1` (docs/memory.md).
//!
//! Mirrors engines/python/src/anga_python/embedding_models.py: same
//! configuration rules, quantization, content digest, cassettes, batching,
//! backfill and coverage results.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::env;
use std::time::Duration;

use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use rig_core::providers::openai::OpenAIConfig;
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::{PgConnection, PgPool};

use crate::embedding::{DIMENSION, EMBEDDING_MODEL, embed, vector_literal};
use crate::{
    Reply, canonical_bytes, check_headers, env_i32, get_run_row, model_timeout, unavailable,
    valid_id,
};

/// Quantization: q = sign(f) * floor(|f| * SCALE + 0.5) in binary64, clamped
/// to +-LIMIT so every stored integer is exact in pgvector's float4.
const SCALE: f64 = 1_000_000.0;
const LIMIT: i32 = 16_777_216;
/// Most texts sent in one provider request.
const BATCH: usize = 64;

fn default_live() -> String {
    "live".to_string()
}

fn default_limit() -> i64 {
    BATCH as i64
}

/// Request shape of an embedding configuration (structural checks only).
#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub struct EmbeddingConfigIn {
    provider: String,
    model: String,
    dimension: i64,
    #[serde(default = "default_live")]
    mode: String,
    #[serde(default)]
    cassette_id: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct EmbeddingConfig {
    pub provider: String,
    pub model: String,
    pub dimension: i32,
    pub mode: String,
    pub cassette_id: Option<String>,
}

pub fn lexical() -> EmbeddingConfig {
    EmbeddingConfig {
        provider: EMBEDDING_MODEL.to_string(),
        model: EMBEDDING_MODEL.to_string(),
        dimension: DIMENSION as i32,
        mode: "live".to_string(),
        cassette_id: None,
    }
}

/// Field-level checks that the Python engine performs while parsing.
pub fn parse_config(input: &EmbeddingConfigIn) -> Result<EmbeddingConfig, StatusCode> {
    if !["local-hash-v1", "openai-compatible", "ollama"].contains(&input.provider.as_str())
        || !valid_id(&input.model)
        || !(1..=4096).contains(&input.dimension)
        || !["live", "record", "replay"].contains(&input.mode.as_str())
        || input.cassette_id.as_deref().is_some_and(|id| !valid_id(id))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(EmbeddingConfig {
        provider: input.provider.clone(),
        model: input.model.clone(),
        dimension: input.dimension as i32,
        mode: input.mode.clone(),
        cassette_id: input.cassette_id.clone(),
    })
}

/// Validated configuration; None means local-hash-v1.
pub fn check_config(config: Option<EmbeddingConfig>) -> Result<EmbeddingConfig, StatusCode> {
    let Some(config) = config else {
        return Ok(lexical());
    };
    if config.provider == EMBEDDING_MODEL {
        if config != lexical() {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    } else if config.model == EMBEDDING_MODEL {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if (config.mode == "live") != config.cassette_id.is_none() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(config)
}

/// Stored model name: one key per vector space.
pub fn model_key(config: &EmbeddingConfig) -> String {
    if config.provider == EMBEDDING_MODEL {
        return EMBEDDING_MODEL.to_string();
    }
    format!("{}:{}:{}", config.provider, config.model, config.dimension)
}

pub fn is_lexical(config: &EmbeddingConfig) -> bool {
    config.provider == EMBEDDING_MODEL
}

pub fn valid_key(value: &str) -> bool {
    (1..=300).contains(&value.len()) && value.chars().all(|character| character.is_ascii_graphic())
}

pub fn quantize(value: f64) -> i32 {
    let magnitude = (value.abs() * SCALE + 0.5).floor().min(f64::from(LIMIT)) as i32;
    if value < 0.0 { -magnitude } else { magnitude }
}

/// Provider floats as integers, or None when the vector is malformed.
pub fn quantize_vector(values: &[f64], dimension: i32) -> Option<Vec<i32>> {
    if values.len() != dimension as usize || values.iter().any(|value| !value.is_finite()) {
        return None;
    }
    let mut result: Vec<i32> = values.iter().map(|value| quantize(*value)).collect();
    if result.iter().all(|value| *value == 0) {
        result[0] = 1;
    }
    Some(result)
}

/// Content digest of one embedding request (Phase 6 canonical bytes).
pub fn request_digest(config: &EmbeddingConfig, text: &str) -> String {
    let payload = json!({
        "task": "embed",
        "provider": config.provider,
        "model": config.model,
        "dimension": config.dimension,
        "text": text,
    });
    let mut bytes = Vec::new();
    canonical_bytes(&payload, &mut bytes);
    Sha256::digest(&bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

pub fn integer_literal(values: &[i32]) -> String {
    let parts: Vec<String> = values.iter().map(|value| value.to_string()).collect();
    format!("[{}]", parts.join(","))
}

// Provider -------------------------------------------------------------------

/// Base URL and key, with the same environment as the chat providers.
fn provider_endpoint(provider: &str) -> (String, String) {
    if provider == "openai-compatible" {
        let base = env::var("ANGA_OPENAI_BASE_URL")
            .unwrap_or_else(|_| "https://api.openai.com/v1".to_string());
        let key = env::var("ANGA_OPENAI_API_KEY")
            .ok()
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| "unused".to_string());
        return (base.trim_end_matches('/').to_string(), key);
    }
    let base =
        env::var("ANGA_OLLAMA_BASE_URL").unwrap_or_else(|_| "http://127.0.0.1:11434".to_string());
    let key = env::var("ANGA_OLLAMA_API_KEY")
        .ok()
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| "ollama".to_string());
    (format!("{}/v1", base.trim_end_matches('/')), key)
}

/// One `/embeddings` request through Rig with the chat timeout and retries.
async fn call_provider(
    config: &EmbeddingConfig,
    texts: &[String],
) -> Result<Vec<Vec<i32>>, StatusCode> {
    let (base_url, api_key) = provider_endpoint(&config.provider);
    let timeout = model_timeout();
    let retries = env_i32("ANGA_MODEL_MAX_RETRIES", 1, 0, 5);
    for attempt in 0..=retries {
        let client = OpenAIConfig::new(api_key.clone())
            .with_base_url(base_url.clone())
            .client();
        let model = client.embedding(config.model.clone(), None);
        let call =
            tokio::time::timeout(Duration::from_secs_f64(timeout), model.call(texts.to_vec()))
                .await;
        if let Ok(Ok(response)) = call
            && response.embeddings.len() == texts.len()
        {
            let vectors: Option<Vec<Vec<i32>>> = response
                .embeddings
                .iter()
                .map(|item| quantize_vector(&item.vec, config.dimension))
                .collect();
            if let Some(vectors) = vectors {
                return Ok(vectors);
            }
        }
        if attempt < retries {
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }
    Err(StatusCode::BAD_GATEWAY)
}

/// Vectors for `texts` in order: lexical, cassette or provider.
pub async fn embed_texts(
    conn: &mut PgConnection,
    config: &EmbeddingConfig,
    texts: &[String],
) -> Result<Vec<Vec<i32>>, StatusCode> {
    if is_lexical(config) {
        return texts
            .iter()
            .map(|text| {
                embed(text)
                    .map(|vector| vector.to_vec())
                    .ok_or(StatusCode::UNPROCESSABLE_ENTITY)
            })
            .collect();
    }
    let unique: Vec<String> = texts
        .iter()
        .cloned()
        .collect::<BTreeSet<String>>()
        .into_iter()
        .collect();
    let key = model_key(config);
    let mut found: HashMap<String, Vec<i32>> = HashMap::new();
    if config.mode != "live" {
        let digests: BTreeMap<String, String> = unique
            .iter()
            .map(|text| (text.clone(), request_digest(config, text)))
            .collect();
        let wanted: Vec<String> = digests.values().cloned().collect();
        let rows: Vec<(String, String, i32, Vec<i32>)> = sqlx::query_as(
            "SELECT request_digest, embedding_model, dimension, vector FROM embedding_cassettes WHERE cassette_id=$1 AND request_digest = ANY($2)",
        )
        .bind(&config.cassette_id)
        .bind(&wanted)
        .fetch_all(&mut *conn)
        .await
        .map_err(unavailable)?;
        let stored: HashMap<String, (String, i32, Vec<i32>)> = rows
            .into_iter()
            .map(|row| (row.0, (row.1, row.2, row.3)))
            .collect();
        for (text, digest) in &digests {
            let Some((model, dimension, vector)) = stored.get(digest) else {
                continue;
            };
            if *model != key || *dimension != config.dimension {
                return Err(StatusCode::CONFLICT);
            }
            found.insert(text.clone(), vector.clone());
        }
    }
    let missing: Vec<String> = unique
        .iter()
        .filter(|text| !found.contains_key(*text))
        .cloned()
        .collect();
    if !missing.is_empty() && config.mode == "replay" {
        return Err(StatusCode::NOT_FOUND);
    }
    for chunk in missing.chunks(BATCH) {
        let vectors = call_provider(config, chunk).await?;
        for (text, vector) in chunk.iter().zip(vectors) {
            if config.mode == "record" {
                sqlx::query(
                    "INSERT INTO embedding_cassettes (cassette_id, request_digest, embedding_model, dimension, vector) VALUES ($1,$2,$3,$4,$5) ON CONFLICT (cassette_id, request_digest) DO NOTHING",
                )
                .bind(&config.cassette_id)
                .bind(request_digest(config, text))
                .bind(&key)
                .bind(config.dimension)
                .bind(&vector)
                .execute(&mut *conn)
                .await
                .map_err(unavailable)?;
            }
            found.insert(text.clone(), vector);
        }
    }
    Ok(texts.iter().map(|text| found[text].clone()).collect())
}

// Persistence ----------------------------------------------------------------

type ConfigRow = (String, String, i32, String, Option<String>);

fn row_config(row: ConfigRow) -> EmbeddingConfig {
    EmbeddingConfig {
        provider: row.0,
        model: row.1,
        dimension: row.2,
        mode: row.3,
        cassette_id: row.4,
    }
}

/// The run's primary model; no row means local-hash-v1.
pub async fn run_config(
    conn: &mut PgConnection,
    run_id: &str,
) -> Result<EmbeddingConfig, StatusCode> {
    let row: Option<ConfigRow> = sqlx::query_as(
        "SELECT provider, model, dimension, mode, cassette_id FROM run_embedding_models WHERE run_id=$1 AND is_primary",
    )
    .bind(run_id)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(row.map_or_else(lexical, row_config))
}

async fn registered_config(
    conn: &mut PgConnection,
    run_id: &str,
    key: &str,
) -> Result<Option<EmbeddingConfig>, StatusCode> {
    let row: Option<ConfigRow> = sqlx::query_as(
        "SELECT provider, model, dimension, mode, cassette_id FROM run_embedding_models WHERE run_id=$1 AND embedding_model=$2",
    )
    .bind(run_id)
    .bind(key)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(row.map(row_config))
}

/// Primary model, or a model registered for the run; 404 otherwise.
pub async fn retrieval_config(
    conn: &mut PgConnection,
    run_id: &str,
    key: Option<&str>,
) -> Result<EmbeddingConfig, StatusCode> {
    let primary = run_config(conn, run_id).await?;
    match key {
        None => Ok(primary),
        Some(key) if key == model_key(&primary) => Ok(primary),
        Some(key) => registered_config(conn, run_id, key)
            .await?
            .ok_or(StatusCode::NOT_FOUND),
    }
}

pub async fn register_primary(
    conn: &mut PgConnection,
    run_id: &str,
    config: &EmbeddingConfig,
) -> Result<(), StatusCode> {
    if is_lexical(config) {
        return Ok(());
    }
    sqlx::query(
        "INSERT INTO run_embedding_models (run_id, embedding_model, provider, model, dimension, mode, cassette_id, is_primary) VALUES ($1,$2,$3,$4,$5,$6,$7,TRUE)",
    )
    .bind(run_id)
    .bind(model_key(config))
    .bind(&config.provider)
    .bind(&config.model)
    .bind(config.dimension)
    .bind(&config.mode)
    .bind(&config.cassette_id)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

pub async fn same_primary(
    conn: &mut PgConnection,
    run_id: &str,
    config: &EmbeddingConfig,
) -> Result<bool, StatusCode> {
    Ok(run_config(conn, run_id).await? == *config)
}

/// Model key and lexical vector literal for a new memory of the run. A
/// semantic run gets no literal: `flush_pending` or `store_vector` writes it.
pub async fn creation_vector(
    conn: &mut PgConnection,
    run_id: &str,
    text: &str,
) -> Result<(String, Option<String>), StatusCode> {
    let config = run_config(conn, run_id).await?;
    if !is_lexical(&config) {
        return Ok((model_key(&config), None));
    }
    let vector = embed(text).ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    Ok((EMBEDDING_MODEL.to_string(), Some(vector_literal(&vector))))
}

pub async fn accepts_text(
    conn: &mut PgConnection,
    run_id: &str,
    text: &str,
) -> Result<bool, StatusCode> {
    let config = run_config(conn, run_id).await?;
    Ok(!is_lexical(&config) || embed(text).is_some())
}

/// Lexical literal of a vector returned by `embed_texts` for a lexical model.
pub fn lexical_literal(config: &EmbeddingConfig, vector: &[i32]) -> Option<String> {
    is_lexical(config).then(|| integer_literal(vector))
}

pub async fn store_vector(
    conn: &mut PgConnection,
    run_id: &str,
    memory_id: &str,
    config: &EmbeddingConfig,
    vector: &[i32],
) -> Result<u64, StatusCode> {
    let result = sqlx::query(
        "INSERT INTO memory_embeddings (run_id, memory_id, embedding_model, dimension, embedding) VALUES ($1,$2,$3,$4,$5::vector) ON CONFLICT (run_id, memory_id, embedding_model) DO NOTHING",
    )
    .bind(run_id)
    .bind(memory_id)
    .bind(model_key(config))
    .bind(config.dimension)
    .bind(integer_literal(vector))
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(result.rows_affected())
}

const MISSING_VECTOR: &str = "NOT EXISTS (SELECT 1 FROM memory_embeddings AS e WHERE e.run_id=m.run_id AND e.memory_id=m.memory_id AND e.embedding_model=$2) AND NOT (m.embedding_model=$2 AND m.embedding IS NOT NULL)";

async fn pending_memories(
    conn: &mut PgConnection,
    run_id: &str,
    key: &str,
) -> Result<Vec<(String, String)>, StatusCode> {
    let sql = format!(
        "SELECT m.memory_id, m.text FROM memories AS m WHERE m.run_id=$1 AND {MISSING_VECTOR} ORDER BY m.memory_id"
    );
    sqlx::query_as(sqlx::AssertSqlSafe(sql))
        .bind(run_id)
        .bind(key)
        .fetch_all(&mut *conn)
        .await
        .map_err(unavailable)
}

/// Embed, in batches, every memory of a semantic run that has no vector.
/// Runs inside the tick or command transaction, so a provider failure aborts
/// the whole tick and leaves no half-written memory.
pub async fn flush_pending(conn: &mut PgConnection, run_id: &str) -> Result<(), StatusCode> {
    let config = run_config(conn, run_id).await?;
    if is_lexical(&config) {
        return Ok(());
    }
    let pending = pending_memories(conn, run_id, &model_key(&config)).await?;
    if pending.is_empty() {
        return Ok(());
    }
    let texts: Vec<String> = pending.iter().map(|item| item.1.clone()).collect();
    let vectors = embed_texts(conn, &config, &texts).await?;
    for ((memory_id, _), vector) in pending.iter().zip(vectors) {
        store_vector(conn, run_id, memory_id, &config, &vector).await?;
    }
    Ok(())
}

/// Active memories of the agent at `tick` with no vector for `key`.
pub async fn missing_for_retrieval(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
    key: &str,
) -> Result<i64, StatusCode> {
    let sql = format!(
        "SELECT count(*) FROM memories AS m WHERE m.run_id=$1 AND {MISSING_VECTOR} AND m.agent_id=$3 AND m.created_tick <= $4 AND (m.retired_tick IS NULL OR m.retired_tick > $4)"
    );
    sqlx::query_scalar(sqlx::AssertSqlSafe(sql))
        .bind(run_id)
        .bind(key)
        .bind(agent_id)
        .bind(tick)
        .fetch_one(&mut *conn)
        .await
        .map_err(unavailable)
}

/// Forks inherit the parent's models and the vectors of copied memories.
pub async fn copy_for_fork(
    conn: &mut PgConnection,
    parent_id: &str,
    fork_id: &str,
) -> Result<(), StatusCode> {
    sqlx::query(
        "INSERT INTO run_embedding_models (run_id, embedding_model, provider, model, dimension, mode, cassette_id, is_primary) SELECT $1, embedding_model, provider, model, dimension, mode, cassette_id, is_primary FROM run_embedding_models WHERE run_id=$2",
    )
    .bind(fork_id)
    .bind(parent_id)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    sqlx::query(
        "INSERT INTO memory_embeddings (run_id, memory_id, embedding_model, dimension, embedding) SELECT $1, e.memory_id, e.embedding_model, e.dimension, e.embedding FROM memory_embeddings AS e JOIN memories AS m ON m.run_id=$1 AND m.memory_id=e.memory_id WHERE e.run_id=$2",
    )
    .bind(fork_id)
    .bind(parent_id)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

// Endpoints ------------------------------------------------------------------

async fn coverage(
    conn: &mut PgConnection,
    run_id: &str,
    config: &EmbeddingConfig,
    primary: bool,
) -> Result<Value, StatusCode> {
    let key = model_key(config);
    let total: i64 = sqlx::query_scalar("SELECT count(*) FROM memories WHERE run_id=$1")
        .bind(run_id)
        .fetch_one(&mut *conn)
        .await
        .map_err(unavailable)?;
    let sql = format!("SELECT count(*) FROM memories AS m WHERE m.run_id=$1 AND {MISSING_VECTOR}");
    let missing: i64 = sqlx::query_scalar(sqlx::AssertSqlSafe(sql))
        .bind(run_id)
        .bind(&key)
        .fetch_one(&mut *conn)
        .await
        .map_err(unavailable)?;
    Ok(json!({
        "embedding_model": key,
        "provider": config.provider,
        "model": config.model,
        "dimension": config.dimension,
        "mode": config.mode,
        "cassette_id": config.cassette_id,
        "primary": primary,
        "memories": total,
        "embedded": total - missing,
        "missing": missing,
    }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct QueryRequest {
    version: u8,
    run_id: String,
}

pub async fn query(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: QueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    if get_run_row(&mut conn, &run)
        .await
        .map_err(unavailable)?
        .is_none()
    {
        return Err(StatusCode::NOT_FOUND);
    }
    let primary = run_config(&mut conn, &run).await?;
    let rows: Vec<ConfigRow> = sqlx::query_as(
        "SELECT provider, model, dimension, mode, cassette_id FROM run_embedding_models WHERE run_id=$1 AND NOT is_primary ORDER BY embedding_model",
    )
    .bind(&run)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let mut models = vec![coverage(&mut conn, &run, &primary, true).await?];
    for row in rows {
        models.push(coverage(&mut conn, &run, &row_config(row), false).await?);
    }
    models.sort_by(|left, right| {
        left["embedding_model"]
            .as_str()
            .cmp(&right["embedding_model"].as_str())
    });
    Ok(Json(json!({
        "version": 1,
        "run_id": run,
        "embedding_model": model_key(&primary),
        "models": models,
    })))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BackfillRequest {
    version: u8,
    run_id: String,
    embedding: EmbeddingConfigIn,
    #[serde(default = "default_limit")]
    limit: i64,
}

/// Embed up to `limit` memories that lack a vector for a model. Resumable and
/// idempotent: each call commits one batch and only adds vectors.
pub async fn backfill(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: BackfillRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) || !(1..=1000).contains(&data.limit) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let parsed = parse_config(&data.embedding)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let config = check_config(Some(parsed))?;
    let key = model_key(&config);
    let mut tx = db.begin().await.map_err(unavailable)?;
    if get_run_row(&mut tx, &run)
        .await
        .map_err(unavailable)?
        .is_none()
    {
        return Err(StatusCode::NOT_FOUND);
    }
    let primary = run_config(&mut tx, &run).await?;
    if key == model_key(&primary) {
        if config != primary {
            return Err(StatusCode::CONFLICT);
        }
    } else {
        sqlx::query(
            "INSERT INTO run_embedding_models (run_id, embedding_model, provider, model, dimension, mode, cassette_id, is_primary) VALUES ($1,$2,$3,$4,$5,$6,$7,FALSE) ON CONFLICT DO NOTHING",
        )
        .bind(&run)
        .bind(&key)
        .bind(&config.provider)
        .bind(&config.model)
        .bind(config.dimension)
        .bind(&config.mode)
        .bind(&config.cassette_id)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
        if registered_config(&mut tx, &run, &key).await? != Some(config.clone()) {
            return Err(StatusCode::CONFLICT);
        }
    }
    let mut pending = pending_memories(&mut tx, &run, &key).await?;
    tx.commit().await.map_err(unavailable)?;
    let mut unembeddable: Vec<String> = Vec::new();
    if is_lexical(&config) {
        unembeddable = pending
            .iter()
            .filter(|item| embed(&item.1).is_none())
            .map(|item| item.0.clone())
            .collect();
        pending.retain(|item| !unembeddable.contains(&item.0));
    }
    pending.truncate(data.limit as usize);
    let texts: Vec<String> = pending.iter().map(|item| item.1.clone()).collect();
    // The provider is called outside any transaction.
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let vectors = embed_texts(&mut conn, &config, &texts).await?;
    drop(conn);
    let mut tx = db.begin().await.map_err(unavailable)?;
    let mut embedded: u64 = 0;
    for ((memory_id, _), vector) in pending.iter().zip(vectors) {
        embedded += store_vector(&mut tx, &run, memory_id, &config, &vector).await?;
    }
    let remaining = pending_memories(&mut tx, &run, &key).await?;
    tx.commit().await.map_err(unavailable)?;
    let left = remaining
        .iter()
        .filter(|item| !unembeddable.contains(&item.0))
        .count();
    Ok(Json(json!({
        "version": 1,
        "run_id": run,
        "embedding_model": key,
        "embedded": embedded,
        "remaining": left,
        "unembeddable": unembeddable,
        "complete": left == 0,
    })))
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURE: &str = include_str!("../../../packages/fixtures/embedding-quantization.json");

    #[test]
    fn quantization_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        for case in fixture["scalars"].as_array().expect("scalars") {
            let input = case["input"].as_f64().expect("input");
            let expected = case["expected"].as_i64().expect("expected") as i32;
            assert_eq!(quantize(input), expected, "{case}");
        }
        for case in fixture["vectors"].as_array().expect("vectors") {
            let input: Vec<f64> = serde_json::from_value(case["input"].clone()).expect("input");
            let dimension = case["dimension"].as_i64().expect("dimension") as i32;
            let expected: Option<Vec<i32>> =
                serde_json::from_value(case["expected"].clone()).expect("expected");
            assert_eq!(quantize_vector(&input, dimension), expected, "{case}");
        }
        for case in fixture["digests"].as_array().expect("digests") {
            let config = EmbeddingConfig {
                provider: case["provider"].as_str().expect("provider").to_string(),
                model: case["model"].as_str().expect("model").to_string(),
                dimension: case["dimension"].as_i64().expect("dimension") as i32,
                mode: "live".to_string(),
                cassette_id: None,
            };
            let text = case["text"].as_str().expect("text");
            assert_eq!(request_digest(&config, text), case["digest"], "{case}");
            assert_eq!(model_key(&config), case["model_key"], "{case}");
        }
    }
}
