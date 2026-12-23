//! Phase 15: retry-safe advance, mixed ownership and worker timing telemetry.
//!
//! Mirrors `engines/python/src/anga_python/paired.py`; the pure helpers are
//! checked against `packages/fixtures/paired-validation.json`. Timings are
//! wall-clock telemetry and never enter snapshots, digests or the stream.

use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode},
};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::postgres::{PgConnection, PgPool};

use crate::{Reply, check_headers, get_run_row, unavailable, valid_id};

pub const ENGINE: &str = "rust";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AdvanceDecision {
    Replay,
    Conflict,
    Stale,
    OutOfRange,
    Noop,
    Advance,
}

impl AdvanceDecision {
    #[cfg(test)]
    fn name(self) -> &'static str {
        match self {
            Self::Replay => "replay",
            Self::Conflict => "conflict",
            Self::Stale => "stale",
            Self::OutOfRange => "out_of_range",
            Self::Noop => "noop",
            Self::Advance => "advance",
        }
    }
}

/// Classify an advance request under the run-row lock. A stored request with
/// the same `request_id` wins over every other rule, so a retry returns the
/// original result even after the run moved on.
pub fn advance_decision(
    stored: Option<(i32, Option<i32>)>,
    until_tick: i32,
    expected_tick: Option<i32>,
    current_tick: i32,
    last_tick: i32,
) -> AdvanceDecision {
    if let Some((stored_until, stored_expected)) = stored {
        if stored_until == until_tick && stored_expected == expected_tick {
            return AdvanceDecision::Replay;
        }
        return AdvanceDecision::Conflict;
    }
    if let Some(expected) = expected_tick
        && expected != current_tick
    {
        return AdvanceDecision::Stale;
    }
    if until_tick < current_tick || until_tick > last_tick {
        return AdvanceDecision::OutOfRange;
    }
    if until_tick == current_tick {
        return AdvanceDecision::Noop;
    }
    AdvanceDecision::Advance
}

pub fn advance_receipt(
    request_id: Option<&str>,
    expected_tick: Option<i32>,
    from_tick: i32,
    until_tick: i32,
) -> Value {
    json!({
        "request_id": request_id,
        "expected_tick": expected_tick,
        "from_tick": from_tick,
        "until_tick": until_tick,
    })
}

/// Nearest-rank percentile on an ascending, non-empty slice.
fn nearest_rank(ordered: &[i64], percent: usize) -> i64 {
    let rank = (percent * ordered.len()).div_ceil(100).max(1);
    ordered[rank - 1]
}

pub fn timing_summary(durations: &[i64]) -> Value {
    let mut ordered = durations.to_vec();
    ordered.sort_unstable();
    if ordered.is_empty() {
        return json!({
            "count": 0,
            "total_us": 0,
            "median_us": null,
            "p95_us": null,
            "max_us": null,
        });
    }
    json!({
        "count": ordered.len(),
        "total_us": ordered.iter().sum::<i64>(),
        "median_us": nearest_rank(&ordered, 50),
        "p95_us": nearest_rank(&ordered, 95),
        "max_us": ordered[ordered.len() - 1],
    })
}

/// Deterministic record replacing a model reply for a human-owned resident.
pub fn awaiting_event(
    message_id: &str,
    tick: i32,
    responder: &str,
    asker: &str,
    subject_id: &str,
) -> Value {
    json!({
        "id": format!("await_{message_id}_{responder}"),
        "kind": "reply_awaiting",
        "tick": tick,
        "message_id": message_id,
        "responder": responder,
        "asker": asker,
        "subject_id": subject_id,
        "owner": "human",
        "outcome": "awaiting",
        "visible_to": [responder, asker],
    })
}

pub fn outcome_event(awaiting: &Value, tick: i32, answer_id: Option<&str>) -> Value {
    let text = |key: &str| awaiting[key].as_str().unwrap_or("").to_string();
    let (message_id, responder, asker) = (text("message_id"), text("responder"), text("asker"));
    json!({
        "id": format!("outcome_{message_id}_{responder}"),
        "kind": "reply_outcome",
        "tick": tick,
        "message_id": message_id,
        "responder": responder,
        "asker": asker,
        "subject_id": awaiting["subject_id"],
        "outcome": if answer_id.is_some() { "answered" } else { "unanswered" },
        "answer_id": answer_id,
        "visible_to": [responder, asker],
    })
}

pub type StoredAdvance = ((i32, Option<i32>), Value);

