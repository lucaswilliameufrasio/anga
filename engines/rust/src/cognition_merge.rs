//! Deterministic same-tick composition of runtime cognition rows (Phase 16).
//!
//! Mirrors `engines/python/src/anga_python/cognition_merge.py`. When a second
//! belief (agent, subject, predicate), relationship (agent, target) or
//! emotion (agent) write arrives in the same tick, the runtime helpers call
//! this module instead of inserting a duplicate row:
//!
//! - emotion: start from the same-tick valence/arousal (no decay), usual trait
//!   modulation and clamping;
//! - relationship: deltas accumulate on the same-tick row (values clamped as
//!   usual, accumulated deltas clamped to `[-1, 1]`);
//! - belief: the later write replaces value, confidence and evidence;
//!   `settles_memory_id` keeps the earlier one unless the later write settles
//!   another memory.
//!
//! The row carries the latest contribution; superseded contributions go to
//! `cognition_merges` so provenance is kept. See `docs/subsystems.md`.

use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::postgres::PgConnection;

use crate::{appraisal_base, fetch_emotion_exact, fetch_traits, round6, unavailable};

type Status<T> = Result<T, StatusCode>;

#[allow(clippy::too_many_arguments)]
async fn record(
    conn: &mut PgConnection,
    run_id: &str,
    tick: i32,
    target: &str,
    agent_id: &str,
    subject_id: Option<&str>,
    predicate: Option<&str>,
    replaced: Value,
) -> Status<()> {
    let ordinal: i32 = sqlx::query_scalar(
        "SELECT COALESCE(MAX(ordinal), 0) + 1 FROM cognition_merges WHERE run_id=$1",
    )
    .bind(run_id)
    .fetch_one(&mut *conn)
    .await
    .map_err(unavailable)?;
    sqlx::query(
        "INSERT INTO cognition_merges (run_id, ordinal, tick, target, agent_id, subject_id, predicate, replaced) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
    )
    .bind(run_id)
    .bind(ordinal)
    .bind(tick)
    .bind(target)
    .bind(agent_id)
    .bind(subject_id)
    .bind(predicate)
    .bind(replaced)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
pub async fn belief(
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
) -> Status<bool> {
    let row: Option<(String, f64, String, Option<String>)> = sqlx::query_as(
        "SELECT value, confidence, evidence_memory_id, settles_memory_id FROM beliefs WHERE run_id=$1 AND agent_id=$2 AND subject_id=$3 AND predicate=$4 AND valid_from_tick=$5",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(subject_id)
    .bind(predicate)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    let Some((old_value, old_confidence, old_evidence, old_settles)) = row else {
        return Ok(false);
    };
    record(
        conn,
        run_id,
        tick,
        "belief",
        agent_id,
        Some(subject_id),
        Some(predicate),
        json!({
            "value": old_value,
            "confidence": old_confidence,
            "evidence_memory_id": old_evidence,
            "settles_memory_id": old_settles,
        }),
    )
    .await?;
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
    let settles = settles_memory_id.map(str::to_string).or(old_settles);
    sqlx::query(
        "UPDATE beliefs SET value=$1, confidence=$2, evidence_memory_id=$3, settles_memory_id=$4 WHERE run_id=$5 AND agent_id=$6 AND subject_id=$7 AND predicate=$8 AND valid_from_tick=$9",
    )
    .bind(value)
    .bind(confidence)
    .bind(evidence_memory_id)
    .bind(settles)
    .bind(run_id)
    .bind(agent_id)
    .bind(subject_id)
    .bind(predicate)
    .bind(tick)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(true)
}

type RelationshipRow = (f64, f64, f64, f64, f64, f64, String);

pub async fn relationship(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    target_id: &str,
    tick: i32,
    deltas: (f64, f64, f64),
    evidence_memory_id: &str,
) -> Status<bool> {
    let row: Option<RelationshipRow> = sqlx::query_as(
        "SELECT trust, affection, attraction, delta, affection_delta, attraction_delta, evidence_memory_id FROM relationships WHERE run_id=$1 AND agent_id=$2 AND target_id=$3 AND valid_from_tick=$4",
    )
    .bind(run_id)
    .bind(agent_id)
    .bind(target_id)
    .bind(tick)
    .fetch_optional(&mut *conn)
    .await
    .map_err(unavailable)?;
    let Some(row) = row else {
        return Ok(false);
    };
    record(
        conn,
        run_id,
        tick,
        "relationship",
        agent_id,
        Some(target_id),
        None,
        json!({
            "trust": row.0,
            "affection": row.1,
            "attraction": row.2,
            "delta": row.3,
            "affection_delta": row.4,
            "attraction_delta": row.5,
            "evidence_memory_id": row.6,
        }),
    )
    .await?;
    let (delta, affection_delta, attraction_delta) = deltas;
    let trust = round6((row.0 + delta).clamp(-1.0, 1.0));
    let affection = round6((row.1 + affection_delta).clamp(-1.0, 1.0));
    let attraction = round6((row.2 + attraction_delta).clamp(0.0, 1.0));
    let total = round6((row.3 + delta).clamp(-1.0, 1.0));
    let affection_total = round6((row.4 + affection_delta).clamp(-1.0, 1.0));
    let attraction_total = round6((row.5 + attraction_delta).clamp(-1.0, 1.0));
    sqlx::query(
        "UPDATE relationships SET trust=$1, affection=$2, attraction=$3, delta=$4, affection_delta=$5, attraction_delta=$6, evidence_memory_id=$7 WHERE run_id=$8 AND agent_id=$9 AND target_id=$10 AND valid_from_tick=$11",
    )
    .bind(trust)
    .bind(affection)
    .bind(attraction)
    .bind(total)
    .bind(affection_total)
    .bind(attraction_total)
    .bind(evidence_memory_id)
    .bind(run_id)
    .bind(agent_id)
    .bind(target_id)
    .bind(tick)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(true)
}

pub async fn emotion(
    conn: &mut PgConnection,
    run_id: &str,
    agent_id: &str,
    tick: i32,
    appraisal: &str,
    intensity: f64,
    source_memory_id: &str,
) -> Status<bool> {
    let Some(row) = fetch_emotion_exact(&mut *conn, run_id, agent_id, tick)
        .await
        .map_err(unavailable)?
    else {
        return Ok(false);
    };
    let (previous_valence, previous_arousal) = (row.5, row.6);
    record(
        conn,
        run_id,
        tick,
        "emotion",
        agent_id,
        None,
        None,
        json!({
            "appraisal": row.2,
            "intensity": row.3,
            "source_memory_id": row.4,
            "valence": previous_valence,
            "arousal": previous_arousal,
        }),
    )
    .await?;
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
        "UPDATE emotion_states SET appraisal=$1, intensity=$2, source_memory_id=$3, valence=$4, arousal=$5 WHERE run_id=$6 AND agent_id=$7 AND tick=$8",
    )
    .bind(appraisal)
    .bind(intensity)
    .bind(source_memory_id)
    .bind(valence)
    .bind(arousal)
    .bind(run_id)
    .bind(agent_id)
    .bind(tick)
    .execute(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(true)
}
