//! Family: partnership, kinship, households, births, aging, death and estates.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/family.py`. Births only
//! activate residents pre-declared with `"active": false`; a death
//! deactivates the resident and settles the estate so money is conserved
//! (debts paid with `up_to` and closed, claims cancelled, homes vacated,
//! property to the first heir, balance split between heirs). See
//! `docs/society-family.md`.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, valid_id,
};

const DEFAULTS: [(&str, i64, i64, i64); 4] = [
    ("year_ticks", 8, 1, 10_000),
    ("adult_age", 16, 0, 150),
    ("frail_age", 70, 0, 150),
    ("mortality", 0, 0, 1000),
];
const MAX_PARTNERS: usize = 512;
const MAX_KIN: usize = 4096;
const MAX_AGES: usize = 1024;
const MAX_HOUSEHOLDS: usize = 256;
const MAX_MEMBERS: usize = 64;
const MAX_MONEY: i64 = 1_000_000;
const MAX_EVENT_ID: usize = 96;

pub struct Family;

fn grief(kind: &str) -> i64 {
    match kind {
        "partner" => 900,
        "sibling" => 600,
        _ => 800,
    }
}

fn relation_text(kind: &str) -> &'static str {
    match kind {
        "partner" => "my partner",
        "child" => "my child",
        "parent" => "my parent",
        _ => "my sibling",
    }
}

#[derive(Clone)]
struct Person {
    agent: String,
    age: Option<i64>,
    born_tick: Option<i64>,
    died_tick: Option<i64>,
}

#[derive(Clone)]
struct Partner {
    a: String,
    b: String,
    since: i64,
}

#[derive(Clone, PartialEq)]
struct Kin {
    parent: String,
    child: String,
}

#[derive(Clone)]
struct Home {
    id: String,
    members: Vec<String>,
    paid: i64,
    shortfall: i64,
}

struct State {
    people: Vec<Person>,
    partners: Vec<Partner>,
    kin: Vec<Kin>,
    households: Vec<Home>,
    births: i64,
    deaths: i64,
    estates: Vec<Value>,
}

fn array<'a>(value: &'a Value, key: &str) -> SubsystemResult<&'a Vec<Value>> {
    value
        .get(key)
        .and_then(Value::as_array)
        .ok_or(SubsystemError)
}

fn opt_i64(value: &Value, key: &str) -> SubsystemResult<Option<i64>> {
    match value.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(item) => item.as_i64().map(Some).ok_or(SubsystemError),
    }
}

fn strings(value: &Value) -> SubsystemResult<Vec<String>> {
    value
        .as_array()
        .ok_or(SubsystemError)?
        .iter()
        .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
        .collect()
}

impl State {
    fn parse(value: &Value) -> SubsystemResult<Self> {
        let people = array(value, "people")?
            .iter()
            .map(|item| {
                Ok(Person {
                    agent: get_str(item, "agent")?,
                    age: opt_i64(item, "age")?,
                    born_tick: opt_i64(item, "born_tick")?,
                    died_tick: opt_i64(item, "died_tick")?,
                })
            })
            .collect::<SubsystemResult<Vec<_>>>()?;
        let partners = array(value, "partners")?
            .iter()
            .map(|item| {
                Ok(Partner {
                    a: get_str(item, "a")?,
                    b: get_str(item, "b")?,
                    since: get_i64(item, "since")?,
                })
            })
            .collect::<SubsystemResult<Vec<_>>>()?;
        let kin = array(value, "kin")?
            .iter()
            .map(|item| {
                Ok(Kin {
                    parent: get_str(item, "parent")?,
                    child: get_str(item, "child")?,
                })
            })
            .collect::<SubsystemResult<Vec<_>>>()?;
        let households = array(value, "households")?
            .iter()
            .map(|item| {
                Ok(Home {
                    id: get_str(item, "id")?,
                    members: strings(item.get("members").ok_or(SubsystemError)?)?,
                    paid: get_i64(item, "paid")?,
                    shortfall: get_i64(item, "shortfall")?,
                })
            })
            .collect::<SubsystemResult<Vec<_>>>()?;
        Ok(Self {
            people,
            partners,
            kin,
            households,
            births: get_i64(value, "births")?,
            deaths: get_i64(value, "deaths")?,
            estates: array(value, "estates")?.clone(),
        })
    }

