//! Deterministic 4-neighbour shortest paths on the world grid.
//!
//! Mirrors `engines/python/src/anga_python/world_path.py`. A distance field
//! holds, for every cell (`y * width + x`), the steps to the target or `-1`
//! when the cell is blocked or cut off. Ties between equally short moves
//! prefer east, west, south, north, which on a grid without obstacles is the
//! legacy "X first, then Y" walk.

use std::collections::VecDeque;

/// East, west, south, north: the fixed tie-breaking order.
const NEIGHBOURS: [(i64, i64); 4] = [(1, 0), (-1, 0), (0, 1), (0, -1)];

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Rect {
    pub x: i64,
    pub y: i64,
    pub width: i64,
    pub height: i64,
}

fn index(width: i64, x: i64, y: i64) -> usize {
    (y * width + x) as usize
}

fn neighbours(width: i64, height: i64, x: i64, y: i64) -> impl Iterator<Item = (i64, i64)> {
    NEIGHBOURS
        .iter()
        .map(move |(dx, dy)| (x + dx, y + dy))
        .filter(move |(nx, ny)| (0..width).contains(nx) && (0..height).contains(ny))
}

/// One flag per cell, true when any rectangle covers it.
pub fn blocked_grid(width: i64, height: i64, obstacles: &[Rect]) -> Vec<bool> {
    let mut grid = vec![false; (width * height) as usize];
    for rect in obstacles {
        for row in rect.y..rect.y + rect.height {
            let start = index(width, rect.x, row);
            grid[start..start + rect.width as usize].fill(true);
        }
    }
    grid
}

pub fn distance_field(width: i64, height: i64, blocked: &[bool], target: (i64, i64)) -> Vec<i64> {
    let mut field = vec![-1; (width * height) as usize];
    let (tx, ty) = target;
    if blocked[index(width, tx, ty)] {
        return field;
    }
    field[index(width, tx, ty)] = 0;
    let mut queue = VecDeque::from([(tx, ty)]);
    while let Some((x, y)) = queue.pop_front() {
        let step = field[index(width, x, y)] + 1;
        for (nx, ny) in neighbours(width, height, x, y) {
            let cell = index(width, nx, ny);
            if field[cell] < 0 && !blocked[cell] {
                field[cell] = step;
                queue.push_back((nx, ny));
            }
        }
    }
    field
}

/// Steps from `(x, y)` to the field's target, or `None` if cut off. A
/// resident on a blocked cell may step off it onto a reachable neighbour.
pub fn path_distance(field: &[i64], width: i64, height: i64, x: i64, y: i64) -> Option<i64> {
    let here = field[index(width, x, y)];
    if here >= 0 {
        return Some(here);
    }
    neighbours(width, height, x, y)
        .map(|(nx, ny)| field[index(width, nx, ny)])
        .filter(|value| *value >= 0)
        .min()
        .map(|value| value + 1)
}

/// One step toward the target along a shortest path: the reachable
/// neighbour with the smallest distance, ties in `NEIGHBOURS` order. When no
/// neighbour is reachable it steps as on an empty grid, X first then Y.
pub fn next_cell(
    field: &[i64],
    width: i64,
    height: i64,
    (x, y): (i64, i64),
    (tx, ty): (i64, i64),
) -> (i64, i64) {
    let mut best: Option<((i64, i64), i64)> = None;
    for (nx, ny) in neighbours(width, height, x, y) {
        let value = field[index(width, nx, ny)];
        if value >= 0 && best.is_none_or(|(_, current)| value < current) {
            best = Some(((nx, ny), value));
        }
    }
    if let Some((cell, _)) = best {
        return cell;
    }
    if x != tx {
        (x + if tx > x { 1 } else { -1 }, y)
    } else {
        (x, y + if ty > y { 1 } else { -1 })
    }
}

