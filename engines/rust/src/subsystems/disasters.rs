//! Disasters: storms, fires and floods drawn from the run seed.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/disasters.py`. Each
//! configured hazard strikes with probability `chance` permille per tick
//! (`draw(seed, tick, "disasters:<kind>")`), so a lookout can foresee it
//! `warning` ticks ahead and warn residents. A strike (severity 1..=3)
//! damages the sites in its zones (a fire burns one drawn site), the owners
//! pay repairs to the builder with `up_to` transfers (halved when warned),
//! everybody active sees it, warned residents take shelter and unaffected
//! neighbours may send automatic aid to the neediest affected resident. `disasters.strike` forces a strike and
//! `disasters.aid` is scripted mutual aid.

use std::collections::BTreeMap;

use serde_json::{Map, Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, rng, valid_id,
};

const KINDS: [&str; 3] = ["fire", "flood", "storm"];
const DEFAULTS: [(&str, i64, i64, i64); 3] = [
    ("aid_amount", 0, 0, 1_000_000),
    ("aid_min_balance", 0, 0, 1_000_000_000),
    ("repair_per_tick", 50, 0, 1000),
];
const MAX_SITES: usize = 64;
const MAX_ZONES: usize = 16;
const MAX_COST: i64 = 1_000_000;
const MAX_AID: i64 = 1_000_000;
const CONDITION: i64 = 1000;
const DAMAGE_PER_SEVERITY: i64 = 250;

pub struct Disasters;

struct State {
    aid_given: i64,
    sites: Vec<Map<String, Value>>,
    strikes: Vec<Value>,
    warnings: Vec<Value>,
}

impl State {
    fn parse(value: &Value) -> SubsystemResult<Self> {
        let array = |key: &str| -> SubsystemResult<Vec<Value>> {
            value
                .get(key)
                .and_then(Value::as_array)
                .cloned()
                .ok_or(SubsystemError)
        };
        let sites = array("sites")?
            .into_iter()
            .map(|item| item.as_object().cloned().ok_or(SubsystemError))
            .collect::<SubsystemResult<Vec<_>>>()?;
        Ok(Self {
            aid_given: get_i64(value, "aid_given")?,
            sites,
            strikes: array("strikes")?,
            warnings: array("warnings")?,
        })
    }

    fn value(&self) -> Value {
        let sites: Vec<Value> = self.sites.iter().cloned().map(Value::Object).collect();
        json!({
            "aid_given": self.aid_given,
            "sites": sites,
            "strikes": self.strikes,
            "warnings": self.warnings,
        })
    }

    fn warned_for(&self, kind: &str, tick: i64) -> bool {
        self.warnings.iter().any(|item| {
            item.get("hazard").and_then(Value::as_str) == Some(kind)
                && item.get("tick").and_then(Value::as_i64) == Some(tick)
        })
    }
}

fn int(map: &Map<String, Value>, key: &str) -> i64 {
    map.get(key).and_then(Value::as_i64).unwrap_or(0)
}

fn text_of<'a>(map: &'a Map<String, Value>, key: &str) -> &'a str {
    map.get(key).and_then(Value::as_str).unwrap_or("")
}

#[allow(clippy::too_many_arguments)]
fn memory(
    memory_id: String,
    agent: &str,
    kind: &str,
    text: &str,
    event_id: &str,
    importance: i64,
    affect: i64,
    source: &str,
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

fn gift(agent: &str, target: &str, memory_id: &str, intensity: i64) -> [Value; 2] {
    [
        json!({
            "type": "relationship",
            "agent": agent,
            "target": target,
            "trust": 80,
            "affection": 60,
            "attraction": 0,
            "evidence_memory_id": memory_id,
        }),
        json!({
            "type": "emotion",
            "agent": agent,
            "appraisal": "gift",
            "intensity": intensity,
            "source_memory_id": memory_id,
        }),
    ]
}

fn property_of<'a>(ctx: &'a Context, property_id: &str) -> Option<&'a Value> {
    ctx.properties
        .iter()
        .find(|item| item.get("property_id").and_then(Value::as_str) == Some(property_id))
}

