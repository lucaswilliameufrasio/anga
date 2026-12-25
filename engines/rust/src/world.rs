//! Deterministic world layer: places, clock, physiological needs and movement.
//!
//! Mirrors `engines/python/src/anga_python/world.py`. Every value is an
//! integer so both engines produce byte-identical snapshots; the step function
//! is pure over the stored state and the scenario configuration.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value, json};

use crate::world_path::{self, Rect};

pub const MINUTES_PER_DAY: i64 = 1440;
const MAX_OBSTACLES: usize = 256;
const PLACE_KINDS: [&str; 5] = ["home", "work", "market", "square", "other"];
const NEED_KEYS: [&str; 2] = ["satiety", "energy"];
const NEED_DEFAULTS: [(&str, i64); 5] = [
    ("satiety_decay", 3),
    ("energy_decay", 2),
    ("hungry_below", 35),
    ("tired_below", 25),
    ("satisfied_at", 90),
];

#[derive(Debug)]
pub struct WorldError;

type WorldResult<T> = Result<T, WorldError>;

#[derive(Clone)]
pub struct Needs {
    satiety_decay: i64,
    energy_decay: i64,
    pub hungry_below: i64,
    pub tired_below: i64,
    satisfied_at: i64,
}

#[derive(Clone)]
pub struct ConfigPlace {
    id: String,
    title: String,
    kind: String,
    x: i64,
    y: i64,
    satiety: i64,
    energy: i64,
}

#[derive(Clone)]
pub struct ScheduleBlock {
    from_hour: i64,
    to_hour: i64,
    place: String,
}

#[derive(Clone)]
pub struct ConfigResident {
    agent: String,
    home: String,
    place: String,
    satiety: i64,
    energy: i64,
    schedule: Vec<ScheduleBlock>,
}

#[derive(Clone)]
pub struct Config {
    width: i64,
    height: i64,
    start_minute: i64,
    minutes_per_tick: i64,
    speed: i64,
    pub needs: Needs,
    places: Vec<ConfigPlace>,
    residents: Vec<ConfigResident>,
    obstacles: Vec<Rect>,
    pub need_memories: bool,
}

fn valid_id(value: &str) -> bool {
    (1..=128).contains(&value.len()) && value.chars().all(|c| c.is_ascii_graphic())
}

fn bounded(value: Option<&Value>, default: Option<i64>, min: i64, max: i64) -> WorldResult<i64> {
    let number = match value {
        None => default.ok_or(WorldError)?,
        Some(item) => item.as_i64().ok_or(WorldError)?,
    };
    if number < min || number > max {
        return Err(WorldError);
    }
    Ok(number)
}

fn object(value: &Value) -> WorldResult<&Map<String, Value>> {
    value.as_object().ok_or(WorldError)
}

fn only_keys(item: &Map<String, Value>, allowed: &[&str]) -> WorldResult<()> {
    if item.keys().all(|key| allowed.contains(&key.as_str())) {
        Ok(())
    } else {
        Err(WorldError)
    }
}

fn member<'a>(value: Option<&'a Value>, items: &HashSet<String>) -> WorldResult<&'a str> {
    match value.and_then(Value::as_str) {
        Some(text) if items.contains(text) => Ok(text),
        _ => Err(WorldError),
    }
}

