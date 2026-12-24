//! Reputation: claims, lies and rumors that spread with provenance.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/reputation.py` line by
//! line. Each resident holds at most one belief per (subject, predicate),
//! `direct` (witnessed) or `reported` (hearsay with teller, origin, claim and
//! hops). Hearsay never replaces a direct belief; a teller contradicted by a
//! witness loses credibility; a witness correction replaces hearsay; believers
//! retell claims to their contacts every `gossip_every` ticks (seeded chance,
//! optional distortion). See `docs/society-reputation.md`.

use std::collections::BTreeSet;

use serde_json::{Map, Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, valid_id,
};

const DEFAULTS: [(&str, i64, i64, i64); 8] = [
    ("base_credibility", 600, 0, 1000),
    ("direct_confidence", 900, 1, 1000),
    ("gossip_every", 2, 1, 10_000),
    ("gossip_chance", 700, 0, 1000),
    ("distortion", 200, 0, 1000),
    ("believe_threshold", 300, 0, 1000),
    ("hop_decay", 150, 0, 1000),
    ("penalty", 200, 0, 1000),
];
const MAX_CLAIMS: usize = 32;
const MAX_ITEMS: usize = 1024;
const MAX_PEOPLE: usize = 16;
const DISMISS_TRUST: i64 = -100;
const MISLED_TRUST: i64 = -60;

pub struct Reputation;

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

fn list<'a>(value: &'a Value, key: &str) -> SubsystemResult<&'a Vec<Value>> {
    value.get(key).and_then(Value::as_array).ok_or(SubsystemError)
}

fn list_mut<'a>(value: &'a mut Value, key: &str) -> SubsystemResult<&'a mut Vec<Value>> {
    value
        .get_mut(key)
        .and_then(Value::as_array_mut)
        .ok_or(SubsystemError)
}

fn bump(state: &mut Value, key: &str) -> SubsystemResult<()> {
    state[key] = json!(get_i64(state, key)? + 1);
    Ok(())
}

fn find(state: &Value, agent: &str, subject: &str, predicate: &str) -> Option<Value> {
    state.get("beliefs")?.as_array()?.iter().find(|item| {
        text_of(item, "agent") == agent
            && text_of(item, "subject") == subject
            && text_of(item, "predicate") == predicate
    })
    .cloned()
}

fn find_mut<'a>(
    state: &'a mut Value,
    agent: &str,
    subject: &str,
    predicate: &str,
) -> Option<&'a mut Value> {
    state.get_mut("beliefs")?.as_array_mut()?.iter_mut().find(|item| {
        text_of(item, "agent") == agent
            && text_of(item, "subject") == subject
            && text_of(item, "predicate") == predicate
    })
}

fn sort_key(item: &Value) -> (String, String, String) {
    (
        text_of(item, "agent").to_string(),
        text_of(item, "subject").to_string(),
        text_of(item, "predicate").to_string(),
    )
}

fn put(state: &mut Value, record: Value) -> SubsystemResult<()> {
    let key = sort_key(&record);
    let beliefs = list_mut(state, "beliefs")?;
    beliefs.retain(|item| sort_key(item) != key);
    beliefs.push(record);
    beliefs.sort_by_key(sort_key);
    Ok(())
}

fn credibility(state: &Value, agent: &str) -> i64 {
    state
        .get("credibility")
        .and_then(Value::as_array)
        .and_then(|items| items.iter().find(|item| text_of(item, "agent") == agent))
        .map_or(0, |item| int_of(item, "value"))
}

fn lower_credibility(state: &mut Value, agent: Option<&str>, amount: i64) -> SubsystemResult<()> {
    for item in list_mut(state, "credibility")? {
        if Some(text_of(item, "agent")) == agent {
            item["value"] = json!((int_of(item, "value") - amount).max(0));
        }
    }
    Ok(())
}

fn impact(config: &Value, predicate: &str, value: &str) -> i64 {
    config
        .get("claims")
        .and_then(Value::as_array)
        .and_then(|items| {
            items
                .iter()
                .find(|item| text_of(item, "predicate") == predicate && text_of(item, "value") == value)
        })
        .map_or(0, |item| int_of(item, "impact"))
}