    fn value(&self) -> Value {
        let people: Vec<Value> = self
            .people
            .iter()
            .map(|item| {
                json!({
                    "agent": item.agent,
                    "age": item.age,
                    "born_tick": item.born_tick,
                    "died_tick": item.died_tick,
                })
            })
            .collect();
        let partners: Vec<Value> = self
            .partners
            .iter()
            .map(|item| json!({"a": item.a, "b": item.b, "since": item.since}))
            .collect();
        let kin: Vec<Value> = self
            .kin
            .iter()
            .map(|item| json!({"parent": item.parent, "child": item.child}))
            .collect();
        let households: Vec<Value> = self
            .households
            .iter()
            .map(|item| {
                json!({
                    "id": item.id,
                    "members": item.members,
                    "paid": item.paid,
                    "shortfall": item.shortfall,
                })
            })
            .collect();
        json!({
            "people": people,
            "partners": partners,
            "kin": kin,
            "households": households,
            "births": self.births,
            "deaths": self.deaths,
            "estates": self.estates,
        })
    }

    fn person(&self, agent: &str) -> Option<&Person> {
        self.people.iter().find(|item| item.agent == agent)
    }

    fn ensure_person(&mut self, agent: &str) -> &mut Person {
        if self.person(agent).is_none() {
            self.people.push(Person {
                agent: agent.to_string(),
                age: None,
                born_tick: None,
                died_tick: None,
            });
            self.people.sort_by(|a, b| a.agent.cmp(&b.agent));
        }
        let index = self
            .people
            .iter()
            .position(|item| item.agent == agent)
            .unwrap_or(0);
        &mut self.people[index]
    }

    fn partner_of(&self, agent: &str) -> Option<String> {
        for item in &self.partners {
            if item.a == agent {
                return Some(item.b.clone());
            }
            if item.b == agent {
                return Some(item.a.clone());
            }
        }
        None
    }

    fn parents_of(&self, agent: &str) -> Vec<String> {
        let mut found: Vec<String> = self
            .kin
            .iter()
            .filter(|item| item.child == agent)
            .map(|item| item.parent.clone())
            .collect();
        found.sort();
        found
    }

    fn children_of(&self, agent: &str) -> Vec<String> {
        let mut found: Vec<String> = self
            .kin
            .iter()
            .filter(|item| item.parent == agent)
            .map(|item| item.child.clone())
            .collect();
        found.sort();
        found
    }

    fn siblings_of(&self, agent: &str) -> Vec<String> {
        let parents: BTreeSet<String> = self.parents_of(agent).into_iter().collect();
        let found: BTreeSet<String> = self
            .kin
            .iter()
            .filter(|item| parents.contains(&item.parent) && item.child != agent)
            .map(|item| item.child.clone())
            .collect();
        found.into_iter().collect()
    }

    /// How `other` relates to `agent` from `agent`'s point of view.
    fn relation(&self, agent: &str, other: &str) -> Option<&'static str> {
        if self.partner_of(agent).as_deref() == Some(other) {
            return Some("partner");
        }
        if self.children_of(agent).iter().any(|item| item == other) {
            return Some("child");
        }
        if self.parents_of(agent).iter().any(|item| item == other) {
            return Some("parent");
        }
        if self.siblings_of(agent).iter().any(|item| item == other) {
            return Some("sibling");
        }
        None
    }

    fn household_of(&self, agent: &str) -> Option<&Home> {
        self.households
            .iter()
            .find(|item| item.members.iter().any(|member| member == agent))
    }

    fn move_to_household(&mut self, agent: &str, household_id: &str) {
        for item in &mut self.households {
            if let Some(index) = item.members.iter().position(|member| member == agent) {
                item.members.remove(index);
            }
        }
        for item in &mut self.households {
            if item.id == household_id {
                item.members.push(agent.to_string());
                item.members.sort();
            }
        }
    }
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

fn perceivers(event: &Value, ctx: &Context) -> Vec<String> {
    let mut found: Vec<String> = match event.get("visible_to").and_then(Value::as_array) {
        Some(items) => items
            .iter()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect(),
        None => ctx.agents.iter().map(|item| item.agent_id.clone()).collect(),
    };
    found.retain(|item| ctx.is_active(item));
    found.sort();
    found
}

fn household_config<'a>(config: &'a Value, household_id: &str) -> SubsystemResult<&'a Value> {
    array(config, "households")?
        .iter()
        .find(|item| item.get("id").and_then(Value::as_str) == Some(household_id))
        .ok_or(SubsystemError)
}

fn setting(config: &Value, key: &str) -> SubsystemResult<i64> {
    get_i64(config, key)
}

