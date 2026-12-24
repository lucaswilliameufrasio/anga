//! Health: contagious illness with incubation, severity, recovery and immunity.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/health.py`. Residents
//! who share a place (configured `places` and, with `proximity`, the same
//! world place) may infect each other every tick; an exposed resident falls
//! ill after `incubation` ticks with severity 1..=3, recovers after enough
//! progress (one per tick, plus rest and care bonuses) and is then immune
//! for `immunity` ticks (0 = for life). Resting residents do not spread the
//! illness; a sick employee who rests (or is severely ill) keeps only
//! `sick_pay` permille of the wage. Exposure is invisible.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Map, Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, valid_id,
};

const DEFAULTS: [(&str, i64, i64, i64); 8] = [
    ("incubation", 2, 0, 100),
    ("duration", 6, 1, 1000),
    ("contagion", 150, 0, 1000),
    ("immunity", 0, 0, 10_000),
    ("rest_bonus", 1, 0, 10),
    ("care_bonus", 2, 0, 100),
    ("care_risk", 100, 0, 1000),
    ("sick_pay", 0, 0, 1000),
];
const MAX_PLACES: usize = 64;
const MAX_MEMBERS: usize = 64;
const MAX_FEE: i64 = 1_000_000;

pub struct Health;

type Case = Map<String, Value>;

struct State {
    infections: i64,
    recoveries: i64,
    cases: Vec<Case>,
}

impl State {
    fn parse(value: &Value) -> SubsystemResult<Self> {
        let cases = value
            .get("cases")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .map(|item| item.as_object().cloned().ok_or(SubsystemError))
            .collect::<SubsystemResult<Vec<_>>>()?;
        Ok(Self {
            infections: get_i64(value, "infections")?,
            recoveries: get_i64(value, "recoveries")?,
            cases,
        })
    }

    fn value(&self) -> Value {
        let cases: Vec<Value> = self.cases.iter().cloned().map(Value::Object).collect();
        json!({
            "infections": self.infections,
            "recoveries": self.recoveries,
            "cases": cases,
        })
    }

    fn position(&self, agent: &str) -> Option<usize> {
        self.cases
            .iter()
            .position(|case| case.get("agent").and_then(Value::as_str) == Some(agent))
    }

    fn susceptible(&self, agent: &str, tick: i64) -> bool {
        let Some(index) = self.position(agent) else {
            return true;
        };
        let case = &self.cases[index];
        status(case) == "recovered"
            && case
                .get("immune_until")
                .and_then(Value::as_i64)
                .is_some_and(|until| until < tick)
    }

    #[allow(clippy::too_many_arguments)]
    fn expose(
        &mut self,
        config: &Value,
        ctx: &Context,
        agent: &str,
        severity: i64,
        source: Option<&str>,
        place: Option<&str>,
    ) -> SubsystemResult<()> {
        let missed = self
            .position(agent)
            .map_or(0, |index| int(&self.cases[index], "missed_work"));
        self.cases
            .retain(|case| case.get("agent").and_then(Value::as_str) != Some(agent));
        let case = json!({
            "agent": agent,
            "status": "exposed",
            "severity": severity,
            "since": ctx.tick,
            "progress": 0,
            "needed": needed(config, severity)?,
            "source": source,
            "place": place,
            "resting_until": 0,
            "immune_until": null,
            "cared": 0,
            "missed_work": missed,
        });
        self.cases
            .push(case.as_object().cloned().ok_or(SubsystemError)?);
        self.cases.sort_by(|a, b| {
            let left = a.get("agent").and_then(Value::as_str).unwrap_or("");
            let right = b.get("agent").and_then(Value::as_str).unwrap_or("");
            left.cmp(right)
        });
        self.infections += 1;
        Ok(())
    }
}

fn status(case: &Case) -> &str {
    case.get("status").and_then(Value::as_str).unwrap_or("")
}

fn int(case: &Case, key: &str) -> i64 {
    case.get(key).and_then(Value::as_i64).unwrap_or(0)
}

fn setting(config: &Value, key: &str) -> SubsystemResult<i64> {
    get_i64(config, key)
}

