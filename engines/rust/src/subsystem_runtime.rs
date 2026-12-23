//! Core glue between the tick runtime and the pure society subsystems.
//!
//! Mirrors `engines/python/src/anga_python/subsystem_runtime.py`. This module
//! owns every database write a subsystem causes: `run_subsystems` state,
//! derived events and generic effects applied through the existing runtime
//! helpers, plus central resident activity. Everything runs inside the
//! caller's transaction, so any failure rolls the tick back.

use std::collections::{BTreeMap, HashSet};

use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::postgres::PgConnection;

use crate::subsystems::{self, AgentView, Context, Outcome, ScenarioInfo, split_kind};
use crate::{RunTuple, Scenario, unavailable};

const MEMORY_KINDS: [&str; 8] = [
    "episodic",
    "semantic",
    "social",
    "procedural",
    "emotional",
    "reflective",
    "prospective",
    "working",
];
const SOURCES: [&str; 3] = ["direct", "reported", "inferred"];
const MAX_AMOUNT: i64 = 1_000_000_000;
const MAX_TEXT: usize = 10_000;

/// Extra run-row columns (tuple fields 13 and 14), appended to every
/// `SELECT ... FROM runs` that builds a `RunTuple`.
macro_rules! run_extra_columns {
    () => {
        ", (SELECT s.disabled FROM run_subsystem_settings AS s WHERE s.run_id = runs.run_id) AS disabled_subsystems, (SELECT jsonb_agg(a.agent_id ORDER BY a.agent_id) FROM run_agent_status AS a WHERE a.run_id = runs.run_id AND NOT a.active) AS inactive_agents"
    };
}

type Status<T> = Result<T, StatusCode>;

const fn unprocessable() -> StatusCode {
    StatusCode::UNPROCESSABLE_ENTITY
}

const fn broken() -> StatusCode {
    StatusCode::SERVICE_UNAVAILABLE
}

// Scenario validation -----------------------------------------------------

pub fn scenario_info(scenario: &Scenario) -> ScenarioInfo {
    let mut agents: Vec<String> = scenario
        .agents
        .iter()
        .map(|agent| agent.id.clone())
        .collect();
    agents.sort();
    ScenarioInfo {
        agents,
        ticks_per_day: i64::from(scenario.ticks_per_day),
        seed: i64::from(scenario.seed),
        last_tick: i64::from(scenario.last_tick),
        has_world: scenario.world.is_some(),
    }
}

/// Validated configuration of every declared subsystem, sorted by name.
pub fn configs(scenario: &Scenario) -> Status<BTreeMap<String, Value>> {
    let Some(raw) = &scenario.subsystems else {
        return Ok(BTreeMap::new());
    };
    let raw = raw.as_object().ok_or_else(unprocessable)?;
    if raw.len() > subsystems::REGISTRY.len() {
        return Err(unprocessable());
    }
    let info = scenario_info(scenario);
    let mut result = BTreeMap::new();
    for (name, config) in raw {
        let subsystem = subsystems::find(name).ok_or_else(unprocessable)?;
        let normalized = subsystem
            .validate_config(config, &info)
            .map_err(|_| unprocessable())?;
        result.insert(name.clone(), normalized);
    }
    Ok(result)
}

/// Validate agent activity flags, subsystem configs and scripted events.
pub fn validate_scenario(scenario: &Scenario) -> Status<()> {
    for agent in &scenario.agents {
        if agent
            .active
            .as_ref()
            .is_some_and(|value| !value.is_boolean())
        {
            return Err(unprocessable());
        }
    }
    let declared = configs(scenario)?;
    let mut branches: Vec<&String> = scenario.branches.keys().collect();
    branches.sort();
    let every = scenario.events.iter().chain(
        branches
            .into_iter()
            .flat_map(|name| &scenario.branches[name]),
    );
    for event in every {
        let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
        if split_kind(kind).is_some() {
            if declared.is_empty() {
                return Err(unprocessable());
            }
            crate::validate_scenario_event(event, scenario, 1, scenario.last_tick)?;
        }
    }
    Ok(())
}

/// Subsystem part of event validation (generic fields already checked).
pub fn validate_event(event: &Value, scenario: &Scenario) -> Status<()> {
    let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
    let (name, short) = split_kind(kind).ok_or_else(unprocessable)?;
    let declared = configs(scenario)?;
    let subsystem = subsystems::find(name).ok_or_else(unprocessable)?;
    let config = declared.get(name).ok_or_else(unprocessable)?;
    if !subsystem.event_kinds().contains(&short) {
        return Err(unprocessable());
    }
    subsystem
        .validate_event(short, event, config, &scenario_info(scenario))
        .map_err(|_| unprocessable())
}