/// Returns the normalized world configuration, or `None` without a world.
pub fn validate_world(
    raw: Option<&Value>,
    ticks_per_day: i32,
    agent_ids: &HashSet<String>,
) -> WorldResult<Option<Config>> {
    let Some(raw) = raw else {
        return Ok(None);
    };
    if raw.is_null() {
        return Ok(None);
    }
    let raw = object(raw)?;
    only_keys(
        raw,
        &[
            "width",
            "height",
            "start_minute",
            "speed",
            "needs",
            "places",
            "residents",
            "obstacles",
            "need_memories",
        ],
    )?;
    let ticks_per_day = i64::from(ticks_per_day);
    if ticks_per_day < 1 || MINUTES_PER_DAY % ticks_per_day != 0 {
        return Err(WorldError);
    }
    let width = bounded(raw.get("width"), None, 1, 64)?;
    let height = bounded(raw.get("height"), None, 1, 64)?;
    let start_minute = bounded(raw.get("start_minute"), Some(360), 0, MINUTES_PER_DAY - 1)?;
    let speed = bounded(raw.get("speed"), Some(1), 1, 8)?;
    let empty = Map::new();
    let needs_raw = match raw.get("needs") {
        None => &empty,
        Some(value) => object(value)?,
    };
    let need_keys: Vec<&str> = NEED_DEFAULTS.iter().map(|(key, _)| *key).collect();
    only_keys(needs_raw, &need_keys)?;
    let need = |key: &str, default: i64| bounded(needs_raw.get(key), Some(default), 0, 100);
    let needs = Needs {
        satiety_decay: need("satiety_decay", NEED_DEFAULTS[0].1)?,
        energy_decay: need("energy_decay", NEED_DEFAULTS[1].1)?,
        hungry_below: need("hungry_below", NEED_DEFAULTS[2].1)?,
        tired_below: need("tired_below", NEED_DEFAULTS[3].1)?,
        satisfied_at: need("satisfied_at", NEED_DEFAULTS[4].1)?,
    };
    let places_raw = raw
        .get("places")
        .and_then(Value::as_array)
        .ok_or(WorldError)?;
    if places_raw.is_empty() || places_raw.len() > 64 {
        return Err(WorldError);
    }
    let mut places: Vec<ConfigPlace> = Vec::new();
    let mut seen_places: HashSet<String> = HashSet::new();
    let mut seen_cells: HashSet<(i64, i64)> = HashSet::new();
    for item in places_raw {
        let item = object(item)?;
        only_keys(item, &["id", "title", "kind", "x", "y", "restores"])?;
        let place_id = item.get("id").and_then(Value::as_str).ok_or(WorldError)?;
        if !valid_id(place_id) || !seen_places.insert(place_id.to_string()) {
            return Err(WorldError);
        }
        let title = item
            .get("title")
            .and_then(Value::as_str)
            .ok_or(WorldError)?;
        if title.trim().is_empty() || title.chars().count() > 200 {
            return Err(WorldError);
        }
        let kind = match item.get("kind") {
            None => "other",
            Some(value) => value.as_str().ok_or(WorldError)?,
        };
        if !PLACE_KINDS.contains(&kind) {
            return Err(WorldError);
        }
        let x = bounded(item.get("x"), None, 0, width - 1)?;
        let y = bounded(item.get("y"), None, 0, height - 1)?;
        if !seen_cells.insert((x, y)) {
            return Err(WorldError);
        }
        let restores = match item.get("restores") {
            None => &empty,
            Some(value) => object(value)?,
        };
        only_keys(restores, &NEED_KEYS)?;
        places.push(ConfigPlace {
            id: place_id.to_string(),
            title: title.to_string(),
            kind: kind.to_string(),
            x,
            y,
            satiety: bounded(restores.get("satiety"), Some(0), 0, 100)?,
            energy: bounded(restores.get("energy"), Some(0), 0, 100)?,
        });
    }
    places.sort_by(|left, right| left.id.cmp(&right.id));
    let obstacles_raw: &[Value] = match raw.get("obstacles") {
        None => &[],
        Some(value) => value.as_array().ok_or(WorldError)?,
    };
    if obstacles_raw.len() > MAX_OBSTACLES {
        return Err(WorldError);
    }
    let obstacles = obstacles_raw
        .iter()
        .map(|item| validate_rect(item, width, height))
        .collect::<WorldResult<Vec<_>>>()?;
    let cells: Vec<(i64, i64)> = places.iter().map(|place| (place.x, place.y)).collect();
    check_open(width, height, &obstacles, &cells)?;
    let need_memories = match raw.get("need_memories") {
        None => false,
        Some(value) => value.as_bool().ok_or(WorldError)?,
    };
    let residents_raw = raw
        .get("residents")
        .and_then(Value::as_array)
        .ok_or(WorldError)?;
    if residents_raw.is_empty() {
        return Err(WorldError);
    }
    let mut residents: Vec<ConfigResident> = Vec::new();
    let mut seen_residents: HashSet<String> = HashSet::new();
    for item in residents_raw {
        let item = object(item)?;
        only_keys(
            item,
            &["agent", "home", "place", "satiety", "energy", "schedule"],
        )?;
        let agent = member(item.get("agent"), agent_ids)?;
        if !seen_residents.insert(agent.to_string()) {
            return Err(WorldError);
        }
        let home = member(item.get("home"), &seen_places)?;
        let place = match item.get("place") {
            None => home,
            Some(value) => member(Some(value), &seen_places)?,
        };
        let satiety = bounded(item.get("satiety"), Some(100), 0, 100)?;
        let energy = bounded(item.get("energy"), Some(100), 0, 100)?;
        let schedule_raw: &[Value] = match item.get("schedule") {
            None => &[],
            Some(value) => value.as_array().ok_or(WorldError)?,
        };
        if schedule_raw.len() > 24 {
            return Err(WorldError);
        }
        let mut schedule = Vec::new();
        for block in schedule_raw {
            let block = object(block)?;
            only_keys(block, &["from_hour", "to_hour", "place"])?;
            let from_hour = bounded(block.get("from_hour"), None, 0, 23)?;
            let to_hour = bounded(block.get("to_hour"), None, 1, 24)?;
            if to_hour <= from_hour {
                return Err(WorldError);
            }
            let block_place = member(block.get("place"), &seen_places)?;
            schedule.push(ScheduleBlock {
                from_hour,
                to_hour,
                place: block_place.to_string(),
            });
        }
        residents.push(ConfigResident {
            agent: agent.to_string(),
            home: home.to_string(),
            place: place.to_string(),
            satiety,
            energy,
            schedule,
        });
    }
    residents.sort_by(|left, right| left.agent.cmp(&right.agent));
    Ok(Some(Config {
        width,
        height,
        start_minute,
        minutes_per_tick: MINUTES_PER_DAY / ticks_per_day,
        speed,
        needs,
        places,
        residents,
        obstacles,
        need_memories,
    }))
}

