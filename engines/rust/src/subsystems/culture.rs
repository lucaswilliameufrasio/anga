//! Culture: invented faiths, traditions and gatherings with adoption by contact.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/culture.py` line by
//! line. Residents have an optional faith with a devotion, a tolerance and an
//! exposure per foreign faith. Gatherings renew members, expose tolerant
//! guests (who adopt the faith once exposure reaches `adopt_at` plus their own
//! devotion) and unsettle intolerant ones; contact raises tolerance. Idle
//! devotion fades and a resident at zero lapses. See `docs/society-culture.md`.

use std::collections::BTreeSet;

use serde_json::{Map, Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, valid_id,
};

const DEFAULTS: [(&str, i64, i64, i64); 9] = [
    ("base_tolerance", 500, 0, 1000),
    ("open_at", 500, 0, 1000),
    ("reinforce", 80, 0, 1000),
    ("exposure_gain", 200, 0, 1000),
    ("adopt_at", 400, 1, 10_000),
    ("initial_devotion", 300, 1, 1000),
    ("tolerance_gain", 50, 0, 1000),
    ("fade_every", 8, 1, 10_000),
    ("fade_amount", 30, 0, 1000),
];
const MAX_FAITHS: usize = 8;
const MAX_TRADITIONS: usize = 16;
const MAX_ITEMS: usize = 1024;
const MAX_ATTENDEES: usize = 16;
const NO_FAITH: &str = "none";

pub struct Culture;

fn short_id(value: Option<&Value>) -> bool {
    value
        .and_then(Value::as_str)
        .is_some_and(|text| valid_id(text) && text.len() <= 64)
}

fn text_of<'a>(value: &'a Value, key: &str) -> &'a str {
    value.get(key).and_then(Value::as_str).unwrap_or("")
}

fn int_of(value: &Value, key: &str) -> i64 {
    value.get(key).and_then(Value::as_i64).unwrap_or(0)
}

fn setting(config: &Value, key: &str) -> SubsystemResult<i64> {
    get_i64(config, key)
}

fn entries(raw: Option<&Value>, maximum: usize, required: bool) -> SubsystemResult<Vec<Value>> {
    match raw {
        None if !required => Ok(Vec::new()),
        Some(Value::Array(items)) if items.len() <= maximum => {
            for item in items {
                object(item)?;
            }
            Ok(items.clone())
        }
        _ => Err(SubsystemError),
    }
}

fn resident_index(state: &Value, agent: &str) -> SubsystemResult<usize> {
    state
        .get("residents")
        .and_then(Value::as_array)
        .and_then(|items| items.iter().position(|item| text_of(item, "agent") == agent))
        .ok_or(SubsystemError)
}

fn exposure(record: &Value, faith: &str) -> i64 {
    record
        .get("exposure")
        .and_then(Value::as_array)
        .and_then(|items| items.iter().find(|item| text_of(item, "faith") == faith))
        .map_or(0, |item| int_of(item, "value"))
}

fn set_exposure(record: &mut Value, faith: &str, value: i64) {
    let mut items: Vec<Value> = record
        .get("exposure")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
        .into_iter()
        .filter(|item| text_of(item, "faith") != faith)
        .collect();
    if value > 0 {
        items.push(json!({"faith": faith, "value": value}));
        items.sort_by(|a, b| text_of(a, "faith").cmp(text_of(b, "faith")));
    }
    record["exposure"] = Value::Array(items);
}

fn memory(
    memory_id: String,
    agent: &str,
    kind: &str,
    text: String,
    event_id: &str,
    importance: i64,
    affect: i64,
) -> Value {
    json!({
        "type": "memory",
        "agent": agent,
        "memory_id": memory_id,
        "kind": kind,
        "text": text,
        "source": "direct",
        "evidence": [event_id],
        "importance": importance,
        "affect": affect,
        "pinned": false,
    })
}