impl Family {
    fn partner(
        &self,
        mut state: State,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let mut pair = [get_str(event, "a")?, get_str(event, "b")?];
        pair.sort();
        let [a, b] = pair;
        let event_id = get_str(event, "id")?;
        if !ctx.is_active(&a) || !ctx.is_active(&b) {
            return Err(SubsystemError);
        }
        if state.partner_of(&a).is_some() || state.partner_of(&b).is_some() {
            return Err(SubsystemError);
        }
        state.partners.push(Partner {
            a: a.clone(),
            b: b.clone(),
            since: ctx.tick,
        });
        state
            .partners
            .sort_by(|x, y| (&x.a, &x.b).cmp(&(&y.a, &y.b)));
        if let Some(household) = event.get("household").and_then(Value::as_str) {
            household_config(config, household)?;
            state.move_to_household(&a, household);
            state.move_to_household(&b, household);
        }
        let mut effects: Vec<Value> = Vec::new();
        for (agent, other) in [(&a, &b), (&b, &a)] {
            let memory_id = format!("{event_id}_{agent}");
            effects.push(memory(
                memory_id.clone(),
                agent,
                "social",
                format!("I became partners with {other}."),
                &event_id,
                800,
                800,
            ));
            effects.push(json!({
                "type": "relationship",
                "agent": agent,
                "target": other,
                "trust": 100,
                "affection": 300,
                "attraction": 200,
                "evidence_memory_id": memory_id,
            }));
            effects.push(json!({
                "type": "belief",
                "agent": agent,
                "subject": agent,
                "predicate": "partner",
                "value": other,
                "confidence": 1000,
                "evidence_memory_id": memory_id,
            }));
        }
        for witness in perceivers(event, ctx) {
            if witness == a || witness == b {
                continue;
            }
            effects.push(memory(
                format!("{event_id}_{witness}"),
                &witness,
                "social",
                format!("{a} and {b} became partners."),
                &event_id,
                300,
                200,
            ));
        }
        Ok(Outcome {
            state: state.value(),
            events: Vec::new(),
            effects,
        })
    }

    fn separate(&self, mut state: State, event: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut pair = [get_str(event, "a")?, get_str(event, "b")?];
        pair.sort();
        let [a, b] = pair;
        let event_id = get_str(event, "id")?;
        if state.partner_of(&a).as_deref() != Some(b.as_str()) {
            return Err(SubsystemError);
        }
        state.partners.retain(|item| item.a != a || item.b != b);
        let mut effects: Vec<Value> = Vec::new();
        for (agent, other) in [(&a, &b), (&b, &a)] {
            if !ctx.is_active(agent) {
                continue;
            }
            let memory_id = format!("{event_id}_{agent}");
            effects.push(memory(
                memory_id.clone(),
                agent,
                "social",
                format!("{other} and I are no longer partners."),
                &event_id,
                700,
                700,
            ));
            effects.push(json!({
                "type": "relationship",
                "agent": agent,
                "target": other,
                "trust": -100,
                "affection": -300,
                "attraction": -200,
                "evidence_memory_id": memory_id,
            }));
            effects.push(json!({
                "type": "belief",
                "agent": agent,
                "subject": agent,
                "predicate": "partner",
                "value": "none",
                "confidence": 1000,
                "evidence_memory_id": memory_id,
            }));
        }
        for witness in perceivers(event, ctx) {
            if witness == a || witness == b {
                continue;
            }
            effects.push(memory(
                format!("{event_id}_{witness}"),
                &witness,
                "social",
                format!("{a} and {b} separated."),
                &event_id,
                300,
                300,
            ));
        }
        Ok(Outcome {
            state: state.value(),
            events: Vec::new(),
            effects,
        })
    }

    fn birth(
        &self,
        mut state: State,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let child = get_str(event, "child")?;
        let mut parents = strings(event.get("parents").ok_or(SubsystemError)?)?;
        parents.sort();
        let event_id = get_str(event, "id")?;
        let unborn = match state.person(&child) {
            Some(record) => record.died_tick.is_none() && record.born_tick.is_none(),
            None => true,
        };
        if ctx.is_active(&child) || ctx.agent(&child).is_none() || !unborn {
            return Err(SubsystemError);
        }
        let present: Vec<String> = parents
            .iter()
            .filter(|item| ctx.is_active(item))
            .cloned()
            .collect();
        if present.is_empty() {
            return Err(SubsystemError);
        }
        let record = state.ensure_person(&child);
        record.age = Some(0);
        record.born_tick = Some(ctx.tick);
        for parent in &parents {
            let entry = Kin {
                parent: parent.clone(),
                child: child.clone(),
            };
            if !state.kin.contains(&entry) {
                state.kin.push(entry);
            }
        }
        state
            .kin
            .sort_by(|x, y| (&x.parent, &x.child).cmp(&(&y.parent, &y.child)));
        state.births += 1;
        if let Some(household) = event.get("household").and_then(Value::as_str) {
            household_config(config, household)?;
            state.move_to_household(&child, household);
        } else {
            for parent in &parents {
                if let Some(home) = state.household_of(parent) {
                    let id = home.id.clone();
                    state.move_to_household(&child, &id);
                    break;
                }
            }
        }
        let mut effects: Vec<Value> = vec![json!({"type": "activity", "agent": child, "active": true})];
        for parent in &present {
            let memory_id = format!("{event_id}_{parent}");
            effects.push(memory(
                memory_id.clone(),
                parent,
                "emotional",
                format!("My child {child} was born."),
                &event_id,
                900,
                900,
            ));
            effects.push(json!({
                "type": "emotion",
                "agent": parent,
                "appraisal": "gift",
                "intensity": 700,
                "source_memory_id": memory_id,
            }));
            effects.push(json!({
                "type": "relationship",
                "agent": parent,
                "target": child,
                "trust": 200,
                "affection": 500,
                "attraction": 0,
                "evidence_memory_id": memory_id,
            }));
            effects.push(json!({
                "type": "belief",
                "agent": parent,
                "subject": child,
                "predicate": "child_of",
                "value": parent,
                "confidence": 1000,
                "evidence_memory_id": memory_id,
            }));
        }
        let names = parents.join(" and ");
        for witness in perceivers(event, ctx) {
            if parents.contains(&witness) {
                continue;
            }
            effects.push(memory(
                format!("{event_id}_{witness}"),
                &witness,
                "social",
                format!("{child} was born to {names}."),
                &event_id,
                300,
                300,
            ));
        }
        Ok(Outcome {
            state: state.value(),
            events: Vec::new(),
            effects,
        })
    }