/// A blocked rectangle `{x, y, width=1, height=1}` inside the grid.
fn validate_rect(item: &Value, width: i64, height: i64) -> WorldResult<Rect> {
    let item = object(item)?;
    only_keys(item, &["x", "y", "width", "height"])?;
    let x = bounded(item.get("x"), None, 0, width - 1)?;
    let y = bounded(item.get("y"), None, 0, height - 1)?;
    Ok(Rect {
        x,
        y,
        width: bounded(item.get("width"), Some(1), 1, width - x)?,
        height: bounded(item.get("height"), Some(1), 1, height - y)?,
    })
}

/// Rejects a place on a blocked cell or a place unreachable from another.
fn check_open(
    width: i64,
    height: i64,
    obstacles: &[Rect],
    cells: &[(i64, i64)],
) -> WorldResult<()> {
    if obstacles.is_empty() {
        return Ok(());
    }
    let blocked = world_path::blocked_grid(width, height, obstacles);
    if world_path::places_connected(width, height, &blocked, cells) {
        Ok(())
    } else {
        Err(WorldError)
    }
}

fn rect_value(rect: &Rect) -> Value {
    json!({"x": rect.x, "y": rect.y, "width": rect.width, "height": rect.height})
}

/// The rectangle fields of a `block` event (other event keys are ignored).
fn event_rect(event: &Value, width: i64, height: i64) -> WorldResult<Rect> {
    let mut rect = Map::new();
    for key in ["x", "y", "width", "height"] {
        if let Some(value) = event.get(key) {
            rect.insert(key.to_string(), value.clone());
        }
    }
    validate_rect(&Value::Object(rect), width, height)
}

#[derive(Clone)]
struct StatePlace {
    place_id: String,
    title: String,
    kind: String,
    x: i64,
    y: i64,
    satiety: i64,
    energy: i64,
}