fn hazard_of<'a>(config: &'a Value, kind: &str) -> SubsystemResult<&'a Value> {
    config
        .get("hazards")
        .and_then(Value::as_array)
        .ok_or(SubsystemError)?
        .iter()
        .find(|hazard| hazard.get("kind").and_then(Value::as_str) == Some(kind))
        .ok_or(SubsystemError)
}

fn strings(value: Option<&Value>) -> SubsystemResult<Vec<String>> {
    value
        .and_then(Value::as_array)
        .ok_or(SubsystemError)?
        .iter()
        .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
        .collect()
}

/// The lookout and the residents they warn, if active (sorted).
fn listeners(config: &Value, ctx: &Context) -> SubsystemResult<Vec<String>> {
    let Some(lookout) = config.get("lookout").and_then(Value::as_str) else {
        return Ok(Vec::new());
    };
    if !ctx.is_active(lookout) {
        return Ok(Vec::new());
    }
    let mut heard: Vec<String> = strings(config.get("warn_to"))?;
    heard.push(lookout.to_string());
    heard.retain(|agent| ctx.is_active(agent));
    heard.sort();
    heard.dedup();
    Ok(heard)
}

fn perception(agent: &str, event_id: &str, source: &str, speaker: Option<&str>, text: &str) -> Value {
    json!({
        "type": "perception",
        "agent": agent,
        "event_id": event_id,
        "source": source,
        "speaker": speaker,
        "text": text,
    })
}