/// Sorted disabled list, or `None` when the scenario declares no subsystem.
pub fn normalize_disabled(
    scenario: &Scenario,
    requested: Option<&Vec<String>>,
) -> Status<Option<Vec<String>>> {
    let declared = configs(scenario)?;
    let mut names: Vec<String> = requested.cloned().unwrap_or_default();
    let unique: HashSet<&String> = names.iter().collect();
    if names.len() > 64
        || unique.len() != names.len()
        || names.iter().any(|name| !declared.contains_key(name))
    {
        return Err(unprocessable());
    }
    if declared.is_empty() {
        return Ok(None);
    }
    names.sort();
    Ok(Some(names))
}

pub fn same_disabled(run: &RunTuple, disabled: Option<&Vec<String>>) -> bool {
    run.13.as_ref() == disabled.map(|names| json!(names)).as_ref()
}

pub fn run_view_extras(run: &RunTuple, view: &mut Value) {
    if let Some(disabled) = &run.13 {
        view["disabled_subsystems"] = disabled.clone();
    }
    if let Some(inactive) = &run.14 {
        view["inactive_agents"] = inactive.clone();
    }
}

// Persistence -------------------------------------------------------------

async fn disabled_set(conn: &mut PgConnection, run_id: &str) -> Status<HashSet<String>> {
    let row: Option<Value> =
        sqlx::query_scalar("SELECT disabled FROM run_subsystem_settings WHERE run_id=$1")
            .bind(run_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    Ok(row
        .and_then(|value| value.as_array().cloned())
        .unwrap_or_default()
        .iter()
        .filter_map(Value::as_str)
        .map(str::to_string)
        .collect())
}

pub async fn load_states(
    conn: &mut PgConnection,
    run_id: &str,
) -> Result<BTreeMap<String, Value>, sqlx::Error> {
    let rows: Vec<(String, Value)> = sqlx::query_as(
        "SELECT subsystem, state FROM run_subsystems WHERE run_id=$1 ORDER BY subsystem",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    Ok(rows.into_iter().collect())
}

async fn save_state(
    conn: &mut PgConnection,
    run_id: &str,
    name: &str,
    state: &Value,
) -> Status<()> {
    if !state.is_object() {
        return Err(broken());
    }
    sqlx::query(
        "INSERT INTO run_subsystems (run_id, subsystem, state) VALUES ($1,$2,$3) ON CONFLICT (run_id, subsystem) DO UPDATE SET state=EXCLUDED.state",
    )
    .bind(run_id)
    .bind(name)
    .bind(state)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

pub async fn initialize_run(
    conn: &mut PgConnection,
    run_id: &str,
    scenario: &Scenario,
    disabled: Option<&Vec<String>>,
) -> Status<()> {
    for agent in &scenario.agents {
        if agent.active == Some(Value::Bool(false)) {
            sqlx::query(
                "INSERT INTO run_agent_status (run_id, agent_id, active, since_tick) VALUES ($1,$2,false,0)",
            )
            .bind(run_id)
            .bind(&agent.id)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
    }
    let Some(disabled) = disabled else {
        return Ok(());
    };
    sqlx::query("INSERT INTO run_subsystem_settings (run_id, disabled) VALUES ($1,$2)")
        .bind(run_id)
        .bind(json!(disabled))
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    let info = scenario_info(scenario);
    for (name, config) in configs(scenario)? {
        if disabled.contains(&name) {
            continue;
        }
        let subsystem = subsystems::find(&name).ok_or_else(broken)?;
        let state = subsystem
            .initial_state(&config, &info)
            .map_err(|_| unprocessable())?;
        save_state(conn, run_id, &name, &state).await?;
    }
    Ok(())
}

pub async fn extend_snapshot(
    conn: &mut PgConnection,
    run_id: &str,
    snapshot: &mut Value,
) -> Result<(), sqlx::Error> {
    let states = load_states(conn, run_id).await?;
    if !states.is_empty() {
        snapshot["subsystems"] = json!(states);
    }
    let rows: Vec<(String, bool, i32)> = sqlx::query_as(
        "SELECT agent_id, active, since_tick FROM run_agent_status WHERE run_id=$1 ORDER BY agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    if !rows.is_empty() {
        snapshot["agent_status"] = Value::Array(
            rows.into_iter()
                .map(|(agent_id, active, since_tick)| {
                    json!({"agent_id": agent_id, "active": active, "since_tick": since_tick})
                })
                .collect(),
        );
    }
    Ok(())
}

/// Inherit the disabled control and restore states/activity from a checkpoint.
pub async fn restore_fork(
    conn: &mut PgConnection,
    parent_id: &str,
    fork_id: &str,
    snapshot: &Value,
) -> Status<()> {
    sqlx::query(
        "INSERT INTO run_subsystem_settings (run_id, disabled) SELECT $1, disabled FROM run_subsystem_settings WHERE run_id=$2",
    )
    .bind(fork_id)
    .bind(parent_id)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    if let Some(states) = snapshot.get("subsystems").and_then(Value::as_object) {
        for (name, state) in states {
            save_state(conn, fork_id, name, state).await?;
        }
    }
    for item in snapshot
        .get("agent_status")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        sqlx::query(
            "INSERT INTO run_agent_status (run_id, agent_id, active, since_tick) VALUES ($1,$2,$3,$4)",
        )
        .bind(fork_id)
        .bind(item.get("agent_id").and_then(Value::as_str).ok_or_else(broken)?)
        .bind(item.get("active").and_then(Value::as_bool).ok_or_else(broken)?)
        .bind(item.get("since_tick").and_then(Value::as_i64).ok_or_else(broken)? as i32)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    Ok(())
}

// Activity ----------------------------------------------------------------

pub async fn inactive_set(conn: &mut PgConnection, run_id: &str) -> Status<HashSet<String>> {
    let rows: Vec<String> =
        sqlx::query_scalar("SELECT agent_id FROM run_agent_status WHERE run_id=$1 AND NOT active")
            .bind(run_id)
            .fetch_all(&mut *conn)
            .await
            .map_err(unavailable)?;
    Ok(rows.into_iter().collect())
}

pub async fn active_only(
    conn: &mut PgConnection,
    run_id: &str,
    agent_ids: Vec<String>,
) -> Status<Vec<String>> {
    let inactive = inactive_set(conn, run_id).await?;
    Ok(agent_ids
        .into_iter()
        .filter(|agent| !inactive.contains(agent))
        .collect())
}

pub async fn ensure_active(
    conn: &mut PgConnection,
    run_id: &str,
    agent_ids: &[&str],
) -> Status<()> {
    let inactive = inactive_set(conn, run_id).await?;
    if agent_ids.iter().any(|agent| inactive.contains(*agent)) {
        return Err(StatusCode::CONFLICT);
    }
    Ok(())
}

async fn agent_views(conn: &mut PgConnection, run_id: &str) -> Status<Vec<AgentView>> {
    let rows: Vec<(String, i32, bool)> = sqlx::query_as(
        "SELECT a.agent_id, a.balance, COALESCE(s.active, true) FROM run_agents AS a LEFT JOIN run_agent_status AS s ON s.run_id=a.run_id AND s.agent_id=a.agent_id WHERE a.run_id=$1 ORDER BY a.agent_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(rows
        .into_iter()
        .map(|(agent_id, balance, active)| AgentView {
            agent_id,
            balance: i64::from(balance),
            active,
        })
        .collect())
}

async fn tick_events(conn: &mut PgConnection, run_id: &str, tick: i32) -> Status<Vec<Value>> {
    sqlx::query_scalar("SELECT payload FROM run_events WHERE run_id=$1 AND tick=$2 ORDER BY seq")
        .bind(run_id)
        .bind(tick)
        .fetch_all(&mut *conn)
        .await
        .map_err(unavailable)
}

#[allow(clippy::too_many_arguments)]
async fn build_context(
    conn: &mut PgConnection,
    run: &RunTuple,
    tick: i32,
    name: &str,
    states: &BTreeMap<String, Value>,
    agents: Vec<AgentView>,
    events: Vec<Value>,
) -> Status<Context> {
    let world = crate::load_world_state(conn, &run.0)
        .await
        .map_err(unavailable)?;
    Ok(Context {
        tick: i64::from(tick),
        ticks_per_day: i64::from(run.4),
        seed: i64::from(run.3),
        agents,
        events,
        others: states
            .iter()
            .filter(|(key, _)| key.as_str() != name)
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect(),
        world,
    })
}

// Tick hooks --------------------------------------------------------------

/// Apply a namespaced scripted event; `false` for core event kinds. Events
/// of disabled subsystems are skipped: nothing is recorded.
pub async fn handle_event(
    conn: &mut PgConnection,
    run_id: &str,
    scenario: &Scenario,
    tick: i32,
    event: &Value,
) -> Status<bool> {
    let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
    let Some((name, short)) = split_kind(kind) else {
        return Ok(false);
    };
    if disabled_set(conn, run_id).await?.contains(name) {
        return Ok(true);
    }
    let declared = configs(scenario)?;
    let subsystem = subsystems::find(name).ok_or_else(unprocessable)?;
    let config = declared.get(name).ok_or_else(unprocessable)?;
    let run = crate::get_run_row(conn, run_id)
        .await
        .map_err(unavailable)?
        .ok_or_else(broken)?;
    let states = load_states(conn, run_id).await.map_err(unavailable)?;
    let state = states.get(name).ok_or_else(broken)?.clone();
    let agents = agent_views(conn, run_id).await?;
    let events = tick_events(conn, run_id, tick).await?;
    let ctx = build_context(conn, &run, tick, name, &states, agents, events).await?;
    let event_id = event.get("id").and_then(Value::as_str).unwrap_or("");
    let visible = crate::event_visible(event, scenario);
    let text = event.get("text").and_then(Value::as_str);
    for agent_id in active_only(conn, run_id, visible).await? {
        sqlx::query(
            "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,'direct',NULL,$5)",
        )
        .bind(run_id)
        .bind(&agent_id)
        .bind(event_id)
        .bind(tick)
        .bind(text)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    let outcome = subsystem
        .apply_event(&state, config, short, event, &ctx)
        .map_err(|_| StatusCode::CONFLICT)?;
    crate::record_derived_event(conn, run_id, tick, event).await?;
    apply_outcome(conn, &run, name, tick, outcome).await?;
    Ok(true)
}

/// Run every enabled subsystem step, in name order, after the world step.
pub async fn step_all(
    conn: &mut PgConnection,
    run: &RunTuple,
    scenario: &Scenario,
    tick: i32,
) -> Status<()> {
    let run_id = run.0.as_str();
    let states = load_states(conn, run_id).await.map_err(unavailable)?;
    if states.is_empty() {
        return Ok(());
    }
    let declared = configs(scenario)?;
    let agents = agent_views(conn, run_id).await?;
    let events = tick_events(conn, run_id, tick).await?;
    for (name, state) in &states {
        let config = declared.get(name).ok_or_else(broken)?;
        let subsystem = subsystems::find(name).ok_or_else(broken)?;
        let ctx = build_context(
            conn,
            run,
            tick,
            name,
            &states,
            agents.clone(),
            events.clone(),
        )
        .await?;
        let outcome = subsystem
            .step(state, config, &ctx)
            .map_err(|_| StatusCode::CONFLICT)?;
        apply_outcome(conn, run, name, tick, outcome).await?;
    }
    Ok(())
}

async fn apply_outcome(
    conn: &mut PgConnection,
    run: &RunTuple,
    name: &str,
    tick: i32,
    outcome: Outcome,
) -> Status<()> {
    let run_id = run.0.as_str();
    save_state(conn, run_id, name, &outcome.state).await?;
    let agent_ids: HashSet<String> = agent_views(conn, run_id)
        .await?
        .into_iter()
        .map(|agent| agent.agent_id)
        .collect();
    let prefix = format!("{name}.");
    for event in &outcome.events {
        let id = event.get("id").and_then(Value::as_str).unwrap_or("");
        let kind = event.get("kind").and_then(Value::as_str).unwrap_or("");
        if !event.is_object()
            || event.get("tick").and_then(Value::as_i64) != Some(i64::from(tick))
            || !kind.starts_with(&prefix)
            || !subsystems::valid_id(id)
        {
            return Err(broken());
        }
        if let Some(visible) = event.get("visible_to")
            && !visible.as_array().is_some_and(|items| {
                items
                    .iter()
                    .all(|item| item.as_str().is_some_and(|id| agent_ids.contains(id)))
            })
        {
            return Err(broken());
        }
        let clash: Option<i32> =
            sqlx::query_scalar("SELECT 1 FROM run_events WHERE run_id=$1 AND event_id=$2")
                .bind(run_id)
                .bind(id)
                .fetch_optional(&mut *conn)
                .await
                .map_err(unavailable)?;
        if clash.is_some() {
            return Err(StatusCode::CONFLICT);
        }
        crate::record_derived_event(conn, run_id, tick, event).await?;
    }
    for effect in &outcome.effects {
        apply_effect(conn, run, tick, &agent_ids, effect).await?;
    }
    Ok(())
}

// Effects -----------------------------------------------------------------

fn need<'a>(effect: &'a Value, key: &str) -> Status<&'a Value> {
    effect.get(key).ok_or_else(broken)
}

fn need_id<'a>(effect: &'a Value, key: &str) -> Status<&'a str> {
    need(effect, key)?
        .as_str()
        .filter(|value| subsystems::valid_id(value))
        .ok_or_else(broken)
}

fn need_int(effect: &Value, key: &str, min: i64, max: i64) -> Status<i64> {
    match need(effect, key)? {
        Value::Number(number) if !number.is_f64() => number
            .as_i64()
            .filter(|value| (min..=max).contains(value))
            .ok_or_else(broken),
        _ => Err(broken()),
    }
}

fn need_text<'a>(effect: &'a Value, key: &str) -> Status<&'a str> {
    need(effect, key)?
        .as_str()
        .filter(|value| !value.trim().is_empty() && value.chars().count() <= MAX_TEXT)
        .ok_or_else(broken)
}