fn needed(config: &Value, severity: i64) -> SubsystemResult<i64> {
    let duration = setting(config, "duration")?;
    Ok(duration + (severity - 1) * duration / 2)
}

fn draw_severity(ctx: &Context, agent: &str) -> SubsystemResult<i64> {
    Ok(1 + ctx.draw(&format!("health:severity:{agent}"), 3)?)
}

fn memory(
    memory_id: String,
    agent: &str,
    kind: &str,
    text: &str,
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

fn perception(agent: &str, event_id: &str, text: &str) -> Value {
    json!({
        "type": "perception",
        "agent": agent,
        "event_id": event_id,
        "source": "direct",
        "speaker": null,
        "text": text,
    })
}

/// Shared places (configured and, optionally, world places), sorted by ID.
fn groups(config: &Value, ctx: &Context) -> SubsystemResult<Vec<(String, Vec<String>)>> {
    let mut result: Vec<(String, Vec<String>)> = Vec::new();
    for place in config
        .get("places")
        .and_then(Value::as_array)
        .ok_or(SubsystemError)?
    {
        let members = place
            .get("members")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
            .collect::<SubsystemResult<Vec<_>>>()?;
        result.push((get_str(place, "id")?, members));
    }
    let proximity = config
        .get("proximity")
        .and_then(Value::as_bool)
        .ok_or(SubsystemError)?;
    if proximity && let Some(world) = ctx.world.as_ref().filter(|world| world.is_object()) {
        let mut located: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for resident in world
            .get("residents")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
        {
            if let Some(place_id) = resident.get("place_id").and_then(Value::as_str) {
                located
                    .entry(format!("@{place_id}"))
                    .or_default()
                    .push(get_str(resident, "agent_id")?);
            }
        }
        for (key, mut members) in located {
            members.sort();
            result.push((key, members));
        }
    }
    result.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(result)
}

fn place_mates(places: &[(String, Vec<String>)], agent: &str, ctx: &Context) -> Vec<String> {
    let mut mates: BTreeSet<String> = BTreeSet::new();
    for (_, members) in places {
        if members.iter().any(|member| member == agent) {
            mates.extend(
                members
                    .iter()
                    .filter(|member| member.as_str() != agent)
                    .cloned(),
            );
        }
    }
    mates
        .into_iter()
        .filter(|mate| ctx.is_active(mate))
        .collect()
}

/// A visible change of health: the resident and active place-mates see it.
#[allow(clippy::too_many_arguments)]
fn announce(
    events: &mut Vec<Value>,
    effects: &mut Vec<Value>,
    places: &[(String, Vec<String>)],
    ctx: &Context,
    agent: &str,
    event_id: &str,
    kind: &str,
    extra: (&str, i64),
    own_text: &str,
    seen_text: &str,
    value: &str,
    importance: i64,
) {
    let mates = place_mates(places, agent, ctx);
    let mut witnesses: Vec<String> = mates.clone();
    witnesses.push(agent.to_string());
    witnesses.sort();
    let mut event = json!({
        "id": event_id,
        "kind": kind,
        "tick": ctx.tick,
        "agent": agent,
        "visible_to": witnesses,
    });
    event[extra.0] = json!(extra.1);
    events.push(event);
    for witness in &witnesses {
        let text = if witness == agent { own_text } else { seen_text };
        effects.push(perception(witness, event_id, text));
    }
    effects.push(memory(
        format!("{event_id}_{agent}"),
        agent,
        "episodic",
        own_text,
        event_id,
        importance,
        400,
    ));
    for mate in &mates {
        let mate_memory = format!("{event_id}_{mate}");
        effects.push(memory(
            mate_memory.clone(),
            mate,
            "social",
            seen_text,
            event_id,
            400,
            200,
        ));
        effects.push(json!({
            "type": "belief",
            "agent": mate,
            "subject": agent,
            "predicate": "health",
            "value": value,
            "confidence": 900,
            "evidence_memory_id": mate_memory,
        }));
    }
}

fn strings(value: Option<&Value>) -> SubsystemResult<Vec<String>> {
    value
        .and_then(Value::as_array)
        .ok_or(SubsystemError)?
        .iter()
        .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
        .collect()
}

impl Health {
    fn care(
        &self,
        mut state: State,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let event_id = get_str(event, "id")?;
        let caregiver = get_str(event, "caregiver")?;
        let patient = get_str(event, "patient")?;
        let fee = event.get("fee").and_then(Value::as_i64).unwrap_or(0);
        if !ctx.is_active(&caregiver) || !ctx.is_active(&patient) {
            return Ok(Outcome::unchanged(state.value()));
        }
        let caregiver_memory = format!("{event_id}_{caregiver}");
        let patient_memory = format!("{event_id}_{patient}");
        let index = state
            .position(&patient)
            .filter(|index| status(&state.cases[*index]) == "sick");
        let Some(index) = index else {
            let effects = vec![
                memory(
                    caregiver_memory,
                    &caregiver,
                    "episodic",
                    &format!("I visited {patient}, who was not ill."),
                    &event_id,
                    300,
                    100,
                ),
                memory(
                    patient_memory,
                    &patient,
                    "episodic",
                    &format!("{caregiver} came to check on me."),
                    &event_id,
                    300,
                    200,
                ),
            ];
            return Ok(Outcome {
                state: state.value(),
                events: Vec::new(),
                effects,
            });
        };
        let progress = int(&state.cases[index], "progress") + setting(config, "care_bonus")?;
        let cared = int(&state.cases[index], "cared") + 1;
        let needed_points = int(&state.cases[index], "needed");
        state.cases[index].insert("progress".into(), json!(progress));
        state.cases[index].insert("cared".into(), json!(cared));
        let mut caught = false;
        if state.susceptible(&caregiver, ctx.tick) {
            caught = ctx.chance(
                &format!("health:care:{event_id}:{caregiver}"),
                setting(config, "care_risk")?,
            )?;
            if caught {
                let severity = draw_severity(ctx, &caregiver)?;
                state.expose(
                    config,
                    ctx,
                    &caregiver,
                    severity,
                    Some(&patient),
                    Some("care"),
                )?;
            }
        }
        let mut effects = vec![
            memory(
                caregiver_memory,
                &caregiver,
                "episodic",
                &format!("I cared for {patient}, who is ill."),
                &event_id,
                500,
                200,
            ),
            memory(
                patient_memory.clone(),
                &patient,
                "episodic",
                &format!("{caregiver} cared for me while I was ill."),
                &event_id,
                700,
                500,
            ),
            json!({
                "type": "relationship",
                "agent": patient,
                "target": caregiver,
                "trust": 80,
                "affection": 60,
                "attraction": 0,
                "evidence_memory_id": patient_memory,
            }),
            json!({
                "type": "emotion",
                "agent": patient,
                "appraisal": "gift",
                "intensity": 400,
                "source_memory_id": patient_memory,
            }),
        ];
        if fee > 0 {
            effects.push(json!({
                "type": "transfer",
                "from": patient,
                "to": caregiver,
                "amount": fee,
                "up_to": true,
                "event_id": format!("{event_id}_fee"),
            }));
        }
        let mut visible = vec![caregiver.clone(), patient.clone()];
        visible.sort();
        let derived = json!({
            "id": format!("{event_id}_care"),
            "kind": "health.cared",
            "tick": ctx.tick,
            "care_id": event_id,
            "caregiver": caregiver,
            "patient": patient,
            "progress": progress,
            "needed": needed_points,
            "caregiver_exposed": caught,
            "visible_to": visible,
        });
        Ok(Outcome {
            state: state.value(),
            events: vec![derived],
            effects,
        })
    }
}

impl Subsystem for Health {
    fn name(&self) -> &'static str {
        "health"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["infect", "rest", "care"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["places", "immune", "proximity"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let places_raw = match raw.get("places") {
            None => Vec::new(),
            Some(Value::Array(items)) if items.len() <= MAX_PLACES => items.clone(),
            Some(_) => return Err(SubsystemError),
        };
        let mut places: Vec<(String, Vec<String>)> = Vec::new();
        for item in &places_raw {
            let map = object(item)?;
            only_keys(map, &["id", "members"])?;
            let place_id = map
                .get("id")
                .and_then(Value::as_str)
                .filter(|id| valid_id(id) && !id.starts_with('@'))
                .ok_or(SubsystemError)?;
            if places.iter().any(|(id, _)| id == place_id) {
                return Err(SubsystemError);
            }
            let members = match map.get("members") {
                Some(Value::Array(items)) if !items.is_empty() && items.len() <= MAX_MEMBERS => {
                    items
                }
                _ => return Err(SubsystemError),
            };
            let mut unique: Vec<String> = Vec::new();
            for member in members {
                if !info.known(Some(member)) {
                    return Err(SubsystemError);
                }
                let id = member.as_str().ok_or(SubsystemError)?.to_string();
                if unique.contains(&id) {
                    return Err(SubsystemError);
                }
                unique.push(id);
            }
            unique.sort();
            places.push((place_id.to_string(), unique));
        }
        places.sort_by(|a, b| a.0.cmp(&b.0));
        let immune_raw = match raw.get("immune") {
            None => Vec::new(),
            Some(Value::Array(items)) => items.clone(),
            Some(_) => return Err(SubsystemError),
        };
        let mut immune: Vec<String> = Vec::new();
        for agent in &immune_raw {
            if !info.known(Some(agent)) {
                return Err(SubsystemError);
            }
            let id = agent.as_str().ok_or(SubsystemError)?.to_string();
            if immune.contains(&id) {
                return Err(SubsystemError);
            }
            immune.push(id);
        }
        immune.sort();
        let proximity = match raw.get("proximity") {
            None => true,
            Some(Value::Bool(flag)) => *flag,
            Some(_) => return Err(SubsystemError),
        };
        let places_value: Vec<Value> = places
            .into_iter()
            .map(|(id, members)| json!({"id": id, "members": members}))
            .collect();
        let mut normalized = json!({
            "places": places_value,
            "immune": immune,
            "proximity": proximity,
        });
        for (key, default, min, max) in DEFAULTS {
            normalized[key] = json!(bounded(raw.get(key), Some(default), min, max)?);
        }
        Ok(normalized)
    }

    fn initial_state(&self, config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        let cases: Vec<Value> = strings(config.get("immune"))?
            .into_iter()
            .map(|agent| {
                json!({
                    "agent": agent,
                    "status": "recovered",
                    "severity": 0,
                    "since": 0,
                    "progress": 0,
                    "needed": 0,
                    "source": null,
                    "place": null,
                    "resting_until": 0,
                    "immune_until": null,
                    "cared": 0,
                    "missed_work": 0,
                })
            })
            .collect();
        Ok(json!({"infections": 0, "recoveries": 0, "cases": cases}))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        _config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        let involved: Vec<&Value> = match kind {
            "infect" => {
                if !info.known(event.get("agent")) {
                    return Err(SubsystemError);
                }
                if let Some(severity) = event.get("severity") {
                    bounded(Some(severity), None, 1, 3)?;
                }
                return Ok(());
            }
            "rest" => {
                let agent = event.get("agent");
                if !info.known(agent) {
                    return Err(SubsystemError);
                }
                let until = bounded(event.get("until"), None, 1, info.last_tick)?;
                let tick = event
                    .get("tick")
                    .and_then(Value::as_i64)
                    .ok_or(SubsystemError)?;
                if until < tick {
                    return Err(SubsystemError);
                }
                vec![agent.ok_or(SubsystemError)?]
            }
            "care" => {
                let caregiver = event.get("caregiver");
                let patient = event.get("patient");
                if !info.known(caregiver) || !info.known(patient) || caregiver == patient {
                    return Err(SubsystemError);
                }
                if let Some(fee) = event.get("fee") {
                    bounded(Some(fee), None, 0, MAX_FEE)?;
                }
                vec![caregiver.ok_or(SubsystemError)?, patient.ok_or(SubsystemError)?]
            }
            _ => return Err(SubsystemError),
        };
        // Memories cite the event, so the residents involved must perceive it.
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
        let mut next = State::parse(state)?;
        let event_id = get_str(event, "id")?;
        match kind {
            "infect" => {
                let agent = get_str(event, "agent")?;
                if ctx.is_active(&agent) && next.susceptible(&agent, ctx.tick) {
                    let severity = match event.get("severity").and_then(Value::as_i64) {
                        Some(severity) => severity,
                        None => draw_severity(ctx, &agent)?,
                    };
                    next.expose(config, ctx, &agent, severity, None, None)?;
                }
                Ok(Outcome::unchanged(next.value()))
            }
            "rest" => {
                let agent = get_str(event, "agent")?;
                if !ctx.is_active(&agent) {
                    return Ok(Outcome::unchanged(next.value()));
                }
                let until = get_i64(event, "until")?;
                if let Some(index) = next.position(&agent) {
                    next.cases[index].insert("resting_until".into(), json!(until));
                }
                let effect = memory(
                    format!("{event_id}_{agent}"),
                    &agent,
                    "episodic",
                    &format!("I stayed home to rest until tick {until}."),
                    &event_id,
                    400,
                    200,
                );
                Ok(Outcome {
                    state: next.value(),
                    events: Vec::new(),
                    effects: vec![effect],
                })
            }
            "care" => self.care(next, config, event, ctx),
            _ => Err(SubsystemError),
        }
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = State::parse(state)?;
        let tick = ctx.tick;
        // Severity and resting flag of every active sick resident at the start.
        let mut sick_at_start: BTreeMap<String, (i64, bool)> = BTreeMap::new();
        for case in &next.cases {
            let agent = case.get("agent").and_then(Value::as_str).unwrap_or("");
            if status(case) == "sick" && ctx.is_active(agent) {
                sick_at_start.insert(
                    agent.to_string(),
                    (int(case, "severity"), int(case, "resting_until") >= tick),
                );
            }
        }
        let incubation = setting(config, "incubation")?;
        let rest_bonus = setting(config, "rest_bonus")?;
        let immunity = setting(config, "immunity")?;
        let mut onsets: Vec<String> = Vec::new();
        let mut recovered: Vec<String> = Vec::new();
        for case in &mut next.cases {
            let agent = case
                .get("agent")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            if !ctx.is_active(&agent) {
                continue;
            }
            match status(case) {
                "exposed" => {
                    if tick - int(case, "since") >= incubation {
                        case.insert("status".into(), json!("sick"));
                        case.insert("since".into(), json!(tick));
                        onsets.push(agent);
                    }
                }
                "sick" => {
                    let mut gain = 1;
                    if int(case, "resting_until") >= tick {
                        gain += rest_bonus;
                    }
                    let progress = int(case, "progress") + gain;
                    case.insert("progress".into(), json!(progress));
                    if progress >= int(case, "needed") {
                        case.insert("status".into(), json!("recovered"));
                        case.insert("since".into(), json!(tick));
                        case.insert("resting_until".into(), json!(0));
                        let until = if immunity == 0 {
                            Value::Null
                        } else {
                            json!(tick + immunity)
                        };
                        case.insert("immune_until".into(), until);
                        recovered.push(agent);
                    }
                }
                _ => {}
            }
        }
        next.recoveries += recovered.len() as i64;
        let places = groups(config, ctx)?;
        let contagion = setting(config, "contagion")?;
        let mut exposures: Vec<Value> = Vec::new();
        let mut exposed_now: BTreeSet<String> = BTreeSet::new();
        for (place_id, members) in &places {
            for source in members {
                let Some((_, resting)) = sick_at_start.get(source) else {
                    continue;
                };
                if *resting || recovered.contains(source) {
                    continue;
                }
                for target in members {
                    if target == source
                        || exposed_now.contains(target)
                        || !ctx.is_active(target)
                        || !next.susceptible(target, tick)
                    {
                        continue;
                    }
                    if !ctx.chance(
                        &format!("health:spread:{place_id}:{source}:{target}"),
                        contagion,
                    )? {
                        continue;
                    }
                    let severity = draw_severity(ctx, target)?;
                    next.expose(config, ctx, target, severity, Some(source), Some(place_id))?;
                    exposed_now.insert(target.clone());
                    exposures.push(json!({"agent": target, "source": source, "place": place_id}));
                }
            }
        }
        let mut events: Vec<Value> = Vec::new();
        let mut effects: Vec<Value> = Vec::new();
        if !exposures.is_empty() {
            // Exposure is invisible: nobody perceives this evaluator record.
            events.push(json!({
                "id": format!("health_exposed_{tick}"),
                "kind": "health.exposed",
                "tick": tick,
                "exposures": exposures,
                "visible_to": [],
            }));
        }
        for agent in &onsets {
            let index = next.position(agent).ok_or(SubsystemError)?;
            let severity = int(&next.cases[index], "severity");
            announce(
                &mut events,
                &mut effects,
                &places,
                ctx,
                agent,
                &format!("health_ill_{agent}_{tick}"),
                "health.ill",
                ("severity", severity),
                &format!("I fell ill with fever and cough (severity {severity}/3)."),
                &format!("I saw {agent} fall ill with fever."),
                "sick",
                500 + 100 * severity,
            );
        }
        for agent in &recovered {
            let index = next.position(agent).ok_or(SubsystemError)?;
            let cared = int(&next.cases[index], "cared");
            announce(
                &mut events,
                &mut effects,
                &places,
                ctx,
                agent,
                &format!("health_recovered_{agent}_{tick}"),
                "health.recovered",
                ("cared", cared),
                "I recovered from the fever.",
                &format!("I saw {agent} recover from the fever."),
                "recovered",
                500,
            );
        }
        let sick_pay = setting(config, "sick_pay")?;
        for event in &ctx.events {
            if event.get("kind").and_then(Value::as_str) != Some("wage") {
                continue;
            }
            let employee = event
                .get("to")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let employer = event
                .get("from")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let Some((severity, resting)) = sick_at_start.get(&employee).copied() else {
                continue;
            };
            if !resting && severity < 3 {
                continue;
            }
            let job_id = event
                .get("job_id")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            let amount = event.get("amount").and_then(Value::as_i64).unwrap_or(0);
            let dock = amount * (1000 - sick_pay) / 1000;
            let index = next.position(&employee).ok_or(SubsystemError)?;
            let missed = int(&next.cases[index], "missed_work") + 1;
            next.cases[index].insert("missed_work".into(), json!(missed));
            let absence_id = format!("health_absence_{job_id}_{tick}");
            let mut pair = vec![employee.clone(), employer.clone()];
            pair.sort();
            events.push(json!({
                "id": absence_id,
                "kind": "health.absence",
                "tick": tick,
                "job_id": job_id,
                "employee": employee,
                "employer": employer,
                "docked": dock,
                "visible_to": pair,
            }));
            for agent in &pair {
                if ctx.is_active(agent) {
                    effects.push(perception(agent, &absence_id, "Off work, ill."));
                }
            }
            if dock > 0 {
                effects.push(json!({
                    "type": "transfer",
                    "from": employee,
                    "to": employer,
                    "amount": dock,
                    "up_to": true,
                    "event_id": format!("health_docked_{job_id}_{tick}"),
                }));
            }
            if ctx.is_active(&employee) {
                effects.push(memory(
                    format!("{absence_id}_{employee}"),
                    &employee,
                    "episodic",
                    &format!(
                        "I was too ill to work for {employer}; {dock} units of my wage were held back."
                    ),
                    &absence_id,
                    600,
                    300,
                ));
            }
            if ctx.is_active(&employer) {
                effects.push(memory(
                    format!("{absence_id}_{employer}"),
                    &employer,
                    "episodic",
                    &format!(
                        "{employee} was too ill to work; I held back {dock} units of the wage."
                    ),
                    &absence_id,
                    500,
                    200,
                ));
            }
        }
        Ok(Outcome {
            state: next.value(),
            events,
            effects,
        })
    }
}