impl Disasters {
    #[allow(clippy::too_many_arguments, clippy::too_many_lines)]
    fn strike(
        &self,
        state: &mut State,
        config: &Value,
        ctx: &Context,
        hazard: &Value,
        severity: i64,
        base: &str,
        events: &mut Vec<Value>,
        effects: &mut Vec<Value>,
    ) -> SubsystemResult<()> {
        let kind = get_str(hazard, "kind")?;
        let tick = ctx.tick;
        let zones: Option<Vec<String>> = match hazard.get("zones") {
            None | Some(Value::Null) => None,
            zones => Some(strings(zones)?),
        };
        let mut candidates: Vec<usize> = state
            .sites
            .iter()
            .enumerate()
            .filter(|(_, site)| {
                zones
                    .as_ref()
                    .is_none_or(|zones| zones.iter().any(|zone| zone == text_of(site, "zone")))
                    && property_of(ctx, text_of(site, "property_id")).is_some()
            })
            .map(|(index, _)| index)
            .collect();
        if kind == "fire" && !candidates.is_empty() {
            let pick = ctx.draw(&format!("disasters:{base}:site"), candidates.len() as i64)?;
            candidates = vec![candidates[usize::try_from(pick).map_err(|_| SubsystemError)?]];
        }
        let warned = state.warned_for(&kind, tick);
        let builder = get_str(config, "builder")?;
        let cost = get_i64(hazard, "cost")?;
        // (property_id, title, owner, tenant, loss, condition)
        let mut damage: Vec<(String, String, String, Option<String>, i64, i64)> = Vec::new();
        for index in candidates {
            let site = &mut state.sites[index];
            let property_id = text_of(site, "property_id").to_string();
            let prop = property_of(ctx, &property_id).ok_or(SubsystemError)?;
            let mut loss = cost * severity;
            if warned {
                loss /= 2;
            }
            let condition = (int(site, "condition") - DAMAGE_PER_SEVERITY * severity).max(0);
            site.insert("condition".into(), json!(condition));
            let total = int(site, "damage_total") + loss;
            site.insert("damage_total".into(), json!(total));
            damage.push((
                property_id,
                get_str(prop, "title")?,
                get_str(prop, "owner_id")?,
                prop.get("tenant_id")
                    .and_then(Value::as_str)
                    .map(str::to_string),
                loss,
                condition,
            ));
        }
        let damaged: Vec<&str> = damage.iter().map(|item| item.0.as_str()).collect();
        state.strikes.push(json!({
            "hazard": kind,
            "tick": tick,
            "severity": severity,
            "warned": warned,
            "sites": damaged,
        }));
        let witnesses: Vec<String> = ctx
            .agents
            .iter()
            .filter(|item| item.active)
            .map(|item| item.agent_id.clone())
            .collect();
        let damage_value: Vec<Value> = damage
            .iter()
            .map(|(property_id, _, owner, tenant, loss, condition)| {
                json!({
                    "property_id": property_id,
                    "owner": owner,
                    "tenant": tenant,
                    "loss": loss,
                    "condition": condition,
                })
            })
            .collect();
        events.push(json!({
            "id": base,
            "kind": "disasters.struck",
            "tick": tick,
            "hazard": kind,
            "severity": severity,
            "warned": warned,
            "damage": damage_value,
            "visible_to": witnesses,
        }));
        let seen = format!("A {kind} struck the town (severity {severity}/3).");
        for agent in &witnesses {
            effects.push(perception(agent, base, "direct", None, &seen));
        }
        let mut repaired = false;
        let mut losses: BTreeMap<String, i64> = BTreeMap::new();
        for (property_id, title, owner, tenant, loss, _) in &damage {
            if ctx.is_active(owner) {
                *losses.entry(owner.clone()).or_insert(0) += loss;
                if *owner != builder && *loss > 0 {
                    repaired = true;
                    effects.push(json!({
                        "type": "transfer",
                        "from": owner,
                        "to": builder,
                        "amount": loss,
                        "up_to": true,
                        "event_id": format!("{base}_repair_{property_id}"),
                    }));
                }
                let owner_memory = format!("{base}_{property_id}_{owner}");
                effects.push(memory(
                    owner_memory.clone(),
                    owner,
                    "episodic",
                    &format!("The {kind} damaged {title}; repairs cost up to {loss} units."),
                    base,
                    600 + 100 * severity,
                    600,
                    "direct",
                ));
                if !warned {
                    effects.push(json!({
                        "type": "emotion",
                        "agent": owner,
                        "appraisal": "grief",
                        "intensity": 150 * severity,
                        "source_memory_id": owner_memory,
                    }));
                }
            }
            if let Some(tenant) = tenant
                && tenant != owner
                && ctx.is_active(tenant)
            {
                losses.entry(tenant.clone()).or_insert(0);
                let tenant_memory = format!("{base}_{property_id}_{tenant}");
                effects.push(memory(
                    tenant_memory.clone(),
                    tenant,
                    "episodic",
                    &format!("The {kind} damaged {title}, where I live."),
                    base,
                    500 + 100 * severity,
                    500,
                    "direct",
                ));
                if !warned {
                    effects.push(json!({
                        "type": "emotion",
                        "agent": tenant,
                        "appraisal": "grief",
                        "intensity": 100 * severity,
                        "source_memory_id": tenant_memory,
                    }));
                }
            }
        }
        if repaired && ctx.is_active(&builder) {
            effects.push(memory(
                format!("{base}_{builder}"),
                &builder,
                "episodic",
                &format!("I was called to repair the damage of the {kind}."),
                base,
                500,
                200,
                "direct",
            ));
        }
        let shelter = config
            .get("shelter")
            .and_then(Value::as_str)
            .and_then(|id| property_of(ctx, id));
        if warned && let Some(shelter) = shelter {
            let host = get_str(shelter, "owner_id")?;
            let title = get_str(shelter, "title")?;
            for agent in listeners(config, ctx)? {
                let shelter_memory = format!("{base}_{agent}_shelter");
                effects.push(memory(
                    shelter_memory.clone(),
                    &agent,
                    "episodic",
                    &format!("I took shelter at {title} during the {kind}."),
                    base,
                    600,
                    300,
                    "direct",
                ));
                if agent != host {
                    effects.push(json!({
                        "type": "relationship",
                        "agent": agent,
                        "target": host,
                        "trust": 60,
                        "affection": 40,
                        "attraction": 0,
                        "evidence_memory_id": shelter_memory,
                    }));
                }
            }
        }
        let amount = get_i64(config, "aid_amount")?;
        // Automatic aid goes to the neediest affected resident (lowest
        // balance when the hook was called, then ID).
        let mut needy: Vec<(i64, &String)> = losses
            .keys()
            .map(|agent| (ctx.agent(agent).map_or(0, |view| view.balance), agent))
            .collect();
        needy.sort();
        let Some((_, receiver)) = needy.first() else {
            return Ok(());
        };
        if amount <= 0 {
            return Ok(());
        }
        let receiver = (*receiver).clone();
        let min_balance = get_i64(config, "aid_min_balance")?;
        for view in &ctx.agents {
            let giver = &view.agent_id;
            if !view.active || losses.contains_key(giver) || view.balance < min_balance {
                continue;
            }
            state.aid_given += amount;
            let aid_id = format!("{base}_aid_{giver}");
            let receiver_memory = format!("{aid_id}_{receiver}");
            effects.push(json!({
                "type": "transfer",
                "from": giver,
                "to": receiver,
                "amount": amount,
                "up_to": true,
                "event_id": aid_id,
            }));
            effects.push(memory(
                format!("{aid_id}_{giver}"),
                giver,
                "episodic",
                &format!("I sent {receiver} up to {amount} units after the {kind}."),
                base,
                500,
                300,
                "direct",
            ));
            effects.push(memory(
                receiver_memory.clone(),
                &receiver,
                "episodic",
                &format!("{giver} sent me up to {amount} units after the {kind}."),
                base,
                700,
                500,
                "direct",
            ));
            effects.extend(gift(&receiver, giver, &receiver_memory, 300));
        }
        Ok(())
    }
}