/// True when no cell is blocked and every cell reaches every other.
pub fn places_connected(width: i64, height: i64, blocked: &[bool], cells: &[(i64, i64)]) -> bool {
    if cells.iter().any(|(x, y)| blocked[index(width, *x, *y)]) {
        return false;
    }
    let field = distance_field(width, height, blocked, cells[0]);
    cells.iter().all(|(x, y)| field[index(width, *x, *y)] >= 0)
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;

    use serde_json::{Value, json};

    use crate::world::{self, Config};

    const FIXTURE: &str = include_str!("../../../packages/fixtures/world-paths.json");
    const FOOTBRIDGE: &str = include_str!("../../../packages/scenarios/footbridge.json");

    fn config(world_value: &Value, agents: &[&str]) -> Option<Config> {
        let agents: HashSet<String> = agents.iter().map(|id| id.to_string()).collect();
        world::validate_world(Some(world_value), 24, &agents)
            .ok()
            .flatten()
    }

    #[test]
    fn shared_path_fixture() {
        let fixture: Value = serde_json::from_str(FIXTURE).expect("fixture");
        let agent = fixture["agent"].as_str().expect("agent");
        for case in fixture["walks"].as_array().expect("walks") {
            let name = &case["name"];
            let config = config(&case["world"], &[agent]).expect("valid walk world");
            let mut state = world::initial_state(&config);
            let mut cells = Vec::new();
            for (offset, _) in case["cells"].as_array().expect("cells").iter().enumerate() {
                let tick = offset as i32 + 1;
                if case["block"]["tick"].as_i64() == Some(i64::from(tick)) {
                    state = world::apply_block(&state, &case["block"]).expect("block");
                }
                state = world::step(&state, &config, tick, &HashSet::new())
                    .expect("step")
                    .0;
                let walker = &state["residents"][0];
                cells.push(json!([walker["x"], walker["y"]]));
            }
            assert_eq!(Value::Array(cells), case["cells"], "{name}");
            if let Some(destination) = case.get("destination") {
                assert_eq!(
                    &state["residents"][0]["destination_id"], destination,
                    "{name}"
                );
            }
        }
        for case in fixture["blocks"].as_array().expect("blocks") {
            let config = config(&case["world"], &[agent]).expect("valid block world");
            let state = world::initial_state(&config);
            let valid = case["valid"].as_bool().expect("valid");
            assert_eq!(
                world::validate_block_event(&case["block"], Some(&config)).is_ok(),
                valid,
                "{}",
                case["name"]
            );
            assert_eq!(
                world::apply_block(&state, &case["block"]).is_ok(),
                valid,
                "{}",
                case["name"]
            );
        }
    }

    #[test]
    fn obstacle_count_is_bounded() {
        let mut scenario: Value = serde_json::from_str(FOOTBRIDGE).expect("scenario");
        let corner = json!({"x": 0, "y": 7});
        scenario["world"]["obstacles"] = Value::Array(vec![corner.clone(); 256]);
        assert!(config(&scenario["world"], &["caua", "bia"]).is_some());
        scenario["world"]["obstacles"] = Value::Array(vec![corner; 257]);
        assert!(config(&scenario["world"], &["caua", "bia"]).is_none());
    }

    #[test]
    fn footbridge_detour_delays_relief() {
        let scenario: Value = serde_json::from_str(FOOTBRIDGE).expect("scenario");
        let config = config(&scenario["world"], &["caua", "bia"]).expect("world");
        let mut reliefs = Vec::new();
        for branch in ["open", "closed"] {
            let mut state = world::initial_state(&config);
            let mut texts = Vec::new();
            for tick in 1..=24 {
                for event in scenario["branches"][branch].as_array().expect("branch") {
                    if event["tick"] == json!(tick) {
                        state = world::apply_block(&state, event).expect("block");
                    }
                }
                let (next, derived) =
                    world::step(&state, &config, tick, &HashSet::new()).expect("step");
                let (next, relief, effects) = crate::world_needs::episodes(
                    &state,
                    &next,
                    &derived,
                    &config,
                    tick,
                    &HashSet::new(),
                )
                .expect("episodes");
                reliefs.extend(relief.iter().map(|event| event["id"].clone()));
                texts.extend(
                    effects
                        .iter()
                        .filter(|effect| effect["type"] == "memory")
                        .map(|effect| effect["text"].clone()),
                );
                state = next;
            }
            assert_eq!(texts[0], json!("I got hungry at Estaleiro."), "{branch}");
        }
        assert_eq!(
            reliefs,
            vec![
                json!("relief_caua_satiety_13"),
                json!("relief_caua_satiety_23")
            ]
        );
    }
}