fn relationship(agent: &str, target: &str, trust: i64, affection: i64, evidence: &str) -> Value {
    json!({
        "type": "relationship",
        "agent": agent,
        "target": target,
        "trust": trust,
        "affection": affection,
        "attraction": 0,
        "evidence_memory_id": evidence,
    })
}

fn faith_belief(agent: &str, faith: &str, evidence: &str) -> Value {
    json!({
        "type": "belief",
        "agent": agent,
        "subject": agent,
        "predicate": "faith",
        "value": faith,
        "confidence": 1000,
        "evidence_memory_id": evidence,
    })
}

fn tradition_faith(config: &Value, tradition: Option<&Value>) -> Option<String> {
    let tradition = tradition?.as_str()?;
    config
        .get("traditions")
        .and_then(Value::as_array)?
        .iter()
        .find(|item| text_of(item, "id") == tradition)
        .map(|item| text_of(item, "faith").to_string())
}

impl Subsystem for Culture {
    fn name(&self) -> &'static str {
        "culture"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["gathering"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["faiths", "traditions", "members", "tolerance"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let faiths_raw = raw
            .get("faiths")
            .and_then(Value::as_array)
            .filter(|items| !items.is_empty() && items.len() <= MAX_FAITHS)
            .ok_or(SubsystemError)?;
        let mut faiths: Vec<String> = Vec::new();
        for faith in faiths_raw {
            if !short_id(Some(faith)) {
                return Err(SubsystemError);
            }
            let faith = faith.as_str().ok_or(SubsystemError)?.to_string();
            if faith == NO_FAITH || faiths.contains(&faith) {
                return Err(SubsystemError);
            }
            faiths.push(faith);
        }
        let is_faith = |value: Option<&Value>| {
            value
                .and_then(Value::as_str)
                .is_some_and(|faith| faiths.iter().any(|known| known == faith))
        };
        let traditions_raw = entries(raw.get("traditions"), MAX_TRADITIONS, true)?;
        if traditions_raw.is_empty() {
            return Err(SubsystemError);
        }
        let mut traditions: Vec<Value> = Vec::new();
        for item in &traditions_raw {
            only_keys(object(item)?, &["id", "faith"])?;
            if !short_id(item.get("id")) || !is_faith(item.get("faith")) {
                return Err(SubsystemError);
            }
            let id = get_str(item, "id")?;
            if traditions.iter().any(|t| text_of(t, "id") == id) {
                return Err(SubsystemError);
            }
            traditions.push(json!({"id": id, "faith": item["faith"]}));
        }
        let mut members: Vec<Value> = Vec::new();
        for item in &entries(raw.get("members"), MAX_ITEMS, false)? {
            let entry = object(item)?;
            only_keys(entry, &["agent", "faith", "devotion"])?;
            if !info.known(entry.get("agent")) || !is_faith(entry.get("faith")) {
                return Err(SubsystemError);
            }
            let agent = get_str(item, "agent")?;
            if members.iter().any(|m| text_of(m, "agent") == agent) {
                return Err(SubsystemError);
            }
            let devotion = bounded(entry.get("devotion"), None, 1, 1000)?;
            members.push(json!({"agent": agent, "faith": item["faith"], "devotion": devotion}));
        }
        let mut tolerance: Vec<Value> = Vec::new();
        for item in &entries(raw.get("tolerance"), MAX_ITEMS, false)? {
            let entry = object(item)?;
            only_keys(entry, &["agent", "value"])?;
            if !info.known(entry.get("agent")) {
                return Err(SubsystemError);
            }
            let agent = get_str(item, "agent")?;
            if tolerance.iter().any(|t| text_of(t, "agent") == agent) {
                return Err(SubsystemError);
            }
            let value = bounded(entry.get("value"), None, 0, 1000)?;
            tolerance.push(json!({"agent": agent, "value": value}));
        }
        faiths.sort();
        traditions.sort_by(|a, b| text_of(a, "id").cmp(text_of(b, "id")));
        members.sort_by(|a, b| text_of(a, "agent").cmp(text_of(b, "agent")));
        tolerance.sort_by(|a, b| text_of(a, "agent").cmp(text_of(b, "agent")));
        let mut normalized = Map::new();
        normalized.insert("faiths".into(), json!(faiths));
        normalized.insert("traditions".into(), Value::Array(traditions));
        normalized.insert("members".into(), Value::Array(members));
        normalized.insert("tolerance".into(), Value::Array(tolerance));
        for (key, default, min, max) in DEFAULTS {
            normalized.insert(key.into(), json!(bounded(raw.get(key), Some(default), min, max)?));
        }
        Ok(Value::Object(normalized))
    }

    fn initial_state(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let base = setting(config, "base_tolerance")?;
        let members = config
            .get("members")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?;
        let tolerance = config
            .get("tolerance")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?;
        let mut agents = info.agents.clone();
        agents.sort();
        let residents: Vec<Value> = agents
            .iter()
            .map(|agent| {
                let member = members.iter().find(|item| text_of(item, "agent") == agent);
                let value = tolerance
                    .iter()
                    .find(|item| text_of(item, "agent") == agent)
                    .map_or(base, |item| int_of(item, "value"));
                json!({
                    "agent": agent,
                    "faith": member.map_or(Value::Null, |item| item["faith"].clone()),
                    "devotion": member.map_or(0, |item| int_of(item, "devotion")),
                    "tolerance": value,
                    "last_tick": 0,
                    "exposure": [],
                })
            })
            .collect();
        Ok(json!({"residents": residents, "gatherings": 0, "adoptions": [], "lapses": []}))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        if kind != "gathering" {
            return Err(SubsystemError);
        }
        let host = event.get("host").cloned().unwrap_or(Value::Null);
        if !info.known(Some(&host)) {
            return Err(SubsystemError);
        }
        if tradition_faith(config, event.get("tradition")).is_none() {
            return Err(SubsystemError);
        }
        let attendees = event
            .get("attendees")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?;
        if attendees.is_empty() || attendees.len() > MAX_ATTENDEES {
            return Err(SubsystemError);
        }
        let mut seen = BTreeSet::new();
        for item in attendees {
            if !info.known(Some(item)) || item == &host || !seen.insert(item.to_string()) {
                return Err(SubsystemError);
            }
        }
        if let Some(Value::Array(visible)) = event.get("visible_to")
            && (!visible.contains(&host) || attendees.iter().any(|item| !visible.contains(item)))
        {
            return Err(SubsystemError);
        }
        Ok(())
    }

    fn apply_event(
        &self,
        state: &Value,
        config: &Value,
        kind: &str,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        if kind != "gathering" {
            return Err(SubsystemError);
        }
        let mut next = state.clone();
        let event_id = get_str(event, "id")?;
        let host = get_str(event, "host")?;
        let tradition = get_str(event, "tradition")?;
        let faith = tradition_faith(config, event.get("tradition")).ok_or(SubsystemError)?;
        let visible = event.get("visible_to").and_then(Value::as_array);
        let mut attending: Vec<String> = event
            .get("attendees")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .filter(|item| {
                item.as_str().is_some_and(|id| ctx.is_active(id))
                    && visible.is_none_or(|list| list.contains(item))
            })
            .map(|item| item.as_str().unwrap_or_default().to_string())
            .collect();
        attending.sort();
        let host_index = resident_index(&next, &host)?;
        let mut visible_to = attending.clone();
        visible_to.push(host.clone());
        visible_to.sort();
        visible_to.dedup();
        let mut derived = json!({
            "id": format!("{event_id}_attendance"),
            "kind": "culture.attendance",
            "tick": ctx.tick,
            "gathering": event_id,
            "tradition": tradition,
            "faith": faith,
            "host": host,
            "cancelled": true,
            "outcomes": [],
            "visible_to": visible_to,
        });
        let host_faith = next["residents"][host_index]["faith"].as_str().map(str::to_string);
        if !ctx.is_active(&host) || host_faith.as_deref() != Some(faith.as_str()) {
            return Ok(Outcome {
                state: next,
                events: vec![derived],
                effects: Vec::new(),
            });
        }
        let reinforce = setting(config, "reinforce")?;
        let open_at = setting(config, "open_at")?;
        let tolerance_gain = setting(config, "tolerance_gain")?;
        let exposure_gain = setting(config, "exposure_gain")?;
        let adopt_at = setting(config, "adopt_at")?;
        let initial_devotion = setting(config, "initial_devotion")?;
        let host_devotion = int_of(&next["residents"][host_index], "devotion");
        next["residents"][host_index]["devotion"] = json!((host_devotion + reinforce).min(1000));
        next["residents"][host_index]["last_tick"] = json!(ctx.tick);
        next["gatherings"] = json!(get_i64(&next, "gatherings")? + 1);
        let company = if attending.is_empty() {
            " alone.".to_string()
        } else {
            format!(" with {}.", attending.join(", "))
        };
        let mut effects = vec![memory(
            format!("{event_id}_{host}"),
            &host,
            "episodic",
            format!("I hosted the {tradition} of the {faith}{company}"),
            &event_id,
            500,
            300,
        )];
        let mut outcomes: Vec<Value> = Vec::new();
        for agent in &attending {
            let index = resident_index(&next, agent)?;
            let memory_id = format!("{event_id}_{agent}");
            let mut record = next["residents"][index].clone();
            let outcome;
            if record["faith"].as_str() == Some(faith.as_str()) {
                record["devotion"] = json!((int_of(&record, "devotion") + reinforce).min(1000));
                record["last_tick"] = json!(ctx.tick);
                outcome = "renewed";
                effects.push(memory(
                    memory_id.clone(),
                    agent,
                    "episodic",
                    format!("I joined the {tradition} of the {faith} with {host}."),
                    &event_id,
                    500,
                    300,
                ));
                effects.push(relationship(agent, &host, 20, 40, &memory_id));
            } else if int_of(&record, "tolerance") >= open_at {
                record["tolerance"] = json!((int_of(&record, "tolerance") + tolerance_gain).min(1000));
                let previous = record["faith"].as_str().map(str::to_string);
                let gained = exposure(&record, &faith)
                    + (exposure_gain * host_devotion).div_euclid(1000);
                let needed = adopt_at
                    + if previous.is_some() {
                        int_of(&record, "devotion")
                    } else {
                        0
                    };
                if gained >= needed {
                    record["faith"] = json!(faith);
                    record["devotion"] = json!(initial_devotion);
                    record["last_tick"] = json!(ctx.tick);
                    set_exposure(&mut record, &faith, 0);
                    next["adoptions"]
                        .as_array_mut()
                        .ok_or(SubsystemError)?
                        .push(json!({
                            "agent": agent,
                            "faith": faith,
                            "previous": previous,
                            "tick": ctx.tick,
                        }));
                    outcome = if previous.is_none() { "adopted" } else { "converted" };
                    let leaving = match &previous {
                        Some(previous) => format!(", leaving the {previous}."),
                        None => ".".to_string(),
                    };
                    effects.push(memory(
                        memory_id.clone(),
                        agent,
                        "reflective",
                        format!("After the {tradition} I took up the {faith}{leaving}"),
                        &event_id,
                        800,
                        500,
                    ));
                    effects.push(faith_belief(agent, &faith, &memory_id));
                    effects.push(relationship(agent, &host, 30, 50, &memory_id));
                } else {
                    set_exposure(&mut record, &faith, gained);
                    outcome = "welcomed";
                    effects.push(memory(
                        memory_id.clone(),
                        agent,
                        "episodic",
                        format!("{host} welcomed me to the {tradition} of the {faith}."),
                        &event_id,
                        400,
                        300,
                    ));
                    effects.push(relationship(agent, &host, 10, 30, &memory_id));
                }
            } else {
                record["tolerance"] =
                    json!((int_of(&record, "tolerance") + tolerance_gain.div_euclid(2)).min(1000));
                outcome = "uneasy";
                effects.push(memory(
                    memory_id.clone(),
                    agent,
                    "episodic",
                    format!("I felt out of place at the {tradition} of the {faith}."),
                    &event_id,
                    400,
                    500,
                ));
                effects.push(relationship(agent, &host, -10, -30, &memory_id));
                effects.push(json!({
                    "type": "emotion",
                    "agent": agent,
                    "appraisal": "insult",
                    "intensity": 200,
                    "source_memory_id": memory_id,
                }));
            }
            outcomes.push(json!({
                "agent": agent,
                "outcome": outcome,
                "faith": record["faith"],
                "devotion": int_of(&record, "devotion"),
                "tolerance": int_of(&record, "tolerance"),
            }));
            next["residents"][index] = record;
        }
        derived["cancelled"] = json!(false);
        derived["outcomes"] = Value::Array(outcomes);
        Ok(Outcome {
            state: next,
            events: vec![derived],
            effects,
        })
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = state.clone();
        let amount = setting(config, "fade_amount")?;
        let every = setting(config, "fade_every")?;
        if amount <= 0 {
            return Ok(Outcome::unchanged(next));
        }
        let mut changes: Vec<Value> = Vec::new();
        let mut lapsed: Vec<(String, String)> = Vec::new();
        let mut lapses: Vec<Value> = Vec::new();
        for record in next["residents"]
            .as_array_mut()
            .ok_or(SubsystemError)?
            .iter_mut()
        {
            let agent = text_of(record, "agent").to_string();
            let Some(faith) = record["faith"].as_str().map(str::to_string) else {
                continue;
            };
            if int_of(record, "devotion") <= 0 || !ctx.is_active(&agent) {
                continue;
            }
            let idle = ctx.tick - int_of(record, "last_tick");
            if idle <= 0 || idle % every != 0 {
                continue;
            }
            let before = int_of(record, "devotion");
            let after = (before - amount).max(0);
            record["devotion"] = json!(after);
            changes.push(json!({"agent": agent, "faith": faith, "before": before, "after": after}));
            if after == 0 {
                record["faith"] = Value::Null;
                lapses.push(json!({"agent": agent, "faith": faith, "tick": ctx.tick}));
                lapsed.push((agent, faith));
            }
        }
        next["lapses"]
            .as_array_mut()
            .ok_or(SubsystemError)?
            .extend(lapses);
        if changes.is_empty() {
            return Ok(Outcome::unchanged(next));
        }
        let event_id = format!("culture_faded_{}", ctx.tick);
        let visible: BTreeSet<String> = changes
            .iter()
            .map(|item| text_of(item, "agent").to_string())
            .collect();
        let derived = json!({
            "id": event_id,
            "kind": "culture.faded",
            "tick": ctx.tick,
            "changes": changes,
            "visible_to": visible.into_iter().collect::<Vec<_>>(),
        });
        let mut effects: Vec<Value> = Vec::new();
        for (agent, faith) in &lapsed {
            let text = format!("My devotion to the {faith} faded away.");
            let memory_id = format!("{event_id}_{agent}");
            effects.push(json!({
                "type": "perception",
                "agent": agent,
                "event_id": event_id,
                "source": "direct",
                "speaker": null,
                "text": text,
            }));
            effects.push(memory(
                memory_id.clone(),
                agent,
                "reflective",
                text,
                &event_id,
                600,
                400,
            ));
            effects.push(faith_belief(agent, NO_FAITH, &memory_id));
        }
        Ok(Outcome {
            state: next,
            events: vec![derived],
            effects,
        })
    }
}