#[derive(Clone)]
struct StateResident {
    agent_id: String,
    home_id: String,
    x: i64,
    y: i64,
    place_id: Option<String>,
    destination_id: Option<String>,
    goal: String,
    scripted_to: Option<String>,
    hold_until: Option<i64>,
    satiety: i64,
    energy: i64,
    /// `(hungry_since, tired_since)`, present only with `need_memories`.
    since: Option<(Option<i64>, Option<i64>)>,
}

#[derive(Clone)]
struct State {
    width: i64,
    height: i64,
    start_minute: i64,
    minutes_per_tick: i64,
    places: Vec<StatePlace>,
    residents: Vec<StateResident>,
    /// Present only once a world has obstacles.
    obstacles: Option<Vec<Rect>>,
}

fn get_i64(value: &Value, key: &str) -> WorldResult<i64> {
    value.get(key).and_then(Value::as_i64).ok_or(WorldError)
}

fn get_str(value: &Value, key: &str) -> WorldResult<String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or(WorldError)
}

fn get_opt_str(value: &Value, key: &str) -> WorldResult<Option<String>> {
    match value.get(key) {
        Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(Some(text.clone())),
        _ => Err(WorldError),
    }
}

fn get_opt_i64(value: &Value, key: &str) -> WorldResult<Option<i64>> {
    match value.get(key) {
        Some(Value::Null) => Ok(None),
        Some(item) => item.as_i64().map(Some).ok_or(WorldError),
        None => Err(WorldError),
    }
}

fn parse_state(value: &Value) -> WorldResult<State> {
    let places = value
        .get("places")
        .and_then(Value::as_array)
        .ok_or(WorldError)?
        .iter()
        .map(|place| {
            let restores = place.get("restores").ok_or(WorldError)?;
            Ok(StatePlace {
                place_id: get_str(place, "place_id")?,
                title: get_str(place, "title")?,
                kind: get_str(place, "kind")?,
                x: get_i64(place, "x")?,
                y: get_i64(place, "y")?,
                satiety: get_i64(restores, "satiety")?,
                energy: get_i64(restores, "energy")?,
            })
        })
        .collect::<WorldResult<Vec<_>>>()?;
    let residents = value
        .get("residents")
        .and_then(Value::as_array)
        .ok_or(WorldError)?
        .iter()
        .map(|resident| {
            Ok(StateResident {
                agent_id: get_str(resident, "agent_id")?,
                home_id: get_str(resident, "home_id")?,
                x: get_i64(resident, "x")?,
                y: get_i64(resident, "y")?,
                place_id: get_opt_str(resident, "place_id")?,
                destination_id: get_opt_str(resident, "destination_id")?,
                goal: get_str(resident, "goal")?,
                scripted_to: get_opt_str(resident, "scripted_to")?,
                hold_until: get_opt_i64(resident, "hold_until")?,
                satiety: get_i64(resident, "satiety")?,
                energy: get_i64(resident, "energy")?,
                since: match resident.get("hungry_since") {
                    None => None,
                    Some(_) => Some((
                        get_opt_i64(resident, "hungry_since")?,
                        get_opt_i64(resident, "tired_since")?,
                    )),
                },
            })
        })
        .collect::<WorldResult<Vec<_>>>()?;
    let obstacles = match value.get("obstacles") {
        None => None,
        Some(items) => Some(
            items
                .as_array()
                .ok_or(WorldError)?
                .iter()
                .map(|rect| {
                    Ok(Rect {
                        x: get_i64(rect, "x")?,
                        y: get_i64(rect, "y")?,
                        width: get_i64(rect, "width")?,
                        height: get_i64(rect, "height")?,
                    })
                })
                .collect::<WorldResult<Vec<_>>>()?,
        ),
    };
    Ok(State {
        obstacles,
        width: get_i64(value, "width")?,
        height: get_i64(value, "height")?,
        start_minute: get_i64(value, "start_minute")?,
        minutes_per_tick: get_i64(value, "minutes_per_tick")?,
        places,
        residents,
    })
}