fn weight(config: &Value, record: Option<&Value>) -> i64 {
    match record {
        None => 0,
        Some(record) => (impact(config, text_of(record, "predicate"), text_of(record, "value"))
            * int_of(record, "confidence"))
        .div_euclid(1000),
    }
}

fn restand(state: &mut Value, config: &Value) -> SubsystemResult<()> {
    let others = (list(state, "credibility")?.len() as i64 - 1).max(1);
    let beliefs = list(state, "beliefs")?.clone();
    for item in list_mut(state, "standing")? {
        let agent = text_of(item, "agent").to_string();
        let total: i64 = beliefs
            .iter()
            .filter(|record| text_of(record, "subject") == agent && text_of(record, "agent") != agent)
            .map(|record| weight(config, Some(record)))
            .sum();
        item["value"] = json!((500 + total.div_euclid(others)).clamp(0, 1000));
    }
    Ok(())
}

fn neighbours(config: &Value, agent: &str) -> Vec<String> {
    let mut found = BTreeSet::new();
    for item in config
        .get("contacts")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        if text_of(item, "agent") == agent {
            found.insert(text_of(item, "target").to_string());
        } else if text_of(item, "target") == agent {
            found.insert(text_of(item, "agent").to_string());
        }
    }
    found.into_iter().collect()
}

fn active_in(event: &Value, ctx: &Context, people: &[String]) -> Vec<String> {
    let visible = event.get("visible_to").and_then(Value::as_array);
    let unique: BTreeSet<&String> = people.iter().collect();
    unique
        .into_iter()
        .filter(|person| {
            ctx.is_active(person)
                && visible.is_none_or(|items| items.iter().any(|item| item.as_str() == Some(person)))
        })
        .cloned()
        .collect()
}

#[allow(clippy::too_many_arguments)]
fn memory(
    memory_id: String,
    agent: &str,
    kind: &str,
    text: String,
    source: &str,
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
        "source": source,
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
        "trust": trust.clamp(-1000, 1000),
        "affection": affection.clamp(-1000, 1000),
        "attraction": 0,
        "evidence_memory_id": evidence,
    })
}

fn belief(
    agent: &str,
    subject: &str,
    predicate: &str,
    value: &str,
    confidence: i64,
    evidence: &str,
) -> Value {
    json!({
        "type": "belief",
        "agent": agent,
        "subject": subject,
        "predicate": predicate,
        "value": value,
        "confidence": confidence,
        "evidence_memory_id": evidence,
    })
}

fn people(raw: Option<&Value>, info: &ScenarioInfo, exclude: Option<&Value>) -> SubsystemResult<Vec<Value>> {
    let items = raw.and_then(Value::as_array).ok_or(SubsystemError)?;
    if items.is_empty() || items.len() > MAX_PEOPLE {
        return Err(SubsystemError);
    }
    let mut seen = BTreeSet::new();
    for item in items {
        if !info.known(Some(item)) || Some(item) == exclude || !seen.insert(item.to_string()) {
            return Err(SubsystemError);
        }
    }
    Ok(items.clone())
}

fn known_claim(config: &Value, predicate: Option<&Value>, value: Option<&Value>) -> bool {
    let (Some(Value::String(predicate)), Some(Value::String(value))) = (predicate, value) else {
        return false;
    };
    config
        .get("claims")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .any(|item| text_of(item, "predicate") == predicate && text_of(item, "value") == value)
}

fn strings(value: &Value, key: &str) -> SubsystemResult<Vec<String>> {
    list(value, key)?
        .iter()
        .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
        .collect()
}

fn opt_str(value: &Value) -> Option<&str> {
    value.as_str()
}

/// One hearing: who tells whom what, and how strongly.
struct Hearing<'a> {
    listener: &'a str,
    speaker: &'a str,
    subject: &'a str,
    predicate: &'a str,
    value: &'a str,
    incoming: i64,
    hops: i64,
    origin: Value,
    claim: Value,
    by_witness: bool,
    memory_id: String,
    event_id: &'a str,
    tick: i64,
}