fn need_agent<'a>(effect: &'a Value, key: &str, agent_ids: &HashSet<String>) -> Status<&'a str> {
    let value = need_id(effect, key)?;
    if agent_ids.contains(value) {
        Ok(value)
    } else {
        Err(StatusCode::CONFLICT)
    }
}

fn only(effect: &Value, keys: &[&str], optional: &[&str]) -> Status<()> {
    let map = effect.as_object().ok_or_else(broken)?;
    if keys.iter().all(|key| map.contains_key(*key))
        && map
            .keys()
            .all(|key| keys.contains(&key.as_str()) || optional.contains(&key.as_str()))
    {
        Ok(())
    } else {
        Err(broken())
    }
}

fn permille(value: i64) -> f64 {
    value as f64 / 1000.0
}

async fn exists(
    conn: &mut PgConnection,
    sql: &'static str,
    binds: &[&str],
    tick: Option<i32>,
) -> Status<bool> {
    let mut query = sqlx::query_scalar::<_, i32>(sql);
    for bind in binds {
        query = query.bind(*bind);
    }
    if let Some(tick) = tick {
        query = query.bind(tick);
    }
    Ok(query
        .fetch_optional(&mut *conn)
        .await
        .map_err(unavailable)?
        .is_some())
}

async fn owned_memory(
    conn: &mut PgConnection,
    run_id: &str,
    memory_id: &str,
    agent_id: &str,
) -> Status<()> {
    let owner: Option<String> =
        sqlx::query_scalar("SELECT agent_id FROM memories WHERE run_id=$1 AND memory_id=$2")
            .bind(run_id)
            .bind(memory_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if owner.as_deref() != Some(agent_id) {
        return Err(StatusCode::CONFLICT);
    }
    Ok(())
}

async fn apply_effect(
    conn: &mut PgConnection,
    run: &RunTuple,
    tick: i32,
    agent_ids: &HashSet<String>,
    effect: &Value,
) -> Status<()> {
    let run_id = run.0.as_str();
    let kind = effect.get("type").and_then(Value::as_str).unwrap_or("");
    match kind {
        "perception" => {
            only(
                effect,
                &["type", "agent", "event_id", "source"],
                &["speaker", "text"],
            )?;
            let agent = need_agent(effect, "agent", agent_ids)?;
            let event_id = need_id(effect, "event_id")?;
            let source = need(effect, "source")?.as_str().unwrap_or("");
            let speaker = match effect.get("speaker") {
                None | Some(Value::Null) => None,
                Some(_) => Some(need_id(effect, "speaker")?),
            };
            let text = match effect.get("text") {
                None | Some(Value::Null) => None,
                Some(_) => Some(need_text(effect, "text")?),
            };
            if !SOURCES.contains(&source) {
                return Err(broken());
            }
            if exists(
                conn,
                "SELECT 1 FROM perceptions WHERE run_id=$1 AND agent_id=$2 AND event_id=$3",
                &[run_id, agent, event_id],
                None,
            )
            .await?
            {
                return Err(StatusCode::CONFLICT);
            }
            sqlx::query(
                "INSERT INTO perceptions (run_id, agent_id, event_id, tick, source, speaker, text) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            )
            .bind(run_id)
            .bind(agent)
            .bind(event_id)
            .bind(tick)
            .bind(source)
            .bind(speaker)
            .bind(text)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
        "memory" => {
            only(
                effect,
                &[
                    "type",
                    "agent",
                    "memory_id",
                    "kind",
                    "text",
                    "source",
                    "evidence",
                    "importance",
                    "affect",
                    "pinned",
                ],
                &[],
            )?;
            let agent = need_agent(effect, "agent", agent_ids)?;
            let memory_id = need_id(effect, "memory_id")?;
            let memory_kind = need(effect, "kind")?.as_str().unwrap_or("");
            let text = need_text(effect, "text")?;
            let source = need(effect, "source")?.as_str().unwrap_or("");
            let importance = need_int(effect, "importance", 0, 1000)?;
            let affect = need_int(effect, "affect", 0, 1000)?;
            let pinned = need(effect, "pinned")?.as_bool().ok_or_else(broken)?;
            let evidence: Vec<String> = need(effect, "evidence")?
                .as_array()
                .ok_or_else(broken)?
                .iter()
                .map(|item| {
                    item.as_str()
                        .filter(|id| subsystems::valid_id(id))
                        .map(str::to_string)
                        .ok_or_else(broken)
                })
                .collect::<Status<_>>()?;
            let unique: HashSet<&String> = evidence.iter().collect();
            if !MEMORY_KINDS.contains(&memory_kind)
                || !SOURCES.contains(&source)
                || evidence.is_empty()
                || evidence.len() > 100
                || unique.len() != evidence.len()
            {
                return Err(broken());
            }
            if exists(
                conn,
                "SELECT 1 FROM memories WHERE run_id=$1 AND memory_id=$2",
                &[run_id, memory_id],
                None,
            )
            .await?
            {
                return Err(StatusCode::CONFLICT);
            }
            for event_id in &evidence {
                if !exists(
                    conn,
                    "SELECT 1 FROM perceptions WHERE run_id=$1 AND agent_id=$2 AND event_id=$3",
                    &[run_id, agent, event_id],
                    None,
                )
                .await?
                {
                    return Err(StatusCode::CONFLICT);
                }
            }
            if crate::embed(text).is_none() {
                return Err(broken());
            }
            crate::runtime_create_memory(
                conn,
                run_id,
                memory_id,
                agent,
                memory_kind,
                text,
                source,
                &evidence,
                permille(importance),
                permille(affect),
                tick,
                pinned,
            )
            .await?;
        }
        "transfer" => {
            only(effect, &["type", "from", "to", "amount"], &[])?;
            let sender = need_agent(effect, "from", agent_ids)?;
            let receiver = need_agent(effect, "to", agent_ids)?;
            let amount = need_int(effect, "amount", 1, MAX_AMOUNT)?;
            if sender == receiver {
                return Err(broken());
            }
            crate::transfer_balance(conn, run_id, sender, receiver, amount as i32).await?;
        }
        "belief" => {
            only(
                effect,
                &[
                    "type",
                    "agent",
                    "subject",
                    "predicate",
                    "value",
                    "confidence",
                    "evidence_memory_id",
                ],
                &["settles_memory_id"],
            )?;
            let agent = need_agent(effect, "agent", agent_ids)?;
            let subject = need_id(effect, "subject")?;
            let predicate = need_id(effect, "predicate")?;
            let value = need_id(effect, "value")?;
            let confidence = need_int(effect, "confidence", 0, 1000)?;
            let evidence = need_id(effect, "evidence_memory_id")?;
            let settles = match effect.get("settles_memory_id") {
                None | Some(Value::Null) => None,
                Some(_) => Some(need_id(effect, "settles_memory_id")?),
            };
            owned_memory(conn, run_id, evidence, agent).await?;
            if let Some(settles) = settles {
                owned_memory(conn, run_id, settles, agent).await?;
            }
            if exists(
                conn,
                "SELECT 1 FROM beliefs WHERE run_id=$1 AND agent_id=$2 AND subject_id=$3 AND predicate=$4 AND valid_from_tick=$5",
                &[run_id, agent, subject, predicate],
                Some(tick),
            )
            .await?
            {
                return Err(StatusCode::CONFLICT);
            }
            crate::runtime_belief_revise(
                conn,
                run_id,
                agent,
                subject,
                predicate,
                value,
                permille(confidence),
                evidence,
                tick,
                settles,
            )
            .await?;
        }
        "relationship" => {
            only(
                effect,
                &[
                    "type",
                    "agent",
                    "target",
                    "trust",
                    "affection",
                    "attraction",
                    "evidence_memory_id",
                ],
                &[],
            )?;
            let agent = need_agent(effect, "agent", agent_ids)?;
            let target = need_agent(effect, "target", agent_ids)?;
            let trust = need_int(effect, "trust", -1000, 1000)?;
            let affection = need_int(effect, "affection", -1000, 1000)?;
            let attraction = need_int(effect, "attraction", -1000, 1000)?;
            let evidence = need_id(effect, "evidence_memory_id")?;
            if agent == target {
                return Err(broken());
            }
            owned_memory(conn, run_id, evidence, agent).await?;
            if exists(
                conn,
                "SELECT 1 FROM relationships WHERE run_id=$1 AND agent_id=$2 AND target_id=$3 AND valid_from_tick=$4",
                &[run_id, agent, target],
                Some(tick),
            )
            .await?
            {
                return Err(StatusCode::CONFLICT);
            }
            crate::runtime_relationship_update(
                conn,
                run_id,
                agent,
                target,
                tick,
                permille(trust),
                permille(affection),
                permille(attraction),
                evidence,
            )
            .await?;
        }
        "emotion" => {
            only(
                effect,
                &[
                    "type",
                    "agent",
                    "appraisal",
                    "intensity",
                    "source_memory_id",
                ],
                &[],
            )?;
            let agent = need_agent(effect, "agent", agent_ids)?;
            let appraisal = need(effect, "appraisal")?.as_str().unwrap_or("");
            let intensity = need_int(effect, "intensity", 0, 1000)?;
            let source = need_id(effect, "source_memory_id")?;
            if crate::appraisal_base(appraisal).is_none() {
                return Err(broken());
            }
            owned_memory(conn, run_id, source, agent).await?;
            if exists(
                conn,
                "SELECT 1 FROM emotion_states WHERE run_id=$1 AND agent_id=$2 AND tick=$3",
                &[run_id, agent],
                Some(tick),
            )
            .await?
            {
                return Err(StatusCode::CONFLICT);
            }
            crate::runtime_emotion_appraise(
                conn,
                run_id,
                agent,
                tick,
                appraisal,
                permille(intensity),
                source,
                run.4,
            )
            .await?;
        }
        "activity" => {
            only(effect, &["type", "agent", "active"], &[])?;
            let agent = need_agent(effect, "agent", agent_ids)?;
            let active = need(effect, "active")?.as_bool().ok_or_else(broken)?;
            set_activity(conn, run_id, agent, active, tick).await?;
        }
        _ => return Err(broken()),
    }
    Ok(())
}

async fn set_activity(
    conn: &mut PgConnection,
    run_id: &str,
    agent: &str,
    active: bool,
    tick: i32,
) -> Status<()> {
    let current: Option<bool> =
        sqlx::query_scalar("SELECT active FROM run_agent_status WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(agent)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    if current.unwrap_or(true) == active {
        return Err(StatusCode::CONFLICT);
    }
    sqlx::query(
        "INSERT INTO run_agent_status (run_id, agent_id, active, since_tick) VALUES ($1,$2,$3,$4) ON CONFLICT (run_id, agent_id) DO UPDATE SET active=EXCLUDED.active, since_tick=EXCLUDED.since_tick",
    )
    .bind(run_id)
    .bind(agent)
    .bind(active)
    .bind(tick)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    if active {
        return Ok(());
    }
    // An inactive resident neither works nor employs: end their jobs at this
    // tick and vacate their slot. In the event phase this tick's rents and
    // wages are then skipped; in the step phase they were already settled.
    sqlx::query(
        "UPDATE run_jobs SET status='ended', ended_tick=GREATEST(started_tick, $1) WHERE run_id=$2 AND status='active' AND (employer_id=$3 OR employee_id=$3)",
    )
    .bind(tick)
    .bind(run_id)
    .bind(agent)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    sqlx::query("DELETE FROM run_slots WHERE run_id=$1 AND agent_id=$2")
        .bind(run_id)
        .bind(agent)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    Ok(())
}