fn state_value(state: &State) -> Value {
    let places: Vec<Value> = state
        .places
        .iter()
        .map(|place| {
            json!({
                "place_id": place.place_id,
                "title": place.title,
                "kind": place.kind,
                "x": place.x,
                "y": place.y,
                "restores": {"satiety": place.satiety, "energy": place.energy},
            })
        })
        .collect();
    let residents: Vec<Value> = state
        .residents
        .iter()
        .map(|resident| {
            let mut item = json!({
                "agent_id": resident.agent_id,
                "home_id": resident.home_id,
                "x": resident.x,
                "y": resident.y,
                "place_id": resident.place_id,
                "destination_id": resident.destination_id,
                "goal": resident.goal,
                "scripted_to": resident.scripted_to,
                "hold_until": resident.hold_until,
                "satiety": resident.satiety,
                "energy": resident.energy,
            });
            if let Some((hungry, tired)) = resident.since {
                item["hungry_since"] = json!(hungry);
                item["tired_since"] = json!(tired);
            }
            item
        })
        .collect();
    let mut value = json!({
        "width": state.width,
        "height": state.height,
        "start_minute": state.start_minute,
        "minutes_per_tick": state.minutes_per_tick,
        "places": places,
        "residents": residents,
    });
    // Optional keys appear only when used, so worlds without obstacles or
    // need memories keep their original snapshots and digests.
    if let Some(obstacles) = &state.obstacles {
        value["obstacles"] = Value::Array(obstacles.iter().map(rect_value).collect());
    }
    value
}

pub fn initial_state(config: &Config) -> Value {
    let cells: HashMap<&str, &ConfigPlace> = config
        .places
        .iter()
        .map(|place| (place.id.as_str(), place))
        .collect();
    let state = State {
        width: config.width,
        height: config.height,
        start_minute: config.start_minute,
        minutes_per_tick: config.minutes_per_tick,
        places: config
            .places
            .iter()
            .map(|place| StatePlace {
                place_id: place.id.clone(),
                title: place.title.clone(),
                kind: place.kind.clone(),
                x: place.x,
                y: place.y,
                satiety: place.satiety,
                energy: place.energy,
            })
            .collect(),
        residents: config
            .residents
            .iter()
            .map(|resident| {
                let start = cells[resident.place.as_str()];
                StateResident {
                    agent_id: resident.agent.clone(),
                    home_id: resident.home.clone(),
                    x: start.x,
                    y: start.y,
                    place_id: Some(resident.place.clone()),
                    destination_id: None,
                    goal: "idle".to_string(),
                    scripted_to: None,
                    hold_until: None,
                    satiety: resident.satiety,
                    energy: resident.energy,
                    since: config.need_memories.then_some((None, None)),
                }
            })
            .collect(),
        obstacles: (!config.obstacles.is_empty()).then(|| config.obstacles.clone()),
    };
    state_value(&state)
}

fn clock_parts(
    start_minute: i64,
    minutes_per_tick: i64,
    tick: i64,
) -> (i64, i64, i64, &'static str) {
    let minutes = start_minute + tick * minutes_per_tick;
    let of_day = minutes.rem_euclid(MINUTES_PER_DAY);
    let hour = of_day / 60;
    let phase = if hour < 6 {
        "night"
    } else if hour < 12 {
        "morning"
    } else if hour < 18 {
        "afternoon"
    } else {
        "evening"
    };
    (
        minutes.div_euclid(MINUTES_PER_DAY) + 1,
        hour,
        of_day % 60,
        phase,
    )
}

pub fn snapshot_view(state: &Value, tick: i32) -> WorldResult<Value> {
    let parsed = parse_state(state)?;
    let (day, hour, minute, phase) = clock_parts(
        parsed.start_minute,
        parsed.minutes_per_tick,
        i64::from(tick),
    );
    let mut view = state_value(&parsed);
    view["clock"] = json!({"day": day, "hour": hour, "minute": minute, "phase": phase});
    Ok(view)
}

/// Rebuilds a stored state from a checkpoint `world` view (drops `clock`).
pub fn state_from_snapshot(view: &Value) -> WorldResult<Value> {
    Ok(state_value(&parse_state(view)?))
}

