//! Society view and economic effects for subsystems (Phase 16).
//!
//! Mirrors `engines/python/src/anga_python/society_effects.py`:
//! read-only jobs, properties and open loans for [`Context`]; effects
//! `transfer` (optionally `up_to` with a report event), `property_owner`,
//! `property_tenant` and `loan_close`; and persistence of `loan_closures` and
//! `cognition_merges` in snapshots and forks (keys present only when rows
//! exist). A loan is the scripted `lend` event (loan ID = event ID), open
//! while no `repay` for it was recorded and no subsystem closed it.
//!
//! [`Context`]: crate::subsystems::Context

use std::collections::HashSet;

use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::postgres::PgConnection;

use crate::subsystem_runtime::{need, need_agent, need_id, need_int, only};
use crate::subsystems;
use crate::unavailable;

type Status<T> = Result<T, StatusCode>;

pub const EFFECTS: [&str; 4] = [
    "transfer",
    "property_owner",
    "property_tenant",
    "loan_close",
];
const LOAN_STATUSES: [&str; 2] = ["cancelled", "settled"];
const MAX_AMOUNT: i64 = 1_000_000_000;

const fn broken() -> StatusCode {
    StatusCode::SERVICE_UNAVAILABLE
}

/// Jobs, properties and open loans as JSON arrays sorted by ID.
#[derive(Clone, Debug, Default)]
pub struct SocietyView {
    pub jobs: Vec<Value>,
    pub properties: Vec<Value>,
    pub loans: Vec<Value>,
}

type JobRow = (String, String, String, i32, i32, i32, Option<i32>, String);
type PropertyRow = (String, String, String, Option<String>, i32, i32, i32);
type LoanRow = (
    String,
    Option<String>,
    Option<String>,
    Option<i64>,
    Option<i64>,
    i32,
    Option<bool>,
);

