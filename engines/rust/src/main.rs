mod cognition_merge;
mod context_budget;
mod embedding;
mod embedding_models;
mod missed_payments;
mod model_budget;
mod paired;
mod schema;
mod society_effects;
mod stream_live;
#[macro_use]
mod subsystem_runtime;
mod subsystems;
mod world;
mod world_needs;
mod world_path;

use axum::{
    Json, Router,
    extract::{
        DefaultBodyLimit, Path, State,
        ws::{CloseFrame, Message, WebSocket},
    },
    http::{HeaderMap, StatusCode},
    routing::{get, post},
};
use embedding::{EMBEDDING_MODEL, embed, vector_literal};
use rig_core::completion::{AssistantContent, CompletionRequest};
use rig_core::embeddings::{Embedding, distance::VectorDistance};
use rig_core::providers::openai::OpenAIConfig;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use sqlx::postgres::{PgConnection, PgPool, PgPoolOptions};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::env;
use std::fs;
use std::path::PathBuf;
use std::time::Duration;

type Reply = Result<Json<Value>, StatusCode>;
type MemoryTuple = (
    String,
    String,
    String,
    String,
    String,
    f64,
    f64,
    i32,
    bool,
    Option<i32>,
    Option<i32>,
    String,
);
type MemoryDistanceTuple = (
    String,
    String,
    String,
    String,
    String,
    f64,
    f64,
    i32,
    bool,
    Option<i32>,
    Option<i32>,
    String,
    f64,
);
type PerceptionTuple = (String, String, i32, String, Option<String>, Option<String>);
type BeliefTuple = (
    String,
    String,
    String,
    f64,
    String,
    i32,
    Option<i32>,
    Option<String>,
    String,
);
type RelationshipTuple = (
    String,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
    String,
    i32,
    Option<i32>,
);
type ProfileTuple = (i32, Option<i32>, f64, f64, f64, f64, f64);
type EmotionTuple = (i32, i32, String, f64, String, f64, f64);
type RunTuple = (
    String,
    String,
    String,
    i32,
    i32,
    i32,
    i32,
    Option<String>,
    Option<i32>,
    Option<String>,
    Option<String>,
    Option<String>,
    Option<Value>,
    Option<Value>,
    Option<Value>,
);
type RunAgentTuple = (String, i32, String);
type RunJobTuple = (String, String, String, i32, i32, i32, Option<i32>, String);
type RunPropertyTuple = (String, String, String, i32, i32, i32, Option<String>);
type RunSlotTuple = (String, String, i32);
type BeliefSnapshotTuple = (
    String,
    String,
    String,
    String,
    f64,
    String,
    i32,
    Option<i32>,
    Option<String>,
);
type RelationshipSnapshotTuple = (
    String,
    String,
    f64,
    f64,
    f64,
    f64,
    f64,
    f64,
    String,
    i32,
    Option<i32>,
);
type ProfileSnapshotTuple = (String, i32, Option<i32>, f64, f64, f64, f64, f64);
type EmotionSnapshotTuple = (String, i32, i32, String, f64, String, f64, f64);

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    version: u8,
    run_id: String,
    tick: i32,
    agent_id: String,
    observations: Vec<Observation>,
    memories: Vec<Memory>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Observation {
    id: String,
    speaker: String,
    text: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Memory {
    id: String,
    source: String,
    evidence: Vec<String>,
    text: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PerceptionCreate {
    version: u8,
    run_id: String,
    agent_id: String,
    event_id: String,
    tick: i32,
    source: String,
    #[serde(default)]
    speaker: Option<String>,
    #[serde(default)]
    text: Option<String>,
}

#[derive(Serialize, PartialEq)]
struct PerceptionView {
    version: u8,
    run_id: String,
    agent_id: String,
    event_id: String,
    tick: i32,
    source: String,
    speaker: Option<String>,
    text: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MemoryCreate {
    version: u8,
    run_id: String,
    memory_id: String,
    agent_id: String,
    kind: String,
    text: String,
    source: String,
    evidence: Vec<String>,
    importance: f64,
    affect: f64,
    created_tick: i32,
    pinned: bool,
}

#[derive(Serialize, Clone, PartialEq)]
struct MemoryView {
    version: u8,
    run_id: String,
    memory_id: String,
    agent_id: String,
    kind: String,
    text: String,
    source: String,
    evidence: Vec<String>,
    importance: f64,
    affect: f64,
    created_tick: i32,
    pinned: bool,
    retired_tick: Option<i32>,
    last_used_tick: Option<i32>,
    embedding_model: String,
}

#[derive(Serialize)]
struct RankedMemoryView {
    version: u8,
    run_id: String,
    memory_id: String,
    agent_id: String,
    kind: String,
    text: String,
    source: String,
    evidence: Vec<String>,
    importance: f64,
    affect: f64,
    created_tick: i32,
    pinned: bool,
    retired_tick: Option<i32>,
    last_used_tick: Option<i32>,
    embedding_model: String,
    similarity: f64,
    recency: f64,
    score: f64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RetrieveRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    query: String,
    #[serde(default = "default_top_k")]
    top_k: i32,
    #[serde(default = "default_one")]
    ticks_per_day: i32,
    #[serde(default)]
    embedding_model: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MaintenanceRequest {
    version: u8,
    run_id: String,
    tick: i32,
    #[serde(default = "default_one")]
    ticks_per_day: i32,
}

#[derive(Serialize)]
struct Weights {
    similarity: f64,
    importance: f64,
    recency: f64,
    affect: f64,
}

#[derive(Serialize)]
struct RetrieveResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    top_k: i32,
    ticks_per_day: i32,
    embedding_model: String,
    weights: Weights,
    pinned: Vec<MemoryView>,
    memories: Vec<RankedMemoryView>,
}

#[derive(Serialize)]
struct MaintenanceResponse {
    version: u8,
    run_id: String,
    tick: i32,
    ticks_per_day: i32,
    retired: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BeliefReviseRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    subject_id: String,
    predicate: String,
    value: String,
    confidence: f64,
    evidence_memory_id: String,
    tick: i32,
    #[serde(default)]
    settles_memory_id: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BeliefQueryRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    subject_id: String,
    predicate: String,
    tick: i32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RelationshipUpdateRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    target_id: String,
    tick: i32,
    delta: f64,
    evidence_memory_id: String,
    #[serde(default)]
    affection_delta: f64,
    #[serde(default)]
    attraction_delta: f64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ProfileUpdateRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    openness: f64,
    conscientiousness: f64,
    extraversion: f64,
    agreeableness: f64,
    neuroticism: f64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ProfileQueryRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EmotionAppraiseRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    appraisal: String,
    intensity: f64,
    source_memory_id: String,
    #[serde(default = "default_one")]
    ticks_per_day: i32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EmotionQueryRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
}

#[derive(Deserialize, Clone)]
struct Scenario {
    version: u8,
    id: String,
    seed: i32,
    ticks_per_day: i32,
    last_tick: i32,
    agents: Vec<ScenarioAgent>,
    #[serde(default)]
    initial_trust: Vec<TrustSeed>,
    #[serde(default)]
    jobs: Vec<ScenarioJob>,
    #[serde(default)]
    properties: Vec<ScenarioProperty>,
    #[serde(default)]
    market: Vec<ScenarioGood>,
    #[serde(default)]
    world: Option<Value>,
    #[serde(default)]
    subsystems: Option<Value>,
    events: Vec<Value>,
    branches: HashMap<String, Vec<Value>>,
}

#[derive(Deserialize, Clone)]
struct ScenarioAgent {
    id: String,
    balance: i32,
    #[serde(default)]
    persona: String,
    #[serde(default)]
    active: Option<Value>,
}

#[derive(Deserialize, Clone)]
struct ScenarioJob {
    id: String,
    employer: String,
    employee: String,
    wage: i32,
    #[serde(default = "default_one")]
    pay_every: i32,
    #[serde(default = "default_one")]
    start_tick: i32,
    #[serde(default)]
    end_tick: Option<i32>,
}

#[derive(Deserialize, Clone)]
struct ScenarioProperty {
    id: String,
    title: String,
    owner: String,
    #[serde(default)]
    rent: i32,
    #[serde(default = "default_one")]
    rent_every: i32,
    #[serde(default = "default_one")]
    rent_started_tick: i32,
    #[serde(default)]
    tenant: Option<String>,
}

#[derive(Deserialize, Clone)]
struct ScenarioGood {
    id: String,
    price: i32,
}

#[derive(Deserialize, Clone)]
struct TrustSeed {
    from: String,
    to: String,
    value: f64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RunCreateRequest {
    version: u8,
    run_id: String,
    scenario: String,
    branch: String,
    #[serde(default)]
    disabled_subsystems: Option<Vec<String>>,
    #[serde(default)]
    embedding: Option<embedding_models::EmbeddingConfigIn>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RunStateRequest {
    version: u8,
    run_id: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AdvanceRequest {
    version: u8,
    run_id: String,
    until_tick: i32,
    request_id: Option<String>,
    expected_tick: Option<i32>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CheckpointQueryRequest {
    version: u8,
    run_id: String,
    tick: i32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ForkRequest {
    version: u8,
    run_id: String,
    fork_run_id: String,
    tick: i32,
    #[serde(default)]
    branch: Option<String>,
    #[serde(default)]
    policy: Option<model_budget::ForkPolicy>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CommandRequest {
    version: u8,
    run_id: String,
    command_id: String,
    agent_id: String,
    kind: String,
    to: String,
    #[serde(default)]
    text: Option<String>,
    #[serde(default)]
    amount: Option<i32>,
    #[serde(default)]
    controller: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SlotRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    controller: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct InterventionRequest {
    version: u8,
    run_id: String,
    intervention_id: String,
    fork_run_id: String,
    tick: i32,
    actor: String,
    origin: String,
    #[serde(default)]
    event: Option<Value>,
    #[serde(default)]
    events: Option<Vec<Value>>,
    #[serde(default)]
    branch: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BenchmarkRequest {
    version: u8,
    run_id: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct StreamRequest {
    version: u8,
    run_id: String,
    #[serde(default)]
    after_seq: i32,
    #[serde(default = "default_stream_limit")]
    limit: i32,
}

fn default_stream_limit() -> i32 {
    100
}

fn default_local_policy() -> String {
    "local-policy-v1".to_string()
}

fn default_live_mode() -> String {
    "live".to_string()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelRespondRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    to: String,
    subject_id: String,
    prompt: String,
    #[serde(default = "default_local_policy")]
    provider: String,
    #[serde(default = "default_local_policy")]
    model: String,
    #[serde(default = "default_live_mode")]
    mode: String,
    #[serde(default)]
    cassette_id: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelReplyRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    to: String,
    subject_id: String,
    prompt: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelProfileSetRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    provider: String,
    model: String,
    mode: String,
    #[serde(default)]
    cassette_id: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelProfileQueryRequest {
    version: u8,
    run_id: String,
    agent_id: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelBudgetSetRequest {
    version: u8,
    run_id: String,
    #[serde(default)]
    agent_id: Option<String>,
    #[serde(default)]
    call_limit: Option<i64>,
    #[serde(default)]
    token_limit: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelContextSetRequest {
    version: u8,
    run_id: String,
    #[serde(default)]
    token_limit: Option<i32>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelAccountingRequest {
    version: u8,
    run_id: String,
    #[serde(default)]
    prices: Vec<model_budget::ModelPrice>,
}

type ModelProfileTuple = (String, String, String, Option<String>, i32);
type ModelProfileSnapshotTuple = (String, String, String, String, Option<String>, i32);

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct GeneratedModelResponse {
    action: String,
    text: String,
    loan_belief: String,
    evidence_memory_ids: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RelationshipQueryRequest {
    version: u8,
    run_id: String,
    agent_id: String,
    target_id: String,
    tick: i32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReflectRequest {
    version: u8,
    run_id: String,
    memory_id: String,
    agent_id: String,
    text: String,
    supporting_memory_ids: Vec<String>,
    importance: f64,
    affect: f64,
    created_tick: i32,
}

#[derive(Serialize, Clone, PartialEq)]
struct BeliefView {
    version: u8,
    run_id: String,
    agent_id: String,
    subject_id: String,
    predicate: String,
    value: String,
    confidence: f64,
    evidence_memory_id: String,
    valid_from_tick: i32,
    valid_until_tick: Option<i32>,
    settles_memory_id: Option<String>,
    evidence_source: String,
}

#[derive(Serialize)]
struct BeliefRevisionResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    subject_id: String,
    predicate: String,
    tick: i32,
    changed: bool,
    reason: String,
    belief: Option<BeliefView>,
    settled_memory_id: Option<String>,
}

#[derive(Serialize)]
struct BeliefQueryResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    subject_id: String,
    predicate: String,
    tick: i32,
    belief: Option<BeliefView>,
}

#[derive(Serialize, Clone, PartialEq)]
struct RelationshipView {
    version: u8,
    run_id: String,
    agent_id: String,
    target_id: String,
    trust: f64,
    affection: f64,
    attraction: f64,
    delta: f64,
    affection_delta: f64,
    attraction_delta: f64,
    evidence_memory_id: String,
    valid_from_tick: i32,
    valid_until_tick: Option<i32>,
}

#[derive(Serialize, Clone, PartialEq)]
struct ProfileView {
    version: u8,
    run_id: String,
    agent_id: String,
    valid_from_tick: i32,
    valid_until_tick: Option<i32>,
    openness: f64,
    conscientiousness: f64,
    extraversion: f64,
    agreeableness: f64,
    neuroticism: f64,
}

#[derive(Serialize)]
struct ProfileQueryResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    profile: Option<ProfileView>,
}

#[derive(Serialize)]
struct EmotionResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    ticks_per_day: i32,
    appraisal: String,
    intensity: f64,
    source_memory_id: String,
    valence: f64,
    arousal: f64,
    label: String,
}

#[derive(Serialize)]
struct EmotionStateView {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    valence: f64,
    arousal: f64,
    label: String,
    last_appraisal_tick: i32,
    last_appraisal: String,
    source_memory_id: String,
}

#[derive(Serialize)]
struct EmotionQueryResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    tick: i32,
    state: Option<EmotionStateView>,
}

#[derive(Serialize)]
struct RelationshipQueryResponse {
    version: u8,
    run_id: String,
    agent_id: String,
    target_id: String,
    tick: i32,
    relationship: Option<RelationshipView>,
}

#[derive(Serialize)]
struct ReflectionResponse {
    version: u8,
    run_id: String,
    memory_id: String,
    agent_id: String,
    supporting_memory_ids: Vec<String>,
    memory: MemoryView,
}

fn default_top_k() -> i32 {
    5
}

fn default_one() -> i32 {
    1
}

fn unavailable(error: sqlx::Error) -> StatusCode {
    eprintln!("database error: {error}");
    StatusCode::SERVICE_UNAVAILABLE
}

fn check_headers(headers: &HeaderMap) -> Result<(), StatusCode> {
    if headers.contains_key("origin")
        || headers
            .get("content-type")
            .is_none_or(|value| value != "application/json")
    {
        return Err(StatusCode::FORBIDDEN);
    }
    Ok(())
}

fn valid_id(value: &str) -> bool {
    (1..=128).contains(&value.len()) && value.chars().all(|character| character.is_ascii_graphic())
}

fn valid_text(value: &str, max: usize) -> bool {
    let count = value.chars().count();
    count >= 1 && count <= max
}

fn one_of(value: &str, choices: &[&str]) -> bool {
    choices.contains(&value)
}

fn round6(value: f64) -> f64 {
    (value * 1_000_000.0 + 0.5).floor() / 1_000_000.0
}

fn memory_from_row(run_id: &str, row: MemoryTuple, evidence: Vec<String>) -> MemoryView {
    let (
        memory_id,
        agent_id,
        kind,
        text,
        source,
        importance,
        affect,
        created_tick,
        pinned,
        retired_tick,
        last_used_tick,
        embedding_model,
    ) = row;
    MemoryView {
        version: 1,
        run_id: run_id.to_string(),
        memory_id,
        agent_id,
        kind,
        text,
        source,
        evidence,
        importance,
        affect,
        created_tick,
        pinned,
        retired_tick,
        last_used_tick,
        embedding_model,
    }
}

fn ranked_from_view(
    memory: &MemoryView,
    similarity: f64,
    recency: f64,
    score: f64,
) -> RankedMemoryView {
    RankedMemoryView {
        version: 1,
        run_id: memory.run_id.clone(),
        memory_id: memory.memory_id.clone(),
        agent_id: memory.agent_id.clone(),
        kind: memory.kind.clone(),
        text: memory.text.clone(),
        source: memory.source.clone(),
        evidence: memory.evidence.clone(),
        importance: memory.importance,
        affect: memory.affect,
        created_tick: memory.created_tick,
        pinned: memory.pinned,
        retired_tick: memory.retired_tick,
        last_used_tick: memory.last_used_tick,
        embedding_model: memory.embedding_model.clone(),
        similarity,
        recency,
        score,
    }
}

fn same_creation(left: &MemoryView, right: &MemoryView) -> bool {
    left.run_id == right.run_id
        && left.memory_id == right.memory_id
        && left.agent_id == right.agent_id
        && left.kind == right.kind
        && left.text == right.text
        && left.source == right.source
        && left.evidence == right.evidence
        && left.importance == right.importance
        && left.affect == right.affect
        && left.created_tick == right.created_tick
        && left.pinned == right.pinned
        && left.embedding_model == right.embedding_model
}

fn ok_json<T: Serialize>(value: &T) -> Reply {
    serde_json::to_value(value)
        .map(Json)
        .map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)
}

fn validate_perception(data: &PerceptionCreate) -> Result<(), StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.event_id)
        || data.tick <= 0
        || !one_of(&data.source, &["direct", "reported", "inferred"])
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if let Some(speaker) = &data.speaker
        && !valid_id(speaker)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if let Some(text) = &data.text
        && !valid_text(text, 10_000)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_memory_create(data: &MemoryCreate) -> Result<Vec<String>, StatusCode> {
    let kinds = [
        "episodic",
        "semantic",
        "social",
        "procedural",
        "emotional",
        "reflective",
        "prospective",
        "working",
    ];
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.memory_id)
        || !valid_id(&data.agent_id)
        || !one_of(&data.kind, &kinds)
        || !one_of(&data.source, &["direct", "reported", "inferred"])
        || !valid_text(&data.text, 10_000)
        || !data.importance.is_finite()
        || !(0.0..=1.0).contains(&data.importance)
        || !data.affect.is_finite()
        || !(0.0..=1.0).contains(&data.affect)
        || data.created_tick <= 0
        || data.evidence.is_empty()
        || data.evidence.len() > 100
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let mut seen = HashSet::new();
    for event_id in &data.evidence {
        if !valid_id(event_id) || !seen.insert(event_id) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    let mut evidence = data.evidence.clone();
    evidence.sort();
    Ok(evidence)
}

fn expected_memory(data: &MemoryCreate, evidence: &[String], model: &str) -> MemoryView {
    MemoryView {
        version: 1,
        run_id: data.run_id.clone(),
        memory_id: data.memory_id.clone(),
        agent_id: data.agent_id.clone(),
        kind: data.kind.clone(),
        text: data.text.clone(),
        source: data.source.clone(),
        evidence: evidence.to_vec(),
        importance: data.importance,
        affect: data.affect,
        created_tick: data.created_tick,
        pinned: data.pinned,
        retired_tick: None,
        last_used_tick: None,
        embedding_model: model.to_string(),
    }
}

async fn load_memory_by_id(
    conn: &mut PgConnection,
    run_id: &str,
    memory_id: &str,
) -> Result<Option<MemoryView>, sqlx::Error> {
    let row: Option<MemoryTuple> = sqlx::query_as(
        "SELECT memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, retired_tick, last_used_tick, embedding_model FROM memories WHERE run_id=$1 AND memory_id=$2",
    )
    .bind(run_id)
    .bind(memory_id)
    .fetch_optional(&mut *conn)
    .await?;
    let Some(row) = row else {
        return Ok(None);
    };
    let evidence: Vec<String> = sqlx::query_scalar(
        "SELECT event_id FROM memory_evidence WHERE run_id=$1 AND memory_id=$2 ORDER BY event_id",
    )
    .bind(run_id)
    .bind(memory_id)
    .fetch_all(&mut *conn)
    .await?;
    Ok(Some(memory_from_row(run_id, row, evidence)))
}

async fn evidence_map(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
) -> Result<HashMap<String, Vec<String>>, sqlx::Error> {
    let rows: Vec<(String, String)> = sqlx::query_as(
        "SELECT memory_id, event_id FROM memory_evidence WHERE run_id=$1 AND agent_id=$2 ORDER BY memory_id, event_id",
    )
    .bind(run_id)
    .bind(agent_id)
    .fetch_all(&mut *conn)
    .await?;
    let mut result: HashMap<String, Vec<String>> = HashMap::new();
    for (memory_id, event_id) in rows {
        result.entry(memory_id).or_default().push(event_id);
    }
    Ok(result)
}

async fn ready(State(db): State<PgPool>) -> Reply {
    let (major, extension, label, distance): (i32, String, String, f64) =
        sqlx::query_as("SELECT * FROM readiness")
            .fetch_one(&db)
            .await
            .map_err(unavailable)?;
    let vector = |vec| Embedding {
        document: String::new(),
        vec,
    };
    let reference = 1.0 - vector(vec![3.0, 4.0]).cosine_similarity(&vector(vec![1.0, 0.0]), false);
    if major != 19 || extension != "1.0.0" || label != "near" || (distance - reference).abs() > 1e-6
    {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    Ok(Json(
        json!({"postgres":major,"pgvector":extension,"nearest":label}),
    ))
}

async fn decide(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: Decision =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || data.tick <= 0 || data.agent_id.contains('\0') {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let (input, output): (Value, Value) = sqlx::query_as(
        "SELECT input, output FROM recordings WHERE run_id=$1 AND tick=$2 AND agent_id=$3",
    )
    .bind(&run)
    .bind(data.tick)
    .bind(&data.agent_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    if input != json!(&data) {
        return Err(StatusCode::CONFLICT);
    }
    sqlx::query("INSERT INTO decisions VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING")
        .bind(&run)
        .bind(data.tick)
        .bind(&data.agent_id)
        .bind(input)
        .bind(output)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    let saved = sqlx::query_scalar(
        "SELECT output FROM decisions WHERE run_id=$1 AND tick=$2 AND agent_id=$3",
    )
    .bind(&run)
    .bind(data.tick)
    .bind(data.agent_id)
    .fetch_one(&mut *tx)
    .await
    .map_err(unavailable)?;
    tx.commit().await.map_err(unavailable)?;
    Ok(Json(saved))
}

async fn create_perception(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: PerceptionCreate =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_perception(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    sqlx::query(
        "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.event_id)
    .bind(data.tick)
    .bind(&data.source)
    .bind(&data.speaker)
    .bind(&data.text)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    let row: Option<PerceptionTuple> = sqlx::query_as(
        "SELECT agent_id, event_id, tick, source, speaker, text FROM perceptions WHERE run_id=$1 AND agent_id=$2 AND event_id=$3",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.event_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?;
    let row = row.ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let existing = PerceptionView {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: row.0,
        event_id: row.1,
        tick: row.2,
        source: row.3,
        speaker: row.4,
        text: row.5,
    };
    let expected = PerceptionView {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: data.agent_id.clone(),
        event_id: data.event_id.clone(),
        tick: data.tick,
        source: data.source.clone(),
        speaker: data.speaker.clone(),
        text: data.text.clone(),
    };
    if existing != expected {
        return Err(StatusCode::CONFLICT);
    }
    tx.commit().await.map_err(unavailable)?;
    ok_json(&existing)
}

async fn create_memory(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: MemoryCreate =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let evidence = validate_memory_create(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let config = embedding_models::run_config(&mut conn, &data.run_id).await?;
    let vector =
        embedding_models::embed_texts(&mut conn, &config, std::slice::from_ref(&data.text))
            .await?
            .remove(0);
    drop(conn);
    let model = embedding_models::model_key(&config);
    let embedding = embedding_models::lexical_literal(&config, &vector);
    let expected = expected_memory(&data, &evidence, &model);
    let mut tx = db.begin().await.map_err(unavailable)?;
    for event_id in &evidence {
        let found: Option<i32> = sqlx::query_scalar(
            "SELECT 1 FROM perceptions WHERE run_id=$1 AND agent_id=$2 AND event_id=$3",
        )
        .bind(&data.run_id)
        .bind(&data.agent_id)
        .bind(event_id)
        .fetch_optional(&mut *tx)
        .await
        .map_err(unavailable)?;
        if found.is_none() {
            return Err(StatusCode::CONFLICT);
        }
    }
    let inserted = sqlx::query(
        "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, embedding_model, embedding) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::vector) ON CONFLICT (run_id, memory_id) DO NOTHING",
    )
    .bind(&data.run_id)
    .bind(&data.memory_id)
    .bind(&data.agent_id)
    .bind(&data.kind)
    .bind(&data.text)
    .bind(&data.source)
    .bind(data.importance)
    .bind(data.affect)
    .bind(data.created_tick)
    .bind(data.pinned)
    .bind(&model)
    .bind(&embedding)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    if inserted.rows_affected() == 1 {
        if embedding.is_none() {
            embedding_models::store_vector(
                &mut tx,
                &data.run_id,
                &data.memory_id,
                &config,
                &vector,
            )
            .await?;
        }
        for event_id in &evidence {
            sqlx::query(
                "INSERT INTO memory_evidence (run_id, memory_id, agent_id, event_id) VALUES ($1,$2,$3,$4)",
            )
            .bind(&data.run_id)
            .bind(&data.memory_id)
            .bind(&data.agent_id)
            .bind(event_id)
            .execute(&mut *tx)
            .await
            .map_err(unavailable)?;
        }
        let existing = load_memory_by_id(&mut tx, &data.run_id, &data.memory_id)
            .await
            .map_err(unavailable)?
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        tx.commit().await.map_err(unavailable)?;
        return ok_json(&existing);
    }
    let existing = load_memory_by_id(&mut tx, &data.run_id, &data.memory_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    if !same_creation(&existing, &expected) {
        return Err(StatusCode::CONFLICT);
    }
    tx.commit().await.map_err(unavailable)?;
    ok_json(&existing)
}

async fn retrieve_memories(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RetrieveRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || data.tick <= 0
        || !valid_text(&data.query, 10_000)
        || !(1..=100).contains(&data.top_k)
        || !(1..=1_000_000).contains(&data.ticks_per_day)
        || data
            .embedding_model
            .as_deref()
            .is_some_and(|key| !embedding_models::valid_key(key))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let config = embedding_models::retrieval_config(
        &mut conn,
        &data.run_id,
        data.embedding_model.as_deref(),
    )
    .await?;
    let model = embedding_models::model_key(&config);
    let query_vector =
        embedding_models::embed_texts(&mut conn, &config, std::slice::from_ref(&data.query))
            .await?
            .remove(0);
    let query_literal = format!(
        "[{}]",
        query_vector
            .iter()
            .map(|value| value.to_string())
            .collect::<Vec<_>>()
            .join(",")
    );
    // Never rank a subset: a model missing any active memory is a 409.
    if embedding_models::missing_for_retrieval(
        &mut conn,
        &data.run_id,
        &data.agent_id,
        data.tick,
        &model,
    )
    .await?
        > 0
    {
        return Err(StatusCode::CONFLICT);
    }
    let evidence = evidence_map(&mut conn, &data.run_id, &data.agent_id)
        .await
        .map_err(unavailable)?;
    let pinned_rows: Vec<MemoryTuple> = sqlx::query_as(
        "SELECT m.memory_id, m.agent_id, m.kind, m.text, m.source, m.importance, m.affect, m.created_tick, m.pinned, m.retired_tick, m.last_used_tick, m.embedding_model FROM memories AS m WHERE m.run_id=$1 AND m.agent_id=$2 AND m.created_tick <= $3 AND (m.retired_tick IS NULL OR m.retired_tick > $3) AND m.pinned AND NOT EXISTS (SELECT 1 FROM memory_unpins AS u WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id AND u.unpinned_tick <= $3) ORDER BY m.memory_id",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(data.tick)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let pinned = pinned_rows
        .into_iter()
        .map(|row| {
            let memory_id = row.0.clone();
            memory_from_row(
                &data.run_id,
                row,
                evidence.get(&memory_id).cloned().unwrap_or_default(),
            )
        })
        .collect();
    let rows: Vec<MemoryDistanceTuple> = sqlx::query_as(
        "SELECT m.memory_id, m.agent_id, m.kind, m.text, m.source, m.importance, m.affect, m.created_tick, m.pinned, m.retired_tick, m.last_used_tick, m.embedding_model, COALESCE(e.embedding, CASE WHEN m.embedding_model=$4 THEN m.embedding END) <=> $1::vector AS distance FROM memories AS m LEFT JOIN memory_embeddings AS e ON e.run_id=m.run_id AND e.memory_id=m.memory_id AND e.embedding_model=$4 WHERE m.run_id=$2 AND m.agent_id=$3 AND m.created_tick <= $5 AND (m.retired_tick IS NULL OR m.retired_tick > $5) AND (NOT m.pinned OR EXISTS (SELECT 1 FROM memory_unpins AS u WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id AND u.unpinned_tick <= $5))",
    )
    .bind(&query_literal)
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&model)
    .bind(data.tick)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let mut ranked: Vec<RankedMemoryView> = Vec::new();
    for row in rows {
        let (
            memory_id,
            agent_id,
            kind,
            text,
            source,
            importance,
            affect,
            created_tick,
            pinned_flag,
            retired_tick,
            last_used_tick,
            embedding_model,
            distance,
        ) = row;
        let evidence_list = evidence.get(&memory_id).cloned().unwrap_or_default();
        let similarity = (1.0 - distance / 2.0).clamp(0.0, 1.0);
        let age_days = f64::from(data.tick - created_tick) / f64::from(data.ticks_per_day);
        let recency = 2.0_f64.powf(-age_days / 3.0);
        let score_raw = 0.40 * similarity + 0.25 * importance + 0.20 * recency + 0.15 * affect;
        let score = round6(score_raw);
        let memory = MemoryView {
            version: 1,
            run_id: data.run_id.clone(),
            memory_id,
            agent_id,
            kind,
            text,
            source,
            evidence: evidence_list,
            importance,
            affect,
            created_tick,
            pinned: pinned_flag,
            retired_tick,
            last_used_tick,
            embedding_model,
        };
        ranked.push(ranked_from_view(
            &memory,
            round6(similarity),
            round6(recency),
            score,
        ));
    }
    ranked.sort_by(|left, right| {
        right
            .score
            .partial_cmp(&left.score)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| left.memory_id.cmp(&right.memory_id))
    });
    ranked.truncate(data.top_k as usize);
    let response = RetrieveResponse {
        version: 1,
        run_id: data.run_id,
        agent_id: data.agent_id,
        tick: data.tick,
        top_k: data.top_k,
        ticks_per_day: data.ticks_per_day,
        embedding_model: model,
        weights: Weights {
            similarity: 0.40,
            importance: 0.25,
            recency: 0.20,
            affect: 0.15,
        },
        pinned,
        memories: ranked,
    };
    ok_json(&response)
}

async fn maintain_memories(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: MaintenanceRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || data.tick <= 0
        || !(1..=1_000_000).contains(&data.ticks_per_day)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let mut retired: Vec<String> = sqlx::query_scalar(
        "UPDATE memories AS m SET retired_tick=$1 WHERE m.run_id=$2 AND (NOT m.pinned OR EXISTS (SELECT 1 FROM memory_unpins AS u WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id AND u.unpinned_tick <= $1)) AND m.importance < 0.1 AND m.retired_tick IS NULL AND m.created_tick <= $1 AND ($1 - m.created_tick) > 5 * $3 RETURNING m.memory_id",
    )
    .bind(data.tick)
    .bind(&data.run_id)
    .bind(data.ticks_per_day)
    .fetch_all(&mut *tx)
    .await
    .map_err(unavailable)?;
    retired.sort();
    tx.commit().await.map_err(unavailable)?;
    let response = MaintenanceResponse {
        version: 1,
        run_id: data.run_id,
        tick: data.tick,
        ticks_per_day: data.ticks_per_day,
        retired,
    };
    ok_json(&response)
}

fn validate_belief_revise(data: &BeliefReviseRequest) -> Result<(), StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.subject_id)
        || !valid_id(&data.predicate)
        || !valid_id(&data.value)
        || !valid_id(&data.evidence_memory_id)
        || data.tick <= 0
        || !data.confidence.is_finite()
        || !(0.0..=1.0).contains(&data.confidence)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if let Some(settles) = &data.settles_memory_id
        && !valid_id(settles)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_belief_query(data: &BeliefQueryRequest) -> Result<(), StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.subject_id)
        || !valid_id(&data.predicate)
        || data.tick <= 0
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_relationship_update(data: &RelationshipUpdateRequest) -> Result<(), StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.target_id)
        || !valid_id(&data.evidence_memory_id)
        || data.tick <= 0
        || !data.delta.is_finite()
        || !(-1.0..=1.0).contains(&data.delta)
        || !data.affection_delta.is_finite()
        || !(-1.0..=1.0).contains(&data.affection_delta)
        || !data.attraction_delta.is_finite()
        || !(-1.0..=1.0).contains(&data.attraction_delta)
        || data.agent_id == data.target_id
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_profile_update(data: &ProfileUpdateRequest) -> Result<(), StatusCode> {
    if data.version != 1 || !valid_id(&data.run_id) || !valid_id(&data.agent_id) || data.tick <= 0 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    for trait_value in [
        data.openness,
        data.conscientiousness,
        data.extraversion,
        data.agreeableness,
        data.neuroticism,
    ] {
        if !trait_value.is_finite() || !(0.0..=1.0).contains(&trait_value) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    Ok(())
}

fn validate_profile_query(data: &ProfileQueryRequest) -> Result<(), StatusCode> {
    if data.version != 1 || !valid_id(&data.run_id) || !valid_id(&data.agent_id) || data.tick <= 0 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_emotion_appraise(data: &EmotionAppraiseRequest) -> Result<(), StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.source_memory_id)
        || data.tick <= 0
        || !data.intensity.is_finite()
        || !(0.0..=1.0).contains(&data.intensity)
        || !one_of(
            &data.appraisal,
            &[
                "repayment",
                "default",
                "betrayal",
                "gift",
                "insult",
                "apology",
                "grief",
                "hardship",
                "relief",
            ],
        )
        || !(1..=1_000_000).contains(&data.ticks_per_day)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_emotion_query(data: &EmotionQueryRequest) -> Result<(), StatusCode> {
    if data.version != 1 || !valid_id(&data.run_id) || !valid_id(&data.agent_id) || data.tick <= 0 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_relationship_query(data: &RelationshipQueryRequest) -> Result<(), StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.target_id)
        || data.tick <= 0
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

fn validate_reflect(data: &ReflectRequest) -> Result<Vec<String>, StatusCode> {
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.memory_id)
        || !valid_id(&data.agent_id)
        || !valid_text(&data.text, 10_000)
        || data.supporting_memory_ids.is_empty()
        || data.supporting_memory_ids.len() > 100
        || !data.importance.is_finite()
        || !(0.0..=1.0).contains(&data.importance)
        || !data.affect.is_finite()
        || !(0.0..=1.0).contains(&data.affect)
        || data.created_tick <= 0
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let mut seen = HashSet::new();
    for support in &data.supporting_memory_ids {
        if !valid_id(support) || !seen.insert(support) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    if seen.contains(&data.memory_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let mut supporting = data.supporting_memory_ids.clone();
    supporting.sort();
    Ok(supporting)
}

fn belief_view(run_id: &str, agent_id: &str, row: &BeliefTuple) -> BeliefView {
    BeliefView {
        version: 1,
        run_id: run_id.to_string(),
        agent_id: agent_id.to_string(),
        subject_id: row.0.clone(),
        predicate: row.1.clone(),
        value: row.2.clone(),
        confidence: row.3,
        evidence_memory_id: row.4.clone(),
        valid_from_tick: row.5,
        valid_until_tick: row.6,
        settles_memory_id: row.7.clone(),
        evidence_source: row.8.clone(),
    }
}

fn relationship_view(run_id: &str, agent_id: &str, row: &RelationshipTuple) -> RelationshipView {
    RelationshipView {
        version: 1,
        run_id: run_id.to_string(),
        agent_id: agent_id.to_string(),
        target_id: row.0.clone(),
        trust: row.1,
        affection: row.2,
        attraction: row.3,
        delta: row.4,
        affection_delta: row.5,
        attraction_delta: row.6,
        evidence_memory_id: row.7.clone(),
        valid_from_tick: row.8,
        valid_until_tick: row.9,
    }
}

fn profile_view(run_id: &str, agent_id: &str, row: &ProfileTuple) -> ProfileView {
    ProfileView {
        version: 1,
        run_id: run_id.to_string(),
        agent_id: agent_id.to_string(),
        valid_from_tick: row.0,
        valid_until_tick: row.1,
        openness: row.2,
        conscientiousness: row.3,
        extraversion: row.4,
        agreeableness: row.5,
        neuroticism: row.6,
    }
}

fn emotion_label(valence: f64, arousal: f64) -> &'static str {
    if valence >= 0.3 && arousal >= 0.35 {
        "joy"
    } else if valence >= 0.3 {
        "contentment"
    } else if valence <= -0.6 && arousal >= 0.5 {
        "anger"
    } else if valence <= -0.6 {
        "sadness"
    } else if valence <= -0.3 && arousal >= 0.5 {
        "fear"
    } else if valence <= -0.3 {
        "distress"
    } else if arousal >= 0.5 {
        "alert"
    } else {
        "calm"
    }
}

fn appraisal_base(appraisal: &str) -> Option<(f64, f64)> {
    match appraisal {
        "repayment" => Some((0.5, 0.2)),
        "default" => Some((-0.5, 0.35)),
        "betrayal" => Some((-0.8, 0.6)),
        "gift" => Some((0.4, 0.15)),
        "insult" => Some((-0.45, 0.3)),
        "apology" => Some((0.2, -0.1)),
        "grief" => Some((-0.7, 0.1)),
        // Need episodes (docs/world-paths.md).
        "hardship" => Some((-0.35, 0.3)),
        "relief" => Some((0.3, -0.15)),
        _ => None,
    }
}

fn emotion_appraise_response(data: &EmotionAppraiseRequest, row: &EmotionTuple) -> EmotionResponse {
    EmotionResponse {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: data.agent_id.clone(),
        tick: data.tick,
        ticks_per_day: row.1,
        appraisal: row.2.clone(),
        intensity: row.3,
        source_memory_id: row.4.clone(),
        valence: row.5,
        arousal: row.6,
        label: emotion_label(row.5, row.6).to_string(),
    }
}

fn belief_revision_response(
    data: &BeliefReviseRequest,
    changed: bool,
    reason: &str,
    belief: Option<BeliefView>,
    settled_memory_id: Option<String>,
) -> BeliefRevisionResponse {
    BeliefRevisionResponse {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: data.agent_id.clone(),
        subject_id: data.subject_id.clone(),
        predicate: data.predicate.clone(),
        tick: data.tick,
        changed,
        reason: reason.to_string(),
        belief,
        settled_memory_id,
    }
}

async fn fetch_belief_exact(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    subject_id: &str,
    predicate: &str,
    tick: i32,
) -> Result<Option<BeliefTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT b.subject_id, b.predicate, b.value, b.confidence, b.evidence_memory_id, b.valid_from_tick, b.valid_until_tick, b.settles_memory_id, m.source FROM beliefs AS b JOIN memories AS m ON m.run_id=b.run_id AND m.memory_id=b.evidence_memory_id WHERE b.run_id=$1 AND b.agent_id=$2 AND b.subject_id=$3 AND b.predicate=$4 AND b.valid_from_tick=$5",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(subject_id)
    .bind(predicate)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_belief_at(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    subject_id: &str,
    predicate: &str,
    tick: i32,
) -> Result<Option<BeliefTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT b.subject_id, b.predicate, b.value, b.confidence, b.evidence_memory_id, b.valid_from_tick, b.valid_until_tick, b.settles_memory_id, m.source FROM beliefs AS b JOIN memories AS m ON m.run_id=b.run_id AND m.memory_id=b.evidence_memory_id WHERE b.run_id=$1 AND b.agent_id=$2 AND b.subject_id=$3 AND b.predicate=$4 AND b.valid_from_tick <= $5 AND (b.valid_until_tick IS NULL OR b.valid_until_tick > $5) ORDER BY b.valid_from_tick DESC LIMIT 1",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(subject_id)
    .bind(predicate)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_relationship_exact(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    target_id: &str,
    tick: i32,
) -> Result<Option<RelationshipTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT target_id, trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id, valid_from_tick, valid_until_tick FROM relationships WHERE run_id=$1 AND agent_id=$2 AND target_id=$3 AND valid_from_tick=$4",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(target_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_relationship_at(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    target_id: &str,
    tick: i32,
) -> Result<Option<RelationshipTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT target_id, trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id, valid_from_tick, valid_until_tick FROM relationships WHERE run_id=$1 AND agent_id=$2 AND target_id=$3 AND valid_from_tick <= $4 AND (valid_until_tick IS NULL OR valid_until_tick > $4) ORDER BY valid_from_tick DESC LIMIT 1",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(target_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn revise_belief(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: BeliefReviseRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_belief_revise(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let evidence_memory: Option<(String, String)> =
        sqlx::query_as("SELECT agent_id, source FROM memories WHERE run_id=$1 AND memory_id=$2")
            .bind(&data.run_id)
            .bind(&data.evidence_memory_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    let Some((evidence_agent, evidence_source)) = evidence_memory else {
        return Err(StatusCode::CONFLICT);
    };
    if evidence_agent != data.agent_id {
        return Err(StatusCode::CONFLICT);
    }
    if let Some(settles) = &data.settles_memory_id {
        let row: Option<(String,)> =
            sqlx::query_as("SELECT agent_id FROM memories WHERE run_id=$1 AND memory_id=$2")
                .bind(&data.run_id)
                .bind(settles)
                .fetch_optional(&mut *tx)
                .await
                .map_err(unavailable)?;
        if row.is_none_or(|(agent,)| agent != data.agent_id) {
            return Err(StatusCode::CONFLICT);
        }
    }
    if let Some(row) = fetch_belief_exact(
        &mut tx,
        &data.run_id,
        &data.agent_id,
        &data.subject_id,
        &data.predicate,
        data.tick,
    )
    .await
    .map_err(unavailable)?
    {
        if row.2 == data.value
            && row.3 == data.confidence
            && row.4 == data.evidence_memory_id
            && row.7 == data.settles_memory_id
        {
            if let Some(settles) = &data.settles_memory_id {
                let unpin: Option<(String, i32)> = sqlx::query_as(
                    "SELECT agent_id, unpinned_tick FROM memory_unpins WHERE run_id=$1 AND memory_id=$2",
                )
                .bind(&data.run_id)
                .bind(settles)
                .fetch_optional(&mut *tx)
                .await
                .map_err(unavailable)?;
                if unpin != Some((data.agent_id.clone(), data.tick)) {
                    return Err(StatusCode::CONFLICT);
                }
            }
            let previous: Option<i32> = sqlx::query_scalar(
                "SELECT 1 FROM beliefs WHERE run_id=$1 AND agent_id=$2 AND subject_id=$3 AND predicate=$4 AND valid_until_tick=$5 AND valid_from_tick < $5 LIMIT 1",
            )
            .bind(&data.run_id)
            .bind(&data.agent_id)
            .bind(&data.subject_id)
            .bind(&data.predicate)
            .bind(data.tick)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
            let reason = if previous.is_some() {
                "revised"
            } else {
                "created"
            };
            let response = belief_revision_response(
                &data,
                true,
                reason,
                Some(belief_view(&data.run_id, &data.agent_id, &row)),
                data.settles_memory_id.clone(),
            );
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&response);
        }
        return Err(StatusCode::CONFLICT);
    }
    let latest: Option<i32> = sqlx::query_scalar(
        "SELECT MAX(valid_from_tick) FROM beliefs WHERE run_id=$1 AND agent_id=$2 AND subject_id=$3 AND predicate=$4",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.subject_id)
    .bind(&data.predicate)
    .fetch_one(&mut *tx)
    .await
    .map_err(unavailable)?;
    if let Some(latest_tick) = latest
        && data.tick < latest_tick
    {
        return Err(StatusCode::CONFLICT);
    }
    let active = fetch_belief_at(
        &mut tx,
        &data.run_id,
        &data.agent_id,
        &data.subject_id,
        &data.predicate,
        data.tick,
    )
    .await
    .map_err(unavailable)?;
    if let Some(row) = &active {
        if row.2 == data.value {
            let response = belief_revision_response(
                &data,
                false,
                "already_held",
                Some(belief_view(&data.run_id, &data.agent_id, row)),
                None,
            );
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&response);
        }
        if evidence_source == "reported" {
            let response = belief_revision_response(
                &data,
                false,
                "reported_evidence_only",
                Some(belief_view(&data.run_id, &data.agent_id, row)),
                None,
            );
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&response);
        }
    }
    let unpin_existing = if let Some(settles) = &data.settles_memory_id {
        let row: Option<(String, i32)> = sqlx::query_as(
            "SELECT agent_id, unpinned_tick FROM memory_unpins WHERE run_id=$1 AND memory_id=$2",
        )
        .bind(&data.run_id)
        .bind(settles)
        .fetch_optional(&mut *tx)
        .await
        .map_err(unavailable)?;
        if let Some((agent, tick)) = &row
            && (agent != &data.agent_id || *tick != data.tick)
        {
            return Err(StatusCode::CONFLICT);
        }
        row
    } else {
        None
    };
    if let Some(row) = &active {
        sqlx::query(
            "UPDATE beliefs SET valid_until_tick=$1 WHERE run_id=$2 AND agent_id=$3 AND subject_id=$4 AND predicate=$5 AND valid_from_tick=$6",
        )
        .bind(data.tick)
        .bind(&data.run_id)
        .bind(&data.agent_id)
        .bind(&data.subject_id)
        .bind(&data.predicate)
        .bind(row.5)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    if let Some(settles) = &data.settles_memory_id
        && unpin_existing.is_none()
    {
        sqlx::query(
            "INSERT INTO memory_unpins (run_id, memory_id, agent_id, unpinned_tick) VALUES ($1,$2,$3,$4)",
        )
        .bind(&data.run_id)
        .bind(settles)
        .bind(&data.agent_id)
        .bind(data.tick)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    sqlx::query(
        "INSERT INTO beliefs (run_id, agent_id, subject_id, predicate, value, confidence, evidence_memory_id, valid_from_tick, valid_until_tick, settles_memory_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,NULL,$9)",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.subject_id)
    .bind(&data.predicate)
    .bind(&data.value)
    .bind(data.confidence)
    .bind(&data.evidence_memory_id)
    .bind(data.tick)
    .bind(&data.settles_memory_id)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    let new_row = fetch_belief_exact(
        &mut tx,
        &data.run_id,
        &data.agent_id,
        &data.subject_id,
        &data.predicate,
        data.tick,
    )
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let reason = if active.is_some() {
        "revised"
    } else {
        "created"
    };
    let response = belief_revision_response(
        &data,
        true,
        reason,
        Some(belief_view(&data.run_id, &data.agent_id, &new_row)),
        data.settles_memory_id.clone(),
    );
    tx.commit().await.map_err(unavailable)?;
    ok_json(&response)
}

async fn query_belief(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: BeliefQueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_belief_query(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let row = fetch_belief_at(
        &mut conn,
        &data.run_id,
        &data.agent_id,
        &data.subject_id,
        &data.predicate,
        data.tick,
    )
    .await
    .map_err(unavailable)?;
    let response = BeliefQueryResponse {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: data.agent_id.clone(),
        subject_id: data.subject_id,
        predicate: data.predicate,
        tick: data.tick,
        belief: row
            .as_ref()
            .map(|value| belief_view(&data.run_id, &data.agent_id, value)),
    };
    ok_json(&response)
}

async fn update_relationship(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RelationshipUpdateRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_relationship_update(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let evidence_memory: Option<(String,)> =
        sqlx::query_as("SELECT agent_id FROM memories WHERE run_id=$1 AND memory_id=$2")
            .bind(&data.run_id)
            .bind(&data.evidence_memory_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if evidence_memory.is_none_or(|(agent,)| agent != data.agent_id) {
        return Err(StatusCode::CONFLICT);
    }
    if let Some(row) = fetch_relationship_exact(
        &mut tx,
        &data.run_id,
        &data.agent_id,
        &data.target_id,
        data.tick,
    )
    .await
    .map_err(unavailable)?
    {
        if row.4 == data.delta
            && row.5 == data.affection_delta
            && row.6 == data.attraction_delta
            && row.7 == data.evidence_memory_id
        {
            let response = relationship_view(&data.run_id, &data.agent_id, &row);
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&response);
        }
        return Err(StatusCode::CONFLICT);
    }
    let latest: Option<i32> = sqlx::query_scalar(
        "SELECT MAX(valid_from_tick) FROM relationships WHERE run_id=$1 AND agent_id=$2 AND target_id=$3",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.target_id)
    .fetch_one(&mut *tx)
    .await
    .map_err(unavailable)?;
    if let Some(latest_tick) = latest
        && data.tick < latest_tick
    {
        return Err(StatusCode::CONFLICT);
    }
    let active = fetch_relationship_at(
        &mut tx,
        &data.run_id,
        &data.agent_id,
        &data.target_id,
        data.tick,
    )
    .await
    .map_err(unavailable)?;
    let previous_trust = active.as_ref().map_or(0.0, |row| row.1);
    let previous_affection = active.as_ref().map_or(0.0, |row| row.2);
    let previous_attraction = active.as_ref().map_or(0.0, |row| row.3);
    let trust = round6((previous_trust + data.delta).clamp(-1.0, 1.0));
    let affection = round6((previous_affection + data.affection_delta).clamp(-1.0, 1.0));
    let attraction = round6((previous_attraction + data.attraction_delta).clamp(0.0, 1.0));
    if let Some(row) = &active {
        sqlx::query(
            "UPDATE relationships SET valid_until_tick=$1 WHERE run_id=$2 AND agent_id=$3 AND target_id=$4 AND valid_from_tick=$5",
        )
        .bind(data.tick)
        .bind(&data.run_id)
        .bind(&data.agent_id)
        .bind(&data.target_id)
        .bind(row.8)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    sqlx::query(
        "INSERT INTO relationships (run_id, agent_id, target_id, valid_from_tick, valid_until_tick, trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id) VALUES ($1,$2,$3,$4,NULL,$5,$6,$7,$8,$9,$10,$11)",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.target_id)
    .bind(data.tick)
    .bind(trust)
    .bind(affection)
    .bind(attraction)
    .bind(data.delta)
    .bind(data.affection_delta)
    .bind(data.attraction_delta)
    .bind(&data.evidence_memory_id)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    let new_row = fetch_relationship_exact(
        &mut tx,
        &data.run_id,
        &data.agent_id,
        &data.target_id,
        data.tick,
    )
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let response = relationship_view(&data.run_id, &data.agent_id, &new_row);
    tx.commit().await.map_err(unavailable)?;
    ok_json(&response)
}

async fn query_relationship(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RelationshipQueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_relationship_query(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let row = fetch_relationship_at(
        &mut conn,
        &data.run_id,
        &data.agent_id,
        &data.target_id,
        data.tick,
    )
    .await
    .map_err(unavailable)?;
    let response = RelationshipQueryResponse {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: data.agent_id.clone(),
        target_id: data.target_id,
        tick: data.tick,
        relationship: row
            .as_ref()
            .map(|value| relationship_view(&data.run_id, &data.agent_id, value)),
    };
    ok_json(&response)
}

async fn reflection_existing(
    conn: &mut PgConnection,
    run_id: &str,
    memory_id: &str,
    supporting_ids: &[String],
    expected: &MemoryView,
) -> Result<Option<MemoryView>, StatusCode> {
    let Some(view) = load_memory_by_id(conn, run_id, memory_id)
        .await
        .map_err(unavailable)?
    else {
        return Ok(None);
    };
    let existing_supports: Vec<String> = sqlx::query_scalar(
        "SELECT supporting_memory_id FROM reflection_sources WHERE run_id=$1 AND memory_id=$2 ORDER BY supporting_memory_id",
    )
    .bind(run_id)
    .bind(memory_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    if existing_supports.as_slice() != supporting_ids || !same_creation(&view, expected) {
        return Err(StatusCode::CONFLICT);
    }
    Ok(Some(view))
}

async fn reflect_memory(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ReflectRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let supporting_ids = validate_reflect(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let config = embedding_models::run_config(&mut conn, &data.run_id).await?;
    let vector =
        embedding_models::embed_texts(&mut conn, &config, std::slice::from_ref(&data.text))
            .await?
            .remove(0);
    drop(conn);
    let model = embedding_models::model_key(&config);
    let embedding_literal = embedding_models::lexical_literal(&config, &vector);
    let mut tx = db.begin().await.map_err(unavailable)?;
    let mut sources: Vec<String> = Vec::new();
    let mut evidence_set: BTreeSet<String> = BTreeSet::new();
    for supporting_id in &supporting_ids {
        let row: Option<(String, String)> = sqlx::query_as(
            "SELECT agent_id, source FROM memories WHERE run_id=$1 AND memory_id=$2",
        )
        .bind(&data.run_id)
        .bind(supporting_id)
        .fetch_optional(&mut *tx)
        .await
        .map_err(unavailable)?;
        let Some((agent, source)) = row else {
            return Err(StatusCode::CONFLICT);
        };
        if agent != data.agent_id {
            return Err(StatusCode::CONFLICT);
        }
        sources.push(source);
        let events: Vec<String> = sqlx::query_scalar(
            "SELECT event_id FROM memory_evidence WHERE run_id=$1 AND memory_id=$2 ORDER BY event_id",
        )
        .bind(&data.run_id)
        .bind(supporting_id)
        .fetch_all(&mut *tx)
        .await
        .map_err(unavailable)?;
        for event in events {
            evidence_set.insert(event);
        }
    }
    if evidence_set.is_empty() {
        return Err(StatusCode::CONFLICT);
    }
    let evidence: Vec<String> = evidence_set.into_iter().collect();
    let derived_source = if sources.iter().any(|source| source == "reported") {
        "reported"
    } else if sources.iter().any(|source| source == "inferred") {
        "inferred"
    } else {
        "direct"
    };
    let expected = MemoryView {
        version: 1,
        run_id: data.run_id.clone(),
        memory_id: data.memory_id.clone(),
        agent_id: data.agent_id.clone(),
        kind: "reflective".to_string(),
        text: data.text.clone(),
        source: derived_source.to_string(),
        evidence: evidence.clone(),
        importance: data.importance,
        affect: data.affect,
        created_tick: data.created_tick,
        pinned: false,
        retired_tick: None,
        last_used_tick: None,
        embedding_model: model.clone(),
    };
    if let Some(view) = reflection_existing(
        &mut tx,
        &data.run_id,
        &data.memory_id,
        &supporting_ids,
        &expected,
    )
    .await?
    {
        let response = ReflectionResponse {
            version: 1,
            run_id: data.run_id,
            memory_id: data.memory_id,
            agent_id: data.agent_id,
            supporting_memory_ids: supporting_ids,
            memory: view,
        };
        tx.commit().await.map_err(unavailable)?;
        return ok_json(&response);
    }
    let inserted = sqlx::query(
        "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, embedding_model, embedding) VALUES ($1,$2,$3,'reflective',$4,$5,$6,$7,$8,FALSE,$9,$10::vector) ON CONFLICT (run_id, memory_id) DO NOTHING",
    )
    .bind(&data.run_id)
    .bind(&data.memory_id)
    .bind(&data.agent_id)
    .bind(&data.text)
    .bind(derived_source)
    .bind(data.importance)
    .bind(data.affect)
    .bind(data.created_tick)
    .bind(&model)
    .bind(&embedding_literal)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    if inserted.rows_affected() == 0 {
        let view = reflection_existing(
            &mut tx,
            &data.run_id,
            &data.memory_id,
            &supporting_ids,
            &expected,
        )
        .await?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        let response = ReflectionResponse {
            version: 1,
            run_id: data.run_id,
            memory_id: data.memory_id,
            agent_id: data.agent_id,
            supporting_memory_ids: supporting_ids,
            memory: view,
        };
        tx.commit().await.map_err(unavailable)?;
        return ok_json(&response);
    }
    for event_id in &evidence {
        sqlx::query(
            "INSERT INTO memory_evidence (run_id, memory_id, agent_id, event_id) VALUES ($1,$2,$3,$4)",
        )
        .bind(&data.run_id)
        .bind(&data.memory_id)
        .bind(&data.agent_id)
        .bind(event_id)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    for supporting_id in &supporting_ids {
        sqlx::query(
            "INSERT INTO reflection_sources (run_id, memory_id, agent_id, supporting_memory_id) VALUES ($1,$2,$3,$4)",
        )
        .bind(&data.run_id)
        .bind(&data.memory_id)
        .bind(&data.agent_id)
        .bind(supporting_id)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    if embedding_literal.is_none() {
        embedding_models::store_vector(&mut tx, &data.run_id, &data.memory_id, &config, &vector)
            .await?;
    }
    let view = load_memory_by_id(&mut tx, &data.run_id, &data.memory_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let response = ReflectionResponse {
        version: 1,
        run_id: data.run_id,
        memory_id: data.memory_id,
        agent_id: data.agent_id,
        supporting_memory_ids: supporting_ids,
        memory: view,
    };
    tx.commit().await.map_err(unavailable)?;
    ok_json(&response)
}

async fn fetch_profile_exact(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
) -> Result<Option<ProfileTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT valid_from_tick, valid_until_tick, openness, conscientiousness, extraversion, agreeableness, neuroticism FROM agent_profiles WHERE run_id=$1 AND agent_id=$2 AND valid_from_tick=$3",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_profile_at(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
) -> Result<Option<ProfileTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT valid_from_tick, valid_until_tick, openness, conscientiousness, extraversion, agreeableness, neuroticism FROM agent_profiles WHERE run_id=$1 AND agent_id=$2 AND valid_from_tick <= $3 AND (valid_until_tick IS NULL OR valid_until_tick > $3) ORDER BY valid_from_tick DESC LIMIT 1",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_traits(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
) -> Result<(f64, f64, f64, f64, f64), sqlx::Error> {
    let row = fetch_profile_at(conn, run_id, agent_id, tick).await?;
    Ok(row.map_or((0.5, 0.5, 0.5, 0.5, 0.5), |value| {
        (value.2, value.3, value.4, value.5, value.6)
    }))
}

async fn fetch_emotion_exact(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
) -> Result<Option<EmotionTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal FROM emotion_states WHERE run_id=$1 AND agent_id=$2 AND tick=$3",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_emotion_previous(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
) -> Result<Option<EmotionTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal FROM emotion_states WHERE run_id=$1 AND agent_id=$2 AND tick < $3 ORDER BY tick DESC LIMIT 1",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn fetch_emotion_at_or_before(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
) -> Result<Option<EmotionTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal FROM emotion_states WHERE run_id=$1 AND agent_id=$2 AND tick <= $3 ORDER BY tick DESC LIMIT 1",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
}

async fn update_profile(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ProfileUpdateRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_profile_update(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    if let Some(row) = fetch_profile_exact(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?
    {
        if row.2 == data.openness
            && row.3 == data.conscientiousness
            && row.4 == data.extraversion
            && row.5 == data.agreeableness
            && row.6 == data.neuroticism
        {
            let response = profile_view(&data.run_id, &data.agent_id, &row);
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&response);
        }
        return Err(StatusCode::CONFLICT);
    }
    let latest: Option<i32> = sqlx::query_scalar(
        "SELECT MAX(valid_from_tick) FROM agent_profiles WHERE run_id=$1 AND agent_id=$2",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .fetch_one(&mut *tx)
    .await
    .map_err(unavailable)?;
    if let Some(latest_tick) = latest
        && data.tick < latest_tick
    {
        return Err(StatusCode::CONFLICT);
    }
    let active = fetch_profile_at(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?;
    if let Some(row) = &active {
        sqlx::query(
            "UPDATE agent_profiles SET valid_until_tick=$1 WHERE run_id=$2 AND agent_id=$3 AND valid_from_tick=$4",
        )
        .bind(data.tick)
        .bind(&data.run_id)
        .bind(&data.agent_id)
        .bind(row.0)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    sqlx::query(
        "INSERT INTO agent_profiles (run_id, agent_id, valid_from_tick, valid_until_tick, openness, conscientiousness, extraversion, agreeableness, neuroticism) VALUES ($1,$2,$3,NULL,$4,$5,$6,$7,$8)",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(data.tick)
    .bind(data.openness)
    .bind(data.conscientiousness)
    .bind(data.extraversion)
    .bind(data.agreeableness)
    .bind(data.neuroticism)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    let new_row = fetch_profile_exact(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let response = profile_view(&data.run_id, &data.agent_id, &new_row);
    tx.commit().await.map_err(unavailable)?;
    ok_json(&response)
}

async fn query_profile(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ProfileQueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_profile_query(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let row = fetch_profile_at(&mut conn, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?;
    let response = ProfileQueryResponse {
        version: 1,
        run_id: data.run_id.clone(),
        agent_id: data.agent_id.clone(),
        tick: data.tick,
        profile: row
            .as_ref()
            .map(|value| profile_view(&data.run_id, &data.agent_id, value)),
    };
    ok_json(&response)
}

async fn appraise_emotion(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: EmotionAppraiseRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_emotion_appraise(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let evidence_memory: Option<(String,)> =
        sqlx::query_as("SELECT agent_id FROM memories WHERE run_id=$1 AND memory_id=$2")
            .bind(&data.run_id)
            .bind(&data.source_memory_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if evidence_memory.is_none_or(|(agent,)| agent != data.agent_id) {
        return Err(StatusCode::CONFLICT);
    }
    if let Some(row) = fetch_emotion_exact(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?
    {
        if row.1 == data.ticks_per_day
            && row.2 == data.appraisal
            && row.3 == data.intensity
            && row.4 == data.source_memory_id
        {
            let response = emotion_appraise_response(&data, &row);
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&response);
        }
        return Err(StatusCode::CONFLICT);
    }
    let latest: Option<i32> =
        sqlx::query_scalar("SELECT MAX(tick) FROM emotion_states WHERE run_id=$1 AND agent_id=$2")
            .bind(&data.run_id)
            .bind(&data.agent_id)
            .fetch_one(&mut *tx)
            .await
            .map_err(unavailable)?;
    if let Some(latest_tick) = latest
        && data.tick < latest_tick
    {
        return Err(StatusCode::CONFLICT);
    }
    let previous = fetch_emotion_previous(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?;
    let (previous_valence, previous_arousal) = if let Some(row) = previous {
        let elapsed_days = f64::from(data.tick - row.0) / f64::from(data.ticks_per_day);
        let decay = 2.0_f64.powf(-elapsed_days / 3.0);
        (row.5 * decay, row.6 * decay)
    } else {
        (0.0, 0.0)
    };
    let traits = fetch_traits(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?;
    let extraversion = traits.2;
    let neuroticism = traits.4;
    let (base_valence, base_arousal) =
        appraisal_base(&data.appraisal).ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    let valence_mod = if base_valence >= 0.0 {
        0.75 + 0.5 * extraversion
    } else {
        0.75 + 0.5 * neuroticism
    };
    let arousal_mod = 0.75 + 0.5 * neuroticism;
    let valence =
        round6((previous_valence + base_valence * data.intensity * valence_mod).clamp(-1.0, 1.0));
    let arousal =
        round6((previous_arousal + base_arousal * data.intensity * arousal_mod).clamp(0.0, 1.0));
    sqlx::query(
        "INSERT INTO emotion_states (run_id, agent_id, tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(data.tick)
    .bind(data.ticks_per_day)
    .bind(&data.appraisal)
    .bind(data.intensity)
    .bind(&data.source_memory_id)
    .bind(valence)
    .bind(arousal)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    let new_row = fetch_emotion_exact(&mut tx, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let response = emotion_appraise_response(&data, &new_row);
    tx.commit().await.map_err(unavailable)?;
    ok_json(&response)
}

async fn query_emotion(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: EmotionQueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    validate_emotion_query(&data)?;
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let row = fetch_emotion_at_or_before(&mut conn, &data.run_id, &data.agent_id, data.tick)
        .await
        .map_err(unavailable)?;
    let state = if let Some(row) = row {
        let elapsed_days = f64::from(data.tick - row.0) / f64::from(row.1);
        let decay = 2.0_f64.powf(-elapsed_days / 3.0);
        let valence = round6(row.5 * decay);
        let arousal = round6(row.6 * decay);
        Some(EmotionStateView {
            version: 1,
            run_id: data.run_id.clone(),
            agent_id: data.agent_id.clone(),
            tick: data.tick,
            valence,
            arousal,
            label: emotion_label(valence, arousal).to_string(),
            last_appraisal_tick: row.0,
            last_appraisal: row.2,
            source_memory_id: row.4,
        })
    } else {
        None
    };
    let response = EmotionQueryResponse {
        version: 1,
        run_id: data.run_id,
        agent_id: data.agent_id,
        tick: data.tick,
        state,
    };
    ok_json(&response)
}

fn scenario_root() -> PathBuf {
    PathBuf::from(env::var("ANGA_ROOT").unwrap_or_else(|_| ".".to_string()))
}

/// Population cap for new runs, unborn and absent residents included.
fn max_residents() -> usize {
    usize::try_from(env_i32("ANGA_MAX_RESIDENTS", 256, 1, 100_000)).unwrap_or(256)
}

fn load_scenario(name: &str) -> Result<Scenario, StatusCode> {
    if name.is_empty()
        || name.len() > 64
        || name.starts_with('-')
        || !name
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let path = scenario_root()
        .join("packages")
        .join("scenarios")
        .join(format!("{name}.json"));
    let text = match fs::read_to_string(path) {
        Ok(text) => text,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        Err(_) => return Err(StatusCode::SERVICE_UNAVAILABLE),
    };
    let scenario: Scenario =
        serde_json::from_str(&text).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if scenario.version != 1
        || scenario.id != name
        || scenario.agents.is_empty()
        || scenario.branches.is_empty()
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    validate_scenario_society(&scenario)?;
    world_config(&scenario)?;
    subsystem_runtime::validate_scenario(&scenario)?;
    Ok(scenario)
}

fn world_config(scenario: &Scenario) -> Result<Option<world::Config>, StatusCode> {
    let agents: HashSet<String> = scenario
        .agents
        .iter()
        .map(|agent| agent.id.clone())
        .collect();
    world::validate_world(scenario.world.as_ref(), scenario.ticks_per_day, &agents)
        .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)
}

async fn load_world_state(
    conn: &mut PgConnection,
    run_id: &str,
) -> Result<Option<Value>, sqlx::Error> {
    sqlx::query_scalar("SELECT state FROM run_world WHERE run_id=$1")
        .bind(run_id)
        .fetch_optional(&mut *conn)
        .await
}

async fn save_world_state(
    conn: &mut PgConnection,
    run_id: &str,
    state: &Value,
) -> Result<(), sqlx::Error> {
    sqlx::query(
        "INSERT INTO run_world (run_id, state) VALUES ($1,$2) ON CONFLICT (run_id) DO UPDATE SET state=EXCLUDED.state",
    )
    .bind(run_id)
    .bind(state)
    .execute(&mut *conn)
    .await?;
    Ok(())
}

async fn record_derived_event(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    event: &Value,
) -> Result<(), StatusCode> {
    let seq: i32 =
        sqlx::query_scalar("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=$1")
            .bind(run_id)
            .fetch_one(&mut *conn)
            .await
            .map_err(unavailable)?;
    sqlx::query(
        "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
    )
    .bind(run_id)
    .bind(seq)
    .bind(tick)
    .bind(event_str(event, "id"))
    .bind(event_str(event, "kind"))
    .bind(event.clone())
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    append_stream(conn, run_id, tick, "event", event.clone())
        .await
        .map_err(unavailable)?;
    Ok(())
}

async fn world_tick(
    conn: &mut PgConnection,
    run_row: &RunTuple,
    scenario: &Scenario,
    tick: i32,
) -> Result<(), StatusCode> {
    let run_id = run_row.0.as_str();
    let state = load_world_state(conn, run_id).await.map_err(unavailable)?;
    let config = world_config(scenario)?;
    let (Some(state), Some(config)) = (state, config) else {
        return Ok(());
    };
    let inactive = subsystem_runtime::inactive_set(conn, run_id).await?;
    let (mut next, mut derived) = world::step(&state, &config, tick, &inactive)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let mut effects = Vec::new();
    if config.need_memories {
        let relief;
        (next, relief, effects) =
            world_needs::episodes(&state, &next, &derived, &config, tick, &inactive)
                .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        derived.extend(relief);
    }
    save_world_state(conn, run_id, &next)
        .await
        .map_err(unavailable)?;
    for event in &derived {
        record_derived_event(conn, run_id, tick, event).await?;
    }
    if !effects.is_empty() {
        // Need episodes go through the subsystem effect path.
        let agent_ids: HashSet<String> = get_run_agents(conn, run_id)
            .await
            .map_err(unavailable)?
            .into_iter()
            .map(|agent| agent.0)
            .collect();
        for effect in &effects {
            subsystem_runtime::apply_effect(conn, run_row, "world", tick, &agent_ids, effect)
                .await?;
        }
    }
    Ok(())
}

fn validate_scenario_society(scenario: &Scenario) -> Result<(), StatusCode> {
    let agents: HashSet<&str> = scenario
        .agents
        .iter()
        .map(|agent| agent.id.as_str())
        .collect();
    let mut seen_jobs: HashSet<&str> = HashSet::new();
    for job in &scenario.jobs {
        if !valid_id(&job.id)
            || !seen_jobs.insert(job.id.as_str())
            || !agents.contains(job.employer.as_str())
            || !agents.contains(job.employee.as_str())
            || job.employer == job.employee
            || job.wage < 1
            || job.wage > 1_000_000_000
            || !(1..=1000).contains(&job.pay_every)
            || job.start_tick < 0
            || job
                .end_tick
                .is_some_and(|end_tick| end_tick < job.start_tick)
        {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    let mut seen_properties: HashSet<&str> = HashSet::new();
    for property in &scenario.properties {
        let tenant_invalid = property
            .tenant
            .as_deref()
            .is_some_and(|tenant| !agents.contains(tenant) || tenant == property.owner);
        if !valid_id(&property.id)
            || !seen_properties.insert(property.id.as_str())
            || property.title.trim().is_empty()
            || property.title.chars().count() > 200
            || !agents.contains(property.owner.as_str())
            || property.rent < 0
            || property.rent > 1_000_000_000
            || !(1..=1000).contains(&property.rent_every)
            || property.rent_started_tick < 0
            || tenant_invalid
        {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    let mut seen_goods: HashSet<&str> = HashSet::new();
    for good in &scenario.market {
        if !valid_id(&good.id)
            || !seen_goods.insert(good.id.as_str())
            || good.price < 0
            || good.price > 1_000_000_000
        {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    Ok(())
}

fn validate_event_visible(event: &Value, agents: &HashSet<&str>) -> Result<(), StatusCode> {
    let Some(value) = event.get("visible_to") else {
        return Ok(());
    };
    let Some(items) = value.as_array() else {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    };
    let mut seen: HashSet<&str> = HashSet::new();
    if items.is_empty() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    for item in items {
        let Some(id) = item.as_str() else {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        };
        if !agents.contains(id) || !seen.insert(id) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    Ok(())
}

fn validate_scenario_event(
    event: &Value,
    scenario: &Scenario,
    min_tick: i32,
    max_tick: i32,
) -> Result<(), StatusCode> {
    let Some(object) = event.as_object() else {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    };
    let Some(event_id) = object.get("id").and_then(Value::as_str) else {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    };
    let Some(kind) = object.get("kind").and_then(Value::as_str) else {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    };
    if !valid_id(event_id)
        || !one_of(
            kind,
            &[
                "lend",
                "overdue",
                "repay",
                "observation",
                "message",
                "hire",
                "fire",
                "wage",
                "sell_property",
                "lease",
                "rent",
                "price",
                "trade",
                "move",
                "block",
            ],
        ) && !kind.contains('.')
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let tick = object
        .get("tick")
        .and_then(Value::as_i64)
        .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    if tick < i64::from(min_tick) || tick > i64::from(max_tick) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let agents: HashSet<&str> = scenario
        .agents
        .iter()
        .map(|agent| agent.id.as_str())
        .collect();
    validate_event_visible(event, &agents)?;
    if kind.contains('.') {
        return subsystem_runtime::validate_event(event, scenario);
    }
    let agent_id = |key: &str| -> Result<&str, StatusCode> {
        let value = event.get(key).and_then(Value::as_str).unwrap_or("");
        if agents.contains(value) {
            Ok(value)
        } else {
            Err(StatusCode::UNPROCESSABLE_ENTITY)
        }
    };
    let integer = |key: &str, minimum: i64, maximum: i64| -> Result<i64, StatusCode> {
        let value = event
            .get(key)
            .and_then(Value::as_i64)
            .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
        if value < minimum || value > maximum {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        Ok(value)
    };
    let text_value = |key: &str| -> Result<(), StatusCode> {
        let value = event.get(key).and_then(Value::as_str).unwrap_or("");
        if value.trim().is_empty() || !valid_text(value, 10_000) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        Ok(())
    };
    let known_id = |key: &str| -> Result<(), StatusCode> {
        let value = event.get(key).and_then(Value::as_str).unwrap_or("");
        if valid_id(value) {
            Ok(())
        } else {
            Err(StatusCode::UNPROCESSABLE_ENTITY)
        }
    };
    match kind {
        "lend" => {
            if agent_id("from")? == agent_id("to")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            integer("amount", 1, 1_000_000_000)?;
            let due = integer("due_tick", 0, i64::from(i32::MAX))?;
            if due < tick {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
        }
        "overdue" => known_id("loan_id")?,
        "repay" => {
            known_id("loan_id")?;
            integer("amount", 1, 1_000_000_000)?;
        }
        "observation" => {
            text_value("text")?;
            for key in ["importance", "affect"] {
                if let Some(value) = event.get(key) {
                    let Some(number) = value.as_f64() else {
                        return Err(StatusCode::UNPROCESSABLE_ENTITY);
                    };
                    if !number.is_finite() || !(0.0..=1.0).contains(&number) {
                        return Err(StatusCode::UNPROCESSABLE_ENTITY);
                    }
                }
            }
        }
        "message" => {
            agent_id("speaker")?;
            text_value("text")?;
            if let Some(subject) = event.get("subject_id")
                && !subject.is_null()
                && !subject.as_str().is_some_and(|id| agents.contains(id))
            {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            if let Some(expects_reply) = event.get("expects_reply")
                && !expects_reply.is_boolean()
            {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
        }
        "hire" => {
            if agent_id("employer")? == agent_id("employee")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            integer("wage", 1, 1_000_000_000)?;
            if event.get("pay_every").is_some() {
                integer("pay_every", 1, 1000)?;
            }
            if event.get("job_id").is_some() {
                known_id("job_id")?;
            }
        }
        "fire" => known_id("job_id")?,
        "sell_property" => {
            known_id("property_id")?;
            if agent_id("from")? == agent_id("to")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            integer("price", 0, 1_000_000_000)?;
        }
        "lease" => {
            known_id("property_id")?;
            if agent_id("from")? == agent_id("to")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
        }
        "rent" => {
            known_id("property_id")?;
            if agent_id("from")? == agent_id("to")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            integer("amount", 1, 1_000_000_000)?;
        }
        "price" => {
            known_id("good_id")?;
            integer("price", 0, 1_000_000_000)?;
        }
        "trade" => {
            if agent_id("buyer")? == agent_id("seller")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            known_id("good_id")?;
            integer("quantity", 1, 1_000_000_000)?;
            if event
                .get("unit_price")
                .is_some_and(|value| !value.is_null())
            {
                integer("unit_price", 0, 1_000_000_000)?;
            }
        }
        "wage" => {
            if agent_id("from")? == agent_id("to")? {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            integer("amount", 1, 1_000_000_000)?;
        }
        "move" => {
            let config = world_config(scenario)?;
            world::validate_move_event(event, config.as_ref())
                .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
        }
        "block" => {
            let config = world_config(scenario)?;
            world::validate_block_event(event, config.as_ref())
                .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
        }
        _ => return Err(StatusCode::UNPROCESSABLE_ENTITY),
    }
    Ok(())
}

fn event_tick(event: &Value) -> i32 {
    event.get("tick").and_then(Value::as_i64).unwrap_or(0) as i32
}

fn event_str(event: &Value, key: &str) -> String {
    event
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string()
}

fn event_i32(event: &Value, key: &str) -> Option<i32> {
    event
        .get(key)
        .and_then(Value::as_i64)
        .map(|value| value as i32)
}

fn event_visible(event: &Value, scenario: &Scenario) -> Vec<String> {
    if let Some(items) = event.get("visible_to").and_then(Value::as_array) {
        return items
            .iter()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect();
    }
    let mut agents: Vec<String> = scenario
        .agents
        .iter()
        .map(|agent| agent.id.clone())
        .collect();
    agents.sort();
    agents
}

fn scenario_events(scenario: &Scenario, branch: &str) -> Result<Vec<Value>, StatusCode> {
    let Some(branch_events) = scenario.branches.get(branch) else {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    };
    let mut events = scenario.events.clone();
    events.extend(branch_events.iter().cloned());
    events.sort_by_key(event_tick);
    Ok(events)
}

fn run_view(run: &RunTuple, agents: &[RunAgentTuple]) -> Value {
    let agent_values: Vec<Value> = agents
        .iter()
        .map(|(agent_id, balance, persona)| {
            json!({"agent_id": agent_id, "balance": balance, "persona": persona})
        })
        .collect();
    let intervention = match (&run.9, &run.10, &run.11, &run.12) {
        (Some(id), Some(actor), Some(origin), Some(stored)) => {
            let events: Vec<Value> = match stored {
                Value::Array(items) => items.clone(),
                other => vec![other.clone()],
            };
            let first = events.first().cloned().unwrap_or(Value::Null);
            json!({
                "id": id,
                "actor": actor,
                "origin": origin,
                "events": events,
                "event": first,
            })
        }
        _ => Value::Null,
    };
    let mut view = json!({
        "version": 1,
        "run_id": run.0,
        "scenario": run.1,
        "branch": run.2,
        "seed": run.3,
        "ticks_per_day": run.4,
        "last_tick": run.5,
        "current_tick": run.6,
        "completed": run.6 == run.5,
        "parent_run_id": run.7,
        "fork_tick": run.8,
        "intervention": intervention,
        "agents": agent_values,
    });
    subsystem_runtime::run_view_extras(run, &mut view);
    view
}

async fn get_run_row(
    conn: &mut PgConnection,
    run_id: &str,
) -> Result<Option<RunTuple>, sqlx::Error> {
    sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1"
        ),
    )
    .bind(run_id)
    .fetch_optional(&mut *conn)
    .await
}

async fn get_run_agents(
    conn: &mut PgConnection,
    run_id: &str,
) -> Result<Vec<RunAgentTuple>, sqlx::Error> {
    sqlx::query_as(
        "SELECT agent_id, balance, persona FROM run_agents WHERE run_id=$1 ORDER BY agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
}

async fn append_stream(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    kind: &str,
    payload: Value,
) -> Result<i32, sqlx::Error> {
    let seq: i32 =
        sqlx::query_scalar("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_stream WHERE run_id=$1")
            .bind(run_id)
            .fetch_one(&mut *conn)
            .await?;
    sqlx::query(
        "INSERT INTO run_stream (run_id, seq, tick, kind, payload) VALUES ($1,$2,$3,$4,$5)",
    )
    .bind(run_id)
    .bind(seq)
    .bind(tick)
    .bind(kind)
    .bind(payload)
    .execute(&mut *conn)
    .await?;
    Ok(seq)
}

async fn build_snapshot(
    conn: &mut PgConnection,
    run_row: &RunTuple,
    tick: i32,
) -> Result<Value, sqlx::Error> {
    let run_id = &run_row.0;
    let agents: Vec<Value> = get_run_agents(&mut *conn, run_id)
        .await?
        .into_iter()
        .map(|(agent_id, balance, persona)| {
            json!({"agent_id": agent_id, "balance": balance, "persona": persona})
        })
        .collect();
    let perception_rows: Vec<PerceptionTuple> = sqlx::query_as(
        "SELECT agent_id, event_id, tick, source, speaker, text FROM perceptions WHERE run_id=$1 ORDER BY agent_id, event_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let perceptions: Vec<Value> = perception_rows
        .into_iter()
        .map(|(agent_id, event_id, tick, source, speaker, text)| {
            json!({"agent_id": agent_id, "event_id": event_id, "tick": tick, "source": source, "speaker": speaker, "text": text})
        })
        .collect();
    let memory_rows: Vec<MemoryTuple> = sqlx::query_as(
        "SELECT memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, retired_tick, last_used_tick, embedding_model FROM memories WHERE run_id=$1 ORDER BY memory_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let memories: Vec<Value> = memory_rows
        .into_iter()
        .map(|row| {
            json!({
                "memory_id": row.0, "agent_id": row.1, "kind": row.2, "text": row.3,
                "source": row.4, "importance": row.5, "affect": row.6,
                "created_tick": row.7, "pinned": row.8, "retired_tick": row.9,
                "last_used_tick": row.10, "embedding_model": row.11,
            })
        })
        .collect();
    let evidence_rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT memory_id, agent_id, event_id FROM memory_evidence WHERE run_id=$1 ORDER BY memory_id, agent_id, event_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let memory_evidence: Vec<Value> = evidence_rows
        .into_iter()
        .map(|(memory_id, agent_id, event_id)| {
            json!({"memory_id": memory_id, "agent_id": agent_id, "event_id": event_id})
        })
        .collect();
    let unpin_rows: Vec<(String, String, i32)> = sqlx::query_as(
        "SELECT memory_id, agent_id, unpinned_tick FROM memory_unpins WHERE run_id=$1 ORDER BY memory_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let memory_unpins: Vec<Value> = unpin_rows
        .into_iter()
        .map(|(memory_id, agent_id, unpinned_tick)| {
            json!({"memory_id": memory_id, "agent_id": agent_id, "unpinned_tick": unpinned_tick})
        })
        .collect();
    let belief_rows: Vec<BeliefSnapshotTuple> = sqlx::query_as(
        "SELECT agent_id, subject_id, predicate, value, confidence, evidence_memory_id, valid_from_tick, valid_until_tick, settles_memory_id FROM beliefs WHERE run_id=$1 ORDER BY agent_id, subject_id, predicate, valid_from_tick",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let beliefs: Vec<Value> = belief_rows
        .into_iter()
        .map(|row| {
            json!({
                "agent_id": row.0, "subject_id": row.1, "predicate": row.2,
                "value": row.3, "confidence": row.4, "evidence_memory_id": row.5,
                "valid_from_tick": row.6, "valid_until_tick": row.7,
                "settles_memory_id": row.8,
            })
        })
        .collect();
    let relationship_rows: Vec<RelationshipSnapshotTuple> = sqlx::query_as(
        "SELECT agent_id, target_id, trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id, valid_from_tick, valid_until_tick FROM relationships WHERE run_id=$1 ORDER BY agent_id, target_id, valid_from_tick",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let relationships: Vec<Value> = relationship_rows
        .into_iter()
        .map(|row| {
            json!({
                "agent_id": row.0, "target_id": row.1, "trust": row.2,
                "affection": row.3, "attraction": row.4, "delta": row.5,
                "affection_delta": row.6, "attraction_delta": row.7,
                "evidence_memory_id": row.8, "valid_from_tick": row.9,
                "valid_until_tick": row.10,
            })
        })
        .collect();
    let profile_rows: Vec<ProfileSnapshotTuple> = sqlx::query_as(
        "SELECT agent_id, valid_from_tick, valid_until_tick, openness, conscientiousness, extraversion, agreeableness, neuroticism FROM agent_profiles WHERE run_id=$1 ORDER BY agent_id, valid_from_tick",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let profiles: Vec<Value> = profile_rows
        .into_iter()
        .map(|row| {
            json!({
                "agent_id": row.0, "valid_from_tick": row.1, "valid_until_tick": row.2,
                "openness": row.3, "conscientiousness": row.4, "extraversion": row.5,
                "agreeableness": row.6, "neuroticism": row.7,
            })
        })
        .collect();
    let emotion_rows: Vec<EmotionSnapshotTuple> = sqlx::query_as(
        "SELECT agent_id, tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal FROM emotion_states WHERE run_id=$1 ORDER BY agent_id, tick",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let emotions: Vec<Value> = emotion_rows
        .into_iter()
        .map(|row| {
            json!({
                "agent_id": row.0, "tick": row.1, "ticks_per_day": row.2,
                "appraisal": row.3, "intensity": row.4,
                "source_memory_id": row.5, "valence": row.6, "arousal": row.7,
            })
        })
        .collect();
    let reflection_rows: Vec<(String, String, String)> = sqlx::query_as(
        "SELECT memory_id, agent_id, supporting_memory_id FROM reflection_sources WHERE run_id=$1 ORDER BY memory_id, supporting_memory_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let reflection_sources: Vec<Value> = reflection_rows
        .into_iter()
        .map(|(memory_id, agent_id, supporting_memory_id)| {
            json!({"memory_id": memory_id, "agent_id": agent_id, "supporting_memory_id": supporting_memory_id})
        })
        .collect();
    let model_profile_rows: Vec<ModelProfileSnapshotTuple> = sqlx::query_as(
        "SELECT agent_id, provider, model, mode, cassette_id, updated_tick FROM agent_model_profiles WHERE run_id=$1 ORDER BY agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let model_profiles: Vec<Value> = model_profile_rows
        .into_iter()
        .map(|row| {
            json!({
                "agent_id": row.0, "provider": row.1, "model": row.2,
                "mode": row.3, "cassette_id": row.4, "updated_tick": row.5,
            })
        })
        .collect();
    let event_rows: Vec<(i32, i32, String, String, Value)> = sqlx::query_as(
        "SELECT seq, tick, event_id, kind, payload FROM run_events WHERE run_id=$1 ORDER BY seq",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let events: Vec<Value> = event_rows
        .into_iter()
        .map(|(seq, tick, event_id, kind, payload)| {
            json!({"seq": seq, "tick": tick, "event_id": event_id, "kind": kind, "payload": payload})
        })
        .collect();
    let job_rows: Vec<RunJobTuple> = sqlx::query_as(
        "SELECT job_id, employer_id, employee_id, wage, pay_every, started_tick, ended_tick, status FROM run_jobs WHERE run_id=$1 ORDER BY job_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let jobs: Vec<Value> = job_rows
        .into_iter()
        .map(|row| {
            json!({
                "job_id": row.0, "employer_id": row.1, "employee_id": row.2,
                "wage": row.3, "pay_every": row.4, "started_tick": row.5,
                "ended_tick": row.6, "status": row.7,
            })
        })
        .collect();
    let property_rows: Vec<RunPropertyTuple> = sqlx::query_as(
        "SELECT property_id, title, owner_id, rent, rent_every, rent_started_tick, tenant_id FROM run_properties WHERE run_id=$1 ORDER BY property_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let properties: Vec<Value> = property_rows
        .into_iter()
        .map(
            |(property_id, title, owner_id, rent, rent_every, rent_started_tick, tenant_id)| {
                json!({
                    "property_id": property_id,
                    "title": title,
                    "owner_id": owner_id,
                    "rent": rent,
                    "rent_every": rent_every,
                    "rent_started_tick": rent_started_tick,
                    "tenant_id": tenant_id,
                })
            },
        )
        .collect();
    let market_rows: Vec<(String, i32)> =
        sqlx::query_as("SELECT good_id, price FROM run_market WHERE run_id=$1 ORDER BY good_id")
            .bind(run_id)
            .fetch_all(&mut *conn)
            .await?;
    let market: Vec<Value> = market_rows
        .into_iter()
        .map(|(good_id, price)| json!({"good_id": good_id, "price": price}))
        .collect();
    let slot_rows: Vec<RunSlotTuple> = sqlx::query_as(
        "SELECT agent_id, controller, claimed_tick FROM run_slots WHERE run_id=$1 ORDER BY agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    let slots: Vec<Value> = slot_rows
        .into_iter()
        .map(|(agent_id, controller, claimed_tick)| {
            json!({"agent_id": agent_id, "controller": controller, "claimed_tick": claimed_tick})
        })
        .collect();
    let world_state = load_world_state(&mut *conn, run_id).await?;
    let mut snapshot = json!({
        "version": 1,
        "scenario": run_row.1,
        "branch": run_row.2,
        "seed": run_row.3,
        "ticks_per_day": run_row.4,
        "tick": tick,
        "agents": agents,
        "perceptions": perceptions,
        "memories": memories,
        "memory_evidence": memory_evidence,
        "memory_unpins": memory_unpins,
        "beliefs": beliefs,
        "relationships": relationships,
        "profiles": profiles,
        "emotions": emotions,
        "reflection_sources": reflection_sources,
        "model_profiles": model_profiles,
        "events": events,
        "jobs": jobs,
        "properties": properties,
        "market": market,
        "slots": slots,
    });
    if let Some(state) = world_state {
        snapshot["world"] = world::snapshot_view(&state, tick)
            .map_err(|_| sqlx::Error::Protocol("invalid world state".to_string()))?;
    }
    subsystem_runtime::extend_snapshot(conn, run_id, &mut snapshot).await?;
    model_budget::extend_snapshot(conn, run_id, &mut snapshot).await?;
    context_budget::extend_snapshot(conn, run_id, &mut snapshot).await?;
    Ok(snapshot)
}

fn canonical_bytes(value: &Value, out: &mut Vec<u8>) {
    match value {
        Value::Null => out.extend_from_slice(b"N;"),
        Value::Bool(true) => out.extend_from_slice(b"T;"),
        Value::Bool(false) => out.extend_from_slice(b"F;"),
        Value::Number(number) => {
            if number.is_f64() {
                let value = number.as_f64().unwrap_or(0.0);
                let normalized = if value == 0.0 { 0.0 } else { value };
                out.extend_from_slice(b"D");
                out.extend_from_slice(format!("{normalized:.6}").as_bytes());
                out.extend_from_slice(b";");
            } else if let Some(value) = number.as_i64() {
                out.extend_from_slice(b"I");
                out.extend_from_slice(value.to_string().as_bytes());
                out.extend_from_slice(b";");
            } else if let Some(value) = number.as_u64() {
                out.extend_from_slice(b"I");
                out.extend_from_slice(value.to_string().as_bytes());
                out.extend_from_slice(b";");
            }
        }
        Value::String(text) => {
            let bytes = text.as_bytes();
            out.extend_from_slice(b"S");
            out.extend_from_slice(bytes.len().to_string().as_bytes());
            out.extend_from_slice(b":");
            out.extend_from_slice(bytes);
            out.extend_from_slice(b";");
        }
        Value::Array(items) => {
            out.extend_from_slice(b"L");
            out.extend_from_slice(items.len().to_string().as_bytes());
            out.extend_from_slice(b"[");
            for item in items {
                canonical_bytes(item, out);
            }
            out.extend_from_slice(b"];");
        }
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            out.extend_from_slice(b"O");
            out.extend_from_slice(keys.len().to_string().as_bytes());
            out.extend_from_slice(b"{");
            for key in keys {
                let bytes = key.as_bytes();
                out.extend_from_slice(b"S");
                out.extend_from_slice(bytes.len().to_string().as_bytes());
                out.extend_from_slice(b":");
                out.extend_from_slice(bytes);
                out.extend_from_slice(b";");
                canonical_bytes(&map[key], out);
            }
            out.extend_from_slice(b"};");
        }
    }
}

fn state_digest(snapshot: &Value) -> String {
    let mut bytes = Vec::new();
    canonical_bytes(snapshot, &mut bytes);
    let mut hasher = Sha256::new();
    hasher.update(&bytes);
    hasher
        .finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

async fn write_checkpoint(
    conn: &mut PgConnection,
    run_row: &RunTuple,
    tick: i32,
) -> Result<(String, Value), sqlx::Error> {
    let snapshot = build_snapshot(&mut *conn, run_row, tick).await?;
    let digest = state_digest(&snapshot);
    sqlx::query(
        "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) VALUES ($1,$2,$3,$4)",
    )
    .bind(&run_row.0)
    .bind(tick)
    .bind(&digest)
    .bind(snapshot.clone())
    .execute(&mut *conn)
    .await?;
    Ok((digest, snapshot))
}

#[allow(clippy::too_many_arguments)]
async fn runtime_create_memory(
    conn: &mut PgConnection,
    run_id: &str,
    memory_id: &str,
    agent_id: &str,
    kind: &str,
    text: &str,
    source: &str,
    evidence: &[String],
    importance: f64,
    affect: f64,
    created_tick: i32,
    pinned: bool,
) -> Result<(), StatusCode> {
    let (model, embedding_literal) = embedding_models::creation_vector(conn, run_id, text).await?;
    let mut sorted_evidence = evidence.to_vec();
    sorted_evidence.sort();
    sqlx::query(
        "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, embedding_model, embedding) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::vector)",
    )
    .bind(run_id)
    .bind(memory_id)
    .bind(agent_id)
    .bind(kind)
    .bind(text)
    .bind(source)
    .bind(importance)
    .bind(affect)
    .bind(created_tick)
    .bind(pinned)
    .bind(&model)
    .bind(&embedding_literal)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    for event_id in &sorted_evidence {
        sqlx::query(
            "INSERT INTO memory_evidence (run_id, memory_id, agent_id, event_id) VALUES ($1,$2,$3,$4)",
        )
        .bind(run_id)
        .bind(memory_id)
        .bind(agent_id)
        .bind(event_id)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn runtime_belief_revise(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    subject_id: &str,
    predicate: &str,
    value: &str,
    confidence: f64,
    evidence_memory_id: &str,
    tick: i32,
    settles_memory_id: Option<&str>,
) -> Result<(), StatusCode> {
    if cognition_merge::belief(
        &mut *conn,
        run_id,
        agent_id,
        subject_id,
        predicate,
        value,
        confidence,
        evidence_memory_id,
        tick,
        settles_memory_id,
    )
    .await?
    {
        return Ok(());
    }
    let active = fetch_belief_at(&mut *conn, run_id, agent_id, subject_id, predicate, tick)
        .await
        .map_err(unavailable)?;
    if let Some(row) = &active {
        sqlx::query(
            "UPDATE beliefs SET valid_until_tick=$1 WHERE run_id=$2 AND agent_id=$3 AND subject_id=$4 AND predicate=$5 AND valid_from_tick=$6",
        )
        .bind(tick)
        .bind(run_id)
        .bind(agent_id)
        .bind(subject_id)
        .bind(predicate)
        .bind(row.5)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    if let Some(settles) = settles_memory_id {
        sqlx::query(
            "INSERT INTO memory_unpins (run_id, memory_id, agent_id, unpinned_tick) VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING",
        )
        .bind(run_id)
        .bind(settles)
        .bind(agent_id)
        .bind(tick)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    sqlx::query(
        "INSERT INTO beliefs (run_id, agent_id, subject_id, predicate, value, confidence, evidence_memory_id, valid_from_tick, valid_until_tick, settles_memory_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,NULL,$9)",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(subject_id)
    .bind(predicate)
    .bind(value)
    .bind(confidence)
    .bind(evidence_memory_id)
    .bind(tick)
    .bind(settles_memory_id)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn runtime_relationship_update(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    target_id: &str,
    tick: i32,
    delta: f64,
    affection_delta: f64,
    attraction_delta: f64,
    evidence_memory_id: &str,
) -> Result<(), StatusCode> {
    if cognition_merge::relationship(
        &mut *conn,
        run_id,
        agent_id,
        target_id,
        tick,
        (delta, affection_delta, attraction_delta),
        evidence_memory_id,
    )
    .await?
    {
        return Ok(());
    }
    let active = fetch_relationship_at(&mut *conn, run_id, agent_id, target_id, tick)
        .await
        .map_err(unavailable)?;
    let previous_trust = active.as_ref().map_or(0.0, |row| row.1);
    let previous_affection = active.as_ref().map_or(0.0, |row| row.2);
    let previous_attraction = active.as_ref().map_or(0.0, |row| row.3);
    let trust = round6((previous_trust + delta).clamp(-1.0, 1.0));
    let affection = round6((previous_affection + affection_delta).clamp(-1.0, 1.0));
    let attraction = round6((previous_attraction + attraction_delta).clamp(0.0, 1.0));
    if let Some(row) = &active {
        sqlx::query(
            "UPDATE relationships SET valid_until_tick=$1 WHERE run_id=$2 AND agent_id=$3 AND target_id=$4 AND valid_from_tick=$5",
        )
        .bind(tick)
        .bind(run_id)
        .bind(agent_id)
        .bind(target_id)
        .bind(row.8)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    sqlx::query(
        "INSERT INTO relationships (run_id, agent_id, target_id, valid_from_tick, valid_until_tick, trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id) VALUES ($1,$2,$3,$4,NULL,$5,$6,$7,$8,$9,$10,$11)",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(target_id)
    .bind(tick)
    .bind(trust)
    .bind(affection)
    .bind(attraction)
    .bind(delta)
    .bind(affection_delta)
    .bind(attraction_delta)
    .bind(evidence_memory_id)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn runtime_emotion_appraise(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
    appraisal: &str,
    intensity: f64,
    source_memory_id: &str,
    ticks_per_day: i32,
) -> Result<(), StatusCode> {
    if cognition_merge::emotion(
        &mut *conn,
        run_id,
        agent_id,
        tick,
        appraisal,
        intensity,
        source_memory_id,
    )
    .await?
    {
        return Ok(());
    }
    let previous = fetch_emotion_previous(&mut *conn, run_id, agent_id, tick)
        .await
        .map_err(unavailable)?;
    let (previous_valence, previous_arousal) = if let Some(row) = previous {
        let elapsed_days = f64::from(tick - row.0) / f64::from(ticks_per_day);
        let decay = 2.0_f64.powf(-elapsed_days / 3.0);
        (row.5 * decay, row.6 * decay)
    } else {
        (0.0, 0.0)
    };
    let traits = fetch_traits(&mut *conn, run_id, agent_id, tick)
        .await
        .map_err(unavailable)?;
    let extraversion = traits.2;
    let neuroticism = traits.4;
    let (base_valence, base_arousal) =
        appraisal_base(appraisal).ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    let valence_mod = if base_valence >= 0.0 {
        0.75 + 0.5 * extraversion
    } else {
        0.75 + 0.5 * neuroticism
    };
    let arousal_mod = 0.75 + 0.5 * neuroticism;
    let valence =
        round6((previous_valence + base_valence * intensity * valence_mod).clamp(-1.0, 1.0));
    let arousal =
        round6((previous_arousal + base_arousal * intensity * arousal_mod).clamp(0.0, 1.0));
    sqlx::query(
        "INSERT INTO emotion_states (run_id, agent_id, tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .bind(ticks_per_day)
    .bind(appraisal)
    .bind(intensity)
    .bind(source_memory_id)
    .bind(valence)
    .bind(arousal)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

async fn runtime_maintenance(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    ticks_per_day: i32,
) -> Result<Vec<String>, StatusCode> {
    let mut retired: Vec<String> = sqlx::query_scalar(
        "UPDATE memories AS m SET retired_tick=$1 WHERE m.run_id=$2 AND (NOT m.pinned OR EXISTS (SELECT 1 FROM memory_unpins AS u WHERE u.run_id=m.run_id AND u.memory_id=m.memory_id AND u.agent_id=m.agent_id AND u.unpinned_tick <= $1)) AND m.importance < 0.1 AND m.retired_tick IS NULL AND m.created_tick <= $1 AND ($1 - m.created_tick) > 5 * $3 RETURNING m.memory_id",
    )
    .bind(tick)
    .bind(run_id)
    .bind(ticks_per_day)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    retired.sort();
    Ok(retired)
}

async fn transfer_balance(
    conn: &mut PgConnection,
    run_id: &str,
    sender: &str,
    receiver: &str,
    amount: i32,
) -> Result<(), StatusCode> {
    let balance: Option<i32> =
        sqlx::query_scalar("SELECT balance FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(sender)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if balance.is_none_or(|value| value < amount) {
        return Err(StatusCode::CONFLICT);
    }
    sqlx::query("UPDATE run_agents SET balance = balance - $1 WHERE run_id=$2 AND agent_id=$3")
        .bind(amount)
        .bind(run_id)
        .bind(sender)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    sqlx::query("UPDATE run_agents SET balance = balance + $1 WHERE run_id=$2 AND agent_id=$3")
        .bind(amount)
        .bind(run_id)
        .bind(receiver)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn process_runtime_event(
    conn: &mut PgConnection,
    run_id: &str,
    scenario: &Scenario,
    events: &[Value],
    initial_trust: &HashMap<(String, String), f64>,
    event: &Value,
) -> Result<Vec<Value>, StatusCode> {
    let tick = event_tick(event);
    let event_id = event_str(event, "id");
    let kind = event_str(event, "kind");
    let visible =
        subsystem_runtime::active_only(conn, run_id, event_visible(event, scenario)).await?;
    let mut dialogues: Vec<Value> = Vec::new();
    let perception_source = if kind == "message" {
        "reported"
    } else {
        "direct"
    };
    let perception_speaker = if kind == "message" {
        event
            .get("speaker")
            .and_then(Value::as_str)
            .map(str::to_string)
    } else {
        None
    };
    let perception_text = event
        .get("text")
        .and_then(Value::as_str)
        .map(str::to_string);
    for agent_id in &visible {
        sqlx::query(
            "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
        )
        .bind(run_id)
        .bind(agent_id)
        .bind(&event_id)
        .bind(tick)
        .bind(perception_source)
        .bind(&perception_speaker)
        .bind(&perception_text)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    match kind.as_str() {
        "lend" => {
            let lender = event_str(event, "from");
            let borrower = event_str(event, "to");
            let amount = event_i32(event, "amount").unwrap_or(0);
            let due = event_i32(event, "due_tick").unwrap_or(0);
            transfer_balance(conn, run_id, &lender, &borrower, amount).await?;
            for agent_id in &visible {
                let (text, importance, affect, pinned) = if agent_id == &lender {
                    (
                        format!("I lent {borrower} {amount} units, due on day {due}."),
                        0.9,
                        0.1,
                        true,
                    )
                } else if agent_id == &borrower {
                    (
                        format!("I borrowed {amount} units from {lender}, due on day {due}."),
                        0.8,
                        0.2,
                        false,
                    )
                } else {
                    continue;
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    pinned,
                )
                .await?;
            }
            let lender_memory = format!("{event_id}_{lender}");
            runtime_belief_revise(
                conn,
                run_id,
                &lender,
                &borrower,
                "loan_status",
                "open",
                0.9,
                &lender_memory,
                tick,
                None,
            )
            .await?;
            let trust_initial = initial_trust
                .get(&(lender.clone(), borrower.clone()))
                .copied()
                .unwrap_or(0.0);
            runtime_relationship_update(
                conn,
                run_id,
                &lender,
                &borrower,
                tick,
                trust_initial,
                0.3,
                0.1,
                &lender_memory,
            )
            .await?;
        }
        "overdue" => {
            let loan_id = event_str(event, "loan_id");
            let loan = events
                .iter()
                .find(|item| event_str(item, "kind") == "lend" && event_str(item, "id") == loan_id)
                .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
            if society_effects::loan_closed(conn, run_id, &loan_id).await? {
                return Ok(dialogues);
            }
            let lender = event_str(loan, "from");
            let borrower = event_str(loan, "to");
            for agent_id in &visible {
                let (text, importance, affect) = if agent_id == &lender {
                    (
                        format!("The deadline passed without payment from {borrower}."),
                        0.8,
                        0.6,
                    )
                } else if agent_id == &borrower {
                    (
                        format!("I missed the deadline to repay {lender}."),
                        0.7,
                        0.5,
                    )
                } else {
                    continue;
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
            let late_memory = format!("{event_id}_{lender}");
            runtime_belief_revise(
                conn,
                run_id,
                &lender,
                &borrower,
                "loan_status",
                "overdue",
                0.95,
                &late_memory,
                tick,
                None,
            )
            .await?;
            runtime_emotion_appraise(
                conn,
                run_id,
                &lender,
                tick,
                "default",
                0.8,
                &late_memory,
                scenario.ticks_per_day,
            )
            .await?;
            runtime_relationship_update(
                conn,
                run_id,
                &lender,
                &borrower,
                tick,
                -0.3,
                -0.6,
                -0.3,
                &late_memory,
            )
            .await?;
        }
        "repay" => {
            let loan_id = event_str(event, "loan_id");
            let loan = events
                .iter()
                .find(|item| event_str(item, "kind") == "lend" && event_str(item, "id") == loan_id)
                .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
            if society_effects::loan_closed(conn, run_id, &loan_id).await? {
                return Ok(dialogues);
            }
            let lender = event_str(loan, "from");
            let borrower = event_str(loan, "to");
            let amount = event_i32(event, "amount").unwrap_or(0);
            transfer_balance(conn, run_id, &borrower, &lender, amount).await?;
            for agent_id in &visible {
                let (text, importance, affect) = if agent_id == &lender {
                    (
                        format!("I received {amount} units from {borrower} on day {tick}."),
                        0.9,
                        0.8,
                    )
                } else if agent_id == &borrower {
                    (
                        format!("I repaid {amount} units to {lender} on day {tick}."),
                        0.8,
                        0.5,
                    )
                } else {
                    continue;
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
            let payment_memory = format!("{event_id}_{lender}");
            let loan_memory = format!("{loan_id}_{lender}");
            runtime_belief_revise(
                conn,
                run_id,
                &lender,
                &borrower,
                "loan_status",
                "paid",
                0.99,
                &payment_memory,
                tick,
                Some(&loan_memory),
            )
            .await?;
            runtime_emotion_appraise(
                conn,
                run_id,
                &lender,
                tick,
                "repayment",
                0.9,
                &payment_memory,
                scenario.ticks_per_day,
            )
            .await?;
            runtime_relationship_update(
                conn,
                run_id,
                &lender,
                &borrower,
                tick,
                0.1,
                0.5,
                0.2,
                &payment_memory,
            )
            .await?;
        }
        "observation" => {
            let importance = event
                .get("importance")
                .and_then(Value::as_f64)
                .unwrap_or(0.5);
            let affect = event.get("affect").and_then(Value::as_f64).unwrap_or(0.0);
            let text = event_str(event, "text");
            for agent_id in &visible {
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "message" => {
            let importance = event
                .get("importance")
                .and_then(Value::as_f64)
                .unwrap_or(0.5);
            let affect = event.get("affect").and_then(Value::as_f64).unwrap_or(0.1);
            let text = event_str(event, "text");
            for agent_id in &visible {
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "social",
                    &text,
                    "reported",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
            if event.get("expects_reply").and_then(Value::as_bool) == Some(true) {
                let speaker = event.get("speaker").and_then(Value::as_str);
                let subject_id = event.get("subject_id").and_then(Value::as_str);
                let prompt = event.get("text").and_then(Value::as_str);
                if let (Some(speaker), Some(subject_id), Some(prompt)) =
                    (speaker, subject_id, prompt)
                    && !prompt.is_empty()
                {
                    for responder in &visible {
                        if responder.as_str() == speaker {
                            continue;
                        }
                        if paired::active_controller(conn, run_id, responder)
                            .await?
                            .is_some()
                        {
                            // A human controls this resident: never let a model speak.
                            dialogues.push(paired::awaiting_event(
                                &event_id, tick, responder, speaker, subject_id,
                            ));
                            continue;
                        }
                        let profile: Option<(String, String, String, Option<String>)> =
                            sqlx::query_as(
                                "SELECT provider, model, mode, cassette_id FROM agent_model_profiles WHERE run_id=$1 AND agent_id=$2",
                            )
                            .bind(run_id)
                            .bind(responder)
                            .fetch_optional(&mut *conn)
                            .await
                            .map_err(unavailable)?;
                        let Some((provider, model_name, mode, cassette_id)) = profile else {
                            continue;
                        };
                        let envelope = invoke_model_with_conn(
                            conn,
                            run_id,
                            responder,
                            tick,
                            speaker,
                            subject_id,
                            prompt,
                            &provider,
                            &model_name,
                            &mode,
                            cassette_id,
                        )
                        .await?;
                        let dialogue_id = format!("reply_{event_id}_{responder}");
                        let response = &envelope["response"];
                        let dialogue = json!({
                            "id": dialogue_id,
                            "kind": "dialogue",
                            "tick": tick,
                            "speaker": responder,
                            "to": speaker,
                            "subject_id": subject_id,
                            "text": response["text"],
                            "action": response["action"],
                            "loan_belief": response["loan_belief"],
                            "evidence_memory_ids": response["evidence_memory_ids"],
                            "provider": envelope["provider"],
                            "model": envelope["model"],
                            "mode": envelope["mode"],
                            "cassette_id": envelope["cassette_id"],
                            "from_cassette": envelope["from_cassette"],
                            "request_digest": envelope["request_digest"],
                            "usage": envelope["usage"],
                        });
                        let mut dialogue = dialogue;
                        if envelope.get("budget_exhausted").is_some() {
                            dialogue["budget_exhausted"] = json!(true);
                        }
                        dialogues.push(dialogue);
                        let action = response["action"].as_str().unwrap_or("");
                        let reply_text = response["text"].as_str().unwrap_or("");
                        if action == "say" && !reply_text.is_empty() {
                            sqlx::query(
                                "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                            )
                            .bind(run_id)
                            .bind(responder)
                            .bind(&dialogue_id)
                            .bind(tick)
                            .bind("direct")
                            .bind(responder)
                            .bind(reply_text)
                            .execute(&mut *conn)
                            .await
                            .map_err(unavailable)?;
                            sqlx::query(
                                "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                            )
                            .bind(run_id)
                            .bind(speaker)
                            .bind(&dialogue_id)
                            .bind(tick)
                            .bind("reported")
                            .bind(responder)
                            .bind(reply_text)
                            .execute(&mut *conn)
                            .await
                            .map_err(unavailable)?;
                            runtime_create_memory(
                                conn,
                                run_id,
                                &format!("{dialogue_id}_{responder}"),
                                responder,
                                "social",
                                reply_text,
                                "direct",
                                std::slice::from_ref(&dialogue_id),
                                0.6,
                                0.1,
                                tick,
                                false,
                            )
                            .await?;
                            runtime_create_memory(
                                conn,
                                run_id,
                                &format!("{dialogue_id}_{speaker}"),
                                speaker,
                                "social",
                                reply_text,
                                "reported",
                                std::slice::from_ref(&dialogue_id),
                                0.5,
                                0.1,
                                tick,
                                false,
                            )
                            .await?;
                        }
                    }
                }
            }
        }
        "wage" => {
            let sender = event_str(event, "from");
            let receiver = event_str(event, "to");
            let amount = event_i32(event, "amount").unwrap_or(0);
            ensure_agent_exists(conn, run_id, &sender).await?;
            ensure_agent_exists(conn, run_id, &receiver).await?;
            transfer_balance(conn, run_id, &sender, &receiver, amount).await?;
            for agent_id in [&sender, &receiver] {
                let (text, importance, affect) = if agent_id == &sender {
                    (
                        format!("I paid {amount} units to {receiver} as wages."),
                        0.6,
                        0.1,
                    )
                } else {
                    (
                        format!("I received {amount} units from {sender} as wages."),
                        0.7,
                        0.3,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "hire" => {
            let employer = event_str(event, "employer");
            let employee = event_str(event, "employee");
            let job_id = event
                .get("job_id")
                .and_then(Value::as_str)
                .map_or_else(|| event_id.clone(), str::to_string);
            let wage = event_i32(event, "wage").unwrap_or(0);
            let pay_every = event_i32(event, "pay_every").unwrap_or(1);
            ensure_agent_exists(conn, run_id, &employer).await?;
            ensure_agent_exists(conn, run_id, &employee).await?;
            if employer == employee || wage < 1 || pay_every < 1 {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            let existing_job: Option<String> =
                sqlx::query_scalar("SELECT job_id FROM run_jobs WHERE run_id=$1 AND job_id=$2")
                    .bind(run_id)
                    .bind(&job_id)
                    .fetch_optional(&mut *conn)
                    .await
                    .map_err(unavailable)?;
            if existing_job.is_some() {
                return Err(StatusCode::CONFLICT);
            }
            sqlx::query(
                "INSERT INTO run_jobs (run_id, job_id, employer_id, employee_id, wage, pay_every, started_tick, ended_tick, status) VALUES ($1,$2,$3,$4,$5,$6,$7,NULL,'active')",
            )
            .bind(run_id)
            .bind(&job_id)
            .bind(&employer)
            .bind(&employee)
            .bind(wage)
            .bind(pay_every)
            .bind(tick)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
            for agent_id in [&employer, &employee] {
                let (text, importance, affect) = if agent_id == &employer {
                    (
                        format!(
                            "I hired {employee} for {wage} units every {pay_every} tick(s) ({job_id})."
                        ),
                        0.7,
                        0.3,
                    )
                } else {
                    (
                        format!(
                            "I now work for {employer} at {wage} units every {pay_every} tick(s) ({job_id})."
                        ),
                        0.7,
                        0.4,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "fire" => {
            let job_id = event_str(event, "job_id");
            let job: Option<(String, String, String)> = sqlx::query_as(
                "SELECT employer_id, employee_id, status FROM run_jobs WHERE run_id=$1 AND job_id=$2",
            )
            .bind(run_id)
            .bind(&job_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            let Some((employer, employee, status)) = job else {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            };
            if status != "active" {
                return Err(StatusCode::CONFLICT);
            }
            sqlx::query(
                "UPDATE run_jobs SET status='ended', ended_tick=$1 WHERE run_id=$2 AND job_id=$3",
            )
            .bind(tick)
            .bind(run_id)
            .bind(&job_id)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
            for agent_id in [&employer, &employee] {
                let (text, importance, affect) = if agent_id == &employer {
                    (format!("I ended {employee}'s job ({job_id})."), 0.6, 0.2)
                } else {
                    (
                        format!("My job with {employer} ended ({job_id})."),
                        0.6,
                        0.4,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "sell_property" => {
            let property_id = event_str(event, "property_id");
            let property: Option<(String, String)> = sqlx::query_as(
                "SELECT owner_id, title FROM run_properties WHERE run_id=$1 AND property_id=$2",
            )
            .bind(run_id)
            .bind(&property_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            let Some((owner, _title)) = property else {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            };
            let seller = event_str(event, "from");
            let buyer = event_str(event, "to");
            let price = event_i32(event, "price").unwrap_or(0);
            if owner != seller || seller == buyer || price < 0 {
                return Err(StatusCode::CONFLICT);
            }
            ensure_agent_exists(conn, run_id, &seller).await?;
            ensure_agent_exists(conn, run_id, &buyer).await?;
            transfer_balance(conn, run_id, &buyer, &seller, price).await?;
            sqlx::query(
                "UPDATE run_properties SET owner_id=$1, tenant_id=NULL WHERE run_id=$2 AND property_id=$3",
            )
                .bind(&buyer)
                .bind(run_id)
                .bind(&property_id)
                .execute(&mut *conn)
                .await
                .map_err(unavailable)?;
            for agent_id in [&seller, &buyer] {
                let (text, importance, affect) = if agent_id == &seller {
                    (
                        format!("I sold {property_id} to {buyer} for {price} units."),
                        0.8,
                        0.2,
                    )
                } else {
                    (
                        format!("I bought {property_id} from {seller} for {price} units."),
                        0.8,
                        0.3,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "lease" => {
            let property_id = event_str(event, "property_id");
            let property: Option<(String, i32, i32)> = sqlx::query_as(
                "SELECT owner_id, rent, rent_every FROM run_properties WHERE run_id=$1 AND property_id=$2",
            )
            .bind(run_id)
            .bind(&property_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            let Some((owner, rent, rent_every)) = property else {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            };
            let from = event_str(event, "from");
            let tenant = event_str(event, "to");
            if owner != from || from == tenant {
                return Err(StatusCode::CONFLICT);
            }
            ensure_agent_exists(conn, run_id, &from).await?;
            ensure_agent_exists(conn, run_id, &tenant).await?;
            sqlx::query(
                "UPDATE run_properties SET tenant_id=$1, rent_started_tick=$2 WHERE run_id=$3 AND property_id=$4",
            )
            .bind(&tenant)
            .bind(tick)
            .bind(run_id)
            .bind(&property_id)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
            for agent_id in [&from, &tenant] {
                let (text, importance, affect) = if agent_id == &from {
                    (
                        format!(
                            "I leased {property_id} to {tenant} at {rent} units every {rent_every} tick(s)."
                        ),
                        0.7,
                        0.2,
                    )
                } else {
                    (
                        format!(
                            "I leased {property_id} from {from} at {rent} units every {rent_every} tick(s)."
                        ),
                        0.7,
                        0.3,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "rent" => {
            let tenant = event_str(event, "from");
            let owner = event_str(event, "to");
            let property_id = event_str(event, "property_id");
            let amount = event_i32(event, "amount").unwrap_or(0);
            ensure_agent_exists(conn, run_id, &tenant).await?;
            ensure_agent_exists(conn, run_id, &owner).await?;
            transfer_balance(conn, run_id, &tenant, &owner, amount).await?;
            for agent_id in [&tenant, &owner] {
                let (text, importance, affect) = if agent_id == &tenant {
                    (
                        format!("I paid {amount} units rent to {owner} for {property_id}."),
                        0.7,
                        0.2,
                    )
                } else {
                    (
                        format!("I received {amount} units rent from {tenant} for {property_id}."),
                        0.7,
                        0.3,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        missed_payments::KIND => {
            missed_payments::remember(conn, run_id, event, &visible).await?;
        }
        "price" => {
            let good_id = event_str(event, "good_id");
            let price = event_i32(event, "price").unwrap_or(-1);
            if price < 0 {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            sqlx::query(
                "INSERT INTO run_market (run_id, good_id, price) VALUES ($1,$2,$3) ON CONFLICT (run_id, good_id) DO UPDATE SET price=EXCLUDED.price",
            )
            .bind(run_id)
            .bind(&good_id)
            .bind(price)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
        "trade" => {
            let buyer = event_str(event, "buyer");
            let seller = event_str(event, "seller");
            let good_id = event_str(event, "good_id");
            let quantity = event_i32(event, "quantity").unwrap_or(0);
            ensure_agent_exists(conn, run_id, &buyer).await?;
            ensure_agent_exists(conn, run_id, &seller).await?;
            if buyer == seller || quantity < 1 {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            let price = if let Some(unit_price) = event_i32(event, "unit_price") {
                unit_price
            } else {
                let stored: Option<i32> = sqlx::query_scalar(
                    "SELECT price FROM run_market WHERE run_id=$1 AND good_id=$2",
                )
                .bind(run_id)
                .bind(&good_id)
                .fetch_optional(&mut *conn)
                .await
                .map_err(unavailable)?;
                stored.ok_or(StatusCode::UNPROCESSABLE_ENTITY)?
            };
            if price < 0 {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            let total = i64::from(quantity)
                .checked_mul(i64::from(price))
                .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
            if total > 1_000_000_000 {
                return Err(StatusCode::UNPROCESSABLE_ENTITY);
            }
            transfer_balance(conn, run_id, &buyer, &seller, total as i32).await?;
            for agent_id in [&buyer, &seller] {
                let (text, importance, affect) = if agent_id == &buyer {
                    (
                        format!("I bought {quantity} {good_id} from {seller} at {price} each."),
                        0.6,
                        0.2,
                    )
                } else {
                    (
                        format!("I sold {quantity} {good_id} to {buyer} at {price} each."),
                        0.6,
                        0.2,
                    )
                };
                runtime_create_memory(
                    conn,
                    run_id,
                    &format!("{event_id}_{agent_id}"),
                    agent_id,
                    "episodic",
                    &text,
                    "direct",
                    std::slice::from_ref(&event_id),
                    importance,
                    affect,
                    tick,
                    false,
                )
                .await?;
            }
        }
        "move" => {
            let state = load_world_state(conn, run_id)
                .await
                .map_err(unavailable)?
                .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
            let next =
                world::apply_move(&state, event).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
            save_world_state(conn, run_id, &next)
                .await
                .map_err(unavailable)?;
        }
        "block" => {
            let state = load_world_state(conn, run_id)
                .await
                .map_err(unavailable)?
                .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
            let next = world::apply_block(&state, event).map_err(|_| StatusCode::CONFLICT)?;
            save_world_state(conn, run_id, &next)
                .await
                .map_err(unavailable)?;
        }
        _ => return Err(StatusCode::UNPROCESSABLE_ENTITY),
    }
    Ok(dialogues)
}

async fn ensure_agent_exists(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
) -> Result<(), StatusCode> {
    let exists: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(agent_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if exists.is_none() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

async fn scheduled_rent_events(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
) -> Result<Vec<Value>, StatusCode> {
    let rows: Vec<(String, String, String, i32, i32, i32)> = sqlx::query_as(
        "SELECT property_id, owner_id, tenant_id, rent, rent_every, rent_started_tick FROM run_properties WHERE run_id=$1 AND tenant_id IS NOT NULL AND rent > 0 AND rent_started_tick <= $2 AND NOT EXISTS (SELECT 1 FROM run_agent_status AS s WHERE s.run_id=run_properties.run_id AND NOT s.active AND s.agent_id IN (owner_id, tenant_id)) ORDER BY property_id",
    )
    .bind(run_id)
    .bind(tick)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let mut events = Vec::new();
    for (property_id, owner, tenant, rent, rent_every, rent_started_tick) in rows {
        if (tick - rent_started_tick) % rent_every != 0 {
            continue;
        }
        events.push(json!({
            "id": format!("rent_{property_id}_{tick}"),
            "kind": "rent",
            "tick": tick,
            "property_id": property_id,
            "from": tenant.clone(),
            "to": owner,
            "amount": rent,
            "visible_to": [tenant, owner],
        }));
    }
    Ok(events)
}

async fn scheduled_wage_events(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
) -> Result<Vec<Value>, StatusCode> {
    let rows: Vec<(String, String, String, i32, i32, i32)> = sqlx::query_as(
        "SELECT job_id, employer_id, employee_id, wage, pay_every, started_tick FROM run_jobs WHERE run_id=$1 AND status='active' AND started_tick <= $2 AND (ended_tick IS NULL OR ended_tick >= $2) AND NOT EXISTS (SELECT 1 FROM run_agent_status AS s WHERE s.run_id=run_jobs.run_id AND NOT s.active AND s.agent_id IN (employer_id, employee_id)) ORDER BY job_id",
    )
    .bind(run_id)
    .bind(tick)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let mut events = Vec::new();
    for (job_id, employer, employee, wage, pay_every, started_tick) in rows {
        if (tick - started_tick) % pay_every != 0 {
            continue;
        }
        events.push(json!({
            "id": format!("wage_{job_id}_{tick}"),
            "kind": "wage",
            "tick": tick,
            "job_id": job_id,
            "from": employer.clone(),
            "to": employee.clone(),
            "amount": wage,
            "visible_to": [employer, employee],
        }));
    }
    Ok(events)
}

#[allow(clippy::too_many_arguments)]
async fn apply_tick_event(
    conn: &mut PgConnection,
    run_id: &str,
    scenario: &Scenario,
    all_events: &[Value],
    initial_trust: &HashMap<(String, String), f64>,
    tick: i32,
    event: &Value,
) -> Result<(), StatusCode> {
    if subsystem_runtime::handle_event(conn, run_id, scenario, tick, event).await? {
        return Ok(());
    }
    let dialogues =
        process_runtime_event(conn, run_id, scenario, all_events, initial_trust, event).await?;
    let seq: i32 =
        sqlx::query_scalar("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=$1")
            .bind(run_id)
            .fetch_one(&mut *conn)
            .await
            .map_err(unavailable)?;
    sqlx::query(
        "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
    )
    .bind(run_id)
    .bind(seq)
    .bind(tick)
    .bind(event_str(event, "id"))
    .bind(event_str(event, "kind"))
    .bind(event.clone())
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    append_stream(conn, run_id, tick, "event", event.clone())
        .await
        .map_err(unavailable)?;
    for dialogue in dialogues {
        if dialogue["kind"] != "dialogue" {
            record_derived_event(conn, run_id, tick, &dialogue).await?;
            continue;
        }
        let seq: i32 =
            sqlx::query_scalar("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=$1")
                .bind(run_id)
                .fetch_one(&mut *conn)
                .await
                .map_err(unavailable)?;
        sqlx::query(
            "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
        )
        .bind(run_id)
        .bind(seq)
        .bind(tick)
        .bind(val_str(&dialogue, "id"))
        .bind("dialogue")
        .bind(dialogue.clone())
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
        append_stream(conn, run_id, tick, "dialogue", dialogue)
            .await
            .map_err(unavailable)?;
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn process_tick(
    conn: &mut PgConnection,
    run_row: &RunTuple,
    scenario: &Scenario,
    events: &[Value],
    initial_trust: &HashMap<(String, String), f64>,
    tick: i32,
    intervention_event: Option<&Value>,
) -> Result<(), StatusCode> {
    let run_id = run_row.0.clone();
    sqlx::query("UPDATE runs SET current_tick=$1 WHERE run_id=$2")
        .bind(tick)
        .bind(&run_id)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    for outcome in paired::reply_outcome_events(conn, &run_id, tick).await? {
        record_derived_event(conn, &run_id, tick, &outcome).await?;
    }
    let injected: Vec<Value> = match intervention_event {
        Some(Value::Array(items)) => items.clone(),
        Some(other) if other.is_object() => vec![other.clone()],
        _ => Vec::new(),
    };
    let mut all_events: Vec<Value> = events.to_vec();
    all_events.extend(injected.iter().cloned());
    let mut tick_events: Vec<Value> = events
        .iter()
        .filter(|event| event_tick(event) == tick)
        .cloned()
        .collect();
    tick_events.extend(
        injected
            .into_iter()
            .filter(|event| event_tick(event) == tick),
    );
    for event in &tick_events {
        apply_tick_event(
            conn,
            &run_id,
            scenario,
            &all_events,
            initial_trust,
            tick,
            event,
        )
        .await?;
    }
    for event in scheduled_rent_events(conn, &run_id, tick).await? {
        let event = missed_payments::screen(conn, &run_id, scenario, event).await?;
        apply_tick_event(
            conn,
            &run_id,
            scenario,
            &all_events,
            initial_trust,
            tick,
            &event,
        )
        .await?;
    }
    for event in scheduled_wage_events(conn, &run_id, tick).await? {
        let event = missed_payments::screen(conn, &run_id, scenario, event).await?;
        apply_tick_event(
            conn,
            &run_id,
            scenario,
            &all_events,
            initial_trust,
            tick,
            &event,
        )
        .await?;
    }
    world_tick(conn, run_row, scenario, tick).await?;
    subsystem_runtime::step_all(conn, run_row, scenario, tick).await?;
    embedding_models::flush_pending(conn, &run_id).await?;
    let retired = runtime_maintenance(conn, &run_id, tick, run_row.4).await?;
    append_stream(
        conn,
        &run_id,
        tick,
        "maintenance",
        json!({"tick": tick, "retired": retired}),
    )
    .await
    .map_err(unavailable)?;
    sqlx::query("UPDATE runs SET current_tick=$1 WHERE run_id=$2")
        .bind(tick)
        .bind(&run_id)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    let current = get_run_row(&mut *conn, &run_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let (digest, _) = write_checkpoint(&mut *conn, &current, tick)
        .await
        .map_err(unavailable)?;
    append_stream(
        conn,
        &run_id,
        tick,
        "checkpoint",
        json!({"tick": tick, "state_digest": digest}),
    )
    .await
    .map_err(unavailable)?;
    Ok(())
}

fn val_str(value: &Value, key: &str) -> String {
    value
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string()
}

fn val_opt_str(value: &Value, key: &str) -> Option<String> {
    value.get(key).and_then(Value::as_str).map(str::to_string)
}

fn val_i32(value: &Value, key: &str) -> i32 {
    value.get(key).and_then(Value::as_i64).unwrap_or(0) as i32
}

fn val_opt_i32(value: &Value, key: &str) -> Option<i32> {
    value
        .get(key)
        .and_then(Value::as_i64)
        .map(|item| item as i32)
}

fn val_f64(value: &Value, key: &str) -> f64 {
    value.get(key).and_then(Value::as_f64).unwrap_or(0.0)
}

fn val_bool(value: &Value, key: &str) -> bool {
    value.get(key).and_then(Value::as_bool).unwrap_or(false)
}

async fn create_run(
    State(db): State<PgPool>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RunCreateRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.scenario)
        || !valid_id(&data.branch)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let requested_embedding = data
        .embedding
        .as_ref()
        .map(embedding_models::parse_config)
        .transpose()?;
    let scenario = load_scenario(&data.scenario)?;
    if data.scenario != scenario.id || !scenario.branches.contains_key(&data.branch) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let disabled =
        subsystem_runtime::normalize_disabled(&scenario, data.disabled_subsystems.as_ref())?;
    let embedding = embedding_models::check_config(requested_embedding)?;
    let mut tx = db.begin().await.map_err(unavailable)?;
    if let Some(existing) = get_run_row(&mut tx, &data.run_id)
        .await
        .map_err(unavailable)?
    {
        if existing.1 == data.scenario
            && existing.2 == data.branch
            && existing.3 == scenario.seed
            && existing.4 == scenario.ticks_per_day
            && existing.5 == scenario.last_tick
            && existing.7.is_none()
            && existing.9.is_none()
            && subsystem_runtime::same_disabled(&existing, disabled.as_ref())
            && embedding_models::same_primary(&mut tx, &data.run_id, &embedding).await?
        {
            let agents = get_run_agents(&mut tx, &data.run_id)
                .await
                .map_err(unavailable)?;
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&run_view(&existing, &agents));
        }
        return Err(StatusCode::CONFLICT);
    }
    if scenario.agents.len() > max_residents() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    for agent in &scenario.agents {
        if agent.balance < 0 {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    let inserted: Option<String> = sqlx::query_scalar(
        "INSERT INTO runs (run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick) VALUES ($1,$2,$3,$4,$5,$6,0,NULL,NULL) ON CONFLICT (run_id) DO NOTHING RETURNING run_id",
    )
    .bind(&data.run_id)
    .bind(&data.scenario)
    .bind(&data.branch)
    .bind(scenario.seed)
    .bind(scenario.ticks_per_day)
    .bind(scenario.last_tick)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?;
    if inserted.is_none() {
        let existing = get_run_row(&mut tx, &data.run_id)
            .await
            .map_err(unavailable)?
            .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        if existing.1 == data.scenario
            && existing.2 == data.branch
            && existing.3 == scenario.seed
            && existing.4 == scenario.ticks_per_day
            && existing.5 == scenario.last_tick
            && existing.7.is_none()
            && existing.9.is_none()
            && subsystem_runtime::same_disabled(&existing, disabled.as_ref())
            && embedding_models::same_primary(&mut tx, &data.run_id, &embedding).await?
        {
            let agents = get_run_agents(&mut tx, &data.run_id)
                .await
                .map_err(unavailable)?;
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&run_view(&existing, &agents));
        }
        return Err(StatusCode::CONFLICT);
    }
    for agent in &scenario.agents {
        sqlx::query(
            "INSERT INTO run_agents (run_id, agent_id, balance, persona) VALUES ($1,$2,$3,$4)",
        )
        .bind(&data.run_id)
        .bind(&agent.id)
        .bind(agent.balance)
        .bind(&agent.persona)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    for job in &scenario.jobs {
        sqlx::query(
            "INSERT INTO run_jobs (run_id, job_id, employer_id, employee_id, wage, pay_every, started_tick, ended_tick, status) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,'active')",
        )
        .bind(&data.run_id)
        .bind(&job.id)
        .bind(&job.employer)
        .bind(&job.employee)
        .bind(job.wage)
        .bind(job.pay_every)
        .bind(job.start_tick)
        .bind(job.end_tick)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    for property in &scenario.properties {
        sqlx::query(
            "INSERT INTO run_properties (run_id, property_id, title, owner_id, rent, rent_every, rent_started_tick, tenant_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
        )
        .bind(&data.run_id)
        .bind(&property.id)
        .bind(&property.title)
        .bind(&property.owner)
        .bind(property.rent)
        .bind(property.rent_every)
        .bind(property.rent_started_tick)
        .bind(&property.tenant)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    for good in &scenario.market {
        sqlx::query("INSERT INTO run_market (run_id, good_id, price) VALUES ($1,$2,$3)")
            .bind(&data.run_id)
            .bind(&good.id)
            .bind(good.price)
            .execute(&mut *tx)
            .await
            .map_err(unavailable)?;
    }
    if let Some(config) = world_config(&scenario)? {
        save_world_state(&mut tx, &data.run_id, &world::initial_state(&config))
            .await
            .map_err(unavailable)?;
    }
    subsystem_runtime::initialize_run(&mut tx, &data.run_id, &scenario, disabled.as_ref()).await?;
    embedding_models::register_primary(&mut tx, &data.run_id, &embedding).await?;
    let run_row = get_run_row(&mut tx, &data.run_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let (digest, _) = write_checkpoint(&mut tx, &run_row, 0)
        .await
        .map_err(unavailable)?;
    append_stream(
        &mut tx,
        &data.run_id,
        0,
        "checkpoint",
        json!({"tick": 0, "state_digest": digest}),
    )
    .await
    .map_err(unavailable)?;
    let agents = get_run_agents(&mut tx, &data.run_id)
        .await
        .map_err(unavailable)?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&run_view(&run_row, &agents))
}

async fn query_run_state(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RunStateRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let run_row = get_run_row(&mut conn, &run)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    let agents = get_run_agents(&mut conn, &run).await.map_err(unavailable)?;
    ok_json(&run_view(&run_row, &agents))
}

async fn advance_run(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: AdvanceRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || data.until_tick <= 0
        || data.request_id.as_deref().is_some_and(|id| !valid_id(id))
        || data.expected_tick.is_some_and(|tick| tick < 0)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let mut run_row: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(&run)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let stored = match data.request_id.as_deref() {
        Some(request_id) => paired::load_advance_request(&mut tx, &run, request_id).await?,
        None => None,
    };
    match paired::advance_decision(
        stored.as_ref().map(|(key, _)| *key),
        data.until_tick,
        data.expected_tick,
        run_row.6,
        run_row.5,
    ) {
        paired::AdvanceDecision::Replay => {
            if let Some((_, response)) = stored {
                return Ok(Json(response));
            }
        }
        paired::AdvanceDecision::Advance | paired::AdvanceDecision::Noop => {}
        _ => return Err(StatusCode::CONFLICT),
    }
    let from_tick = run_row.6;
    if data.until_tick > run_row.6 {
        let scenario = load_scenario(&run_row.1)?;
        let events = scenario_events(&scenario, &run_row.2)?;
        let initial_trust: HashMap<(String, String), f64> = scenario
            .initial_trust
            .iter()
            .map(|item| ((item.from.clone(), item.to.clone()), item.value))
            .collect();
        while run_row.6 < data.until_tick {
            let tick = run_row.6 + 1;
            let started = std::time::Instant::now();
            process_tick(
                &mut tx,
                &run_row,
                &scenario,
                &events,
                &initial_trust,
                tick,
                run_row.12.as_ref(),
            )
            .await?;
            let elapsed = i64::try_from(started.elapsed().as_micros()).unwrap_or(i64::MAX);
            paired::record_tick_timing(&mut tx, &run, tick, elapsed).await?;
            run_row = get_run_row(&mut tx, &run)
                .await
                .map_err(unavailable)?
                .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
        }
    }
    let agents = get_run_agents(&mut tx, &run).await.map_err(unavailable)?;
    let mut view = run_view(&run_row, &agents);
    if data.request_id.is_some() || data.expected_tick.is_some() {
        view["advance"] = paired::advance_receipt(
            data.request_id.as_deref(),
            data.expected_tick,
            from_tick,
            data.until_tick,
        );
        if let Some(request_id) = data.request_id.as_deref() {
            paired::store_advance_request(
                &mut tx,
                &run,
                request_id,
                data.until_tick,
                data.expected_tick,
                from_tick,
                &view,
            )
            .await?;
        }
    }
    tx.commit().await.map_err(unavailable)?;
    ok_json(&view)
}

async fn query_checkpoint(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: CheckpointQueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) || data.tick < 0 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let row: Option<(String, Value)> = sqlx::query_as(
        "SELECT state_digest, snapshot FROM checkpoints WHERE run_id=$1 AND tick=$2",
    )
    .bind(&run)
    .bind(data.tick)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    let (digest, snapshot) = row.ok_or(StatusCode::NOT_FOUND)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "tick": data.tick,
        "state_digest": digest,
        "snapshot": snapshot,
    }))
}

async fn create_current_checkpoint(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RunStateRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let run_row: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(&run)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let snapshot = build_snapshot(&mut tx, &run_row, run_row.6)
        .await
        .map_err(unavailable)?;
    let digest = state_digest(&snapshot);
    let existing: Option<(String, Value)> = sqlx::query_as(
        "SELECT state_digest, snapshot FROM checkpoints WHERE run_id=$1 AND tick=$2",
    )
    .bind(&run)
    .bind(run_row.6)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?;
    if existing.is_none() {
        sqlx::query(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) VALUES ($1,$2,$3,$4)",
        )
        .bind(&run)
        .bind(run_row.6)
        .bind(&digest)
        .bind(snapshot.clone())
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    } else if existing.as_ref().is_some_and(|(old, _)| old != &digest) {
        sqlx::query(
            "UPDATE checkpoints SET state_digest=$1, snapshot=$2 WHERE run_id=$3 AND tick=$4",
        )
        .bind(&digest)
        .bind(snapshot.clone())
        .bind(&run)
        .bind(run_row.6)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    tx.commit().await.map_err(unavailable)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "tick": run_row.6,
        "state_digest": digest,
        "snapshot": snapshot,
    }))
}

async fn stream_batch(
    db: &PgPool,
    run_id: &str,
    after_seq: i32,
    limit: i32,
) -> Result<Value, sqlx::Error> {
    let mut conn = db.acquire().await?;
    let rows: Vec<(i32, i32, String, Value)> = sqlx::query_as(
        "SELECT seq, tick, kind, payload FROM run_stream WHERE run_id=$1 AND seq > $2 ORDER BY seq LIMIT $3",
    )
    .bind(run_id)
    .bind(after_seq)
    .bind(limit + 1)
    .fetch_all(&mut *conn)
    .await?;
    let has_more = rows.len() > limit as usize;
    let selected: Vec<(i32, i32, String, Value)> = rows.into_iter().take(limit as usize).collect();
    let next_seq = selected.last().map_or(after_seq, |row| row.0);
    let entries: Vec<Value> = selected
        .into_iter()
        .map(|(seq, tick, kind, payload)| {
            json!({
                "version": 1,
                "run_id": run_id,
                "seq": seq,
                "tick": tick,
                "kind": kind,
                "payload": payload,
            })
        })
        .collect();
    Ok(json!({
        "version": 1,
        "run_id": run_id,
        "after_seq": after_seq,
        "next_seq": next_seq,
        "has_more": has_more,
        "entries": entries,
    }))
}

async fn query_stream(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: StreamRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || data.after_seq < 0
        || !(1..=1000).contains(&data.limit)
    {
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
    drop(conn);
    let packet = stream_batch(&db, &run, data.after_seq, data.limit)
        .await
        .map_err(unavailable)?;
    ok_json(&packet)
}

async fn send_ws_frame(socket: &mut WebSocket, payload: &Value) -> bool {
    socket
        .send(Message::Text(payload.to_string().into()))
        .await
        .is_ok()
}

async fn close_ws(socket: &mut WebSocket, code: u16, reason: &'static str) {
    let _ = socket
        .send(Message::Close(Some(CloseFrame {
            code,
            reason: reason.into(),
        })))
        .await;
}

fn command_payload_matches(existing_kind: &str, payload: &Value, data: &CommandRequest) -> bool {
    if payload.get("source").and_then(Value::as_str) != Some("participant") {
        return false;
    }
    if data.kind == "say" {
        existing_kind == "dialogue"
            && payload.get("kind").and_then(Value::as_str) == Some("dialogue")
            && payload.get("speaker").and_then(Value::as_str) == Some(data.agent_id.as_str())
            && payload.get("to").and_then(Value::as_str) == Some(data.to.as_str())
            && payload.get("text").and_then(Value::as_str) == data.text.as_deref()
    } else {
        existing_kind == "command"
            && payload.get("action").and_then(Value::as_str) == Some("transfer")
            && payload.get("from").and_then(Value::as_str) == Some(data.agent_id.as_str())
            && payload.get("to").and_then(Value::as_str) == Some(data.to.as_str())
            && payload.get("amount").and_then(Value::as_i64) == data.amount.map(i64::from)
    }
}

fn command_view(data: &CommandRequest, tick: i32) -> Value {
    json!({
        "version": 1,
        "run_id": data.run_id,
        "command_id": data.command_id,
        "tick": tick,
        "accepted": true,
        "kind": data.kind,
        "agent_id": data.agent_id,
        "to": data.to,
        "event_id": data.command_id,
    })
}

#[allow(clippy::too_many_lines)]
async fn run_command(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: CommandRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.command_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.to)
        || !one_of(&data.kind, &["say", "transfer"])
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    if data.agent_id == data.to {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.kind == "say" {
        let Some(text) = data.text.as_deref() else {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        };
        if data.amount.is_some() || text.trim().is_empty() || !valid_text(text, 1000) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    } else if data.text.is_some() || !matches!(data.amount, Some(1..=1_000_000_000)) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data
        .controller
        .as_deref()
        .is_some_and(|controller| !valid_id(controller))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let run_row: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(&run)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let agents = get_run_agents(&mut tx, &run).await.map_err(unavailable)?;
    if !agents.iter().any(|agent| agent.0 == data.agent_id)
        || !agents.iter().any(|agent| agent.0 == data.to)
    {
        return Err(StatusCode::NOT_FOUND);
    }
    let existing: Option<(i32, String, Value)> = sqlx::query_as(
        "SELECT tick, kind, payload FROM run_events WHERE run_id=$1 AND event_id=$2",
    )
    .bind(&run)
    .bind(&data.command_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?;
    if let Some((existing_tick, existing_kind, payload)) = existing {
        if command_payload_matches(&existing_kind, &payload, &data) {
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&command_view(&data, existing_tick));
        }
        return Err(StatusCode::CONFLICT);
    }
    let slot_controller: Option<String> =
        sqlx::query_scalar("SELECT controller FROM run_slots WHERE run_id=$1 AND agent_id=$2")
            .bind(&run)
            .bind(&data.agent_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if let Some(controller) = slot_controller
        && data.controller.as_deref() != Some(controller.as_str())
    {
        return Err(StatusCode::FORBIDDEN);
    }
    subsystem_runtime::ensure_active(&mut tx, &run, &[&data.agent_id, &data.to]).await?;
    if run_row.6 == 0 || run_row.6 >= run_row.5 {
        return Err(StatusCode::CONFLICT);
    }
    let tick = run_row.6;
    let next_event_seq: i32 =
        sqlx::query_scalar("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=$1")
            .bind(&run)
            .fetch_one(&mut *tx)
            .await
            .map_err(unavailable)?;
    if data.kind == "say" {
        let text = data.text.clone().unwrap_or_default();
        let dialogue = json!({
            "id": data.command_id,
            "kind": "dialogue",
            "tick": tick,
            "speaker": data.agent_id,
            "to": data.to,
            "subject_id": Value::Null,
            "text": text,
            "action": "say",
            "source": "participant",
        });
        for (agent_id, source) in [
            (data.agent_id.as_str(), "direct"),
            (data.to.as_str(), "reported"),
        ] {
            sqlx::query(
                "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            )
            .bind(&run)
            .bind(agent_id)
            .bind(&data.command_id)
            .bind(tick)
            .bind(source)
            .bind(&data.agent_id)
            .bind(&text)
            .execute(&mut *tx)
            .await
            .map_err(unavailable)?;
        }
        sqlx::query(
            "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
        )
        .bind(&run)
        .bind(next_event_seq)
        .bind(tick)
        .bind(&data.command_id)
        .bind("dialogue")
        .bind(&dialogue)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
        append_stream(&mut tx, &run, tick, "dialogue", dialogue)
            .await
            .map_err(unavailable)?;
        runtime_create_memory(
            &mut tx,
            &run,
            &format!("{}_{}", data.command_id, data.agent_id),
            &data.agent_id,
            "social",
            &text,
            "direct",
            std::slice::from_ref(&data.command_id),
            0.6,
            0.1,
            tick,
            false,
        )
        .await?;
        runtime_create_memory(
            &mut tx,
            &run,
            &format!("{}_{}", data.command_id, data.to),
            &data.to,
            "social",
            &text,
            "reported",
            std::slice::from_ref(&data.command_id),
            0.5,
            0.1,
            tick,
            false,
        )
        .await?;
    } else {
        let amount = data.amount.unwrap_or_default();
        transfer_balance(&mut tx, &run, &data.agent_id, &data.to, amount).await?;
        let event = json!({
            "id": data.command_id,
            "kind": "command",
            "tick": tick,
            "action": "transfer",
            "from": data.agent_id,
            "to": data.to,
            "amount": amount,
            "visible_to": [data.agent_id, data.to],
            "source": "participant",
        });
        for agent_id in [data.agent_id.as_str(), data.to.as_str()] {
            sqlx::query(
                "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            )
            .bind(&run)
            .bind(agent_id)
            .bind(&data.command_id)
            .bind(tick)
            .bind("direct")
            .bind(Option::<String>::None)
            .bind(Option::<String>::None)
            .execute(&mut *tx)
            .await
            .map_err(unavailable)?;
        }
        sqlx::query(
            "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
        )
        .bind(&run)
        .bind(next_event_seq)
        .bind(tick)
        .bind(&data.command_id)
        .bind("command")
        .bind(&event)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
        append_stream(&mut tx, &run, tick, "event", event)
            .await
            .map_err(unavailable)?;
        runtime_create_memory(
            &mut tx,
            &run,
            &format!("{}_{}", data.command_id, data.agent_id),
            &data.agent_id,
            "episodic",
            &format!("I transferred {amount} units to {}.", data.to),
            "direct",
            std::slice::from_ref(&data.command_id),
            0.7,
            0.1,
            tick,
            false,
        )
        .await?;
        runtime_create_memory(
            &mut tx,
            &run,
            &format!("{}_{}", data.command_id, data.to),
            &data.to,
            "episodic",
            &format!("I received {amount} units from {}.", data.agent_id),
            "direct",
            std::slice::from_ref(&data.command_id),
            0.7,
            0.1,
            tick,
            false,
        )
        .await?;
    }
    embedding_models::flush_pending(&mut tx, &run).await?;
    let snapshot = build_snapshot(&mut tx, &run_row, tick)
        .await
        .map_err(unavailable)?;
    let digest = state_digest(&snapshot);
    let updated = sqlx::query(
        "UPDATE checkpoints SET state_digest=$1, snapshot=$2 WHERE run_id=$3 AND tick=$4",
    )
    .bind(&digest)
    .bind(&snapshot)
    .bind(&run)
    .bind(tick)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    if updated.rows_affected() == 0 {
        sqlx::query(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) VALUES ($1,$2,$3,$4)",
        )
        .bind(&run)
        .bind(tick)
        .bind(&digest)
        .bind(&snapshot)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    }
    append_stream(
        &mut tx,
        &run,
        tick,
        "checkpoint",
        json!({"tick": tick, "state_digest": digest}),
    )
    .await
    .map_err(unavailable)?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&command_view(&data, tick))
}

#[allow(clippy::too_many_lines)]
struct InterventionSpec {
    id: String,
    actor: String,
    origin: String,
    event: Value,
}

async fn rewrite_current_checkpoint(
    conn: &mut PgConnection,
    run_row: &RunTuple,
    tick: i32,
) -> Result<String, StatusCode> {
    let snapshot = build_snapshot(&mut *conn, run_row, tick)
        .await
        .map_err(unavailable)?;
    let digest = state_digest(&snapshot);
    let updated = sqlx::query(
        "UPDATE checkpoints SET state_digest=$1, snapshot=$2 WHERE run_id=$3 AND tick=$4",
    )
    .bind(&digest)
    .bind(&snapshot)
    .bind(&run_row.0)
    .bind(tick)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    if updated.rows_affected() == 0 {
        sqlx::query(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) VALUES ($1,$2,$3,$4)",
        )
        .bind(&run_row.0)
        .bind(tick)
        .bind(&digest)
        .bind(&snapshot)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    append_stream(
        conn,
        &run_row.0,
        tick,
        "checkpoint",
        json!({"tick": tick, "state_digest": digest}),
    )
    .await
    .map_err(unavailable)?;
    Ok(digest)
}

async fn record_slot_event(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    kind: &str,
    agent_id: &str,
    controller: &str,
) -> Result<Value, StatusCode> {
    let seq: i32 =
        sqlx::query_scalar("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=$1")
            .bind(run_id)
            .fetch_one(&mut *conn)
            .await
            .map_err(unavailable)?;
    let event_id = format!("{kind}_{agent_id}_{seq}");
    let payload = json!({
        "id": event_id,
        "kind": kind,
        "tick": tick,
        "agent_id": agent_id,
        "controller": controller,
    });
    sqlx::query(
        "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
    )
    .bind(run_id)
    .bind(seq)
    .bind(tick)
    .bind(&event_id)
    .bind(kind)
    .bind(&payload)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    append_stream(conn, run_id, tick, "event", payload.clone())
        .await
        .map_err(unavailable)?;
    Ok(payload)
}

/// A fork retry with a policy switch must match the fork's stored policy.
async fn fork_policy_matches(
    conn: &mut PgConnection,
    run: &str,
    data: &ForkRequest,
    policy: &model_budget::ForkPolicy,
) -> Result<bool, StatusCode> {
    let mut snapshots = Vec::new();
    for source in [run, data.fork_run_id.as_str()] {
        let row: Option<(Value,)> =
            sqlx::query_as("SELECT snapshot FROM checkpoints WHERE run_id=$1 AND tick=$2")
                .bind(source)
                .bind(data.tick)
                .fetch_optional(&mut *conn)
                .await
                .map_err(unavailable)?;
        let Some((snapshot,)) = row else {
            return Ok(false);
        };
        snapshots.push(snapshot);
    }
    let Ok(expected) = model_budget::apply_fork_policy(&snapshots[0], policy, data.tick) else {
        return Ok(false);
    };
    Ok(model_budget::policy_view(&expected) == model_budget::policy_view(&snapshots[1]))
}

async fn create_fork_run(
    conn: &mut PgConnection,
    run: &str,
    data: &ForkRequest,
    intervention: Option<&InterventionSpec>,
) -> Result<Value, StatusCode> {
    let parent: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(run)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let scenario = load_scenario(&parent.1)?;
    let target_branch = data.branch.clone().unwrap_or_else(|| parent.2.clone());
    if !scenario.branches.contains_key(&target_branch) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let branch_changed = target_branch != parent.2;
    let effective_intervention: Option<(String, String, String, Value)> =
        if let Some(spec) = intervention {
            Some((
                spec.id.clone(),
                spec.actor.clone(),
                spec.origin.clone(),
                spec.event.clone(),
            ))
        } else if let (Some(id), Some(actor), Some(origin), Some(event)) =
            (&parent.9, &parent.10, &parent.11, &parent.12)
        {
            Some((id.clone(), actor.clone(), origin.clone(), event.clone()))
        } else {
            None
        };
    if let Some(existing) = get_run_row(&mut *conn, &data.fork_run_id)
        .await
        .map_err(unavailable)?
    {
        let same_intervention = match (
            &effective_intervention,
            &existing.9,
            &existing.10,
            &existing.11,
            &existing.12,
        ) {
            (None, None, _, _, _) => true,
            (
                Some((id, actor, origin, event)),
                Some(rid),
                Some(ractor),
                Some(rorigin),
                Some(revent),
            ) => id == rid && actor == ractor && origin == rorigin && event == revent,
            _ => false,
        };
        if existing.7.as_deref() == Some(run)
            && existing.8 == Some(data.tick)
            && existing.2 == target_branch
            && same_intervention
        {
            if let Some(policy) = &data.policy
                && !fork_policy_matches(&mut *conn, run, data, policy).await?
            {
                return Err(StatusCode::CONFLICT);
            }
            let agents = get_run_agents(&mut *conn, &data.fork_run_id)
                .await
                .map_err(unavailable)?;
            return Ok(run_view(&existing, &agents));
        }
        return Err(StatusCode::CONFLICT);
    }
    let checkpoint: Option<(String, Value)> = sqlx::query_as(
        "SELECT state_digest, snapshot FROM checkpoints WHERE run_id=$1 AND tick=$2",
    )
    .bind(run)
    .bind(data.tick)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    let (original_digest, mut snapshot) = checkpoint.ok_or(StatusCode::NOT_FOUND)?;
    if val_i32(&snapshot, "tick") != data.tick || val_str(&snapshot, "scenario") != parent.1 {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    let mut fork_digest = if branch_changed {
        let Some(object) = snapshot.as_object_mut() else {
            return Err(StatusCode::SERVICE_UNAVAILABLE);
        };
        object.insert("branch".to_string(), Value::String(target_branch.clone()));
        state_digest(&snapshot)
    } else {
        original_digest
    };
    if let Some(policy) = &data.policy {
        snapshot = model_budget::apply_fork_policy(&snapshot, policy, data.tick)?;
        fork_digest = state_digest(&snapshot);
    }
    let rewritten = branch_changed || data.policy.is_some();
    sqlx::query(
        "INSERT INTO runs (run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)",
    )
    .bind(&data.fork_run_id)
    .bind(val_str(&snapshot, "scenario"))
    .bind(&target_branch)
    .bind(val_i32(&snapshot, "seed"))
    .bind(val_i32(&snapshot, "ticks_per_day"))
    .bind(parent.5)
    .bind(data.tick)
    .bind(run)
    .bind(data.tick)
    .bind(effective_intervention.as_ref().map(|item| item.0.clone()))
    .bind(effective_intervention.as_ref().map(|item| item.1.clone()))
    .bind(effective_intervention.as_ref().map(|item| item.2.clone()))
    .bind(effective_intervention.as_ref().map(|item| item.3.clone()))
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    if let Some(agents) = snapshot.get("agents").and_then(Value::as_array) {
        for agent in agents {
            sqlx::query(
                "INSERT INTO run_agents (run_id, agent_id, balance, persona) VALUES ($1,$2,$3,$4)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(agent, "agent_id"))
            .bind(val_i32(agent, "balance"))
            .bind(val_str(agent, "persona"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("jobs").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO run_jobs (run_id, job_id, employer_id, employee_id, wage, pay_every, started_tick, ended_tick, status) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "job_id"))
            .bind(val_str(item, "employer_id"))
            .bind(val_str(item, "employee_id"))
            .bind(val_i32(item, "wage"))
            .bind(val_i32(item, "pay_every"))
            .bind(val_i32(item, "started_tick"))
            .bind(val_opt_i32(item, "ended_tick"))
            .bind(val_str(item, "status"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("properties").and_then(Value::as_array) {
        for item in items {
            let tenant_id = val_opt_str(item, "tenant_id");
            sqlx::query(
                "INSERT INTO run_properties (run_id, property_id, title, owner_id, rent, rent_every, rent_started_tick, tenant_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "property_id"))
            .bind(val_str(item, "title"))
            .bind(val_str(item, "owner_id"))
            .bind(item.get("rent").and_then(Value::as_i64).unwrap_or(0) as i32)
            .bind(item.get("rent_every").and_then(Value::as_i64).unwrap_or(1) as i32)
            .bind(item.get("rent_started_tick").and_then(Value::as_i64).unwrap_or(1) as i32)
            .bind(&tenant_id)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("market").and_then(Value::as_array) {
        for item in items {
            sqlx::query("INSERT INTO run_market (run_id, good_id, price) VALUES ($1,$2,$3)")
                .bind(&data.fork_run_id)
                .bind(val_str(item, "good_id"))
                .bind(val_i32(item, "price"))
                .execute(&mut *conn)
                .await
                .map_err(unavailable)?;
        }
    }
    if let Some(view) = snapshot.get("world").filter(|value| value.is_object()) {
        let state =
            world::state_from_snapshot(view).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        save_world_state(&mut *conn, &data.fork_run_id, &state)
            .await
            .map_err(unavailable)?;
    }
    subsystem_runtime::restore_fork(&mut *conn, run, &data.fork_run_id, &snapshot).await?;
    if let Some(items) = snapshot.get("slots").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO run_slots (run_id, agent_id, controller, claimed_tick) VALUES ($1,$2,$3,$4)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "controller"))
            .bind(val_i32(item, "claimed_tick"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("model_profiles").and_then(Value::as_array) {
        for item in items {
            let cassette_id = val_opt_str(item, "cassette_id");
            sqlx::query(
                "INSERT INTO agent_model_profiles (run_id, agent_id, provider, model, mode, cassette_id, updated_tick) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "provider"))
            .bind(val_str(item, "model"))
            .bind(val_str(item, "mode"))
            .bind(&cassette_id)
            .bind(val_i32(item, "updated_tick"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    model_budget::restore_fork(&mut *conn, &data.fork_run_id, &snapshot).await?;
    context_budget::restore_fork(&mut *conn, &data.fork_run_id, &snapshot).await?;
    if let Some(items) = snapshot.get("perceptions").and_then(Value::as_array) {
        for item in items {
            let speaker = val_opt_str(item, "speaker");
            let text = val_opt_str(item, "text");
            sqlx::query(
                "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "event_id"))
            .bind(val_i32(item, "tick"))
            .bind(val_str(item, "source"))
            .bind(&speaker)
            .bind(&text)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("memories").and_then(Value::as_array) {
        for item in items {
            let text = val_str(item, "text");
            let embedding_literal = if val_str(item, "embedding_model") == EMBEDDING_MODEL {
                let embedding = embed(&text).ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
                Some(vector_literal(&embedding))
            } else {
                None
            };
            sqlx::query(
                "INSERT INTO memories (run_id, memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, retired_tick, last_used_tick, embedding_model, embedding) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::vector)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "memory_id"))
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "kind"))
            .bind(&text)
            .bind(val_str(item, "source"))
            .bind(val_f64(item, "importance"))
            .bind(val_f64(item, "affect"))
            .bind(val_i32(item, "created_tick"))
            .bind(val_bool(item, "pinned"))
            .bind(val_opt_i32(item, "retired_tick"))
            .bind(val_opt_i32(item, "last_used_tick"))
            .bind(val_str(item, "embedding_model"))
            .bind(embedding_literal)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    embedding_models::copy_for_fork(conn, run, &data.fork_run_id).await?;
    if let Some(items) = snapshot.get("memory_evidence").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO memory_evidence (run_id, memory_id, agent_id, event_id) VALUES ($1,$2,$3,$4)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "memory_id"))
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "event_id"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("memory_unpins").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO memory_unpins (run_id, memory_id, agent_id, unpinned_tick) VALUES ($1,$2,$3,$4)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "memory_id"))
            .bind(val_str(item, "agent_id"))
            .bind(val_i32(item, "unpinned_tick"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("beliefs").and_then(Value::as_array) {
        for item in items {
            let settles = val_opt_str(item, "settles_memory_id");
            sqlx::query(
                "INSERT INTO beliefs (run_id, agent_id, subject_id, predicate, value, confidence, evidence_memory_id, valid_from_tick, valid_until_tick, settles_memory_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "subject_id"))
            .bind(val_str(item, "predicate"))
            .bind(val_str(item, "value"))
            .bind(val_f64(item, "confidence"))
            .bind(val_str(item, "evidence_memory_id"))
            .bind(val_i32(item, "valid_from_tick"))
            .bind(val_opt_i32(item, "valid_until_tick"))
            .bind(&settles)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("relationships").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO relationships (run_id, agent_id, target_id, valid_from_tick, valid_until_tick, trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "target_id"))
            .bind(val_i32(item, "valid_from_tick"))
            .bind(val_opt_i32(item, "valid_until_tick"))
            .bind(val_f64(item, "trust"))
            .bind(val_f64(item, "affection"))
            .bind(val_f64(item, "attraction"))
            .bind(val_f64(item, "delta"))
            .bind(val_f64(item, "affection_delta"))
            .bind(val_f64(item, "attraction_delta"))
            .bind(val_str(item, "evidence_memory_id"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("profiles").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO agent_profiles (run_id, agent_id, valid_from_tick, valid_until_tick, openness, conscientiousness, extraversion, agreeableness, neuroticism) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_i32(item, "valid_from_tick"))
            .bind(val_opt_i32(item, "valid_until_tick"))
            .bind(val_f64(item, "openness"))
            .bind(val_f64(item, "conscientiousness"))
            .bind(val_f64(item, "extraversion"))
            .bind(val_f64(item, "agreeableness"))
            .bind(val_f64(item, "neuroticism"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("emotions").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO emotion_states (run_id, agent_id, tick, ticks_per_day, appraisal, intensity, source_memory_id, valence, arousal) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "agent_id"))
            .bind(val_i32(item, "tick"))
            .bind(val_i32(item, "ticks_per_day"))
            .bind(val_str(item, "appraisal"))
            .bind(val_f64(item, "intensity"))
            .bind(val_str(item, "source_memory_id"))
            .bind(val_f64(item, "valence"))
            .bind(val_f64(item, "arousal"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("reflection_sources").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO reflection_sources (run_id, memory_id, agent_id, supporting_memory_id) VALUES ($1,$2,$3,$4)",
            )
            .bind(&data.fork_run_id)
            .bind(val_str(item, "memory_id"))
            .bind(val_str(item, "agent_id"))
            .bind(val_str(item, "supporting_memory_id"))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if let Some(items) = snapshot.get("events").and_then(Value::as_array) {
        for item in items {
            sqlx::query(
                "INSERT INTO run_events (run_id, seq, tick, event_id, kind, payload) VALUES ($1,$2,$3,$4,$5,$6)",
            )
            .bind(&data.fork_run_id)
            .bind(val_i32(item, "seq"))
            .bind(val_i32(item, "tick"))
            .bind(val_str(item, "event_id"))
            .bind(val_str(item, "kind"))
            .bind(item.get("payload").cloned().unwrap_or(Value::Null))
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    if rewritten {
        sqlx::query(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) SELECT $1, tick, state_digest, snapshot FROM checkpoints WHERE run_id=$2 AND tick < $3",
        )
        .bind(&data.fork_run_id)
        .bind(run)
        .bind(data.tick)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
        sqlx::query(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) VALUES ($1,$2,$3,$4)",
        )
        .bind(&data.fork_run_id)
        .bind(data.tick)
        .bind(&fork_digest)
        .bind(snapshot.clone())
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    } else {
        sqlx::query(
            "INSERT INTO checkpoints (run_id, tick, state_digest, snapshot) SELECT $1, tick, state_digest, snapshot FROM checkpoints WHERE run_id=$2 AND tick <= $3",
        )
        .bind(&data.fork_run_id)
        .bind(run)
        .bind(data.tick)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    sqlx::query(
        "INSERT INTO run_stream (run_id, seq, tick, kind, payload) SELECT $1, seq, tick, kind, payload FROM run_stream WHERE run_id=$2 AND tick <= $3 ORDER BY seq",
    )
    .bind(&data.fork_run_id)
    .bind(run)
    .bind(data.tick)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    if rewritten {
        sqlx::query(
            "UPDATE run_stream SET payload = jsonb_build_object('tick', $1::int, 'state_digest', $2::text) WHERE run_id=$3 AND seq = (SELECT MAX(seq) FROM run_stream WHERE run_id=$3 AND kind='checkpoint' AND tick=$1)",
        )
        .bind(data.tick)
        .bind(&fork_digest)
        .bind(&data.fork_run_id)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    let fork_row = get_run_row(&mut *conn, &data.fork_run_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let agents = get_run_agents(&mut *conn, &data.fork_run_id)
        .await
        .map_err(unavailable)?;
    Ok(run_view(&fork_row, &agents))
}

#[allow(clippy::too_many_lines)]
async fn fork_run(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ForkRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) || !valid_id(&data.fork_run_id) || data.tick < 0
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data
        .branch
        .as_deref()
        .is_some_and(|branch| !valid_id(branch))
        || data
            .policy
            .as_ref()
            .is_some_and(|policy| !model_budget::fork_policy_shape_ok(policy))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run || data.fork_run_id == run {
        return Err(StatusCode::CONFLICT);
    }
    if let Some(policy) = &data.policy {
        let agents: HashSet<&str> = policy
            .profiles
            .iter()
            .map(|item| item.agent_id.as_str())
            .collect();
        let scopes: HashSet<Option<&str>> = policy
            .budgets
            .iter()
            .map(|item| item.agent_id.as_deref())
            .collect();
        if agents.len() != policy.profiles.len() || scopes.len() != policy.budgets.len() {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        for item in &policy.profiles {
            validate_model_config(
                &item.provider,
                &item.model,
                &item.mode,
                item.cassette_id.as_deref(),
            )?;
        }
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let view = create_fork_run(&mut tx, &run, &data, None).await?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&view)
}

async fn claim_slot(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: SlotRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.controller)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let run_row: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(&run)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let agent_exists: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(&run)
            .bind(&data.agent_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if agent_exists.is_none() {
        return Err(StatusCode::NOT_FOUND);
    }
    let tick = run_row.6;
    let existing: Option<(String, i32)> = sqlx::query_as(
        "SELECT controller, claimed_tick FROM run_slots WHERE run_id=$1 AND agent_id=$2",
    )
    .bind(&run)
    .bind(&data.agent_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?;
    if let Some((controller, _claimed_tick)) = existing {
        if controller == data.controller {
            tx.commit().await.map_err(unavailable)?;
            return ok_json(&json!({
                "version": 1,
                "run_id": run,
                "agent_id": data.agent_id,
                "controller": data.controller,
                "status": "claimed",
                "tick": tick,
            }));
        }
        return Err(StatusCode::CONFLICT);
    }
    if tick >= run_row.5 {
        return Err(StatusCode::CONFLICT);
    }
    subsystem_runtime::ensure_active(&mut tx, &run, &[&data.agent_id]).await?;
    let other: Option<String> =
        sqlx::query_scalar("SELECT agent_id FROM run_slots WHERE run_id=$1 AND controller=$2")
            .bind(&run)
            .bind(&data.controller)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if other.is_some() {
        return Err(StatusCode::CONFLICT);
    }
    sqlx::query(
        "INSERT INTO run_slots (run_id, agent_id, controller, claimed_tick) VALUES ($1,$2,$3,$4)",
    )
    .bind(&run)
    .bind(&data.agent_id)
    .bind(&data.controller)
    .bind(tick)
    .execute(&mut *tx)
    .await
    .map_err(unavailable)?;
    let event = record_slot_event(
        &mut tx,
        &run,
        tick,
        "slot_claim",
        &data.agent_id,
        &data.controller,
    )
    .await?;
    rewrite_current_checkpoint(&mut tx, &run_row, tick).await?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "agent_id": data.agent_id,
        "controller": data.controller,
        "status": "claimed",
        "tick": tick,
        "event_id": event["id"],
    }))
}

async fn release_slot(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: SlotRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.controller)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let run_row: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(&run)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let agent_exists: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(&run)
            .bind(&data.agent_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if agent_exists.is_none() {
        return Err(StatusCode::NOT_FOUND);
    }
    let existing: Option<String> =
        sqlx::query_scalar("SELECT controller FROM run_slots WHERE run_id=$1 AND agent_id=$2")
            .bind(&run)
            .bind(&data.agent_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if existing.as_deref() != Some(data.controller.as_str()) {
        return Err(StatusCode::CONFLICT);
    }
    let tick = run_row.6;
    sqlx::query("DELETE FROM run_slots WHERE run_id=$1 AND agent_id=$2")
        .bind(&run)
        .bind(&data.agent_id)
        .execute(&mut *tx)
        .await
        .map_err(unavailable)?;
    let event = record_slot_event(
        &mut tx,
        &run,
        tick,
        "slot_release",
        &data.agent_id,
        &data.controller,
    )
    .await?;
    rewrite_current_checkpoint(&mut tx, &run_row, tick).await?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "agent_id": data.agent_id,
        "controller": data.controller,
        "status": "released",
        "tick": tick,
        "event_id": event["id"],
    }))
}

async fn create_intervention(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: InterventionRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.intervention_id)
        || !valid_id(&data.fork_run_id)
        || data.tick < 0
        || data.actor.trim().is_empty()
        || data.actor.chars().count() > 128
        || data.origin.trim().is_empty()
        || data.origin.chars().count() > 256
        || data
            .branch
            .as_deref()
            .is_some_and(|branch| !valid_id(branch))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run || data.fork_run_id == run {
        return Err(StatusCode::CONFLICT);
    }
    let raw_events: Vec<Value> = match (data.event.as_ref(), data.events.as_ref()) {
        (Some(event), None) => vec![event.clone()],
        (None, Some(events)) => events.clone(),
        _ => return Err(StatusCode::UNPROCESSABLE_ENTITY),
    };
    if raw_events.is_empty() || raw_events.len() > 20 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let parent: RunTuple = sqlx::query_as(
        concat!(
            "SELECT run_id, scenario, branch, seed, ticks_per_day, last_tick, current_tick, parent_run_id, fork_tick, intervention_id, intervention_actor, intervention_origin, intervention_event",
            run_extra_columns!(),
            " FROM runs WHERE run_id=$1 FOR UPDATE"
        ),
    )
    .bind(&run)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?
    .ok_or(StatusCode::NOT_FOUND)?;
    let scenario = load_scenario(&parent.1)?;
    let target_branch = data.branch.clone().unwrap_or_else(|| parent.2.clone());
    if !scenario.branches.contains_key(&target_branch) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let scenario_ids: HashSet<String> = scenario
        .events
        .iter()
        .chain(
            scenario
                .branches
                .get(&target_branch)
                .into_iter()
                .flat_map(|items| items.iter()),
        )
        .map(|item| val_str(item, "id"))
        .collect();
    let mut seen_ids: HashSet<String> = HashSet::new();
    for raw in &raw_events {
        validate_scenario_event(raw, &scenario, data.tick + 1, parent.5)?;
        let event_id = val_str(raw, "id");
        if scenario_ids.contains(&event_id) || !seen_ids.insert(event_id.clone()) {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
        let clash: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM run_events WHERE run_id=$1 AND event_id=$2")
                .bind(&run)
                .bind(&event_id)
                .fetch_optional(&mut *tx)
                .await
                .map_err(unavailable)?;
        if clash.is_some() {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    }
    let mut augmented_events: Vec<(i32, usize, Value)> = Vec::new();
    for (index, raw) in raw_events.into_iter().enumerate() {
        let mut augmented = raw.clone();
        if let Some(object) = augmented.as_object_mut() {
            object.insert("actor".to_string(), Value::String(data.actor.clone()));
            object.insert("origin".to_string(), Value::String(data.origin.clone()));
            object.insert(
                "intervention_id".to_string(),
                Value::String(data.intervention_id.clone()),
            );
            object.insert(
                "source".to_string(),
                Value::String("intervention".to_string()),
            );
        }
        augmented_events.push((event_tick(&raw), index, augmented));
    }
    augmented_events.sort_by_key(|item| (item.0, item.1));
    let stored_events: Vec<Value> = augmented_events.into_iter().map(|item| item.2).collect();
    let spec = InterventionSpec {
        id: data.intervention_id.clone(),
        actor: data.actor.clone(),
        origin: data.origin.clone(),
        event: Value::Array(stored_events),
    };
    let fork_data = ForkRequest {
        version: 1,
        run_id: data.run_id.clone(),
        fork_run_id: data.fork_run_id.clone(),
        tick: data.tick,
        branch: data.branch.clone(),
        policy: None,
    };
    let view = create_fork_run(&mut tx, &run, &fork_data, Some(&spec)).await?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&view)
}

async fn run_benchmark(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: BenchmarkRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let run_row = get_run_row(&mut conn, &run)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    if run_row.9.is_some() {
        return Err(StatusCode::CONFLICT);
    }
    let agents = get_run_agents(&mut conn, &run).await.map_err(unavailable)?;
    let balances: Vec<Value> = agents
        .iter()
        .map(|(agent_id, balance, _)| json!({"agent_id": agent_id, "balance": balance}))
        .collect();
    let total_balance: i64 = agents.iter().map(|agent| i64::from(agent.1)).sum();
    let checkpoint: Option<String> =
        sqlx::query_scalar("SELECT state_digest FROM checkpoints WHERE run_id=$1 AND tick=$2")
            .bind(&run)
            .bind(run_row.6)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    let final_digest = checkpoint.ok_or(StatusCode::CONFLICT)?;
    let event_count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM run_events WHERE run_id=$1")
        .bind(&run)
        .fetch_one(&mut *conn)
        .await
        .map_err(unavailable)?;
    let stream_entries: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM run_stream WHERE run_id=$1")
        .bind(&run)
        .fetch_one(&mut *conn)
        .await
        .map_err(unavailable)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "scenario": run_row.1,
        "branch": run_row.2,
        "seed": run_row.3,
        "ticks_per_day": run_row.4,
        "last_tick": run_row.5,
        "current_tick": run_row.6,
        "completed": run_row.6 == run_row.5,
        "eligible": true,
        "excluded_reason": Value::Null,
        "final_digest": final_digest,
        "total_balance": total_balance,
        "balances": balances,
        "event_count": event_count,
        "stream_entries": stream_entries,
    }))
}

const MODEL_SYSTEM_TEXT: &str = "You are an Anga resident. Answer using only your own memories and beliefs. Return JSON with keys action, text, loan_belief, evidence_memory_ids. action is say or wait; loan_belief is unknown, open, overdue or paid; evidence_memory_ids must be IDs from the provided memories.";
/// Sent instead when the run limits the context (docs/models.md).
const LIMITED_SYSTEM_TEXT: &str = "You are an Anga resident. Answer using only your own memories and beliefs, in the language of the question. Read every memory before answering: an old one is as good as a recent one. Only when two memories give different values for the same thing, such as a home, a job or a debt, the one with the smaller days_ago is true now. days_ago is how many days ago it happened: 0 is today, 1 is yesterday. times is how many times the same thing happened; without it, it happened once. Say that number when asked how often or how many times. A memory that is a question is something you were asked, not something that happened. Return JSON with keys action, text, loan_belief, evidence_memory_ids. action is say or wait; loan_belief is open, overdue or paid only when the question is about a loan or debt, otherwise unknown; evidence_memory_ids lists only the memories that support your answer, by their IDs. outdated true means that a later memory replaced it: it is no longer true now, so use it only when asked about the past.";

fn env_i32(name: &str, default: i32, minimum: i32, maximum: i32) -> i32 {
    let value = env::var(name)
        .ok()
        .and_then(|raw| raw.parse::<i32>().ok())
        .unwrap_or(default);
    value.clamp(minimum, maximum)
}

fn model_timeout() -> f64 {
    let value = env::var("ANGA_MODEL_TIMEOUT_SECONDS")
        .ok()
        .and_then(|raw| raw.parse::<f64>().ok())
        .unwrap_or(10.0);
    value.clamp(0.1, 120.0)
}

fn local_policy_output(context: &Value) -> Value {
    let belief = &context["loan_belief"];
    let subject = context["subject_id"].as_str().unwrap_or("");
    if belief.is_null() {
        return json!({
            "action": "wait", "text": "", "loan_belief": "unknown",
            "evidence_memory_ids": [],
        });
    }
    let value = belief["value"].as_str().unwrap_or("");
    let evidence_id = belief["evidence_memory_id"]
        .as_str()
        .unwrap_or("")
        .to_string();
    let evidence = json!([evidence_id]);
    match value {
        "paid" => json!({
            "action": "say",
            "text": format!("{subject} has repaid me. I would lend again."),
            "loan_belief": "paid",
            "evidence_memory_ids": evidence,
        }),
        "overdue" => json!({
            "action": "say",
            "text": format!("I have not received repayment from {subject}. I would wait."),
            "loan_belief": "overdue",
            "evidence_memory_ids": evidence,
        }),
        "open" => json!({
            "action": "say",
            "text": format!("The matter with {subject} is still open."),
            "loan_belief": "open",
            "evidence_memory_ids": evidence,
        }),
        _ => json!({
            "action": "wait", "text": "", "loan_belief": "unknown",
            "evidence_memory_ids": [],
        }),
    }
}

fn validate_generated_output(
    value: Value,
    allowed_memory_ids: &HashSet<String>,
) -> Result<Value, StatusCode> {
    let parsed: GeneratedModelResponse =
        serde_json::from_value(value).map_err(|_| StatusCode::BAD_GATEWAY)?;
    if !one_of(&parsed.action, &["say", "wait"])
        || !one_of(&parsed.loan_belief, &["unknown", "open", "overdue", "paid"])
        || parsed.text.chars().count() > 1000
        || parsed.evidence_memory_ids.len() > 100
        || (parsed.action == "say" && parsed.text.trim().is_empty())
    {
        return Err(StatusCode::BAD_GATEWAY);
    }
    let mut seen = HashSet::new();
    for memory_id in &parsed.evidence_memory_ids {
        if !valid_id(memory_id)
            || !seen.insert(memory_id)
            || !allowed_memory_ids.contains(memory_id)
        {
            return Err(StatusCode::BAD_GATEWAY);
        }
    }
    serde_json::to_value(parsed).map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)
}

async fn build_model_context(
    conn: &mut PgConnection,
    data: &ModelRespondRequest,
) -> Result<Value, StatusCode> {
    let belief_row: Option<BeliefTuple> = sqlx::query_as(
        "SELECT b.subject_id, b.predicate, b.value, b.confidence, b.evidence_memory_id, b.valid_from_tick, b.valid_until_tick, b.settles_memory_id, m.source FROM beliefs AS b JOIN memories AS m ON m.run_id=b.run_id AND m.memory_id=b.evidence_memory_id WHERE b.run_id=$1 AND b.agent_id=$2 AND b.subject_id=$3 AND b.predicate='loan_status' AND b.valid_from_tick <= $4 AND (b.valid_until_tick IS NULL OR b.valid_until_tick > $4) ORDER BY b.valid_from_tick DESC LIMIT 1",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(&data.subject_id)
    .bind(data.tick)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    let loan_belief = belief_row.map_or(Value::Null, |row| {
        json!({
            "predicate": "loan_status",
            "value": row.2,
            "confidence": row.3,
            "evidence_memory_id": row.4,
            "evidence_source": row.8,
        })
    });
    let emotion_row =
        fetch_emotion_at_or_before(&mut *conn, &data.run_id, &data.agent_id, data.tick)
            .await
            .map_err(unavailable)?;
    let emotion = if let Some(row) = emotion_row {
        let elapsed_days = f64::from(data.tick - row.0) / f64::from(row.1);
        let decay = 2.0_f64.powf(-elapsed_days / 3.0);
        let valence = round6(row.5 * decay);
        let arousal = round6(row.6 * decay);
        json!({
            "valence": valence,
            "arousal": arousal,
            "label": emotion_label(valence, arousal),
            "last_appraisal_tick": row.0,
            "last_appraisal": row.2,
            "source_memory_id": row.4,
        })
    } else {
        Value::Null
    };
    let relationship_row = fetch_relationship_at(
        &mut *conn,
        &data.run_id,
        &data.agent_id,
        &data.subject_id,
        data.tick,
    )
    .await
    .map_err(unavailable)?;
    let relationship = relationship_row.map_or(Value::Null, |row| {
        json!({
            "target_id": row.0,
            "trust": row.1,
            "affection": row.2,
            "attraction": row.3,
        })
    });
    let evidence = evidence_map(&mut *conn, &data.run_id, &data.agent_id)
        .await
        .map_err(unavailable)?;
    let memory_rows: Vec<MemoryTuple> = sqlx::query_as(
        "SELECT memory_id, agent_id, kind, text, source, importance, affect, created_tick, pinned, retired_tick, last_used_tick, embedding_model FROM memories WHERE run_id=$1 AND agent_id=$2 AND created_tick <= $3 AND (retired_tick IS NULL OR retired_tick > $3) ORDER BY memory_id",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .bind(data.tick)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let memories: Vec<Value> = memory_rows
        .into_iter()
        .map(|row| {
            let memory_evidence = evidence.get(&row.0).cloned().unwrap_or_default();
            json!({
                "memory_id": row.0,
                "kind": row.2,
                "source": row.4,
                "text": row.3,
                "evidence": memory_evidence,
                "created_tick": row.7,
                "pinned": row.8,
            })
        })
        .collect();
    Ok(json!({
        "agent_id": data.agent_id,
        "tick": data.tick,
        "to": data.to,
        "subject_id": data.subject_id,
        "prompt": data.prompt,
        "loan_belief": loan_belief,
        "emotion": emotion,
        "relationship": relationship,
        "memories": memories,
    }))
}

fn model_context_prompt(
    data: &ModelRespondRequest,
    context: &Value,
) -> Result<(String, String), StatusCode> {
    let context_text =
        serde_json::to_string(context).map_err(|_| StatusCode::INTERNAL_SERVER_ERROR)?;
    let user_text = format!(
        "Question from {} to {} at tick {} about {}: {}\nContext: {context_text}",
        data.to, data.agent_id, data.tick, data.subject_id, data.prompt
    );
    let system_text = if context.get("memories_omitted").is_some() {
        LIMITED_SYSTEM_TEXT
    } else {
        MODEL_SYSTEM_TEXT
    };
    Ok((system_text.to_string(), user_text))
}

/// One provider attempt; `None` on a timeout, transport or provider error.
/// Retries and their 50 ms pause live in `model_budget::call_with_budget`,
/// which charges every attempt to the run's budgets.
async fn call_rig_once(
    provider: &str,
    model_name: &str,
    system_text: &str,
    user_text: &str,
) -> Result<Option<(String, (i64, i64))>, StatusCode> {
    let timeout = model_timeout();
    let max_tokens = env_i32("ANGA_MODEL_MAX_OUTPUT_TOKENS", 512, 1, 4096);
    let (base_url, api_key) = match provider {
        "openai-compatible" => {
            let base = env::var("ANGA_OPENAI_BASE_URL")
                .unwrap_or_else(|_| "https://api.openai.com/v1".to_string());
            let key = env::var("ANGA_OPENAI_API_KEY")
                .ok()
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| "unused".to_string());
            (base, key)
        }
        "ollama" => {
            let base = env::var("ANGA_OLLAMA_BASE_URL")
                .unwrap_or_else(|_| "http://127.0.0.1:11434".to_string());
            let key = env::var("ANGA_OLLAMA_API_KEY")
                .ok()
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| "ollama".to_string());
            (format!("{}/v1", base.trim_end_matches('/')), key)
        }
        _ => return Err(StatusCode::UNPROCESSABLE_ENTITY),
    };
    let client = OpenAIConfig::new(api_key).with_base_url(base_url).client();
    let model = client.chat(model_name);
    let request = CompletionRequest::new(user_text.to_string())
        .preamble(system_text.to_string())
        .temperature(Some(0.0))
        .max_tokens(Some(max_tokens as u64));
    let call = tokio::time::timeout(Duration::from_secs_f64(timeout), model.call(request)).await;
    if let Ok(Ok(response)) = call {
        let text = AssistantContent::concat_text(&response.choice);
        let input = response.usage.input_tokens.unwrap_or(0) as i64;
        let output = response.usage.output_tokens.unwrap_or(0) as i64;
        return Ok(Some((text, (input, output))));
    }
    Ok(None)
}

#[allow(clippy::too_many_arguments)]
fn model_response_envelope(
    data: &ModelRespondRequest,
    digest: &str,
    from_cassette: bool,
    output: Value,
    usage: Value,
) -> Value {
    json!({
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "tick": data.tick,
        "provider": data.provider,
        "model": data.model,
        "mode": data.mode,
        "cassette_id": data.cassette_id,
        "request_digest": digest,
        "from_cassette": from_cassette,
        "response": output,
        "usage": usage,
    })
}

fn validate_model_config(
    provider: &str,
    model: &str,
    mode: &str,
    cassette_id: Option<&str>,
) -> Result<(), StatusCode> {
    if !valid_id(model)
        || !one_of(
            provider,
            &["local-policy-v1", "openai-compatible", "ollama"],
        )
        || !one_of(mode, &["live", "record", "replay"])
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if let Some(id) = cassette_id
        && !valid_id(id)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if (provider == "local-policy-v1") != (model == "local-policy-v1") {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if mode == "live" {
        if cassette_id.is_some() {
            return Err(StatusCode::UNPROCESSABLE_ENTITY);
        }
    } else if cassette_id.is_none() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn log_model_call(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
    provider: &str,
    model: &str,
    mode: &str,
    cassette_id: Option<&str>,
    digest: &str,
    from_cassette: bool,
    usage: &Value,
) -> Result<(), StatusCode> {
    let input_tokens = usage["input_tokens"].as_i64().unwrap_or(0) as i32;
    let output_tokens = usage["output_tokens"].as_i64().unwrap_or(0) as i32;
    sqlx::query(
        "INSERT INTO model_calls (run_id, agent_id, tick, provider, model, mode, cassette_id, request_digest, from_cassette, input_tokens, output_tokens) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .bind(provider)
    .bind(model)
    .bind(mode)
    .bind(cassette_id)
    .bind(digest)
    .bind(from_cassette)
    .bind(input_tokens)
    .bind(output_tokens)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
async fn invoke_model_with_conn(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
    to: &str,
    subject_id: &str,
    prompt: &str,
    provider: &str,
    model: &str,
    mode: &str,
    cassette_id: Option<String>,
) -> Result<Value, StatusCode> {
    validate_model_config(provider, model, mode, cassette_id.as_deref())?;
    let data = ModelRespondRequest {
        version: 1,
        run_id: run_id.to_string(),
        agent_id: agent_id.to_string(),
        tick,
        to: to.to_string(),
        subject_id: subject_id.to_string(),
        prompt: prompt.to_string(),
        provider: provider.to_string(),
        model: model.to_string(),
        mode: mode.to_string(),
        cassette_id,
    };
    let run_row = get_run_row(&mut *conn, &data.run_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    if data.tick > run_row.6 {
        return Err(StatusCode::CONFLICT);
    }
    let known_agents: HashSet<String> = get_run_agents(&mut *conn, &data.run_id)
        .await
        .map_err(unavailable)?
        .into_iter()
        .map(|row| row.0)
        .collect();
    if !known_agents.contains(&data.agent_id)
        || !known_agents.contains(&data.to)
        || !known_agents.contains(&data.subject_id)
    {
        return Err(StatusCode::NOT_FOUND);
    }
    let mut context = build_model_context(&mut *conn, &data).await?;
    let context_use = context_budget::apply(&mut *conn, &data, &mut context, run_row.4).await?;
    let allowed_memory_ids: HashSet<String> = context["memories"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|item| item["memory_id"].as_str().map(str::to_string))
        .collect();
    let (system_text, user_text) = model_context_prompt(&data, &context)?;
    let digest = state_digest(&json!({
        "task": "respond",
        "provider": data.provider,
        "model": data.model,
        "system": system_text,
        "user": user_text,
    }));
    if data.mode == "replay" {
        let cassette: Option<(String, String, Value, Value)> = sqlx::query_as(
            "SELECT provider, model, response, usage FROM model_cassettes WHERE cassette_id=$1 AND request_digest=$2",
        )
        .bind(data.cassette_id.as_deref().unwrap_or(""))
        .bind(&digest)
        .fetch_optional(&mut *conn)
        .await
        .map_err(unavailable)?;
        let (stored_provider, stored_model, response, usage) =
            cassette.ok_or(StatusCode::NOT_FOUND)?;
        if stored_provider != data.provider || stored_model != data.model {
            return Err(StatusCode::CONFLICT);
        }
        let output = validate_generated_output(response, &allowed_memory_ids)?;
        log_model_call(
            &mut *conn,
            &data.run_id,
            &data.agent_id,
            data.tick,
            &data.provider,
            &data.model,
            &data.mode,
            data.cassette_id.as_deref(),
            &digest,
            true,
            &usage,
        )
        .await?;
        return Ok(context_budget::with_use(
            model_response_envelope(&data, &digest, true, output, usage),
            context_use,
        ));
    }
    let (output, usage) = if data.provider == "local-policy-v1" {
        let raw = local_policy_output(&context);
        let output = validate_generated_output(raw, &allowed_memory_ids)?;
        (output, json!({"input_tokens": 0, "output_tokens": 0}))
    } else {
        let outcome = model_budget::call_with_budget(
            &data.run_id,
            &data.agent_id,
            &data.provider,
            &data.model,
            env_i32("ANGA_MODEL_MAX_RETRIES", 1, 0, 5) + 1,
            &system_text,
            &user_text,
        )
        .await?;
        let (content_text, (input_tokens, output_tokens)) = match outcome {
            model_budget::Outcome::Ok(text, usage) => (text, usage),
            model_budget::Outcome::Failed => return Err(StatusCode::BAD_GATEWAY),
            model_budget::Outcome::Exhausted => {
                // No provider call, no cassette, no model_calls row.
                let mut envelope = model_response_envelope(
                    &data,
                    &digest,
                    false,
                    model_budget::exhausted_output(),
                    json!({"input_tokens": 0, "output_tokens": 0}),
                );
                envelope["budget_exhausted"] = json!(true);
                return Ok(envelope);
            }
        };
        let raw: Value =
            serde_json::from_str(&content_text).map_err(|_| StatusCode::BAD_GATEWAY)?;
        let output = validate_generated_output(raw, &allowed_memory_ids)?;
        (
            output,
            json!({"input_tokens": input_tokens, "output_tokens": output_tokens}),
        )
    };
    if data.mode == "record" {
        sqlx::query(
            "INSERT INTO model_cassettes (cassette_id, request_digest, provider, model, response, usage) VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (cassette_id, request_digest) DO UPDATE SET provider=EXCLUDED.provider, model=EXCLUDED.model, response=EXCLUDED.response, usage=EXCLUDED.usage",
        )
        .bind(data.cassette_id.as_deref().unwrap_or(""))
        .bind(&digest)
        .bind(&data.provider)
        .bind(&data.model)
        .bind(output.clone())
        .bind(usage.clone())
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    log_model_call(
        &mut *conn,
        &data.run_id,
        &data.agent_id,
        data.tick,
        &data.provider,
        &data.model,
        &data.mode,
        data.cassette_id.as_deref(),
        &digest,
        false,
        &usage,
    )
    .await?;
    Ok(context_budget::with_use(
        model_response_envelope(&data, &digest, false, output, usage),
        context_use,
    ))
}

#[allow(clippy::too_many_arguments)]
async fn invoke_model_provider(
    db: &PgPool,
    run_id: &str,
    agent_id: &str,
    tick: i32,
    to: &str,
    subject_id: &str,
    prompt: &str,
    provider: &str,
    model: &str,
    mode: &str,
    cassette_id: Option<String>,
) -> Result<Value, StatusCode> {
    let mut tx = db.begin().await.map_err(unavailable)?;
    let envelope = invoke_model_with_conn(
        &mut tx,
        run_id,
        agent_id,
        tick,
        to,
        subject_id,
        prompt,
        provider,
        model,
        mode,
        cassette_id,
    )
    .await?;
    tx.commit().await.map_err(unavailable)?;
    if envelope.get("budget_exhausted").is_some() {
        return Err(StatusCode::TOO_MANY_REQUESTS);
    }
    Ok(envelope)
}

async fn model_respond(
    State(db): State<PgPool>,
    Path((run, agent)): Path<(String, String)>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelRespondRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let prompt_count = data.prompt.chars().count();
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.to)
        || !valid_id(&data.subject_id)
        || data.tick < 0
        || !(1..=4000).contains(&prompt_count)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    validate_model_config(
        &data.provider,
        &data.model,
        &data.mode,
        data.cassette_id.as_deref(),
    )?;
    if data.run_id != run || data.agent_id != agent {
        return Err(StatusCode::CONFLICT);
    }
    let envelope = invoke_model_provider(
        &db,
        &data.run_id,
        &data.agent_id,
        data.tick,
        &data.to,
        &data.subject_id,
        &data.prompt,
        &data.provider,
        &data.model,
        &data.mode,
        data.cassette_id.clone(),
    )
    .await?;
    ok_json(&envelope)
}

fn model_profile_view(run_id: &str, agent_id: &str, row: &ModelProfileTuple) -> Value {
    json!({
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "provider": row.0,
        "model": row.1,
        "mode": row.2,
        "cassette_id": row.3,
        "updated_tick": row.4,
    })
}

async fn set_model_profile(
    State(db): State<PgPool>,
    Path((run, agent)): Path<(String, String)>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelProfileSetRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) || !valid_id(&data.agent_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    validate_model_config(
        &data.provider,
        &data.model,
        &data.mode,
        data.cassette_id.as_deref(),
    )?;
    if data.run_id != run || data.agent_id != agent {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    let run_row = get_run_row(&mut tx, &data.run_id)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    let agent_exists: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(&data.run_id)
            .bind(&data.agent_id)
            .fetch_optional(&mut *tx)
            .await
            .map_err(unavailable)?;
    if agent_exists.is_none() {
        return Err(StatusCode::NOT_FOUND);
    }
    let existing: Option<ModelProfileTuple> = sqlx::query_as(
        "SELECT provider, model, mode, cassette_id, updated_tick FROM agent_model_profiles WHERE run_id=$1 AND agent_id=$2",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(unavailable)?;
    let row = if let Some(existing_row) = existing {
        if existing_row.0 == data.provider
            && existing_row.1 == data.model
            && existing_row.2 == data.mode
            && existing_row.3 == data.cassette_id
        {
            existing_row
        } else {
            sqlx::query_as(
                "INSERT INTO agent_model_profiles (run_id, agent_id, provider, model, mode, cassette_id, updated_tick) VALUES ($1,$2,$3,$4,$5,$6,$7) ON CONFLICT (run_id, agent_id) DO UPDATE SET provider=EXCLUDED.provider, model=EXCLUDED.model, mode=EXCLUDED.mode, cassette_id=EXCLUDED.cassette_id, updated_tick=EXCLUDED.updated_tick RETURNING provider, model, mode, cassette_id, updated_tick",
            )
            .bind(&data.run_id)
            .bind(&data.agent_id)
            .bind(&data.provider)
            .bind(&data.model)
            .bind(&data.mode)
            .bind(&data.cassette_id)
            .bind(run_row.6)
            .fetch_one(&mut *tx)
            .await
            .map_err(unavailable)?
        }
    } else {
        sqlx::query_as(
            "INSERT INTO agent_model_profiles (run_id, agent_id, provider, model, mode, cassette_id, updated_tick) VALUES ($1,$2,$3,$4,$5,$6,$7) ON CONFLICT (run_id, agent_id) DO UPDATE SET provider=EXCLUDED.provider, model=EXCLUDED.model, mode=EXCLUDED.mode, cassette_id=EXCLUDED.cassette_id, updated_tick=EXCLUDED.updated_tick RETURNING provider, model, mode, cassette_id, updated_tick",
        )
        .bind(&data.run_id)
        .bind(&data.agent_id)
        .bind(&data.provider)
        .bind(&data.model)
        .bind(&data.mode)
        .bind(&data.cassette_id)
        .bind(run_row.6)
        .fetch_one(&mut *tx)
        .await
        .map_err(unavailable)?
    };
    let view = model_profile_view(&data.run_id, &data.agent_id, &row);
    tx.commit().await.map_err(unavailable)?;
    ok_json(&view)
}

async fn query_model_profile(
    State(db): State<PgPool>,
    Path((run, agent)): Path<(String, String)>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelProfileQueryRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) || !valid_id(&data.agent_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run || data.agent_id != agent {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    if get_run_row(&mut conn, &data.run_id)
        .await
        .map_err(unavailable)?
        .is_none()
    {
        return Err(StatusCode::NOT_FOUND);
    }
    let agent_exists: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(&data.run_id)
            .bind(&data.agent_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if agent_exists.is_none() {
        return Err(StatusCode::NOT_FOUND);
    }
    let row: Option<ModelProfileTuple> = sqlx::query_as(
        "SELECT provider, model, mode, cassette_id, updated_tick FROM agent_model_profiles WHERE run_id=$1 AND agent_id=$2",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    let profile = row.as_ref().map_or(Value::Null, |value| {
        model_profile_view(&data.run_id, &data.agent_id, value)
    });
    ok_json(&json!({
        "version": 1,
        "run_id": data.run_id,
        "agent_id": data.agent_id,
        "profile": profile,
    }))
}

async fn model_reply(
    State(db): State<PgPool>,
    Path((run, agent)): Path<(String, String)>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelReplyRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    let prompt_count = data.prompt.chars().count();
    if data.version != 1
        || !valid_id(&data.run_id)
        || !valid_id(&data.agent_id)
        || !valid_id(&data.to)
        || !valid_id(&data.subject_id)
        || data.tick < 0
        || !(1..=4000).contains(&prompt_count)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run || data.agent_id != agent {
        return Err(StatusCode::CONFLICT);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let profile: Option<(String, String, String, Option<String>)> = sqlx::query_as(
        "SELECT provider, model, mode, cassette_id FROM agent_model_profiles WHERE run_id=$1 AND agent_id=$2",
    )
    .bind(&data.run_id)
    .bind(&data.agent_id)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    drop(conn);
    let (provider, model_name, mode, cassette_id) = profile.unwrap_or_else(|| {
        (
            "local-policy-v1".to_string(),
            "local-policy-v1".to_string(),
            "live".to_string(),
            None,
        )
    });
    validate_model_config(&provider, &model_name, &mode, cassette_id.as_deref())?;
    let envelope = invoke_model_provider(
        &db,
        &data.run_id,
        &data.agent_id,
        data.tick,
        &data.to,
        &data.subject_id,
        &data.prompt,
        &provider,
        &model_name,
        &mode,
        cassette_id,
    )
    .await?;
    ok_json(&envelope)
}

async fn query_model_usage(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: RunStateRequest =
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
    let row: (i64, i64, i64, i64, i64) = sqlx::query_as(
        "SELECT COUNT(*), COALESCE(SUM(CASE WHEN from_cassette THEN 1 ELSE 0 END), 0), COALESCE(SUM(CASE WHEN from_cassette THEN 0 ELSE 1 END), 0), COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0) FROM model_calls WHERE run_id=$1",
    )
    .bind(&run)
    .fetch_one(&mut *conn)
    .await
    .map_err(unavailable)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "calls": row.0,
        "replayed_calls": row.1,
        "provider_calls": row.2,
        "input_tokens": row.3,
        "output_tokens": row.4,
    }))
}

async fn set_model_budget(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelBudgetSetRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || data
            .agent_id
            .as_deref()
            .is_some_and(|agent| !valid_id(agent))
        || !model_budget::valid_limit(data.call_limit)
        || !model_budget::valid_limit(data.token_limit)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    if get_run_row(&mut tx, &run)
        .await
        .map_err(unavailable)?
        .is_none()
    {
        return Err(StatusCode::NOT_FOUND);
    }
    model_budget::set_budget(
        &mut tx,
        &run,
        data.agent_id.as_deref(),
        data.call_limit,
        data.token_limit,
    )
    .await?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&json!({
        "version": 1,
        "run_id": run,
        "agent_id": data.agent_id,
        "call_limit": data.call_limit,
        "token_limit": data.token_limit,
    }))
}

async fn set_model_context(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelContextSetRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || !context_budget::valid_limit(data.token_limit)
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let mut tx = db.begin().await.map_err(unavailable)?;
    if get_run_row(&mut tx, &run)
        .await
        .map_err(unavailable)?
        .is_none()
    {
        return Err(StatusCode::NOT_FOUND);
    }
    context_budget::set_limit(&mut tx, &run, data.token_limit)
        .await
        .map_err(unavailable)?;
    tx.commit().await.map_err(unavailable)?;
    ok_json(&json!({"version": 1, "run_id": run, "token_limit": data.token_limit}))
}

async fn query_model_accounting(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    check_headers(&headers)?;
    let data: ModelAccountingRequest =
        serde_json::from_slice(&body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1
        || !valid_id(&data.run_id)
        || data.prices.len() > 100
        || data.prices.iter().any(|price| {
            !valid_id(&price.provider)
                || !valid_id(&price.model)
                || !model_budget::valid_limit(Some(price.input_micros_per_million))
                || !model_budget::valid_limit(Some(price.output_micros_per_million))
        })
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    let keys: HashSet<(&str, &str)> = data
        .prices
        .iter()
        .map(|price| (price.provider.as_str(), price.model.as_str()))
        .collect();
    if keys.len() != data.prices.len() {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let run_row = get_run_row(&mut conn, &run)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    let mut view = model_budget::accounting(&mut conn, &run, run_row.6, &data.prices).await?;
    view["context_token_limit"] = json!(
        context_budget::load_limit(&mut conn, &run)
            .await
            .map_err(unavailable)?
    );
    ok_json(&view)
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    if env::args().skip(1).eq(["init-db"]) {
        let report = schema::apply_schema(&env::var("ANGA_DB_URL")?, &scenario_root()).await?;
        println!("{report}");
        return Ok(());
    }
    let db = PgPoolOptions::new()
        .max_connections(4)
        .connect(&env::var("ANGA_DB_URL")?)
        .await?;
    let stream_hub = stream_live::StreamHub::new();
    stream_hub.spawn_listener(env::var("ANGA_DB_URL")?);
    let app = Router::new()
        .route("/ready", get(ready))
        .route("/runs/{run}/decisions", post(decide))
        .route("/runs/{run}/perceptions", post(create_perception))
        .route("/runs/{run}/memories", post(create_memory))
        .route("/runs/{run}/memories/retrieve", post(retrieve_memories))
        .route("/runs/{run}/memories/maintenance", post(maintain_memories))
        .route(
            "/runs/{run}/embeddings/query",
            post(embedding_models::query),
        )
        .route(
            "/runs/{run}/embeddings/backfill",
            post(embedding_models::backfill),
        )
        .route("/runs/{run}/memories/reflect", post(reflect_memory))
        .route("/runs/{run}/beliefs/revise", post(revise_belief))
        .route("/runs/{run}/beliefs/query", post(query_belief))
        .route(
            "/runs/{run}/relationships/update",
            post(update_relationship),
        )
        .route("/runs/{run}/relationships/query", post(query_relationship))
        .route("/runs/{run}/agents/profile", post(update_profile))
        .route("/runs/{run}/agents/profile/query", post(query_profile))
        .route("/runs/{run}/emotions/appraise", post(appraise_emotion))
        .route("/runs/{run}/emotions/query", post(query_emotion))
        .route("/runs", post(create_run))
        .route("/runs/{run}/state", post(query_run_state))
        .route("/runs/{run}/advance", post(advance_run))
        .route("/runs/{run}/ownership", post(paired::query_ownership))
        .route("/runs/{run}/timings", post(paired::query_timings))
        .route("/runs/{run}/checkpoints", post(create_current_checkpoint))
        .route("/runs/{run}/checkpoints/query", post(query_checkpoint))
        .route("/runs/{run}/stream", post(query_stream))
        .route("/runs/{run}/stream/ws", get(stream_live::stream_ws))
        .route("/stream/subscribers", get(stream_live::subscribers))
        .route("/runs/{run}/commands", post(run_command))
        .route("/runs/{run}/slots/claim", post(claim_slot))
        .route("/runs/{run}/slots/release", post(release_slot))
        .route("/runs/{run}/fork", post(fork_run))
        .route("/runs/{run}/interventions", post(create_intervention))
        .route("/runs/{run}/benchmark", post(run_benchmark))
        .route("/runs/{run}/agents/{agent}/respond", post(model_respond))
        .route("/runs/{run}/agents/{agent}/reply", post(model_reply))
        .route(
            "/runs/{run}/agents/{agent}/model-profile",
            post(set_model_profile),
        )
        .route(
            "/runs/{run}/agents/{agent}/model-profile/query",
            post(query_model_profile),
        )
        .route("/runs/{run}/models/usage", post(query_model_usage))
        .route("/runs/{run}/models/budget", post(set_model_budget))
        .route("/runs/{run}/models/context", post(set_model_context))
        .route(
            "/runs/{run}/models/accounting",
            post(query_model_accounting),
        )
        .layer(DefaultBodyLimit::max(65536))
        .layer(axum::Extension(stream_hub))
        .with_state(db);
    let port: u16 = env::var("ANGA_PORT")
        .unwrap_or_else(|_| "8102".into())
        .parse()?;
    let host = env::var("ANGA_HOST").unwrap_or_else(|_| "127.0.0.1".into());
    let listener = tokio::net::TcpListener::bind((host.as_str(), port)).await?;
    axum::serve(listener, app).await?;
    Ok(())
}
