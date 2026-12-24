//! Society subsystem contract and registry (Phase 16).
//!
//! Mirrors `engines/python/src/anga_python/subsystems/__init__.py`. A
//! subsystem is pure and integer-only: the core passes JSON values and a
//! read-only [`Context`], then validates and applies the returned
//! [`Outcome`] (next state, derived events and generic effects) inside the
//! tick transaction. See `docs/subsystems.md`.

use std::collections::BTreeMap;

use serde_json::{Map, Value};

pub mod probe;
pub mod rng;

/// Registers subsystem modules: one line per subsystem, sorted by name. The
/// Python engine has the matching line in `anga_python/subsystems/registry.py`.
macro_rules! register {
    ($($module:ident => $value:expr),* $(,)?) => {
        $(pub mod $module;)*
        pub static REGISTRY: &[&(dyn Subsystem + Sync)] = &[$(&$value),*];
    };
}

register! {
    civics => civics::Civics,
    culture => culture::Culture,
    disasters => disasters::Disasters,
    education => education::Education,
    education => education::Education,
    family => family::Family,
    health => health::Health,
    reputation => reputation::Reputation,
    residency => residency::Residency,
}

/// Invalid configuration, event or state. The core maps it to 422 during
/// validation and to 409 while applying an event or step.
#[derive(Debug)]
pub struct SubsystemError;

pub type SubsystemResult<T> = Result<T, SubsystemError>;

/// Static scenario facts available to config and event validation.
// Every field is part of the contract even if no current subsystem reads it.
#[allow(dead_code)]
#[derive(Clone, Debug)]
pub struct ScenarioInfo {
    /// Sorted agent IDs (including residents declared inactive).
    pub agents: Vec<String>,
    pub ticks_per_day: i64,
    pub seed: i64,
    pub last_tick: i64,
    pub has_world: bool,
}

impl ScenarioInfo {
    pub fn known(&self, value: Option<&Value>) -> bool {
        value
            .and_then(Value::as_str)
            .is_some_and(|id| self.agents.iter().any(|agent| agent == id))
    }
}

#[derive(Clone, Debug)]
pub struct AgentView {
    pub agent_id: String,
    pub balance: i64,
    pub active: bool,
}

/// Read-only facts for one hook call. `events` are the payloads already
/// recorded at this tick, `others` the states of the other enabled
/// subsystems and `world` the world state (without clock), if any. `jobs`,
/// `properties` and `loans` (open loans only) are JSON objects sorted by ID.
#[allow(dead_code)]
#[derive(Clone, Debug)]
pub struct Context {
    pub tick: i64,
    pub ticks_per_day: i64,
    pub seed: i64,
    pub agents: Vec<AgentView>,
    pub events: Vec<Value>,
    pub others: BTreeMap<String, Value>,
    pub world: Option<Value>,
    pub jobs: Vec<Value>,
    pub properties: Vec<Value>,
    pub loans: Vec<Value>,
}

impl Context {
    pub fn agent(&self, agent_id: &str) -> Option<&AgentView> {
        self.agents.iter().find(|agent| agent.agent_id == agent_id)
    }

    pub fn is_active(&self, agent_id: &str) -> bool {
        self.agent(agent_id).is_some_and(|agent| agent.active)
    }

    #[allow(dead_code)]
    pub fn draw(&self, key: &str, bound: i64) -> SubsystemResult<i64> {
        rng::draw(self.seed, self.tick, key, bound)
    }

    pub fn chance(&self, key: &str, permille: i64) -> SubsystemResult<bool> {
        rng::chance(self.seed, self.tick, key, permille)
    }
}

#[derive(Clone, Debug)]
pub struct Outcome {
    pub state: Value,
    pub events: Vec<Value>,
    pub effects: Vec<Value>,
}

impl Outcome {
    pub fn unchanged(state: Value) -> Self {
        Self {
            state,
            events: Vec::new(),
            effects: Vec::new(),
        }
    }
}

/// One society subsystem. `event_kinds` lists scripted kinds without the
/// namespace: scenarios use `"<name>.<kind>"`.
pub trait Subsystem {
    fn name(&self) -> &'static str;
    fn event_kinds(&self) -> &'static [&'static str];
    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value>;
    fn initial_state(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value>;
    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()>;
    fn apply_event(
        &self,
        state: &Value,
        config: &Value,
        kind: &str,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome>;
    fn step(&self, state: &Value, _config: &Value, _ctx: &Context) -> SubsystemResult<Outcome> {
        Ok(Outcome::unchanged(state.clone()))
    }
}

/// Environment flag that makes the test-only `probe` subsystem resolvable
/// (set by the local integration harness). It is never in [`REGISTRY`].
pub const TEST_ENV: &str = "ANGA_TEST_SUBSYSTEMS";

pub fn find(name: &str) -> Option<&'static (dyn Subsystem + Sync)> {
    let found = REGISTRY
        .iter()
        .copied()
        .find(|subsystem| subsystem.name() == name);
    if found.is_none() && name == "probe" && std::env::var(TEST_ENV).as_deref() == Ok("1") {
        return Some(&probe::Probe);
    }
    found
}