pub fn validate_move_event(event: &Value, config: Option<&Config>) -> WorldResult<()> {
    let config = config.ok_or(WorldError)?;
    let residents: HashSet<String> = config.residents.iter().map(|r| r.agent.clone()).collect();
    let places: HashSet<String> = config.places.iter().map(|p| p.id.clone()).collect();
    member(event.get("agent"), &residents)?;
    member(event.get("place"), &places)?;
    if let Some(until) = event.get("until_tick")
        && !until.is_null()
    {
        let until = until.as_i64().ok_or(WorldError)?;
        let tick = event
            .get("tick")
            .and_then(Value::as_i64)
            .ok_or(WorldError)?;
        if until < tick || until > i64::from(i32::MAX) {
            return Err(WorldError);
        }
    }
    Ok(())
}

/// A `block` event closes a rectangle; it must keep every place open.
pub fn validate_block_event(event: &Value, config: Option<&Config>) -> WorldResult<()> {
    let config = config.ok_or(WorldError)?;
    let mut obstacles = config.obstacles.clone();
    obstacles.push(event_rect(event, config.width, config.height)?);
    let cells: Vec<(i64, i64)> = config.places.iter().map(|p| (p.x, p.y)).collect();
    check_open(config.width, config.height, &obstacles, &cells)
}

pub fn apply_block(state: &Value, event: &Value) -> WorldResult<Value> {
    let mut parsed = parse_state(state)?;
    let mut obstacles = parsed.obstacles.take().unwrap_or_default();
    obstacles.push(event_rect(event, parsed.width, parsed.height)?);
    let cells: Vec<(i64, i64)> = parsed.places.iter().map(|p| (p.x, p.y)).collect();
    check_open(parsed.width, parsed.height, &obstacles, &cells)?;
    parsed.obstacles = Some(obstacles);
    Ok(state_value(&parsed))
}

pub fn apply_move(state: &Value, event: &Value) -> WorldResult<Value> {
    let mut parsed = parse_state(state)?;
    let place = event
        .get("place")
        .and_then(Value::as_str)
        .ok_or(WorldError)?;
    if !parsed.places.iter().any(|item| item.place_id == place) {
        return Err(WorldError);
    }
    let agent = event
        .get("agent")
        .and_then(Value::as_str)
        .ok_or(WorldError)?;
    let resident = parsed
        .residents
        .iter_mut()
        .find(|item| item.agent_id == agent)
        .ok_or(WorldError)?;
    resident.scripted_to = Some(place.to_string());
    resident.hold_until = match event.get("until_tick") {
        None | Some(Value::Null) => None,
        Some(value) => Some(value.as_i64().ok_or(WorldError)?),
    };
    Ok(state_value(&parsed))
}

/// The distance field toward `place`, computed once per step.
fn field<'a>(
    fields: &'a mut HashMap<String, Vec<i64>>,
    place: &StatePlace,
    (width, height): (i64, i64),
    blocked: &[bool],
) -> &'a [i64] {
    fields
        .entry(place.place_id.clone())
        .or_insert_with(|| world_path::distance_field(width, height, blocked, (place.x, place.y)))
}

fn scripted_active(resident: &StateResident, tick: i64) -> bool {
    let Some(scripted_to) = &resident.scripted_to else {
        return false;
    };
    match resident.hold_until {
        None => resident.place_id.as_deref() != Some(scripted_to.as_str()),
        Some(hold_until) => tick <= hold_until,
    }
}

