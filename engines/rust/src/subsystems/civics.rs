//! Civics: candidates, campaigns, elections and laws that change simple rules.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/civics.py` line by line.
//! Voters keep `support` per candidate (`0..=1000`, mirrored as the belief
//! `fit_for_<office>`) and `trust` per resident (`-1000..=1000`, mirrored as
//! relationship deltas). Ballots are derived from
//! `support + trust × trust_weight ÷ 1000`; seeded lots break ties. The
//! winner's platform becomes law; laws change the `tax_rate` and the `fine`.
//! See `docs/society-civics.md`.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Map, Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, valid_id,
};

const DEFAULTS: [(&str, i64, i64, i64); 6] = [
    ("tax_rate", 0, 0, 500),
    ("tax_every", 4, 1, 10_000),
    ("fine", 0, 0, 1_000_000),
    ("campaign_gain", 120, 1, 1000),
    ("trust_weight", 500, 0, 1000),
    ("turnout_min", 100, 0, 2000),
];
const MAX_AUDIENCE: usize = 16;
const MAX_ITEMS: usize = 1024;
const MAX_AMOUNT: i64 = 1_000_000_000;
const CAMPAIGN_TRUST: i64 = 20;

pub struct Civics;

fn rule_bounds(rule: &str) -> Option<(i64, i64)> {
    match rule {
        "tax_rate" => Some((0, 500)),
        "fine" => Some((0, 1_000_000)),
        _ => None,
    }
}

fn rule_value(event: &Value) -> SubsystemResult<()> {
    let rule = event.get("rule").and_then(Value::as_str).ok_or(SubsystemError)?;
    let (min, max) = rule_bounds(rule).ok_or(SubsystemError)?;
    bounded(event.get("value"), None, min, max)?;
    Ok(())
}

fn items<'a>(value: &'a Value, key: &str) -> SubsystemResult<&'a Vec<Value>> {
    value.get(key).and_then(Value::as_array).ok_or(SubsystemError)
}

fn items_mut<'a>(value: &'a mut Value, key: &str) -> SubsystemResult<&'a mut Vec<Value>> {
    value
        .get_mut(key)
        .and_then(Value::as_array_mut)
        .ok_or(SubsystemError)
}

fn text_of<'a>(value: &'a Value, key: &str) -> &'a str {
    value.get(key).and_then(Value::as_str).unwrap_or("")
}

fn lookup(items: &[Value], left: &str, right: &str, a: &str, b: &str) -> i64 {
    items
        .iter()
        .find(|item| text_of(item, left) == a && text_of(item, right) == b)
        .and_then(|item| item.get("value").and_then(Value::as_i64))
        .unwrap_or(0)
}

fn store(items: &mut Vec<Value>, left: &str, right: &str, a: &str, b: &str, value: i64) {
    if let Some(item) = items
        .iter_mut()
        .find(|item| text_of(item, left) == a && text_of(item, right) == b)
    {
        item["value"] = json!(value);
        return;
    }
    let mut entry = Map::new();
    entry.insert(left.to_string(), json!(a));
    entry.insert(right.to_string(), json!(b));
    entry.insert("value".to_string(), json!(value));
    items.push(Value::Object(entry));
    items.sort_by(|x, y| {
        (text_of(x, left), text_of(x, right)).cmp(&(text_of(y, left), text_of(y, right)))
    });
}