impl Subsystem for Disasters {
    fn name(&self) -> &'static str {
        "disasters"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["strike", "aid"]
    }

    #[allow(clippy::too_many_lines)]
    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["builder", "hazards", "sites", "lookout", "warn_to", "shelter"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let builder = raw.get("builder");
        if !info.known(builder) {
            return Err(SubsystemError);
        }
        let sites_raw = match raw.get("sites") {
            Some(Value::Array(items)) if !items.is_empty() && items.len() <= MAX_SITES => items,
            _ => return Err(SubsystemError),
        };
        let mut sites: Vec<(String, String)> = Vec::new();
        for item in sites_raw {
            let map = object(item)?;
            only_keys(map, &["property_id", "zone"])?;
            let property_id = map
                .get("property_id")
                .and_then(Value::as_str)
                .filter(|id| valid_id(id))
                .ok_or(SubsystemError)?;
            let zone = map
                .get("zone")
                .and_then(Value::as_str)
                .filter(|id| valid_id(id))
                .ok_or(SubsystemError)?;
            if sites.iter().any(|(id, _)| id == property_id) {
                return Err(SubsystemError);
            }
            sites.push((property_id.to_string(), zone.to_string()));
        }
        sites.sort();
        let hazards_raw = match raw.get("hazards") {
            Some(Value::Array(items)) if !items.is_empty() && items.len() <= KINDS.len() => items,
            _ => return Err(SubsystemError),
        };
        let mut hazards: Vec<(String, Value)> = Vec::new();
        for item in hazards_raw {
            let map = object(item)?;
            only_keys(
                map,
                &["kind", "chance", "cost", "zones", "warning", "from_tick"],
            )?;
            let kind = map
                .get("kind")
                .and_then(Value::as_str)
                .filter(|kind| KINDS.contains(kind))
                .ok_or(SubsystemError)?;
            if hazards.iter().any(|(existing, _)| existing == kind) {
                return Err(SubsystemError);
            }
            let zones = match map.get("zones") {
                None | Some(Value::Null) => Value::Null,
                Some(Value::Array(items)) if !items.is_empty() && items.len() <= MAX_ZONES => {
                    let mut zones: Vec<String> = Vec::new();
                    for zone in items {
                        let zone = zone
                            .as_str()
                            .filter(|zone| valid_id(zone))
                            .ok_or(SubsystemError)?;
                        if zones.iter().any(|existing| existing == zone) {
                            return Err(SubsystemError);
                        }
                        zones.push(zone.to_string());
                    }
                    zones.sort();
                    json!(zones)
                }
                Some(_) => return Err(SubsystemError),
            };
            hazards.push((
                kind.to_string(),
                json!({
                    "kind": kind,
                    "chance": bounded(map.get("chance"), None, 0, 1000)?,
                    "cost": bounded(map.get("cost"), None, 1, MAX_COST)?,
                    "zones": zones,
                    "warning": bounded(map.get("warning"), Some(0), 0, 24)?,
                    "from_tick": bounded(map.get("from_tick"), Some(1), 1, 1_000_000)?,
                }),
            ));
        }
        hazards.sort_by(|a, b| a.0.cmp(&b.0));
        let lookout = match raw.get("lookout") {
            None | Some(Value::Null) => None,
            value if info.known(value) => value.and_then(Value::as_str),
            _ => return Err(SubsystemError),
        };
        let warn_raw = match raw.get("warn_to") {
            None => Vec::new(),
            Some(Value::Array(items)) => items.clone(),
            Some(_) => return Err(SubsystemError),
        };
        let mut warn_to: Vec<String> = Vec::new();
        for agent in &warn_raw {
            if !info.known(Some(agent)) {
                return Err(SubsystemError);
            }
            let id = agent.as_str().ok_or(SubsystemError)?;
            if warn_to.iter().any(|existing| existing == id) || Some(id) == lookout {
                return Err(SubsystemError);
            }
            warn_to.push(id.to_string());
        }
        if !warn_to.is_empty() && lookout.is_none() {
            return Err(SubsystemError);
        }
        warn_to.sort();
        let shelter = match raw.get("shelter") {
            None | Some(Value::Null) => None,
            Some(Value::String(id)) if valid_id(id) => Some(id.clone()),
            Some(_) => return Err(SubsystemError),
        };
        let sites_value: Vec<Value> = sites
            .into_iter()
            .map(|(property_id, zone)| json!({"property_id": property_id, "zone": zone}))
            .collect();
        let hazards_value: Vec<Value> = hazards.into_iter().map(|(_, value)| value).collect();
        let mut normalized = json!({
            "builder": builder,
            "hazards": hazards_value,
            "sites": sites_value,
            "lookout": lookout,
            "warn_to": warn_to,
            "shelter": shelter,
        });
        for (key, default, min, max) in DEFAULTS {
            normalized[key] = json!(bounded(raw.get(key), Some(default), min, max)?);
        }
        Ok(normalized)
    }

    fn initial_state(&self, config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        let sites: Vec<Value> = config
            .get("sites")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .map(|site| {
                Ok(json!({
                    "property_id": get_str(site, "property_id")?,
                    "zone": get_str(site, "zone")?,
                    "condition": CONDITION,
                    "damage_total": 0,
                }))
            })
            .collect::<SubsystemResult<_>>()?;
        Ok(json!({"aid_given": 0, "sites": sites, "strikes": [], "warnings": []}))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        match kind {
            "strike" => {
                let hazard = event.get("hazard").and_then(Value::as_str).unwrap_or("");
                hazard_of(config, hazard)?;
                if let Some(severity) = event.get("severity") {
                    bounded(Some(severity), None, 1, 3)?;
                }
                Ok(())
            }
            "aid" => {
                let giver = event.get("from");
                let receiver = event.get("to");
                if !info.known(giver) || !info.known(receiver) || giver == receiver {
                    return Err(SubsystemError);
                }
                bounded(event.get("amount"), None, 1, MAX_AID)?;
                if let Some(Value::Array(visible)) = event.get("visible_to") {
                    let giver = giver.ok_or(SubsystemError)?;
                    let receiver = receiver.ok_or(SubsystemError)?;
                    if !visible.contains(giver) || !visible.contains(receiver) {
                        return Err(SubsystemError);
                    }
                }
                Ok(())
            }
            _ => Err(SubsystemError),
        }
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
            "strike" => {
                let hazard = hazard_of(config, &get_str(event, "hazard")?)?;
                let severity = match event.get("severity").and_then(Value::as_i64) {
                    Some(severity) => severity,
                    None => 1 + ctx.draw(&format!("disasters:{event_id}:severity"), 3)?,
                };
                let mut events = Vec::new();
                let mut effects = Vec::new();
                self.strike(
                    &mut next,
                    config,
                    ctx,
                    hazard,
                    severity,
                    &format!("{event_id}_damage"),
                    &mut events,
                    &mut effects,
                )?;
                Ok(Outcome {
                    state: next.value(),
                    events,
                    effects,
                })
            }
            "aid" => {
                let giver = get_str(event, "from")?;
                let receiver = get_str(event, "to")?;
                let amount = get_i64(event, "amount")?;
                if !ctx.is_active(&giver) || !ctx.is_active(&receiver) {
                    return Ok(Outcome::unchanged(next.value()));
                }
                next.aid_given += amount;
                let receiver_memory = format!("{event_id}_{receiver}");
                let mut effects = vec![
                    json!({
                        "type": "transfer",
                        "from": giver,
                        "to": receiver,
                        "amount": amount,
                        "up_to": true,
                        "event_id": format!("{event_id}_transfer"),
                    }),
                    memory(
                        format!("{event_id}_{giver}"),
                        &giver,
                        "episodic",
                        &format!("I gave {receiver} up to {amount} units to help them recover."),
                        &event_id,
                        500,
                        300,
                        "direct",
                    ),
                    memory(
                        receiver_memory.clone(),
                        &receiver,
                        "episodic",
                        &format!("{giver} gave me up to {amount} units to help me recover."),
                        &event_id,
                        700,
                        500,
                        "direct",
                    ),
                ];
                effects.extend(gift(&receiver, &giver, &receiver_memory, 400));
                Ok(Outcome {
                    state: next.value(),
                    events: Vec::new(),
                    effects,
                })
            }
            _ => Err(SubsystemError),
        }
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = State::parse(state)?;
        let tick = ctx.tick;
        let repair = get_i64(config, "repair_per_tick")?;
        for site in &mut next.sites {
            let condition = (int(site, "condition") + repair).min(CONDITION);
            site.insert("condition".into(), json!(condition));
        }
        let hazards = config
            .get("hazards")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?;
        let mut events: Vec<Value> = Vec::new();
        let mut effects: Vec<Value> = Vec::new();
        let heard = listeners(config, ctx)?;
        let lookout = config.get("lookout").and_then(Value::as_str);
        for hazard in hazards {
            let kind = get_str(hazard, "kind")?;
            let lead = get_i64(hazard, "warning")?;
            let target = tick + lead;
            if heard.is_empty()
                || lead <= 0
                || target < get_i64(hazard, "from_tick")?
                || !rng::chance(
                    ctx.seed,
                    target,
                    &format!("disasters:{kind}"),
                    get_i64(hazard, "chance")?,
                )?
            {
                continue;
            }
            let lookout = lookout.ok_or(SubsystemError)?;
            next.warnings
                .push(json!({"hazard": kind, "tick": target, "issued": tick}));
            let warning_id = format!("disasters_warning_{kind}_{target}");
            events.push(json!({
                "id": warning_id,
                "kind": "disasters.warning",
                "tick": tick,
                "hazard": kind,
                "at_tick": target,
                "lookout": lookout,
                "visible_to": heard,
            }));
            for agent in &heard {
                let (text, source, speaker) = if agent == lookout {
                    (
                        format!("I read the signs of a {kind} coming around tick {target}."),
                        "direct",
                        None,
                    )
                } else {
                    (
                        format!("{lookout} warned me that a {kind} is coming around tick {target}."),
                        "reported",
                        Some(lookout),
                    )
                };
                effects.push(perception(agent, &warning_id, source, speaker, &text));
                effects.push(memory(
                    format!("{warning_id}_{agent}"),
                    agent,
                    "prospective",
                    &text,
                    &warning_id,
                    700,
                    300,
                    source,
                ));
            }
        }
        for hazard in hazards {
            let kind = get_str(hazard, "kind")?;
            if tick < get_i64(hazard, "from_tick")?
                || !ctx.chance(&format!("disasters:{kind}"), get_i64(hazard, "chance")?)?
            {
                continue;
            }
            let severity = 1 + ctx.draw(&format!("disasters:{kind}:severity"), 3)?;
            self.strike(
                &mut next,
                config,
                ctx,
                hazard,
                severity,
                &format!("disasters_{kind}_{tick}"),
                &mut events,
                &mut effects,
            )?;
        }
        Ok(Outcome {
            state: next.value(),
            events,
            effects,
        })
    }
}