pub fn step(
    state: &Value,
    config: &Config,
    tick: i32,
    inactive: &HashSet<String>,
) -> WorldResult<(Value, Vec<Value>)> {
    let mut parsed = parse_state(state)?;
    let tick = i64::from(tick);
    let places: HashMap<String, StatePlace> = parsed
        .places
        .iter()
        .map(|place| (place.place_id.clone(), place.clone()))
        .collect();
    let food: Vec<StatePlace> = parsed
        .places
        .iter()
        .filter(|place| place.satiety > 0)
        .cloned()
        .collect();
    let schedules: HashMap<&str, &Vec<ScheduleBlock>> = config
        .residents
        .iter()
        .map(|resident| (resident.agent.as_str(), &resident.schedule))
        .collect();
    let needs = &config.needs;
    let (_, hour, _, _) = clock_parts(parsed.start_minute, parsed.minutes_per_tick, tick);
    let (width, height) = (parsed.width, parsed.height);
    let blocked = parsed
        .obstacles
        .as_deref()
        .filter(|items| !items.is_empty())
        .map(|items| world_path::blocked_grid(width, height, items));
    let mut fields: HashMap<String, Vec<i64>> = HashMap::new();
    let mut events: Vec<Value> = Vec::new();
    for resident in &mut parsed.residents {
        let agent_id = resident.agent_id.clone();
        if inactive.contains(&agent_id) {
            // Inactive residents (departed, dead, unborn) are frozen in place.
            continue;
        }
        let before = [resident.satiety, resident.energy];
        let current = resident.place_id.clone();
        if let Some(place_id) = &current {
            let place = places.get(place_id).ok_or(WorldError)?;
            resident.satiety = (resident.satiety + place.satiety).min(100);
            resident.energy = (resident.energy + place.energy).min(100);
        }
        resident.satiety = (resident.satiety - needs.satiety_decay).max(0);
        resident.energy = (resident.energy - needs.energy_decay).max(0);
        for (index, (key, threshold)) in [
            ("satiety", needs.hungry_below),
            ("energy", needs.tired_below),
        ]
        .into_iter()
        .enumerate()
        {
            let value = if index == 0 {
                resident.satiety
            } else {
                resident.energy
            };
            if before[index] >= threshold && threshold > value {
                events.push(json!({
                    "id": format!("need_{agent_id}_{key}_{tick}"),
                    "kind": "need",
                    "tick": tick,
                    "agent": agent_id,
                    "need": key,
                    "value": value,
                    "visible_to": [agent_id],
                }));
            }
        }
        let previous_goal = resident.goal.clone();
        let (goal, target): (String, String) = if resident.energy < needs.tired_below
            || (previous_goal == "energy" && resident.energy < needs.satisfied_at)
        {
            ("energy".to_string(), resident.home_id.clone())
        } else if !food.is_empty()
            && (resident.satiety < needs.hungry_below
                || (previous_goal == "satiety" && resident.satiety < needs.satisfied_at))
        {
            let (rx, ry) = (resident.x, resident.y);
            let mut ranked: Vec<(i64, &StatePlace)> = Vec::new();
            for place in &food {
                let manhattan = (place.x - rx).abs() + (place.y - ry).abs();
                let distance = match &blocked {
                    None => manhattan,
                    Some(grid) => world_path::path_distance(
                        field(&mut fields, place, (width, height), grid),
                        width,
                        height,
                        rx,
                        ry,
                    )
                    .unwrap_or(manhattan),
                };
                ranked.push((distance, place));
            }
            let nearest = ranked
                .into_iter()
                .min_by(|(left_distance, left), (right_distance, right)| {
                    left_distance
                        .cmp(right_distance)
                        .then_with(|| left.place_id.cmp(&right.place_id))
                })
                .map(|(_, place)| place)
                .ok_or(WorldError)?;
            ("satiety".to_string(), nearest.place_id.clone())
        } else if scripted_active(resident, tick) {
            (
                "scripted".to_string(),
                resident.scripted_to.clone().ok_or(WorldError)?,
            )
        } else {
            resident.scripted_to = None;
            resident.hold_until = None;
            let block = schedules.get(agent_id.as_str()).and_then(|blocks| {
                blocks
                    .iter()
                    .find(|block| block.from_hour <= hour && hour < block.to_hour)
            });
            match block {
                Some(block) => ("schedule".to_string(), block.place.clone()),
                None => ("home".to_string(), resident.home_id.clone()),
            }
        };
        resident.goal = goal.clone();
        resident.destination_id = Some(target.clone());
        let destination = places.get(&target).ok_or(WorldError)?;
        let (tx, ty) = (destination.x, destination.y);
        let (mut x, mut y) = (resident.x, resident.y);
        if (x, y) != (tx, ty)
            && let Some(from) = &current
        {
            events.push(json!({
                "id": format!("depart_{agent_id}_{tick}"),
                "kind": "depart",
                "tick": tick,
                "agent": agent_id,
                "from": from,
                "to": target,
                "reason": goal,
                "visible_to": [agent_id],
            }));
            resident.place_id = None;
        }
        let mut remaining = config.speed;
        let path = blocked
            .as_ref()
            .map(|grid| field(&mut fields, destination, (width, height), grid));
        while remaining > 0 && (x, y) != (tx, ty) {
            if let Some(path) = &path {
                (x, y) = world_path::next_cell(path, width, height, (x, y), (tx, ty));
            } else if x != tx {
                x += if tx > x { 1 } else { -1 };
            } else {
                y += if ty > y { 1 } else { -1 };
            }
            remaining -= 1;
        }
        resident.x = x;
        resident.y = y;
        if (x, y) == (tx, ty) && resident.place_id.as_deref() != Some(target.as_str()) {
            resident.place_id = Some(target.clone());
            events.push(json!({
                "id": format!("arrive_{agent_id}_{tick}"),
                "kind": "arrive",
                "tick": tick,
                "agent": agent_id,
                "place": target,
                "reason": goal,
                "visible_to": [agent_id],
            }));
        }
    }
    Ok((state_value(&parsed), events))
}