    fn heirs(
        &self,
        state: &State,
        agent: &str,
        excluded: &BTreeSet<String>,
        ctx: &Context,
    ) -> Vec<String> {
        let alive = |items: Vec<String>| -> Vec<String> {
            items
                .into_iter()
                .filter(|item| ctx.is_active(item) && !excluded.contains(item))
                .collect()
        };
        let mut first = alive(state.partner_of(agent).into_iter().collect());
        first.extend(alive(state.children_of(agent)));
        if !first.is_empty() {
            return first;
        }
        let parents = alive(state.parents_of(agent));
        if !parents.is_empty() {
            return parents;
        }
        alive(state.siblings_of(agent))
    }

    /// Deactivate `agent` and settle the estate (money is conserved).
    /// `received` accumulates what living residents get from this estate so
    /// later household expenses in the same step can count it.
    #[allow(clippy::too_many_arguments)]
    fn settle(
        &self,
        state: &mut State,
        agent: &str,
        base: &str,
        witnesses: &[String],
        dying: &BTreeSet<String>,
        closed: &mut BTreeSet<String>,
        received: &mut BTreeMap<String, i64>,
        ctx: &Context,
        events: &mut Vec<Value>,
        effects: &mut Vec<Value>,
    ) -> SubsystemResult<()> {
        let balance = ctx.agent(agent).map_or(0, |item| item.balance);
        let mut remaining = balance.max(0);
        let heirs = self.heirs(state, agent, dying, ctx);
        let mut debts: Vec<Value> = Vec::new();
        let mut forgiven: Vec<String> = Vec::new();
        for loan in &ctx.loans {
            let loan_id = get_str(loan, "loan_id")?;
            if closed.contains(&loan_id) {
                continue;
            }
            if get_str(loan, "borrower_id")? == agent {
                let lender = get_str(loan, "lender_id")?;
                let amount = get_i64(loan, "amount")?;
                let mut pay = 0;
                if ctx.is_active(&lender) && !dying.contains(&lender) {
                    pay = amount.min(remaining);
                }
                if pay > 0 {
                    effects.push(json!({
                        "type": "transfer",
                        "from": agent,
                        "to": lender,
                        "amount": pay,
                        "up_to": true,
                        "event_id": format!("{base}_debt_{}", debts.len()),
                    }));
                }
                let status = if pay == amount {
                    "settled"
                } else {
                    "cancelled"
                };
                remaining -= pay;
                *received.entry(lender.clone()).or_insert(0) += pay;
                effects.push(json!({"type": "loan_close", "loan_id": loan_id, "status": status}));
                debts.push(json!({
                    "loan_id": loan_id,
                    "lender": lender,
                    "paid": pay,
                    "status": status,
                }));
                closed.insert(loan_id);
            } else if get_str(loan, "lender_id")? == agent {
                effects.push(json!({
                    "type": "loan_close",
                    "loan_id": loan_id,
                    "status": "cancelled",
                }));
                forgiven.push(loan_id.clone());
                closed.insert(loan_id);
            }
        }
        let mut vacated: Vec<String> = Vec::new();
        let mut inherited: Vec<(String, String)> = Vec::new();
        for item in &ctx.properties {
            let property_id = get_str(item, "property_id")?;
            if item.get("tenant_id").and_then(Value::as_str) == Some(agent) {
                effects.push(json!({
                    "type": "property_tenant",
                    "property_id": property_id,
                    "tenant": null,
                }));
                vacated.push(property_id);
            }
        }
        for item in &ctx.properties {
            let property_id = get_str(item, "property_id")?;
            if item.get("owner_id").and_then(Value::as_str) == Some(agent) && !heirs.is_empty() {
                effects.push(json!({
                    "type": "property_owner",
                    "property_id": property_id,
                    "owner": heirs[0],
                }));
                inherited.push((property_id, heirs[0].clone()));
            }
        }
        let mut shares: Vec<(String, i64)> = Vec::new();
        if !heirs.is_empty() {
            let count = heirs.len() as i64;
            let share = remaining / count;
            let extra = remaining % count;
            for (index, heir) in heirs.iter().enumerate() {
                let amount = share + i64::from((index as i64) < extra);
                shares.push((heir.clone(), amount));
                *received.entry(heir.clone()).or_insert(0) += amount;
                if amount > 0 {
                    effects.push(json!({
                        "type": "transfer",
                        "from": agent,
                        "to": heir,
                        "amount": amount,
                        "up_to": true,
                        "event_id": format!("{base}_heir_{index}"),
                    }));
                }
            }
        }
        let unclaimed = if heirs.is_empty() { remaining } else { 0 };
        effects.push(json!({"type": "activity", "agent": agent, "active": false}));
        for witness in witnesses {
            if witness == agent || dying.contains(witness) {
                continue;
            }
            let memory_id = format!("{base}_{witness}");
            let Some(kind) = state.relation(witness, agent) else {
                effects.push(memory(
                    memory_id,
                    witness,
                    "episodic",
                    format!("{agent} died."),
                    base,
                    400,
                    300,
                ));
                continue;
            };
            let mut text = format!("{agent}, {}, died.", relation_text(kind));
            for (heir, amount) in &shares {
                if heir == witness && *amount > 0 {
                    text.push_str(&format!(" I inherit {amount} units."));
                }
            }
            let owned: Vec<String> = inherited
                .iter()
                .filter(|(_, to)| to == witness)
                .map(|(property_id, _)| property_id.clone())
                .collect();
            if !owned.is_empty() {
                text.push_str(&format!(" I inherit {}.", owned.join(", ")));
            }
            effects.push(memory(
                memory_id.clone(),
                witness,
                "emotional",
                text,
                base,
                900,
                900,
            ));
            effects.push(json!({
                "type": "emotion",
                "agent": witness,
                "appraisal": "grief",
                "intensity": grief(kind),
                "source_memory_id": memory_id,
            }));
            for property_id in &owned {
                effects.push(json!({
                    "type": "belief",
                    "agent": witness,
                    "subject": property_id,
                    "predicate": "owner",
                    "value": witness,
                    "confidence": 1000,
                    "evidence_memory_id": memory_id,
                }));
            }
        }
        state.ensure_person(agent).died_tick = Some(ctx.tick);
        state.deaths += 1;
        state
            .partners
            .retain(|item| item.a != agent && item.b != agent);
        for item in &mut state.households {
            if let Some(index) = item.members.iter().position(|member| member == agent) {
                item.members.remove(index);
            }
        }
        let estate = json!({
            "agent": agent,
            "tick": ctx.tick,
            "estate": balance,
            "debts": debts,
            "forgiven": forgiven,
            "heirs": shares
                .iter()
                .map(|(heir, amount)| json!({"agent": heir, "amount": amount}))
                .collect::<Vec<_>>(),
            "properties": inherited
                .iter()
                .map(|(property_id, to)| json!({"property_id": property_id, "to": to}))
                .collect::<Vec<_>>(),
            "vacated": vacated,
            "unclaimed": unclaimed,
        });
        state.estates.push(estate.clone());
        let mut derived = estate;
        let fields = derived.as_object_mut().ok_or(SubsystemError)?;
        fields.insert("id".to_string(), json!(format!("{base}_estate")));
        fields.insert("kind".to_string(), json!("family.estate"));
        if !heirs.is_empty() {
            let mut visible = heirs.clone();
            visible.sort();
            fields.insert("visible_to".to_string(), json!(visible));
        }
        events.push(derived);
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    fn expenses(
        &self,
        state: &mut State,
        config: &Value,
        ctx: &Context,
        dying: &BTreeSet<String>,
        received: &BTreeMap<String, i64>,
        events: &mut Vec<Value>,
        effects: &mut Vec<Value>,
    ) -> SubsystemResult<()> {
        if ctx.tick <= 0 {
            return Ok(());
        }
        let adult_age = setting(config, "adult_age")?;
        let ages: BTreeMap<String, Option<i64>> = state
            .people
            .iter()
            .map(|item| (item.agent.clone(), item.age))
            .collect();
        for home in &mut state.households {
            let settings = household_config(config, &home.id)?;
            let payee = get_str(settings, "payee")?;
            if ctx.tick % get_i64(settings, "every")? != 0 {
                continue;
            }
            if !ctx.is_active(&payee) || dying.contains(&payee) {
                continue;
            }
            let members: Vec<String> = home
                .members
                .iter()
                .filter(|item| ctx.is_active(item) && !dying.contains(*item))
                .cloned()
                .collect();
            if members.is_empty() {
                continue;
            }
            let cost = get_i64(settings, "expense")?
                + get_i64(settings, "per_member")? * members.len() as i64;
            if cost <= 0 {
                continue;
            }
            let adults: Vec<String> = members
                .iter()
                .filter(|item| match ages.get(*item) {
                    Some(Some(age)) => *age >= adult_age,
                    _ => true,
                })
                .cloned()
                .collect();
            let mut owed: Vec<i64> = Vec::new();
            let mut available: Vec<i64> = Vec::new();
            if !adults.is_empty() {
                let count = adults.len() as i64;
                let share = cost / count;
                let extra = cost % count;
                for (index, adult) in adults.iter().enumerate() {
                    let balance = ctx.agent(adult).map_or(0, |item| item.balance);
                    owed.push(share + i64::from((index as i64) < extra));
                    available.push((balance + received.get(adult).copied().unwrap_or(0)).max(0));
                }
            }
            let mut paying: Vec<i64> = owed
                .iter()
                .zip(&available)
                .map(|(owe, have)| *owe.min(have))
                .collect();
            let mut short = cost - paying.iter().sum::<i64>();
            for index in 0..adults.len() {
                let extra_pay = short.min(available[index] - paying[index]);
                paying[index] += extra_pay;
                short -= extra_pay;
            }
            let hid = home.id.clone();
            for (adult, amount) in adults.iter().zip(&paying) {
                if *amount > 0 {
                    effects.push(json!({
                        "type": "transfer",
                        "from": adult,
                        "to": payee,
                        "amount": amount,
                        "up_to": true,
                        "event_id": format!("family_expense_{hid}_{adult}_{}", ctx.tick),
                    }));
                }
            }
            let paid: i64 = paying.iter().sum();
            home.paid += paid;
            if short <= 0 {
                continue;
            }
            home.shortfall += short;
            let event_id = format!("family_shortfall_{hid}_{}", ctx.tick);
            events.push(json!({
                "id": event_id,
                "kind": "family.shortfall",
                "tick": ctx.tick,
                "household": hid,
                "cost": cost,
                "paid": paid,
                "shortfall": short,
                "visible_to": members,
            }));
            let text = format!("Household {hid} could not cover {short} of {cost} in expenses.");
            for member in &members {
                effects.push(perception(member, &event_id, &text));
                effects.push(memory(
                    format!("{event_id}_{member}"),
                    member,
                    "episodic",
                    text.clone(),
                    &event_id,
                    500,
                    600,
                ));
            }
        }
        Ok(())
    }
}

fn validate_list(value: Option<&Value>, maximum: usize) -> SubsystemResult<Vec<Value>> {
    match value {
        None => Ok(Vec::new()),
        Some(Value::Array(items)) if items.len() <= maximum => Ok(items.clone()),
        Some(_) => Err(SubsystemError),
    }
}

fn known_str(info: &ScenarioInfo, value: Option<&Value>) -> SubsystemResult<String> {
    if !info.known(value) {
        return Err(SubsystemError);
    }
    value
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or(SubsystemError)
}

impl Subsystem for Family {
    fn name(&self) -> &'static str {
        "family"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["birth", "death", "partner", "separate"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["partners", "kin", "ages", "households"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let mut partners: Vec<(String, String)> = Vec::new();
        let mut partnered: BTreeSet<String> = BTreeSet::new();
        for item in validate_list(raw.get("partners"), MAX_PARTNERS)? {
            let fields = object(&item)?;
            only_keys(fields, &["a", "b"])?;
            let a = known_str(info, fields.get("a"))?;
            let b = known_str(info, fields.get("b"))?;
            if a == b || partnered.contains(&a) || partnered.contains(&b) {
                return Err(SubsystemError);
            }
            partnered.insert(a.clone());
            partnered.insert(b.clone());
            partners.push(if a < b { (a, b) } else { (b, a) });
        }
        partners.sort();
        let mut kin: Vec<(String, String)> = Vec::new();
        for item in validate_list(raw.get("kin"), MAX_KIN)? {
            let fields = object(&item)?;
            only_keys(fields, &["parent", "child"])?;
            let parent = known_str(info, fields.get("parent"))?;
            let child = known_str(info, fields.get("child"))?;
            let entry = (parent, child);
            if entry.0 == entry.1 || kin.contains(&entry) {
                return Err(SubsystemError);
            }
            kin.push(entry);
        }
        kin.sort();
        let mut ages: Vec<(String, i64)> = Vec::new();
        for item in validate_list(raw.get("ages"), MAX_AGES)? {
            let fields = object(&item)?;
            only_keys(fields, &["agent", "age"])?;
            let agent = known_str(info, fields.get("agent"))?;
            if ages.iter().any(|(other, _)| *other == agent) {
                return Err(SubsystemError);
            }
            let age = bounded(fields.get("age"), None, 0, 150)?;
            ages.push((agent, age));
        }
        ages.sort();
        let mut households: Vec<Value> = Vec::new();
        let mut housed: BTreeSet<String> = BTreeSet::new();
        for item in validate_list(raw.get("households"), MAX_HOUSEHOLDS)? {
            let fields = object(&item)?;
            only_keys(
                fields,
                &["id", "members", "payee", "expense", "per_member", "every"],
            )?;
            let id = fields
                .get("id")
                .and_then(Value::as_str)
                .filter(|id| valid_id(id))
                .ok_or(SubsystemError)?
                .to_string();
            if households.iter().any(|other| other["id"] == json!(id)) {
                return Err(SubsystemError);
            }
            let members = fields
                .get("members")
                .and_then(Value::as_array)
                .ok_or(SubsystemError)?;
            if members.is_empty() || members.len() > MAX_MEMBERS {
                return Err(SubsystemError);
            }
            let mut names: Vec<String> = Vec::new();
            for member in members {
                let name = known_str(info, Some(member))?;
                if names.contains(&name) {
                    return Err(SubsystemError);
                }
                names.push(name);
            }
            let payee = known_str(info, fields.get("payee"))?;
            if names.contains(&payee) || names.iter().any(|name| housed.contains(name)) {
                return Err(SubsystemError);
            }
            housed.extend(names.iter().cloned());
            names.sort();
            households.push(json!({
                "id": id,
                "members": names,
                "payee": payee,
                "expense": bounded(fields.get("expense"), Some(0), 0, MAX_MONEY)?,
                "per_member": bounded(fields.get("per_member"), Some(0), 0, MAX_MONEY)?,
                "every": bounded(fields.get("every"), Some(1), 1, 10_000)?,
            }));
        }
        households.sort_by(|x, y| x["id"].as_str().cmp(&y["id"].as_str()));
        let mut normalized = json!({
            "partners": partners
                .iter()
                .map(|(a, b)| json!({"a": a, "b": b}))
                .collect::<Vec<_>>(),
            "kin": kin
                .iter()
                .map(|(parent, child)| json!({"parent": parent, "child": child}))
                .collect::<Vec<_>>(),
            "ages": ages
                .iter()
                .map(|(agent, age)| json!({"agent": agent, "age": age}))
                .collect::<Vec<_>>(),
            "households": households,
        });
        let fields = normalized.as_object_mut().ok_or(SubsystemError)?;
        for (key, default, min, max) in DEFAULTS {
            fields.insert(
                key.to_string(),
                json!(bounded(raw.get(key), Some(default), min, max)?),
            );
        }
        Ok(normalized)
    }

    fn initial_state(&self, config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        let people: Vec<Value> = array(config, "ages")?
            .iter()
            .map(|item| {
                json!({
                    "agent": item["agent"],
                    "age": item["age"],
                    "born_tick": null,
                    "died_tick": null,
                })
            })
            .collect();
        let partners: Vec<Value> = array(config, "partners")?
            .iter()
            .map(|item| json!({"a": item["a"], "b": item["b"], "since": 0}))
            .collect();
        let households: Vec<Value> = array(config, "households")?
            .iter()
            .map(|item| {
                json!({
                    "id": item["id"],
                    "members": item["members"],
                    "paid": 0,
                    "shortfall": 0,
                })
            })
            .collect();
        Ok(json!({
            "people": people,
            "partners": partners,
            "kin": array(config, "kin")?,
            "households": households,
            "births": 0,
            "deaths": 0,
            "estates": [],
        }))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        let event_id = event.get("id").and_then(Value::as_str).ok_or(SubsystemError)?;
        if event_id.chars().count() > MAX_EVENT_ID {
            return Err(SubsystemError);
        }
        let household = event.get("household").filter(|value| !value.is_null());
        let involved: Vec<Value> = match kind {
            "partner" | "separate" => {
                let a = event.get("a");
                let b = event.get("b");
                if !info.known(a) || !info.known(b) || a == b {
                    return Err(SubsystemError);
                }
                if kind == "separate" && household.is_some() {
                    return Err(SubsystemError);
                }
                vec![a.cloned().unwrap_or(Value::Null), b.cloned().unwrap_or(Value::Null)]
            }
            "birth" => {
                let child = event.get("child");
                if !info.known(child) {
                    return Err(SubsystemError);
                }
                let parents = event
                    .get("parents")
                    .and_then(Value::as_array)
                    .ok_or(SubsystemError)?;
                if parents.is_empty() || parents.len() > 2 {
                    return Err(SubsystemError);
                }
                for (index, parent) in parents.iter().enumerate() {
                    if !info.known(Some(parent))
                        || Some(parent) == child
                        || parents[..index].contains(parent)
                    {
                        return Err(SubsystemError);
                    }
                }
                parents.clone()
            }
            "death" => {
                if !info.known(event.get("agent")) {
                    return Err(SubsystemError);
                }
                Vec::new()
            }
            _ => return Err(SubsystemError),
        };
        if let Some(household) = household {
            let household = household.as_str().ok_or(SubsystemError)?;
            let target = household_config(config, household)?;
            let payee = target.get("payee").ok_or(SubsystemError)?;
            let child = event.get("child").cloned().unwrap_or(Value::Null);
            if involved.iter().chain([&child]).any(|item| item == payee) {
                return Err(SubsystemError);
            }
        }
        if let Some(visible) = event.get("visible_to").and_then(Value::as_array)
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
        match kind {
            "partner" => self.partner(next, config, event, ctx),
            "separate" => self.separate(next, event, ctx),
            "birth" => self.birth(next, config, event, ctx),
            "death" => {
                let agent = get_str(event, "agent")?;
                if !ctx.is_active(&agent) {
                    return Err(SubsystemError);
                }
                let mut events = Vec::new();
                let mut effects = Vec::new();
                let dying: BTreeSet<String> = [agent.clone()].into_iter().collect();
                self.settle(
                    &mut next,
                    &agent,
                    &get_str(event, "id")?,
                    &perceivers(event, ctx),
                    &dying,
                    &mut BTreeSet::new(),
                    &mut BTreeMap::new(),
                    ctx,
                    &mut events,
                    &mut effects,
                )?;
                Ok(Outcome {
                    state: next.value(),
                    events,
                    effects,
                })
            }
            _ => Err(SubsystemError),
        }
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = State::parse(state)?;
        let mut events: Vec<Value> = Vec::new();
        let mut effects: Vec<Value> = Vec::new();
        let mut dying: Vec<String> = Vec::new();
        let year_ticks = setting(config, "year_ticks")?;
        let frail_age = setting(config, "frail_age")?;
        let mortality = setting(config, "mortality")?;
        if ctx.tick > 0 && ctx.tick % year_ticks == 0 {
            for record in &mut next.people {
                let Some(age) = record.age else {
                    continue;
                };
                if record.died_tick.is_some() || !ctx.is_active(&record.agent) {
                    continue;
                }
                let age = age + 1;
                record.age = Some(age);
                if mortality <= 0 || age < frail_age {
                    continue;
                }
                let risk = ((age - frail_age + 1) * mortality).min(1000);
                if ctx.chance(&format!("family:death:{}", record.agent), risk)? {
                    dying.push(record.agent.clone());
                }
            }
        }
        let dying_set: BTreeSet<String> = dying.iter().cloned().collect();
        let mut closed: BTreeSet<String> = BTreeSet::new();
        let mut received: BTreeMap<String, i64> = BTreeMap::new();
        for agent in &dying {
            let base = format!("family_death_{agent}_{}", ctx.tick);
            let mut witnesses: BTreeSet<String> = BTreeSet::new();
            if let Some(home) = next.household_of(agent) {
                witnesses.extend(home.members.iter().cloned());
            }
            witnesses.extend(next.partner_of(agent));
            witnesses.extend(next.parents_of(agent));
            witnesses.extend(next.children_of(agent));
            witnesses.extend(next.siblings_of(agent));
            let seen: Vec<String> = witnesses
                .into_iter()
                .filter(|item| item != agent && !dying_set.contains(item) && ctx.is_active(item))
                .collect();
            let age = next.person(agent).and_then(|item| item.age);
            let mut death = json!({
                "id": base,
                "kind": "family.death",
                "tick": ctx.tick,
                "agent": agent,
                "age": age,
                "cause": "age",
            });
            if !seen.is_empty() {
                death["visible_to"] = json!(seen);
            }
            events.push(death);
            let age_text = age.map_or_else(|| "None".to_string(), |age| age.to_string());
            let text = format!("{agent} died of old age at {age_text}.");
            for witness in &seen {
                effects.push(perception(witness, &base, &text));
            }
            self.settle(
                &mut next,
                agent,
                &base,
                &seen,
                &dying_set,
                &mut closed,
                &mut received,
                ctx,
                &mut events,
                &mut effects,
            )?;
        }
        self.expenses(
            &mut next,
            config,
            ctx,
            &dying_set,
            &received,
            &mut events,
            &mut effects,
        )?;
        Ok(Outcome {
            state: next.value(),
            events,
            effects,
        })
    }
}