pub async fn society_view(conn: &mut PgConnection, run_id: &str) -> Status<SocietyView> {
    let jobs: Vec<JobRow> = sqlx::query_as(
        "SELECT job_id, employer_id, employee_id, wage, pay_every, started_tick, ended_tick, status FROM run_jobs WHERE run_id=$1 ORDER BY job_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let properties: Vec<PropertyRow> = sqlx::query_as(
        "SELECT property_id, title, owner_id, tenant_id, rent, rent_every, rent_started_tick FROM run_properties WHERE run_id=$1 ORDER BY property_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    let loans: Vec<LoanRow> = sqlx::query_as(
        "SELECT e.event_id, e.payload->>'from', e.payload->>'to', (e.payload->>'amount')::bigint, (e.payload->>'due_tick')::bigint, e.tick, EXISTS (SELECT 1 FROM run_events AS o WHERE o.run_id=e.run_id AND o.kind='overdue' AND o.payload->>'loan_id'=e.event_id) FROM run_events AS e WHERE e.run_id=$1 AND e.kind='lend' AND NOT EXISTS (SELECT 1 FROM run_events AS r WHERE r.run_id=e.run_id AND r.kind='repay' AND r.payload->>'loan_id'=e.event_id) AND NOT EXISTS (SELECT 1 FROM run_loan_closures AS c WHERE c.run_id=e.run_id AND c.loan_id=e.event_id) ORDER BY e.event_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await
    .map_err(unavailable)?;
    Ok(SocietyView {
        jobs: jobs
            .into_iter()
            .map(|row| {
                json!({
                    "job_id": row.0,
                    "employer_id": row.1,
                    "employee_id": row.2,
                    "wage": row.3,
                    "pay_every": row.4,
                    "started_tick": row.5,
                    "ended_tick": row.6,
                    "status": row.7,
                })
            })
            .collect(),
        properties: properties
            .into_iter()
            .map(|row| {
                json!({
                    "property_id": row.0,
                    "title": row.1,
                    "owner_id": row.2,
                    "tenant_id": row.3,
                    "rent": row.4,
                    "rent_every": row.5,
                    "rent_started_tick": row.6,
                })
            })
            .collect(),
        loans: loans
            .into_iter()
            .map(|row| {
                Ok(json!({
                    "loan_id": row.0,
                    "lender_id": row.1,
                    "borrower_id": row.2,
                    "amount": row.3.ok_or_else(broken)?,
                    "due_tick": row.4.ok_or_else(broken)?,
                    "lent_tick": row.5,
                    "overdue": row.6.unwrap_or(false),
                }))
            })
            .collect::<Status<Vec<_>>>()?,
    })
}

pub async fn loan_closed(conn: &mut PgConnection, run_id: &str, loan_id: &str) -> Status<bool> {
    let row: Option<i32> =
        sqlx::query_scalar("SELECT 1 FROM run_loan_closures WHERE run_id=$1 AND loan_id=$2")
            .bind(run_id)
            .bind(loan_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
    Ok(row.is_some())
}

// Effects ---------------------------------------------------------------------

pub async fn apply(
    conn: &mut PgConnection,
    run_id: &str,
    name: &str,
    tick: i32,
    agent_ids: &HashSet<String>,
    effect: &Value,
) -> Status<()> {
    let kind = effect.get("type").and_then(Value::as_str).unwrap_or("");
    match kind {
        "transfer" => {
            only(
                effect,
                &["type", "from", "to", "amount"],
                &["up_to", "event_id"],
            )?;
            let sender = need_agent(effect, "from", agent_ids)?;
            let receiver = need_agent(effect, "to", agent_ids)?;
            let amount = need_int(effect, "amount", 1, MAX_AMOUNT)?;
            let up_to = match effect.get("up_to") {
                None => false,
                Some(value) => value.as_bool().ok_or_else(broken)?,
            };
            let event_id = match effect.get("event_id") {
                None | Some(Value::Null) => None,
                Some(_) => Some(need_id(effect, "event_id")?),
            };
            if sender == receiver {
                return Err(broken());
            }
            let mut moved = amount;
            if up_to {
                let balance: Option<i32> = sqlx::query_scalar(
                    "SELECT balance FROM run_agents WHERE run_id=$1 AND agent_id=$2",
                )
                .bind(run_id)
                .bind(sender)
                .fetch_optional(&mut *conn)
                .await
                .map_err(unavailable)?;
                moved = amount.min(i64::from(balance.unwrap_or(0))).max(0);
            }
            if moved > 0 {
                crate::transfer_balance(conn, run_id, sender, receiver, moved as i32).await?;
            }
            if let Some(event_id) = event_id {
                let clash: Option<i32> =
                    sqlx::query_scalar("SELECT 1 FROM run_events WHERE run_id=$1 AND event_id=$2")
                        .bind(run_id)
                        .bind(event_id)
                        .fetch_optional(&mut *conn)
                        .await
                        .map_err(unavailable)?;
                if clash.is_some() {
                    return Err(StatusCode::CONFLICT);
                }
                let report = json!({
                    "id": event_id,
                    "tick": tick,
                    "kind": format!("{name}.transfer"),
                    "from": sender,
                    "to": receiver,
                    "requested": amount,
                    "amount": moved,
                });
                crate::record_derived_event(conn, run_id, tick, &report).await?;
            }
        }
        "property_owner" => {
            only(effect, &["type", "property_id", "owner"], &[])?;
            let property_id = need_id(effect, "property_id")?;
            let owner = need_agent(effect, "owner", agent_ids)?;
            let current: Option<String> = sqlx::query_scalar(
                "SELECT owner_id FROM run_properties WHERE run_id=$1 AND property_id=$2",
            )
            .bind(run_id)
            .bind(property_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            let current = current.ok_or(StatusCode::CONFLICT)?;
            if current == owner {
                return Ok(());
            }
            sqlx::query(
                "UPDATE run_properties SET owner_id=$1, tenant_id=CASE WHEN tenant_id=$1 THEN NULL ELSE tenant_id END WHERE run_id=$2 AND property_id=$3",
            )
            .bind(owner)
            .bind(run_id)
            .bind(property_id)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
        "property_tenant" => {
            only(effect, &["type", "property_id", "tenant"], &[])?;
            let property_id = need_id(effect, "property_id")?;
            let tenant = match need(effect, "tenant")? {
                Value::Null => None,
                _ => Some(need_agent(effect, "tenant", agent_ids)?),
            };
            let row: Option<(String, Option<String>)> = sqlx::query_as(
                "SELECT owner_id, tenant_id FROM run_properties WHERE run_id=$1 AND property_id=$2",
            )
            .bind(run_id)
            .bind(property_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            let (owner, current) = row.ok_or(StatusCode::CONFLICT)?;
            if tenant == Some(owner.as_str()) {
                return Err(StatusCode::CONFLICT);
            }
            if current.as_deref() == tenant {
                return Ok(());
            }
            match tenant {
                None => {
                    sqlx::query(
                        "UPDATE run_properties SET tenant_id=NULL WHERE run_id=$1 AND property_id=$2",
                    )
                    .bind(run_id)
                    .bind(property_id)
                    .execute(&mut *conn)
                    .await
                    .map_err(unavailable)?;
                }
                Some(tenant) => {
                    sqlx::query(
                        "UPDATE run_properties SET tenant_id=$1, rent_started_tick=$2 WHERE run_id=$3 AND property_id=$4",
                    )
                    .bind(tenant)
                    .bind(tick)
                    .bind(run_id)
                    .bind(property_id)
                    .execute(&mut *conn)
                    .await
                    .map_err(unavailable)?;
                }
            }
        }
        "loan_close" => {
            only(effect, &["type", "loan_id", "status"], &[])?;
            let loan_id = need_id(effect, "loan_id")?;
            let status = need(effect, "status")?.as_str().unwrap_or("");
            if !LOAN_STATUSES.contains(&status) {
                return Err(broken());
            }
            let lent: Option<i32> = sqlx::query_scalar(
                "SELECT 1 FROM run_events WHERE run_id=$1 AND kind='lend' AND event_id=$2",
            )
            .bind(run_id)
            .bind(loan_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            if lent.is_none() {
                return Err(StatusCode::CONFLICT);
            }
            let closed: Option<i32> = sqlx::query_scalar(
                "SELECT 1 FROM run_events WHERE run_id=$1 AND kind='repay' AND payload->>'loan_id'=$2 UNION ALL SELECT 1 FROM run_loan_closures WHERE run_id=$1 AND loan_id=$2",
            )
            .bind(run_id)
            .bind(loan_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(unavailable)?;
            if closed.is_some() {
                return Ok(());
            }
            sqlx::query(
                "INSERT INTO run_loan_closures (run_id, loan_id, status, tick, subsystem) VALUES ($1,$2,$3,$4,$5)",
            )
            .bind(run_id)
            .bind(loan_id)
            .bind(status)
            .bind(tick)
            .bind(name)
            .execute(&mut *conn)
            .await
            .map_err(unavailable)?;
        }
        _ => return Err(broken()),
    }
    Ok(())
}

// Snapshots and forks -----------------------------------------------------------

type MergeRow = (
    i32,
    i32,
    String,
    String,
    Option<String>,
    Option<String>,
    Value,
);

pub async fn extend_snapshot(
    conn: &mut PgConnection,
    run_id: &str,
    snapshot: &mut Value,
) -> Result<(), sqlx::Error> {
    let closures: Vec<(String, String, i32, String)> = sqlx::query_as(
        "SELECT loan_id, status, tick, subsystem FROM run_loan_closures WHERE run_id=$1 ORDER BY loan_id",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    if !closures.is_empty() {
        snapshot["loan_closures"] = Value::Array(
            closures
                .into_iter()
                .map(|row| {
                    json!({"loan_id": row.0, "status": row.1, "tick": row.2, "subsystem": row.3})
                })
                .collect(),
        );
    }
    let merges: Vec<MergeRow> = sqlx::query_as(
        "SELECT ordinal, tick, target, agent_id, subject_id, predicate, replaced FROM cognition_merges WHERE run_id=$1 ORDER BY ordinal",
    )
    .bind(run_id)
    .fetch_all(&mut *conn)
    .await?;
    if !merges.is_empty() {
        snapshot["cognition_merges"] = Value::Array(
            merges
                .into_iter()
                .map(|row| {
                    json!({
                        "ordinal": row.0,
                        "tick": row.1,
                        "target": row.2,
                        "agent_id": row.3,
                        "subject_id": row.4,
                        "predicate": row.5,
                        "replaced": row.6,
                    })
                })
                .collect(),
        );
    }
    Ok(())
}

fn text_of<'a>(item: &'a Value, key: &str) -> Status<&'a str> {
    item.get(key)
        .and_then(Value::as_str)
        .filter(|value| subsystems::valid_id(value))
        .ok_or_else(broken)
}

fn int_of(item: &Value, key: &str) -> Status<i32> {
    item.get(key)
        .and_then(Value::as_i64)
        .and_then(|value| i32::try_from(value).ok())
        .ok_or_else(broken)
}

pub async fn restore_fork(conn: &mut PgConnection, fork_id: &str, snapshot: &Value) -> Status<()> {
    for item in snapshot
        .get("loan_closures")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        sqlx::query(
            "INSERT INTO run_loan_closures (run_id, loan_id, status, tick, subsystem) VALUES ($1,$2,$3,$4,$5)",
        )
        .bind(fork_id)
        .bind(text_of(item, "loan_id")?)
        .bind(text_of(item, "status")?)
        .bind(int_of(item, "tick")?)
        .bind(text_of(item, "subsystem")?)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    for item in snapshot
        .get("cognition_merges")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        sqlx::query(
            "INSERT INTO cognition_merges (run_id, ordinal, tick, target, agent_id, subject_id, predicate, replaced) VALUES ($1,$2,$3,$4,$5,$6,$7,$8)",
        )
        .bind(fork_id)
        .bind(int_of(item, "ordinal")?)
        .bind(int_of(item, "tick")?)
        .bind(text_of(item, "target")?)
        .bind(text_of(item, "agent_id")?)
        .bind(item.get("subject_id").and_then(Value::as_str))
        .bind(item.get("predicate").and_then(Value::as_str))
        .bind(item.get("replaced").cloned().ok_or_else(broken)?)
        .execute(&mut *conn)
        .await
        .map_err(unavailable)?;
    }
    Ok(())
}
