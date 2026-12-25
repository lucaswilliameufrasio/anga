//! Need episodes that become the resident's own memories (`need_memories`).
//!
//! Mirrors `engines/python/src/anga_python/world_needs.py`. Pure: it compares
//! the world state before and after one `world::step` and returns the updated
//! state, the extra `relief` events and generic effects (perception, memory,
//! emotion) applied through the subsystem effect path. An episode is the
//! interval a need stays below its threshold; it yields at most two memories,
//! when it starts (the existing `need` event) and when the value climbs back
//! to the threshold (a `relief` event with where and how long it lasted).

use std::collections::{HashMap, HashSet};

use serde_json::{Value, json};

use crate::world::{Config, WorldError};

const HARDSHIP_INTENSITY: i64 = 500;
/// A relief earns an emotion only after a meaningful wait, and it reaches
/// full intensity after half a day.
const RELIEF_EMOTION_MINUTES: i64 = 180;
const FULL_WAIT_MINUTES: i64 = 720;

type Episodes = (Value, Vec<Value>, Vec<Value>);

fn duration(minutes: i64) -> String {
    if minutes % 60 != 0 {
        return format!("{minutes} minutes");
    }
    match minutes / 60 {
        1 => "1 hour".to_string(),
        hours => format!("{hours} hours"),
    }
}

fn place_title<'a>(titles: &'a HashMap<String, String>, key: &Value) -> Option<&'a str> {
    key.as_str()
        .and_then(|id| titles.get(id))
        .map(String::as_str)
}

fn location(resident: &Value, titles: &HashMap<String, String>) -> String {
    if let Some(title) = place_title(titles, &resident["place_id"]) {
        return format!("at {title}");
    }
    if let Some(title) = place_title(titles, &resident["destination_id"]) {
        return format!("on the way to {title}");
    }
    "on the road".to_string()
}

fn remember(
    agent: &str,
    event_id: &str,
    text: &str,
    (importance, affect): (i64, i64),
    emotion: Option<(&str, i64)>,
) -> Vec<Value> {
    let memory_id = format!("{event_id}_{agent}");
    let mut effects = vec![
        json!({
            "type": "perception",
            "agent": agent,
            "event_id": event_id,
            "source": "direct",
            "text": text,
        }),
        json!({
            "type": "memory",
            "agent": agent,
            "memory_id": memory_id,
            "kind": "episodic",
            "text": text,
            "source": "direct",
            "evidence": [event_id],
            "importance": importance,
            "affect": affect,
            "pinned": false,
        }),
    ];
    if let Some((appraisal, intensity)) = emotion {
        effects.push(json!({
            "type": "emotion",
            "agent": agent,
            "appraisal": appraisal,
            "intensity": intensity,
            "source_memory_id": memory_id,
        }));
    }
    effects
}

pub fn episodes(
    before: &Value,
    after: &Value,
    derived: &[Value],
    config: &Config,
    tick: i32,
    inactive: &HashSet<String>,
) -> Result<Episodes, WorldError> {
    let tick = i64::from(tick);
    let mut state = after.clone();
    let minutes_per_tick = state["minutes_per_tick"].as_i64().ok_or(WorldError)?;
    let titles: HashMap<String, String> = state["places"]
        .as_array()
        .ok_or(WorldError)?
        .iter()
        .map(|place| {
            (
                place["place_id"].as_str().unwrap_or_default().to_string(),
                place["title"].as_str().unwrap_or_default().to_string(),
            )
        })
        .collect();
    let previous: HashMap<&str, &Value> = before["residents"]
        .as_array()
        .ok_or(WorldError)?
        .iter()
        .map(|resident| (resident["agent_id"].as_str().unwrap_or_default(), resident))
        .collect();
    let crossed: HashSet<&str> = derived
        .iter()
        .filter(|event| event["kind"] == "need")
        .filter_map(|event| event["id"].as_str())
        .collect();
    let needs = [
        (
            "satiety",
            config.needs.hungry_below,
            "hungry_since",
            "hungry",
            "ate",
        ),
        (
            "energy",
            config.needs.tired_below,
            "tired_since",
            "exhausted",
            "rested",
        ),
    ];
    let mut events = Vec::new();
    let mut effects = Vec::new();
    let residents = state["residents"].as_array_mut().ok_or(WorldError)?;
    for resident in residents.iter_mut() {
        let agent = resident["agent_id"].as_str().ok_or(WorldError)?.to_string();
        if inactive.contains(&agent) {
            continue;
        }
        let prior = *previous.get(agent.as_str()).ok_or(WorldError)?;
        for (need, threshold, since_key, feeling, verb) in needs {
            // A missing key (flag added after the run started) counts as null.
            let since = match &prior[since_key] {
                Value::Null => None,
                value => Some(value.as_i64().ok_or(WorldError)?),
            };
            let value = resident[need].as_i64().ok_or(WorldError)?;
            let need_id = format!("need_{agent}_{need}_{tick}");
            let next_since = match since {
                Some(start) if value >= threshold => {
                    // Values only rise while at a place, so `prior` was there.
                    let waited = (tick - start) * minutes_per_tick;
                    let event_id = format!("relief_{agent}_{need}_{tick}");
                    events.push(json!({
                        "id": event_id,
                        "kind": "relief",
                        "tick": tick,
                        "agent": agent,
                        "need": need,
                        "place": prior["place_id"],
                        "waited_minutes": waited,
                        "value": value,
                        "visible_to": [agent],
                    }));
                    let share = waited.min(FULL_WAIT_MINUTES);
                    let text = format!(
                        "I finally {verb} {} after {} {feeling}.",
                        location(prior, &titles),
                        duration(waited)
                    );
                    effects.extend(remember(
                        &agent,
                        &event_id,
                        &text,
                        (
                            500 + share * 500 / FULL_WAIT_MINUTES,
                            300 + share * 700 / FULL_WAIT_MINUTES,
                        ),
                        (waited >= RELIEF_EMOTION_MINUTES)
                            .then_some(("relief", share * 1000 / FULL_WAIT_MINUTES)),
                    ));
                    None
                }
                _ if crossed.contains(need_id.as_str()) => {
                    let text = format!("I got {feeling} {}.", location(prior, &titles));
                    effects.extend(remember(
                        &agent,
                        &need_id,
                        &text,
                        (600, 400),
                        Some(("hardship", HARDSHIP_INTENSITY)),
                    ));
                    Some(tick)
                }
                // Already below at the start: the wait counts, nothing to recall.
                None if value < threshold => Some(tick),
                other => other,
            };
            resident[since_key] = json!(next_since);
        }
    }
    Ok((state, events, effects))
}