pub async fn load_advance_request(
    conn: &mut PgConnection,
    run_id: &str,
    request_id: &str,
) -> Result<Option<StoredAdvance>, StatusCode> {
    let row: Option<(i32, Option<i32>, Value)> = sqlx::query_as(
        "SELECT until_tick, expected_tick, response FROM run_advance_requests WHERE run_id=$1 AND request_id=$2",
    )
    .bind(run_id)
    .bind(request_id)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(row.map(|(until, expected, response)| ((until, expected), response)))
}

pub async fn store_advance_request(
    conn: &mut PgConnection,
    run_id: &str,
    request_id: &str,
    until_tick: i32,
    expected_tick: Option<i32>,
    from_tick: i32,
    response: &Value,
) -> Result<(), StatusCode> {
    // The run row is locked, so a concurrent duplicate waits and then replays.
    sqlx::query(
        "INSERT INTO run_advance_requests (run_id, request_id, until_tick, expected_tick, from_tick, response) VALUES ($1,$2,$3,$4,$5,$6)",
    )
    .bind(run_id)
    .bind(request_id)
    .bind(until_tick)
    .bind(expected_tick)
    .bind(from_tick)
    .bind(response.clone())
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

pub async fn record_tick_timing(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    duration_us: i64,
) -> Result<(), StatusCode> {
    sqlx::query(
        "INSERT INTO run_tick_timings (run_id, tick, engine, duration_us) VALUES ($1,$2,$3,$4) ON CONFLICT (run_id, tick) DO UPDATE SET engine=EXCLUDED.engine, duration_us=EXCLUDED.duration_us",
    )
    .bind(run_id)
    .bind(tick)
    .bind(ENGINE)
    .bind(duration_us.max(0))
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

pub async fn active_controller(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
) -> Result<Option<String>, StatusCode> {
    sqlx::query_scalar("SELECT controller FROM run_slots WHERE run_id=$1 AND agent_id=$2")
        .bind(run_id)
        .bind(agent_id)
        .fetch_optional(&mut *conn)
        .await
        .map_err(unavailable)
}

/// Resolve the previous tick's awaiting replies at this tick boundary. A reply
/// counts as answered when the responder sent a participant `say` command to
/// the asker during the awaiting tick (the earliest one by seq).
pub async fn reply_outcome_events(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
) -> Result<Vec<Value>, StatusCode> {
    let previous = tick - 1;
    if previous < 1 {
        return Ok(Vec::new());
    }
    let awaiting: Vec<Value> = sqlx::query_scalar(
        "SELECT payload FROM run_events WHERE run_id=$1 AND tick=$2 AND kind='reply_awaiting' ORDER BY seq",
    )
    .bind(run_id)
    .bind(previous)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let mut events = Vec::with_capacity(awaiting.len());
    for item in awaiting {
        let answer: Option<String> = sqlx::query_scalar(
            "SELECT event_id FROM run_events WHERE run_id=$1 AND tick=$2 AND kind='dialogue' AND payload->>'source'='participant' AND payload->>'speaker'=$3 AND payload->>'to'=$4 ORDER BY seq LIMIT 1",
        )
        .bind(run_id)
        .bind(previous)
        .bind(item["responder"].as_str().unwrap_or(""))
        .bind(item["asker"].as_str().unwrap_or(""))
        .fetch_optional(&mut *conn)
        .await
        .map_err(unavailable)?;
        events.push(outcome_event(&item, tick, answer.as_deref()));
    }
    Ok(events)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RunReadRequest {
    version: u8,
    run_id: String,
}

fn parse_read(run: &str, headers: &HeaderMap, body: &[u8]) -> Result<(), StatusCode> {
    check_headers(headers)?;
    let data: RunReadRequest =
        serde_json::from_slice(body).map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
    if data.version != 1 || !valid_id(&data.run_id) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    if data.run_id != run {
        return Err(StatusCode::CONFLICT);
    }
    Ok(())
}

type OwnershipRow = (
    String,
    Option<String>,
    Option<i32>,
    Option<String>,
    Option<String>,
    Option<String>,
);

/// `POST /runs/{run}/ownership`: per-resident owner derived from slots (human)
/// and model profiles (model); everyone else follows the deterministic policy.
pub async fn query_ownership(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    parse_read(&run, &headers, &body)?;
    let mut conn = db.acquire().await.map_err(unavailable)?;
    let run_row = get_run_row(&mut conn, &run)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    let rows: Vec<OwnershipRow> = sqlx::query_as(
        "SELECT a.agent_id, s.controller, s.claimed_tick, p.provider, p.model, p.mode FROM run_agents a LEFT JOIN run_slots s ON s.run_id=a.run_id AND s.agent_id=a.agent_id LEFT JOIN agent_model_profiles p ON p.run_id=a.run_id AND p.agent_id=a.agent_id WHERE a.run_id=$1 ORDER BY a.agent_id",
    )
    .bind(&run)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let (mut human, mut model, mut policy) = (0, 0, 0);
    let residents: Vec<Value> = rows
        .into_iter()
        .map(
            |(agent_id, controller, claimed_tick, provider, model_name, mode)| {
                let owner = if controller.is_some() {
                    human += 1;
                    "human"
                } else if provider.is_some() {
                    model += 1;
                    "model"
                } else {
                    policy += 1;
                    "policy"
                };
                json!({
                    "agent_id": agent_id,
                    "owner": owner,
                    "controller": controller,
                    "claimed_tick": claimed_tick,
                    "provider": provider,
                    "model": model_name,
                    "mode": mode,
                })
            },
        )
        .collect();
    Ok(Json(json!({
        "version": 1,
        "run_id": run,
        "tick": run_row.6,
        "residents": residents,
        "counts": {"human": human, "model": model, "policy": policy},
    })))
}

/// `POST /runs/{run}/timings`: wall-clock per-tick processing durations.
pub async fn query_timings(
    State(db): State<PgPool>,
    Path(run): Path<String>,
    headers: HeaderMap,
    body: axum::body::Bytes,
) -> Reply {
    parse_read(&run, &headers, &body)?;
    let mut conn = db.acquire().await.map_err(unavailable)?;
    get_run_row(&mut conn, &run)
        .await
        .map_err(unavailable)?
        .ok_or(StatusCode::NOT_FOUND)?;
    let rows: Vec<(i32, i64)> = sqlx::query_as(
        "SELECT tick, duration_us FROM run_tick_timings WHERE run_id=$1 ORDER BY tick",
    )
    .bind(&run)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let durations: Vec<i64> = rows.iter().map(|(_, duration)| *duration).collect();
    let ticks: Vec<Value> = rows
        .iter()
        .map(|(tick, duration)| json!({"tick": tick, "duration_us": duration}))
        .collect();
    Ok(Json(json!({
        "version": 1,
        "run_id": run,
        "engine": ENGINE,
        "unit": "us",
        "ticks": ticks,
        "summary": timing_summary(&durations),
    })))
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURE: &str = include_str!("../../../packages/fixtures/paired-validation.json");

    fn opt_i32(value: &Value) -> Option<i32> {
        value.as_i64().map(|number| number as i32)
    }

    #[test]
    fn advance_decisions_match_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        for case in fixture["advance"].as_array().expect("cases") {
            let stored = case["stored"]
                .as_array()
                .map(|pair| (opt_i32(&pair[0]).expect("until"), opt_i32(&pair[1])));
            let decision = advance_decision(
                stored,
                opt_i32(&case["until_tick"]).expect("until"),
                opt_i32(&case["expected_tick"]),
                opt_i32(&case["current_tick"]).expect("current"),
                opt_i32(&case["last_tick"]).expect("last"),
            );
            assert_eq!(decision.name(), case["decision"], "{}", case["name"]);
        }
    }

    #[test]
    fn timing_summaries_match_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        for case in fixture["timings"].as_array().expect("cases") {
            let durations: Vec<i64> = case["durations"]
                .as_array()
                .expect("durations")
                .iter()
                .map(|value| value.as_i64().expect("int"))
                .collect();
            assert_eq!(timing_summary(&durations), case["summary"]);
        }
    }

    #[test]
    fn awaiting_and_outcome_events_match_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        let spec = &fixture["awaiting"];
        let awaiting = awaiting_event(
            spec["message_id"].as_str().expect("id"),
            opt_i32(&spec["tick"]).expect("tick"),
            spec["responder"].as_str().expect("responder"),
            spec["asker"].as_str().expect("asker"),
            spec["subject_id"].as_str().expect("subject"),
        );
        assert_eq!(awaiting, spec["event"]);
        for case in fixture["outcomes"].as_array().expect("outcomes") {
            let event = outcome_event(
                &awaiting,
                opt_i32(&case["tick"]).expect("tick"),
                case["answer_id"].as_str(),
            );
            assert_eq!(event, case["event"]);
        }
    }
}