fn hear(
    state: &mut Value,
    config: &Value,
    item: Hearing<'_>,
    effects: &mut Vec<Value>,
) -> SubsystemResult<Value> {
    let current = find(state, item.listener, item.subject, item.predicate);
    let claim_text = format!("{} {} {}", item.subject, item.predicate, item.value);
    let speaker = item.speaker;
    let mut record = json!({
        "agent": item.listener,
        "subject": item.subject,
        "predicate": item.predicate,
        "value": item.value,
        "confidence": item.incoming,
        "source": "reported",
        "heard_from": speaker,
        "origin": item.origin,
        "claim": item.claim,
        "hops": item.hops,
        "tick": item.tick,
        "told": [],
    });
    let threshold = setting(config, "believe_threshold")?;
    let (outcome, text) = if item.listener == item.subject {
        ("denied", format!("{speaker} told me that {claim_text}; I know what I did."))
    } else if let Some(current) = current.as_ref().filter(|c| text_of(c, "source") == "direct") {
        if text_of(current, "value") == item.value {
            ("confirmed", format!("{speaker} told me that {claim_text}, as I saw myself."))
        } else {
            ("dismissed", format!("{speaker} told me that {claim_text}, but I saw otherwise."))
        }
    } else if current
        .as_ref()
        .is_some_and(|c| text_of(c, "value") == item.value)
    {
        ("reinforced", format!("{speaker} also told me that {claim_text}."))
    } else if let Some(current) = current.as_ref() {
        let held = int_of(current, "hops");
        let closer = item.hops < held
            || (item.hops == held && item.incoming > int_of(current, "confidence"));
        if closer && item.by_witness {
            ("corrected", format!("{speaker}, who saw it, told me that {claim_text}; I was misled."))
        } else if closer {
            ("replaced", format!("{speaker} told me that {claim_text}; I now believe it."))
        } else {
            ("doubted", format!("{speaker} told me that {claim_text}; I do not believe it."))
        }
    } else if item.incoming >= threshold {
        ("adopted", format!("{speaker} told me that {claim_text}; I believe it."))
    } else {
        ("doubted", format!("{speaker} told me that {claim_text}; I do not believe it."))
    };
    effects.push(memory(
        item.memory_id.clone(),
        item.listener,
        "social",
        text,
        "reported",
        item.event_id,
        500,
        300,
    ));
    let mut adopted = matches!(outcome, "adopted" | "replaced" | "corrected");
    if outcome == "reinforced" {
        let current = current.as_ref().ok_or(SubsystemError)?;
        if item.incoming > int_of(current, "confidence") {
            record["told"] = current.get("told").cloned().unwrap_or_else(|| json!([]));
            adopted = true;
        }
    }
    if adopted {
        put(state, record.clone())?;
        effects.push(belief(
            item.listener,
            item.subject,
            item.predicate,
            item.value,
            item.incoming,
            &item.memory_id,
        ));
        let delta = weight(config, Some(&record)) - weight(config, current.as_ref());
        if delta != 0 {
            effects.push(relationship(
                item.listener,
                item.subject,
                delta,
                delta.div_euclid(2),
                &item.memory_id,
            ));
        }
    }
    if outcome == "corrected" {
        let current = current.as_ref().ok_or(SubsystemError)?;
        bump(state, "corrections")?;
        lower_credibility(state, opt_str(&current["origin"]), setting(config, "penalty")?)?;
        if let Some(previous) = opt_str(&current["heard_from"])
            && previous != speaker
            && previous != item.listener
        {
            effects.push(relationship(item.listener, previous, MISLED_TRUST, 0, &item.memory_id));
        }
    }
    if outcome == "dismissed" {
        bump(state, "dismissals")?;
        lower_credibility(state, Some(speaker), setting(config, "penalty")?)?;
        effects.push(relationship(item.listener, speaker, DISMISS_TRUST, 0, &item.memory_id));
    }
    if outcome == "denied" {
        let harm = impact(config, item.predicate, item.value);
        effects.push(relationship(item.listener, speaker, DISMISS_TRUST, 0, &item.memory_id));
        if harm < 0 {
            effects.push(json!({
                "type": "emotion",
                "agent": item.listener,
                "appraisal": "insult",
                "intensity": (-harm * 2).min(1000),
                "source_memory_id": item.memory_id,
            }));
        }
    }
    let confidence = if adopted { item.incoming } else { 0 };
    Ok(json!({"agent": item.listener, "outcome": outcome, "confidence": confidence}))
}