/// Split `"<subsystem>.<kind>"`; `None` for core (non-namespaced) kinds.
pub fn split_kind(kind: &str) -> Option<(&str, &str)> {
    kind.split_once('.')
}

// Validation helpers shared by subsystem modules -------------------------

pub fn valid_id(value: &str) -> bool {
    (1..=128).contains(&value.len()) && value.chars().all(|c| c.is_ascii_graphic())
}

pub fn object(value: &Value) -> SubsystemResult<&Map<String, Value>> {
    value.as_object().ok_or(SubsystemError)
}

pub fn only_keys(item: &Map<String, Value>, allowed: &[&str]) -> SubsystemResult<()> {
    if item.keys().all(|key| allowed.contains(&key.as_str())) {
        Ok(())
    } else {
        Err(SubsystemError)
    }
}

/// Integer (not bool/float) in `min..=max`; `default` when the value is absent.
pub fn bounded(
    value: Option<&Value>,
    default: Option<i64>,
    min: i64,
    max: i64,
) -> SubsystemResult<i64> {
    let number = match value {
        None => default.ok_or(SubsystemError)?,
        Some(Value::Number(number)) if !number.is_f64() => number.as_i64().ok_or(SubsystemError)?,
        Some(_) => return Err(SubsystemError),
    };
    if number < min || number > max {
        return Err(SubsystemError);
    }
    Ok(number)
}

pub fn get_str(value: &Value, key: &str) -> SubsystemResult<String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or(SubsystemError)
}

pub fn get_i64(value: &Value, key: &str) -> SubsystemResult<i64> {
    value.get(key).and_then(Value::as_i64).ok_or(SubsystemError)
}

/// Build a context from its fixture JSON form (used by the shared fixtures).
#[cfg(test)]
pub fn context_from_json(value: &Value) -> SubsystemResult<Context> {
    let agents = value
        .get("agents")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .map(|item| {
                    Ok(AgentView {
                        agent_id: get_str(item, "agent_id")?,
                        balance: get_i64(item, "balance")?,
                        active: item
                            .get("active")
                            .and_then(Value::as_bool)
                            .ok_or(SubsystemError)?,
                    })
                })
                .collect::<SubsystemResult<Vec<_>>>()
        })
        .transpose()?
        .unwrap_or_default();
    Ok(Context {
        tick: get_i64(value, "tick")?,
        ticks_per_day: value
            .get("ticks_per_day")
            .and_then(Value::as_i64)
            .unwrap_or(1),
        seed: value.get("seed").and_then(Value::as_i64).unwrap_or(0),
        agents,
        events: value
            .get("events")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default(),
        others: value
            .get("others")
            .and_then(Value::as_object)
            .map(|map| map.iter().map(|(k, v)| (k.clone(), v.clone())).collect())
            .unwrap_or_default(),
        world: value.get("world").filter(|world| !world.is_null()).cloned(),
        jobs: array_of(value, "jobs"),
        properties: array_of(value, "properties"),
        loans: array_of(value, "loans"),
    })
}