#[cfg(test)]
mod tests {
    use super::*;

    const FIXTURE: &str = include_str!("../../../packages/fixtures/world-validation.json");
    const SCENARIO: &str = include_str!("../../../packages/scenarios/quay-days.json");

    fn set_path(target: &mut Value, path: &[Value], value: Value) {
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
        match last {
            Value::String(name) => {
                cursor
                    .as_object_mut()
                    .expect("object")
                    .insert(name.clone(), value);
            }
            Value::Number(index) => {
                cursor[index.as_u64().expect("index") as usize] = value;
            }
            _ => panic!("invalid path"),
        }
    }

    #[test]
    fn shared_validation_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        let scenario: Value = serde_json::from_str(SCENARIO).expect("scenario");
        let agents: HashSet<String> = scenario["agents"]
            .as_array()
            .expect("agents")
            .iter()
            .map(|agent| agent["id"].as_str().expect("id").to_string())
            .collect();
        for case in fixture["cases"].as_array().expect("cases") {
            let mut world = scenario["world"].clone();
            if case.get("world_null").is_some() {
                world = Value::Null;
            }
            for item in case
                .get("set")
                .and_then(Value::as_array)
                .into_iter()
                .flatten()
            {
                set_path(
                    &mut world,
                    item["path"].as_array().expect("path"),
                    item["value"].clone(),
                );
            }
            let ticks_per_day = case
                .get("ticks_per_day")
                .and_then(Value::as_i64)
                .unwrap_or_else(|| scenario["ticks_per_day"].as_i64().expect("tpd"))
                as i32;
            let result = validate_world(Some(&world), ticks_per_day, &agents);
            assert_eq!(
                result.is_ok(),
                case["valid"].as_bool().expect("valid"),
                "{}",
                case["name"]
            );
        }
    }

    #[test]
    fn clock_and_step_are_deterministic() {
        let scenario: Value = serde_json::from_str(SCENARIO).expect("scenario");
        let agents: HashSet<String> = ["rosa", "davi", "noemi"]
            .into_iter()
            .map(str::to_string)
            .collect();
        let config = validate_world(Some(&scenario["world"]), 24, &agents)
            .expect("valid")
            .expect("world");
        let mut state = initial_state(&config);
        let view = snapshot_view(&state, 18).expect("view");
        assert_eq!(
            view["clock"],
            json!({"day": 2, "hour": 0, "minute": 0, "phase": "night"})
        );
        let mut ids = Vec::new();
        for tick in 1..=8 {
            let (next, events) = step(&state, &config, tick, &HashSet::new()).expect("step");
            ids.extend(events.iter().map(|event| event["id"].clone()));
            state = next;
        }
        assert!(ids.contains(&json!("need_rosa_satiety_6")));
        assert!(ids.contains(&json!("arrive_rosa_8")));
        let rosa = &state["residents"][2];
        assert_eq!(rosa["place_id"], json!("market"));
        assert_eq!(rosa["satiety"], json!(23));
    }
}
