//! Test-only `probe` subsystem: returns scripted effects verbatim.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/probe.py`. It is not in
//! the registry; [`super::find`] resolves it only when the engine runs with
//! `ANGA_TEST_SUBSYSTEMS=1`, so integration checks can drive every generic
//! effect, same-tick composition and malformed outcomes through the runtime.

use serde_json::{Map, Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded, object,
};

pub struct Probe;

fn view(ctx: &Context) -> Value {
    json!({
        "tick": ctx.tick,
        "jobs": ctx.jobs,
        "properties": ctx.properties,
        "loans": ctx.loans,
        "balances": ctx
            .agents
            .iter()
            .map(|agent| json!({"agent_id": agent.agent_id, "balance": agent.balance}))
            .collect::<Vec<_>>(),
    })
}

fn entry_list(value: Option<&Value>, default_empty: bool) -> SubsystemResult<Vec<Value>> {
    match value {
        None if default_empty => Ok(Vec::new()),
        Some(Value::Array(items)) => Ok(items.clone()),
        _ => Err(SubsystemError),
    }
}

fn bump(state: &Value, key: &str) -> SubsystemResult<Map<String, Value>> {
    let mut next = object(state)?.clone();
    let count = next
        .get(key)
        .and_then(Value::as_i64)
        .ok_or(SubsystemError)?;
    next.insert(key.to_string(), json!(count + 1));
    Ok(next)
}

impl Subsystem for Probe {
    fn name(&self) -> &'static str {
        "probe"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["apply"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut steps = Vec::new();
        for item in entry_list(raw.get("steps"), true)? {
            let entry = object(&item)?;
            steps.push(json!({
                "tick": bounded(entry.get("tick"), None, 1, info.last_tick)?,
                "effects": entry_list(entry.get("effects"), true)?,
                "events": entry_list(entry.get("events"), true)?,
                "capture": entry.get("capture") == Some(&Value::Bool(true)),
            }));
        }
        Ok(json!({"steps": steps}))
    }

    fn initial_state(&self, _config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        Ok(json!({"applied": 0, "stepped": 0, "seen": null}))
    }

    fn validate_event(
        &self,
        _kind: &str,
        event: &Value,
        _config: &Value,
        _info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        entry_list(event.get("effects"), false)?;
        entry_list(event.get("events"), true)?;
        Ok(())
    }

    fn apply_event(
        &self,
        state: &Value,
        _config: &Value,
        _kind: &str,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        if event.get("fail") == Some(&Value::Bool(true)) {
            return Err(SubsystemError);
        }
        let mut next = bump(state, "applied")?;
        if event.get("capture") == Some(&Value::Bool(true)) {
            next.insert("seen".to_string(), view(ctx));
        }
        let next_state = match event.get("state") {
            Some(raw) => raw.clone(),
            None => Value::Object(next),
        };
        Ok(Outcome {
            state: next_state,
            events: entry_list(event.get("events"), true)?,
            effects: entry_list(event.get("effects"), false)?,
        })
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let entries: Vec<&Value> = config["steps"]
            .as_array()
            .ok_or(SubsystemError)?
            .iter()
            .filter(|item| item["tick"].as_i64() == Some(ctx.tick))
            .collect();
        if entries.is_empty() {
            return Ok(Outcome::unchanged(state.clone()));
        }
        let mut next = bump(state, "stepped")?;
        let mut events = Vec::new();
        let mut effects = Vec::new();
        for item in entries {
            events.extend(entry_list(item.get("events"), true)?);
            effects.extend(entry_list(item.get("effects"), true)?);
            if item["capture"] == Value::Bool(true) {
                next.insert("seen".to_string(), view(ctx));
            }
        }
        Ok(Outcome {
            state: Value::Object(next),
            events,
            effects,
        })
    }
}