fn sorted_union(base: &Value, extra: &[String]) -> Value {
    let mut set: BTreeSet<String> = base
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|item| item.as_str().map(str::to_string))
        .collect();
    set.extend(extra.iter().cloned());
    json!(set.into_iter().collect::<Vec<_>>())
}

impl Reputation {
    fn witness(
        &self,
        state: &mut Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<(Vec<Value>, Vec<Value>)> {
        let event_id = get_str(event, "id")?;
        let subject = get_str(event, "subject")?;
        let predicate = get_str(event, "predicate")?;
        let value = get_str(event, "value")?;
        let direct = setting(config, "direct_confidence")?;
        let seen = active_in(event, ctx, &strings(event, "witnesses")?);
        let mut effects: Vec<Value> = Vec::new();
        for agent in &seen {
            let old = find(state, agent, &subject, &predicate);
            let record = json!({
                "agent": agent,
                "subject": subject,
                "predicate": predicate,
                "value": value,
                "confidence": direct,
                "source": "direct",
                "heard_from": null,
                "origin": null,
                "claim": null,
                "hops": 0,
                "tick": ctx.tick,
                "told": [],
            });
            put(state, record.clone())?;
            let memory_id = format!("{event_id}_{agent}");
            effects.push(memory(
                memory_id.clone(),
                agent,
                "episodic",
                format!("I saw for myself that {subject} {predicate} {value}."),
                "direct",
                &event_id,
                700,
                300,
            ));
            effects.push(belief(agent, &subject, &predicate, &value, direct, &memory_id));
            let delta = weight(config, Some(&record)) - weight(config, old.as_ref());
            if agent != &subject && delta != 0 {
                effects.push(relationship(agent, &subject, delta, delta.div_euclid(2), &memory_id));
            }
            if let Some(old) = old.as_ref()
                && text_of(old, "source") == "reported"
                && text_of(old, "value") != value
            {
                bump(state, "corrections")?;
                lower_credibility(state, opt_str(&old["origin"]), setting(config, "penalty")?)?;
                if let Some(previous) = opt_str(&old["heard_from"])
                    && previous != agent
                {
                    effects.push(relationship(agent, previous, MISLED_TRUST, 0, &memory_id));
                }
            }
        }
        let mut events = Vec::new();
        if !seen.is_empty() {
            events.push(json!({
                "id": format!("{event_id}_seen"),
                "kind": "reputation.witnessed",
                "tick": ctx.tick,
                "subject": subject,
                "predicate": predicate,
                "value": value,
                "witnesses": seen,
                "visible_to": seen,
            }));
        }
        Ok((events, effects))
    }

    fn tell(
        &self,
        state: &mut Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<(Vec<Value>, Vec<Value>)> {
        let speaker = get_str(event, "speaker")?;
        if !ctx.is_active(&speaker) {
            return Ok((Vec::new(), Vec::new()));
        }
        let event_id = get_str(event, "id")?;
        let subject = get_str(event, "subject")?;
        let predicate = get_str(event, "predicate")?;
        let value = get_str(event, "value")?;
        let own = find(state, &speaker, &subject, &predicate);
        let lie = own
            .as_ref()
            .is_none_or(|own| text_of(own, "value") != value);
        let witness = own
            .as_ref()
            .is_some_and(|own| !lie && text_of(own, "source") == "direct");
        let cred = credibility(state, &speaker);
        let (incoming, hops, origin, claim) = match own.as_ref() {
            Some(own) if !lie && !witness => (
                (int_of(own, "confidence") * cred).div_euclid(1000)
                    * (1000 - setting(config, "hop_decay")?)
                    / 1000,
                int_of(own, "hops") + 1,
                own["origin"].clone(),
                own["claim"].clone(),
            ),
            _ => {
                let told = match own.as_ref() {
                    Some(own) if !lie => int_of(own, "confidence"),
                    _ => setting(config, "direct_confidence")?,
                };
                ((told * cred).div_euclid(1000), 1, json!(speaker), json!(event_id))
            }
        };
        list_mut(state, "claims")?.push(json!({
            "id": event_id,
            "tick": ctx.tick,
            "speaker": speaker,
            "subject": subject,
            "predicate": predicate,
            "value": value,
            "distorted": event.get("distorted_value").cloned().unwrap_or(Value::Null),
            "lie": lie,
        }));
        if lie {
            bump(state, "lies")?;
        }
        let listeners: Vec<String> = active_in(event, ctx, &strings(event, "listeners")?)
            .into_iter()
            .filter(|item| item != &speaker)
            .collect();
        let mut effects: Vec<Value> = Vec::new();
        let mut outcomes: Vec<Value> = Vec::new();
        if !listeners.is_empty() {
            let names = listeners.join(", ");
            let text = if lie {
                format!("I told {names} that {subject} {predicate} {value}, though I never saw it.")
            } else {
                format!("I told {names} that {subject} {predicate} {value}.")
            };
            effects.push(memory(
                format!("{event_id}_{speaker}"),
                &speaker,
                "social",
                text,
                "direct",
                &event_id,
                400,
                if lie { 500 } else { 200 },
            ));
        }
        if let Some(record) = find_mut(state, &speaker, &subject, &predicate) {
            record["told"] = sorted_union(&record["told"], &listeners);
        }
        for listener in &listeners {
            let result = hear(
                state,
                config,
                Hearing {
                    listener,
                    speaker: &speaker,
                    subject: &subject,
                    predicate: &predicate,
                    value: &value,
                    incoming,
                    hops,
                    origin: origin.clone(),
                    claim: claim.clone(),
                    by_witness: witness,
                    memory_id: format!("{event_id}_{listener}"),
                    event_id: &event_id,
                    tick: ctx.tick,
                },
                &mut effects,
            )?;
            outcomes.push(result);
        }
        let mut visible = listeners.clone();
        visible.push(speaker.clone());
        visible.sort();
        visible.dedup();
        let derived = json!({
            "id": format!("{event_id}_heard"),
            "kind": "reputation.heard",
            "tick": ctx.tick,
            "claim": event_id,
            "speaker": speaker,
            "subject": subject,
            "predicate": predicate,
            "value": value,
            "lie": lie,
            "outcomes": outcomes,
            "visible_to": visible,
        });
        Ok((vec![derived], effects))
    }
}

impl Subsystem for Reputation {
    fn name(&self) -> &'static str {
        "reputation"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["tell", "witness"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["claims", "credibility", "contacts"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let claims_raw = raw
            .get("claims")
            .and_then(Value::as_array)
            .filter(|items| !items.is_empty() && items.len() <= MAX_CLAIMS)
            .ok_or(SubsystemError)?;
        let mut claims: Vec<Value> = Vec::new();
        for item in claims_raw {
            let entry = object(item)?;
            only_keys(entry, &["predicate", "value", "impact"])?;
            if !short_id(entry.get("predicate")) || !short_id(entry.get("value")) {
                return Err(SubsystemError);
            }
            let predicate = get_str(item, "predicate")?;
            let value = get_str(item, "value")?;
            if claims
                .iter()
                .any(|c| text_of(c, "predicate") == predicate && text_of(c, "value") == value)
            {
                return Err(SubsystemError);
            }
            let impact = bounded(entry.get("impact"), None, -500, 500)?;
            claims.push(json!({"predicate": predicate, "value": value, "impact": impact}));
        }
        let mut cred: Vec<Value> = Vec::new();
        let cred_raw = match raw.get("credibility") {
            None => Vec::new(),
            Some(Value::Array(items)) if items.len() <= MAX_ITEMS => items.clone(),
            Some(_) => return Err(SubsystemError),
        };
        for item in &cred_raw {
            let entry = object(item)?;
            only_keys(entry, &["agent", "value"])?;
            if !info.known(entry.get("agent")) {
                return Err(SubsystemError);
            }
            let agent = get_str(item, "agent")?;
            if cred.iter().any(|c| text_of(c, "agent") == agent) {
                return Err(SubsystemError);
            }
            let value = bounded(entry.get("value"), None, 0, 1000)?;
            cred.push(json!({"agent": agent, "value": value}));
        }
        let contacts_raw = match raw.get("contacts") {
            None => Vec::new(),
            Some(Value::Array(items)) if items.len() <= MAX_ITEMS => items.clone(),
            Some(_) => return Err(SubsystemError),
        };
        let mut contacts: Vec<Value> = Vec::new();
        for item in &contacts_raw {
            let entry = object(item)?;
            only_keys(entry, &["agent", "target"])?;
            if !info.known(entry.get("agent")) || !info.known(entry.get("target")) {
                return Err(SubsystemError);
            }
            let a = get_str(item, "agent")?;
            let b = get_str(item, "target")?;
            if a == b {
                return Err(SubsystemError);
            }
            let pair = json!({"agent": a.clone().min(b.clone()), "target": a.max(b)});
            if contacts.contains(&pair) {
                return Err(SubsystemError);
            }
            contacts.push(pair);
        }
        claims.sort_by(|x, y| {
            (text_of(x, "predicate"), text_of(x, "value"))
                .cmp(&(text_of(y, "predicate"), text_of(y, "value")))
        });
        cred.sort_by(|x, y| text_of(x, "agent").cmp(text_of(y, "agent")));
        contacts.sort_by(|x, y| {
            (text_of(x, "agent"), text_of(x, "target"))
                .cmp(&(text_of(y, "agent"), text_of(y, "target")))
        });
        let mut normalized = Map::new();
        normalized.insert("claims".into(), Value::Array(claims));
        normalized.insert("credibility".into(), Value::Array(cred));
        normalized.insert("contacts".into(), Value::Array(contacts));
        for (key, default, min, max) in DEFAULTS {
            normalized.insert(key.into(), json!(bounded(raw.get(key), Some(default), min, max)?));
        }
        Ok(Value::Object(normalized))
    }

    fn initial_state(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let base = setting(config, "base_credibility")?;
        let declared = list(config, "credibility")?;
        let mut agents = info.agents.clone();
        agents.sort();
        let credibility: Vec<Value> = agents
            .iter()
            .map(|agent| {
                let value = declared
                    .iter()
                    .find(|item| text_of(item, "agent") == agent)
                    .map_or(base, |item| int_of(item, "value"));
                json!({"agent": agent, "value": value})
            })
            .collect();
        let standing: Vec<Value> = agents
            .iter()
            .map(|agent| json!({"agent": agent, "value": 500}))
            .collect();
        Ok(json!({
            "beliefs": [],
            "credibility": credibility,
            "standing": standing,
            "claims": [],
            "lies": 0,
            "corrections": 0,
            "dismissals": 0,
        }))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        if !info.known(event.get("subject")) {
            return Err(SubsystemError);
        }
        let predicate = event.get("predicate");
        if !known_claim(config, predicate, event.get("value")) {
            return Err(SubsystemError);
        }
        let involved: Vec<Value> = match kind {
            "witness" => people(event.get("witnesses"), info, None)?,
            "tell" => {
                let speaker = event.get("speaker");
                if !info.known(speaker) {
                    return Err(SubsystemError);
                }
                let mut involved = vec![speaker.cloned().unwrap_or(Value::Null)];
                involved.extend(people(event.get("listeners"), info, speaker)?);
                if let Some(distorted) = event.get("distorted_value")
                    && (Some(distorted) == event.get("value")
                        || !known_claim(config, predicate, Some(distorted)))
                {
                    return Err(SubsystemError);
                }
                involved
            }
            _ => return Err(SubsystemError),
        };
        if let Some(Value::Array(visible)) = event.get("visible_to")
            && involved.iter().any(|item| !visible.contains(item))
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
        let mut next = state.clone();
        let (events, effects) = match kind {
            "witness" => self.witness(&mut next, config, event, ctx)?,
            "tell" => self.tell(&mut next, config, event, ctx)?,
            _ => return Err(SubsystemError),
        };
        restand(&mut next, config)?;
        Ok(Outcome {
            state: next,
            events,
            effects,
        })
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = state.clone();
        let every = setting(config, "gossip_every")?;
        if ctx.tick <= 0 || ctx.tick % every != 0 {
            return Ok(Outcome::unchanged(next));
        }
        let threshold = setting(config, "believe_threshold")?;
        let chance = setting(config, "gossip_chance")?;
        let distortion = setting(config, "distortion")?;
        let decay = setting(config, "hop_decay")?;
        let tellers: Vec<Value> = list(&next, "beliefs")?
            .iter()
            .filter(|item| {
                text_of(item, "source") == "reported"
                    && int_of(item, "confidence") >= threshold
                    && ctx.is_active(text_of(item, "agent"))
            })
            .cloned()
            .collect();
        let mut events: Vec<Value> = Vec::new();
        let mut effects: Vec<Value> = Vec::new();
        for teller in &tellers {
            let speaker = text_of(teller, "agent").to_string();
            let subject = text_of(teller, "subject").to_string();
            let predicate = text_of(teller, "predicate").to_string();
            let told_value = text_of(teller, "value").to_string();
            for listener in neighbours(config, &speaker) {
                let Some(live) = find(&next, &speaker, &subject, &predicate) else {
                    break;
                };
                if text_of(&live, "source") != "reported" || text_of(&live, "value") != told_value
                {
                    break;
                }
                let already = live
                    .get("told")
                    .and_then(Value::as_array)
                    .is_some_and(|items| items.iter().any(|item| item.as_str() == Some(&listener)));
                if !ctx.is_active(&listener)
                    || already
                    || teller["origin"].as_str() == Some(listener.as_str())
                {
                    continue;
                }
                if let Some(current) = find(&next, &listener, &subject, &predicate)
                    && text_of(&current, "value") == told_value
                {
                    continue;
                }
                let key = format!("reputation:{speaker}:{listener}:{subject}:{predicate}");
                if !ctx.chance(&key, chance)? {
                    continue;
                }
                let mut value = told_value.clone();
                let mut distorted = false;
                let source_claim = list(&next, "claims")?
                    .iter()
                    .find(|claim| claim.get("id") == teller.get("claim") && claim.get("id").is_some_and(Value::is_string))
                    .cloned();
                if let Some(source_claim) = source_claim
                    && let Some(variant) = source_claim["distorted"].as_str()
                    && value == text_of(&source_claim, "value")
                    && ctx.chance(&format!("{key}:distort"), distortion)?
                {
                    value = variant.to_string();
                    distorted = true;
                }
                let incoming = (int_of(teller, "confidence") * credibility(&next, &speaker))
                    .div_euclid(1000)
                    * (1000 - decay)
                    / 1000;
                if let Some(record) = find_mut(&mut next, &speaker, &subject, &predicate) {
                    record["told"] = sorted_union(&record["told"], std::slice::from_ref(&listener));
                }
                let event_id = format!("reputation_gossip_{}_{}", ctx.tick, events.len());
                effects.push(json!({
                    "type": "perception",
                    "agent": listener,
                    "event_id": event_id,
                    "source": "reported",
                    "speaker": speaker,
                    "text": format!("{speaker} told me that {subject} {predicate} {value}."),
                }));
                let result = hear(
                    &mut next,
                    config,
                    Hearing {
                        listener: &listener,
                        speaker: &speaker,
                        subject: &subject,
                        predicate: &predicate,
                        value: &value,
                        incoming,
                        hops: int_of(teller, "hops") + 1,
                        origin: teller["origin"].clone(),
                        claim: teller["claim"].clone(),
                        by_witness: false,
                        memory_id: format!("{event_id}_{listener}"),
                        event_id: &event_id,
                        tick: ctx.tick,
                    },
                    &mut effects,
                )?;
                let mut visible = vec![speaker.clone(), listener.clone()];
                visible.sort();
                events.push(json!({
                    "id": event_id,
                    "kind": "reputation.gossip",
                    "tick": ctx.tick,
                    "speaker": speaker,
                    "listener": listener,
                    "subject": subject,
                    "predicate": predicate,
                    "value": value,
                    "distorted": distorted,
                    "claim": teller["claim"],
                    "outcome": result["outcome"],
                    "confidence": result["confidence"],
                    "visible_to": visible,
                }));
            }
        }
        restand(&mut next, config)?;
        Ok(Outcome {
            state: next,
            events,
            effects,
        })
    }
}
