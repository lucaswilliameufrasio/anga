//! Residency: residents arrive in or depart from town.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/residency.py`.
//! `residency.arrive` activates a resident pre-declared with
//! `"active": false`; `residency.depart` deactivates one, optionally passing
//! their whole balance to an heir first.

use serde_json::{Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, get_str, object,
    only_keys,
};

pub struct Residency;

fn list(state: &Value, key: &str) -> SubsystemResult<Vec<Value>> {
    state
        .get(key)
        .and_then(Value::as_array)
        .cloned()
        .ok_or(SubsystemError)
}

impl Subsystem for Residency {
    fn name(&self) -> &'static str {
        "residency"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["arrive", "depart"]
    }

    fn validate_config(&self, config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        only_keys(object(config)?, &[])?;
        Ok(json!({}))
    }

    fn initial_state(&self, _config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        Ok(json!({"arrivals": [], "departures": []}))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        _config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        let agent = event.get("agent");
        if !info.known(agent) {
            return Err(SubsystemError);
        }
        match kind {
            "arrive" => Ok(()),
            "depart" => match event.get("heir") {
                None | Some(Value::Null) => Ok(()),
                heir if info.known(heir) && heir != agent => Ok(()),
                _ => Err(SubsystemError),
            },
            _ => Err(SubsystemError),
        }
    }

    fn apply_event(
        &self,
        state: &Value,
        _config: &Value,
        kind: &str,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let agent = get_str(event, "agent")?;
        let event_id = get_str(event, "id")?;
        let resident = ctx.agent(&agent).ok_or(SubsystemError)?;
        let mut arrivals = list(state, "arrivals")?;
        let mut departures = list(state, "departures")?;
        let mut effects: Vec<Value> = Vec::new();
        match kind {
            "arrive" => {
                if resident.active {
                    return Err(SubsystemError);
                }
                arrivals.push(json!({"agent": agent, "tick": ctx.tick}));
                let text = format!("I arrived in town on tick {}.", ctx.tick);
                effects.push(json!({"type": "activity", "agent": agent, "active": true}));
                // The resident was inactive when the event was perceived, so
                // the arrival memory needs its own perception.
                effects.push(json!({
                    "type": "perception",
                    "agent": agent,
                    "event_id": event_id,
                    "source": "direct",
                    "speaker": null,
                    "text": text,
                }));
                effects.push(json!({
                    "type": "memory",
                    "agent": agent,
                    "memory_id": format!("{event_id}_{agent}"),
                    "kind": "episodic",
                    "text": text,
                    "source": "direct",
                    "evidence": [event_id],
                    "importance": 700,
                    "affect": 400,
                    "pinned": false,
                }));
            }
            "depart" => {
                if !resident.active {
                    return Err(SubsystemError);
                }
                let heir = event.get("heir").and_then(Value::as_str);
                let mut amount = 0;
                if let Some(heir) = heir {
                    if !ctx.is_active(heir) {
                        return Err(SubsystemError);
                    }
                    amount = resident.balance;
                    if amount > 0 {
                        effects.push(json!({
                            "type": "transfer",
                            "from": agent,
                            "to": heir,
                            "amount": amount,
                        }));
                    }
                }
                departures.push(json!({
                    "agent": agent,
                    "tick": ctx.tick,
                    "heir": heir,
                    "amount": amount,
                }));
                effects.push(json!({"type": "activity", "agent": agent, "active": false}));
            }
            _ => return Err(SubsystemError),
        }
        Ok(Outcome {
            state: json!({"arrivals": arrivals, "departures": departures}),
            events: Vec::new(),
            effects,
        })
    }
}