fn perceivers(event: &Value, ctx: &Context) -> Vec<String> {
    let visible = event.get("visible_to").and_then(Value::as_array);
    let mut found: Vec<String> = ctx
        .agents
        .iter()
        .filter(|agent| {
            agent.active
                && visible.is_none_or(|list| list.iter().any(|item| item == &json!(agent.agent_id)))
        })
        .map(|agent| agent.agent_id.clone())
        .collect();
    found.sort();
    found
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

fn number_text(value: &Value) -> String {
    match value {
        Value::Number(number) => number.to_string(),
        Value::String(text) => text.clone(),
        _ => "None".to_string(),
    }
}

fn promise(rule: &Value, value: &Value) -> String {
    match rule.as_str() {
        Some(rule) => format!(", promising {rule} = {}", number_text(value)),
        None => String::new(),
    }
}

fn pairs(
    raw: Option<&Value>,
    info: &ScenarioInfo,
    left: &str,
    right: &str,
    key: &str,
    low: i64,
) -> SubsystemResult<Vec<Value>> {
    let list = match raw {
        None => return Ok(Vec::new()),
        Some(Value::Array(list)) if list.len() <= MAX_ITEMS => list,
        Some(_) => return Err(SubsystemError),
    };
    let mut result: Vec<Value> = Vec::new();
    let mut seen: BTreeSet<(String, String)> = BTreeSet::new();
    for item in list {
        let entry = object(item)?;
        only_keys(entry, &[left, right, key])?;
        if !info.known(entry.get(left)) || !info.known(entry.get(right)) {
            return Err(SubsystemError);
        }
        let a = get_str(item, left)?;
        let b = get_str(item, right)?;
        if a == b || !seen.insert((a.clone(), b.clone())) {
            return Err(SubsystemError);
        }
        let value = bounded(entry.get(key), None, low, 1000)?;
        let mut normalized = Map::new();
        normalized.insert(left.to_string(), json!(a));
        normalized.insert(right.to_string(), json!(b));
        normalized.insert("value".to_string(), json!(value));
        result.push(Value::Object(normalized));
    }
    result.sort_by(|x, y| {
        (text_of(x, left), text_of(x, right)).cmp(&(text_of(y, left), text_of(y, right)))
    });
    Ok(result)
}

fn people(raw: Option<&Value>, info: &ScenarioInfo, exclude: &Value) -> SubsystemResult<()> {
    let list = raw.and_then(Value::as_array).ok_or(SubsystemError)?;
    if list.is_empty() || list.len() > MAX_AUDIENCE {
        return Err(SubsystemError);
    }
    let mut seen = BTreeSet::new();
    for item in list {
        if !info.known(Some(item)) || item == exclude || !seen.insert(item.to_string()) {
            return Err(SubsystemError);
        }
    }
    Ok(())
}

fn strings(value: &Value, key: &str) -> SubsystemResult<Vec<String>> {
    items(value, key)?
        .iter()
        .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
        .collect()
}

impl Civics {
    fn candidacy(
        &self,
        mut state: Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let agent = get_str(event, "agent")?;
        if !ctx.is_active(&agent) {
            return Ok(Outcome::unchanged(state));
        }
        let event_id = get_str(event, "id")?;
        let rule = event.get("rule").cloned().unwrap_or(Value::Null);
        let value = if rule.is_null() {
            Value::Null
        } else {
            json!(get_i64(event, "value")?)
        };
        let tick = ctx.tick;
        {
            let candidates = items_mut(&mut state, "candidates")?;
            candidates.retain(|item| text_of(item, "agent") != agent);
            candidates.push(json!({"agent": agent, "rule": rule, "value": value, "tick": tick}));
            candidates.sort_by(|a, b| text_of(a, "agent").cmp(text_of(b, "agent")));
        }
        let office = get_str(config, "office")?;
        let pledge = promise(&rule, &value);
        let mut effects = vec![memory(
            format!("{event_id}_{agent}"),
            &agent,
            "episodic",
            format!("I declared my candidacy for {office}{pledge}."),
            &event_id,
            600,
            300,
        )];
        for other in perceivers(event, ctx) {
            if other != agent {
                effects.push(memory(
                    format!("{event_id}_{other}"),
                    &other,
                    "social",
                    format!("{agent} is running for {office}{pledge}."),
                    &event_id,
                    300,
                    100,
                ));
            }
        }
        Ok(Outcome {
            state,
            events: Vec::new(),
            effects,
        })
    }

    fn campaign(
        &self,
        mut state: Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let candidate = get_str(event, "candidate")?;
        let registered = items(&state, "candidates")?
            .iter()
            .any(|item| text_of(item, "agent") == candidate);
        if !registered || !ctx.is_active(&candidate) {
            return Ok(Outcome::unchanged(state));
        }
        let event_id = get_str(event, "id")?;
        let office = get_str(config, "office")?;
        let gain_base = get_i64(config, "campaign_gain")?;
        let seen = perceivers(event, ctx);
        let mut listeners: Vec<String> = strings(event, "audience")?
            .into_iter()
            .filter(|item| seen.contains(item))
            .collect();
        listeners.sort();
        let mut effects: Vec<Value> = Vec::new();
        let mut gains: Vec<Value> = Vec::new();
        if !listeners.is_empty() {
            effects.push(memory(
                format!("{event_id}_{candidate}"),
                &candidate,
                "episodic",
                format!(
                    "I campaigned for {office} with {}.",
                    listeners.join(", ")
                ),
                &event_id,
                500,
                300,
            ));
        }
        for listener in &listeners {
            let trust = lookup(items(&state, "trust")?, "agent", "target", listener, &candidate);
            let gain = (gain_base * (1000 + trust)).div_euclid(1000);
            let before = lookup(
                items(&state, "support")?,
                "voter",
                "candidate",
                listener,
                &candidate,
            );
            let after = (before + gain).min(1000);
            store(
                items_mut(&mut state, "support")?,
                "voter",
                "candidate",
                listener,
                &candidate,
                after,
            );
            store(
                items_mut(&mut state, "trust")?,
                "agent",
                "target",
                listener,
                &candidate,
                (trust + CAMPAIGN_TRUST).clamp(-1000, 1000),
            );
            gains.push(json!({"agent": listener, "before": before, "after": after}));
            let memory_id = format!("{event_id}_{listener}");
            effects.push(memory(
                memory_id.clone(),
                listener,
                "social",
                format!(
                    "{candidate} asked for my vote for {office}; my support is {after}/1000."
                ),
                &event_id,
                400,
                200,
            ));
            effects.push(json!({
                "type": "belief",
                "agent": listener,
                "subject": candidate,
                "predicate": format!("fit_for_{office}"),
                "value": if after >= 500 { "yes" } else { "no" },
                "confidence": if after >= 500 { after } else { 1000 - after },
                "evidence_memory_id": memory_id,
            }));
            effects.push(relationship(
                listener,
                &candidate,
                CAMPAIGN_TRUST,
                10,
                &memory_id,
            ));
        }
        let mut visible: Vec<String> = listeners.clone();
        visible.push(candidate.clone());
        visible.sort();
        visible.dedup();
        let derived = json!({
            "id": format!("{event_id}_reach"),
            "kind": "civics.reach",
            "tick": ctx.tick,
            "campaign": event_id,
            "candidate": candidate,
            "gains": gains,
            "visible_to": visible,
        });
        Ok(Outcome {
            state,
            events: vec![derived],
            effects,
        })
    }

    fn election(
        &self,
        mut state: Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let event_id = get_str(event, "id")?;
        let office = get_str(config, "office")?;
        let trust_weight = get_i64(config, "trust_weight")?;
        let turnout_min = get_i64(config, "turnout_min")?;
        let candidates: Vec<Value> = items(&state, "candidates")?
            .iter()
            .filter(|item| ctx.is_active(text_of(item, "agent")))
            .cloned()
            .collect();
        let names: Vec<String> = candidates
            .iter()
            .map(|item| text_of(item, "agent").to_string())
            .collect();
        let mut voters: Vec<String> = ctx
            .agents
            .iter()
            .filter(|agent| agent.active)
            .map(|agent| agent.agent_id.clone())
            .collect();
        voters.sort();
        let mut tally: BTreeMap<String, i64> =
            names.iter().map(|name| (name.clone(), 0)).collect();
        let mut choices: BTreeMap<String, Option<String>> = BTreeMap::new();
        let mut abstained = 0;
        for voter in &voters {
            let mut choice: Option<String> = None;
            if tally.contains_key(voter) {
                choice = Some(voter.clone());
            } else if !names.is_empty() {
                let support = items(&state, "support")?;
                let trust = items(&state, "trust")?;
                let scores: Vec<(String, i64)> = names
                    .iter()
                    .map(|name| {
                        let value = lookup(support, "voter", "candidate", voter, name)
                            + (lookup(trust, "agent", "target", voter, name) * trust_weight)
                                .div_euclid(1000);
                        (name.clone(), value)
                    })
                    .collect();
                let best = scores.iter().map(|(_, score)| *score).max().unwrap_or(0);
                if best >= turnout_min {
                    let tied: Vec<String> = scores
                        .iter()
                        .filter(|(_, score)| *score == best)
                        .map(|(name, _)| name.clone())
                        .collect();
                    let mut index = 0;
                    if tied.len() > 1 {
                        index = ctx.draw(&format!("civics:{event_id}:{voter}"), tied.len() as i64)?
                            as usize;
                    }
                    choice = Some(tied[index].clone());
                }
            }
            match &choice {
                None => abstained += 1,
                Some(name) => *tally.entry(name.clone()).or_insert(0) += 1,
            }
            choices.insert(voter.clone(), choice);
        }
        let mut winner: Option<String> = None;
        let mut tie_break = false;
        let top = tally.values().copied().max().unwrap_or(0);
        if top > 0 {
            let leaders: Vec<String> = names
                .iter()
                .filter(|name| tally.get(*name) == Some(&top))
                .cloned()
                .collect();
            let mut index = 0;
            if leaders.len() > 1 {
                tie_break = true;
                index = ctx.draw(&format!("civics:{event_id}:tie"), leaders.len() as i64)? as usize;
            }
            winner = Some(leaders[index].clone());
        }
        let mut enacted = Value::Null;
        if let Some(name) = &winner {
            state["holder"] = json!(name);
            let platform = candidates
                .iter()
                .find(|item| text_of(item, "agent") == name)
                .ok_or(SubsystemError)?;
            if let Some(rule) = platform.get("rule").and_then(Value::as_str) {
                let value = get_i64(platform, "value")?;
                let previous = state["rules"]
                    .get(rule)
                    .and_then(Value::as_i64)
                    .ok_or(SubsystemError)?;
                state["rules"][rule] = json!(value);
                items_mut(&mut state, "laws")?.push(json!({
                    "id": format!("{event_id}_platform"),
                    "tick": ctx.tick,
                    "proposer": name,
                    "rule": rule,
                    "value": value,
                    "previous": previous,
                    "passed": true,
                }));
                enacted = json!({"rule": rule, "value": value, "previous": previous});
            }
        }
        let tally_list: Vec<Value> = names
            .iter()
            .map(|name| json!({"candidate": name, "votes": tally.get(name).copied().unwrap_or(0)}))
            .collect();
        items_mut(&mut state, "elections")?.push(json!({
            "id": event_id,
            "tick": ctx.tick,
            "winner": winner,
            "tally": tally_list,
            "abstained": abstained,
            "tie_break": tie_break,
        }));
        state["candidates"] = json!([]);
        let outcome = match &winner {
            Some(name) => format!("{name} won."),
            None => "nobody was elected.".to_string(),
        };
        let mut effects: Vec<Value> = Vec::new();
        for voter in perceivers(event, ctx) {
            let choice = choices.get(&voter).cloned().flatten();
            let text = match &choice {
                None => format!("I did not vote for {office}; {outcome}"),
                Some(name) => format!("I voted for {name} for {office}; {outcome}"),
            };
            let memory_id = format!("{event_id}_{voter}");
            effects.push(memory(
                memory_id.clone(),
                &voter,
                "episodic",
                text,
                &event_id,
                600,
                300,
            ));
            let Some(name) = &winner else {
                continue;
            };
            if &voter == name {
                effects.push(json!({
                    "type": "emotion",
                    "agent": voter,
                    "appraisal": "gift",
                    "intensity": 400,
                    "source_memory_id": memory_id,
                }));
            } else if choice.as_ref() == Some(name) {
                effects.push(relationship(&voter, name, 10, 20, &memory_id));
            }
        }
        let derived = json!({
            "id": format!("{event_id}_result"),
            "kind": "civics.result",
            "tick": ctx.tick,
            "election": event_id,
            "office": office,
            "winner": winner,
            "tally": tally_list,
            "abstained": abstained,
            "tie_break": tie_break,
            "enacted": enacted,
            "visible_to": voters,
        });
        Ok(Outcome {
            state,
            events: vec![derived],
            effects,
        })
    }

    fn law(&self, mut state: Value, event: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let event_id = get_str(event, "id")?;
        let proposer = get_str(event, "proposer")?;
        let rule = get_str(event, "rule")?;
        let value = get_i64(event, "value")?;
        let previous = state["rules"]
            .get(&rule)
            .and_then(Value::as_i64)
            .ok_or(SubsystemError)?;
        let passed = ctx.is_active(&proposer) && state["holder"].as_str() == Some(&proposer);
        if passed {
            state["rules"][&rule] = json!(value);
        }
        items_mut(&mut state, "laws")?.push(json!({
            "id": event_id,
            "tick": ctx.tick,
            "proposer": proposer,
            "rule": rule,
            "value": value,
            "previous": previous,
            "passed": passed,
        }));
        let verdict = if passed { "passed" } else { "failed" };
        let effects: Vec<Value> = perceivers(event, ctx)
            .iter()
            .map(|agent| {
                memory(
                    format!("{event_id}_{agent}"),
                    agent,
                    "social",
                    format!("{proposer} proposed {rule} = {value} (was {previous}); it {verdict}."),
                    &event_id,
                    400,
                    200,
                )
            })
            .collect();
        let derived = json!({
            "id": format!("{event_id}_result"),
            "kind": "civics.law_result",
            "tick": ctx.tick,
            "law": event_id,
            "proposer": proposer,
            "rule": rule,
            "value": value,
            "previous": previous,
            "passed": passed,
        });
        Ok(Outcome {
            state,
            events: vec![derived],
            effects,
        })
    }

    fn offense(
        &self,
        mut state: Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let agent = get_str(event, "agent")?;
        if !ctx.is_active(&agent) {
            return Ok(Outcome::unchanged(state));
        }
        let event_id = get_str(event, "id")?;
        state["offenses"] = json!(get_i64(&state, "offenses")? + 1);
        let fine = state["rules"]
            .get("fine")
            .and_then(Value::as_i64)
            .ok_or(SubsystemError)?;
        let treasury = get_str(config, "treasury")?;
        let charged = fine > 0 && agent != treasury;
        let mut effects: Vec<Value> = Vec::new();
        if charged {
            effects.push(json!({
                "type": "transfer",
                "from": agent,
                "to": treasury,
                "amount": fine,
                "up_to": true,
                "event_id": format!("{event_id}_fine"),
            }));
        }
        let own = format!("{event_id}_{agent}");
        effects.push(memory(
            own.clone(),
            &agent,
            "episodic",
            if charged {
                format!("I broke a rule and was fined {fine}.")
            } else {
                "I broke a rule; no fine applies.".to_string()
            },
            &event_id,
            500,
            400,
        ));
        if let Some(holder) = state["holder"].as_str()
            && charged
            && holder != agent
        {
            effects.push(relationship(&agent, holder, -40, -20, &own));
        }
        let charged_fine = if charged { fine } else { 0 };
        for other in perceivers(event, ctx) {
            if other != agent {
                effects.push(memory(
                    format!("{event_id}_{other}"),
                    &other,
                    "social",
                    format!("{agent} broke a rule (fine {charged_fine})."),
                    &event_id,
                    300,
                    100,
                ));
            }
        }
        Ok(Outcome {
            state,
            events: Vec::new(),
            effects,
        })
    }
}

impl Subsystem for Civics {
    fn name(&self) -> &'static str {
        "civics"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["campaign", "candidacy", "election", "law", "offense"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["office", "treasury", "holder", "leanings", "ties"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let office = match raw.get("office") {
            None => "warden".to_string(),
            Some(Value::String(office)) if valid_id(office) && office.len() <= 64 => {
                office.clone()
            }
            Some(_) => return Err(SubsystemError),
        };
        if !info.known(raw.get("treasury")) {
            return Err(SubsystemError);
        }
        let holder = match raw.get("holder") {
            None | Some(Value::Null) => Value::Null,
            Some(value) if info.known(Some(value)) => value.clone(),
            Some(_) => return Err(SubsystemError),
        };
        let mut normalized = Map::new();
        normalized.insert("office".into(), json!(office));
        normalized.insert("treasury".into(), raw["treasury"].clone());
        normalized.insert("holder".into(), holder);
        normalized.insert(
            "leanings".into(),
            Value::Array(pairs(
                raw.get("leanings"),
                info,
                "voter",
                "candidate",
                "support",
                0,
            )?),
        );
        normalized.insert(
            "ties".into(),
            Value::Array(pairs(raw.get("ties"), info, "agent", "target", "trust", -1000)?),
        );
        for (key, default, min, max) in DEFAULTS {
            normalized.insert(key.into(), json!(bounded(raw.get(key), Some(default), min, max)?));
        }
        Ok(Value::Object(normalized))
    }

    fn initial_state(&self, config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        Ok(json!({
            "holder": config.get("holder").cloned().unwrap_or(Value::Null),
            "rules": {
                "tax_rate": get_i64(config, "tax_rate")?,
                "fine": get_i64(config, "fine")?,
            },
            "candidates": [],
            "support": items(config, "leanings")?.clone(),
            "trust": items(config, "ties")?.clone(),
            "elections": [],
            "laws": [],
            "offenses": 0,
            "levies": 0,
        }))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        _config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        let visible = event.get("visible_to").filter(|value| !value.is_null());
        let involved: Vec<Value> = match kind {
            "candidacy" => {
                if !info.known(event.get("agent")) {
                    return Err(SubsystemError);
                }
                if event.get("rule").is_some() {
                    rule_value(event)?;
                } else if event.get("value").is_some() {
                    return Err(SubsystemError);
                }
                vec![event["agent"].clone()]
            }
            "campaign" => {
                let candidate = event.get("candidate").cloned().unwrap_or(Value::Null);
                if !info.known(Some(&candidate)) {
                    return Err(SubsystemError);
                }
                people(event.get("audience"), info, &candidate)?;
                let mut involved = vec![candidate];
                involved.extend(items(event, "audience")?.iter().cloned());
                involved
            }
            "election" => {
                if visible.is_some() {
                    return Err(SubsystemError);
                }
                Vec::new()
            }
            "law" => {
                if !info.known(event.get("proposer")) {
                    return Err(SubsystemError);
                }
                rule_value(event)?;
                vec![event["proposer"].clone()]
            }
            "offense" => {
                if !info.known(event.get("agent")) {
                    return Err(SubsystemError);
                }
                vec![event["agent"].clone()]
            }
            _ => return Err(SubsystemError),
        };
        if let Some(Value::Array(list)) = visible
            && involved.iter().any(|item| !list.contains(item))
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
        let state = state.clone();
        match kind {
            "candidacy" => self.candidacy(state, config, event, ctx),
            "campaign" => self.campaign(state, config, event, ctx),
            "election" => self.election(state, config, event, ctx),
            "law" => self.law(state, event, ctx),
            "offense" => self.offense(state, config, event, ctx),
            _ => Err(SubsystemError),
        }
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = state.clone();
        let rate = next["rules"]
            .get("tax_rate")
            .and_then(Value::as_i64)
            .ok_or(SubsystemError)?;
        let treasury = get_str(config, "treasury")?;
        let every = get_i64(config, "tax_every")?;
        if rate <= 0 || ctx.tick <= 0 || ctx.tick % every != 0 || !ctx.is_active(&treasury) {
            return Ok(Outcome::unchanged(next));
        }
        let mut levied: Vec<Value> = Vec::new();
        let mut effects: Vec<Value> = Vec::new();
        for agent in &ctx.agents {
            if !agent.active || agent.agent_id == treasury || agent.balance <= 0 {
                continue;
            }
            let amount = (agent.balance * rate).div_euclid(1000).min(MAX_AMOUNT);
            if amount < 1 {
                continue;
            }
            effects.push(json!({
                "type": "transfer",
                "from": agent.agent_id,
                "to": treasury,
                "amount": amount,
                "up_to": true,
                "event_id": format!("civics_tax_{}_{}", ctx.tick, levied.len()),
            }));
            levied.push(json!({"agent": agent.agent_id, "amount": amount}));
        }
        if levied.is_empty() {
            return Ok(Outcome::unchanged(next));
        }
        next["levies"] = json!(get_i64(&next, "levies")? + 1);
        let mut visible: Vec<String> = levied
            .iter()
            .map(|item| text_of(item, "agent").to_string())
            .collect();
        visible.push(treasury.clone());
        visible.sort();
        visible.dedup();
        let derived = json!({
            "id": format!("civics_tax_{}", ctx.tick),
            "kind": "civics.tax",
            "tick": ctx.tick,
            "rate": rate,
            "treasury": treasury,
            "levied": levied,
            "visible_to": visible,
        });
        Ok(Outcome {
            state: next,
            events: vec![derived],
            effects,
        })
    }
}