#[cfg(test)]
fn array_of(value: &Value, key: &str) -> Vec<Value> {
    value
        .get(key)
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::path::PathBuf;

    fn fixture_root() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../packages/fixtures")
    }

    fn apply_path(target: &mut Value, path: &[Value], value: Option<Value>) {
        let (last, parents) = path.split_last().expect("non-empty path");
        let mut cursor = target;
        for key in parents {
            cursor = match key {
                Value::String(name) => cursor.get_mut(name.as_str()).expect("object key"),
                Value::Number(index) => cursor
                    .get_mut(index.as_u64().expect("index") as usize)
                    .expect("array index"),
                _ => panic!("invalid path"),
            };
        }
        match (last, value) {
            (Value::String(name), Some(value)) => {
                cursor
                    .as_object_mut()
                    .expect("object")
                    .insert(name.clone(), value);
            }
            (Value::String(name), None) => {
                cursor.as_object_mut().expect("object").remove(name);
            }
            (Value::Number(index), Some(value)) => {
                cursor[index.as_u64().expect("index") as usize] = value;
            }
            _ => panic!("invalid path"),
        }
    }

    fn info_of(scenario: &Value) -> ScenarioInfo {
        let mut agents: Vec<String> = scenario["agents"]
            .as_array()
            .expect("agents")
            .iter()
            .map(|agent| agent.as_str().expect("agent").to_string())
            .collect();
        agents.sort();
        ScenarioInfo {
            agents,
            ticks_per_day: scenario["ticks_per_day"].as_i64().expect("tpd"),
            seed: scenario["seed"].as_i64().expect("seed"),
            last_tick: scenario["last_tick"].as_i64().expect("last tick"),
            has_world: scenario
                .get("has_world")
                .and_then(Value::as_bool)
                .unwrap_or(false),
        }
    }

    /// Every registered subsystem must ship a shared fixture in
    /// `packages/fixtures/subsystems/<name>.json`; both engines run it.
    #[test]
    fn shared_subsystem_fixtures() {
        for subsystem in REGISTRY {
            let name = subsystem.name();
            let path = fixture_root().join(format!("subsystems/{name}.json"));
            let text = std::fs::read_to_string(&path)
                .unwrap_or_else(|_| panic!("missing fixture {}", path.display()));
            let doc: Value = serde_json::from_str(&text).expect("fixture json");
            assert_eq!(doc["subsystem"], json!(name));
            let info = info_of(&doc["scenario"]);
            let config = subsystem
                .validate_config(&doc["config"], &info)
                .expect("base config");
            assert_eq!(config, doc["normalized"], "{name}: normalized config");
            for case in doc["config_cases"].as_array().expect("config cases") {
                let mut raw = doc["config"].clone();
                for item in case
                    .get("set")
                    .and_then(Value::as_array)
                    .into_iter()
                    .flatten()
                {
                    apply_path(
                        &mut raw,
                        item["path"].as_array().expect("path"),
                        Some(item["value"].clone()),
                    );
                }
                for path in case
                    .get("remove")
                    .and_then(Value::as_array)
                    .into_iter()
                    .flatten()
                {
                    apply_path(&mut raw, path.as_array().expect("path"), None);
                }
                if let Some(replacement) = case.get("replace") {
                    raw = replacement.clone();
                }
                let valid = subsystem.validate_config(&raw, &info).is_ok();
                assert_eq!(
                    valid,
                    case["valid"].as_bool().expect("valid"),
                    "{name}: {}",
                    case["name"]
                );
            }
            for case in doc["event_cases"].as_array().expect("event cases") {
                let event = &case["event"];
                let kind = event["kind"].as_str().expect("kind");
                let (_, short) = split_kind(kind).expect("namespaced");
                let valid = subsystem.event_kinds().contains(&short)
                    && subsystem
                        .validate_event(short, event, &config, &info)
                        .is_ok();
                assert_eq!(
                    valid,
                    case["valid"].as_bool().expect("valid"),
                    "{name}: {}",
                    case["name"]
                );
            }
            for trace in doc["traces"].as_array().expect("traces") {
                let state = match trace.get("state") {
                    Some(Value::Null) | None => {
                        subsystem.initial_state(&config, &info).expect("initial")
                    }
                    Some(state) => state.clone(),
                };
                let ctx = context_from_json(&trace["ctx"]).expect("ctx");
                let result = match trace.get("event") {
                    Some(event) => {
                        let kind = event["kind"].as_str().expect("kind");
                        let (_, short) = split_kind(kind).expect("namespaced");
                        subsystem.apply_event(&state, &config, short, event, &ctx)
                    }
                    None => subsystem.step(&state, &config, &ctx),
                };
                if trace.get("error").and_then(Value::as_bool) == Some(true) {
                    assert!(result.is_err(), "{name}: {} should fail", trace["name"]);
                    continue;
                }
                let outcome = result.unwrap_or_else(|_| panic!("{name}: {}", trace["name"]));
                let actual = json!({
                    "state": outcome.state,
                    "events": outcome.events,
                    "effects": outcome.effects,
                });
                assert_eq!(actual, trace["expect"], "{name}: {}", trace["name"]);
            }
        }
    }

    #[test]
    fn registry_is_sorted_and_unique() {
        let names: Vec<&str> = REGISTRY.iter().map(|subsystem| subsystem.name()).collect();
        let mut sorted = names.clone();
        sorted.sort_unstable();
        sorted.dedup();
        assert_eq!(names, sorted);
    }
}
