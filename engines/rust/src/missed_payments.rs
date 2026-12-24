//! Missed automatic payments in scenarios that declare subsystems (Phase 16).
//!
//! Mirrors `engines/python/src/anga_python/missed_payments.py`. In a scenario
//! that declares at least one subsystem, an automatic `rent` or `wage` the
//! payer cannot afford becomes a `payment_missed` event instead of failing
//! the tick: nothing moves, no debt is created, and payer and payee perceive
//! the event and remember it. Scenarios without subsystems keep the 409.
//! See `docs/composition.md`.

use axum::http::StatusCode;
use serde_json::{Map, Value, json};
use sqlx::postgres::PgConnection;

use crate::{Scenario, event_str, event_tick, runtime_create_memory, unavailable};

pub const KIND: &str = "payment_missed";

pub fn declares_subsystems(scenario: &Scenario) -> bool {
    scenario
        .subsystems
        .as_ref()
        .and_then(Value::as_object)
        .is_some_and(|raw| !raw.is_empty())
}

/// Return the scheduled payment, or its `payment_missed` replacement.
pub async fn screen(
    conn: &mut PgConnection,
    run_id: &str,
    scenario: &Scenario,
    event: Value,
) -> Result<Value, StatusCode> {
    if !declares_subsystems(scenario) {
        return Ok(event);
    }
    let balance: Option<i32> =
        sqlx::query_scalar("SELECT balance FROM run_agents WHERE run_id=$1 AND agent_id=$2")
            .bind(run_id)
            .bind(event_str(&event, "from"))
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    let Some(balance) = balance else {
        return Ok(event);
    };
    let amount = event.get("amount").and_then(Value::as_i64).unwrap_or(0);
    if i64::from(balance) >= amount {
        return Ok(event);
    }
    let mut missed = Map::new();
    missed.insert(
        "id".into(),
        json!(format!("{}_missed", event_str(&event, "id"))),
    );
    missed.insert("kind".into(), json!(KIND));
    missed.insert("tick".into(), event["tick"].clone());
    missed.insert("payment".into(), event["kind"].clone());
    for key in ["property_id", "job_id"] {
        if let Some(value) = event.get(key) {
            missed.insert(key.into(), value.clone());
        }
    }
    missed.insert("from".into(), event["from"].clone());
    missed.insert("to".into(), event["to"].clone());
    missed.insert("amount".into(), json!(amount));
    missed.insert("available".into(), json!(balance));
    missed.insert("visible_to".into(), event["visible_to"].clone());
    Ok(Value::Object(missed))
}

fn memory_texts(event: &Value) -> (String, String) {
    let payer = event_str(event, "from");
    let payee = event_str(event, "to");
    let amount = event.get("amount").and_then(Value::as_i64).unwrap_or(0);
    let available = event.get("available").and_then(Value::as_i64).unwrap_or(0);
    let what = if event_str(event, "payment") == "rent" {
        format!(
            "{amount} units rent for {}",
            event_str(event, "property_id")
        )
    } else {
        format!("{amount} units of wages ({})", event_str(event, "job_id"))
    };
    (
        format!("I could not pay {payee} {what}; I had only {available}."),
        format!("{payer} could not pay me {what}."),
    )
}

/// Episodic memories for the payer and payee who perceived the event.
pub async fn remember(
    conn: &mut PgConnection,
    run_id: &str,
    event: &Value,
    visible: &[String],
) -> Result<(), StatusCode> {
    let (payer_text, payee_text) = memory_texts(event);
    let event_id = event_str(event, "id");
    let tick = event_tick(event);
    for (agent_id, text, importance, affect) in [
        (event_str(event, "from"), payer_text, 0.8, 0.4),
        (event_str(event, "to"), payee_text, 0.7, 0.3),
    ] {
        if !visible.contains(&agent_id) {
            continue;
        }
        runtime_create_memory(
            conn,
            run_id,
            &format!("{event_id}_{agent_id}"),
            &agent_id,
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
    Ok(())
}
