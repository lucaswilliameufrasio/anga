"""Deterministic world layer: places, clock, physiological needs and movement.

Every value is an integer so both engines produce byte-identical snapshots.
The step function is pure: it takes the stored world state plus the scenario
configuration and returns the next state and the derived events.
"""

from __future__ import annotations

import copy
from typing import Any, TypeGuard

from . import world_path

MINUTES_PER_DAY = 1440
MAX_OBSTACLES = 256
PLACE_KINDS = ("home", "work", "market", "square", "other")
NEED_KEYS = ("satiety", "energy")
NEED_DEFAULTS = {
    "satiety_decay": 3,
    "energy_decay": 2,
    "hungry_below": 35,
    "tired_below": 25,
    "satisfied_at": 90,
}


class WorldError(ValueError):
    """Invalid world configuration or world event."""


def is_int(value: Any) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def valid_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and all("!" <= char <= "~" for char in value)
    )


def member(value: Any, items: set[str]) -> bool:
    return isinstance(value, str) and value in items


def bounded(value: Any, minimum: int, maximum: int) -> int:
    if not is_int(value) or value < minimum or value > maximum:
        raise WorldError("integer out of range")
    return int(value)


def only_keys(item: dict[str, Any], allowed: set[str]) -> None:
    if not set(item).issubset(allowed):
        raise WorldError("unknown key")


def validate_world(scenario: dict[str, Any]) -> dict[str, Any] | None:
    """Return the normalized world configuration, or None without a world."""
    raw = scenario.get("world")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise WorldError("world must be an object")
    only_keys(
        raw,
        {
            "width",
            "height",
            "start_minute",
            "speed",
            "needs",
            "places",
            "residents",
            "obstacles",
            "need_memories",
        },
    )
    ticks_per_day = scenario.get("ticks_per_day")
    if (
        not is_int(ticks_per_day)
        or ticks_per_day < 1
        or MINUTES_PER_DAY % ticks_per_day != 0
    ):
        raise WorldError("ticks_per_day must divide 1440")
    width = bounded(raw.get("width"), 1, 64)
    height = bounded(raw.get("height"), 1, 64)
    start_minute = bounded(raw.get("start_minute", 360), 0, MINUTES_PER_DAY - 1)
    speed = bounded(raw.get("speed", 1), 1, 8)
    needs_raw = raw.get("needs", {})
    if not isinstance(needs_raw, dict):
        raise WorldError("needs must be an object")
    only_keys(needs_raw, set(NEED_DEFAULTS))
    needs = {
        key: bounded(needs_raw.get(key, default), 0, 100)
        for key, default in NEED_DEFAULTS.items()
    }
    places_raw = raw.get("places")
    if not isinstance(places_raw, list) or not places_raw or len(places_raw) > 64:
        raise WorldError("places must be a non-empty list")
    places: list[dict[str, Any]] = []
    seen_places: set[str] = set()
    seen_cells: set[tuple[int, int]] = set()
    for item in places_raw:
        if not isinstance(item, dict):
            raise WorldError("place must be an object")
        only_keys(item, {"id", "title", "kind", "x", "y", "restores"})
        place_id = item.get("id")
        if not valid_id(place_id) or place_id in seen_places:
            raise WorldError("invalid place id")
        seen_places.add(place_id)
        title = item.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 200:
            raise WorldError("invalid place title")
        kind = item.get("kind", "other")
        if kind not in PLACE_KINDS:
            raise WorldError("invalid place kind")
        x = bounded(item.get("x"), 0, width - 1)
        y = bounded(item.get("y"), 0, height - 1)
        if (x, y) in seen_cells:
            raise WorldError("duplicate place cell")
        seen_cells.add((x, y))
        restores_raw = item.get("restores", {})
        if not isinstance(restores_raw, dict):
            raise WorldError("restores must be an object")
        only_keys(restores_raw, set(NEED_KEYS))
        restores = {key: bounded(restores_raw.get(key, 0), 0, 100) for key in NEED_KEYS}
        places.append(
            {
                "place_id": place_id,
                "title": title,
                "kind": kind,
                "x": x,
                "y": y,
                "restores": restores,
            }
        )
    places.sort(key=lambda place: place["place_id"])
    obstacles_raw = raw.get("obstacles", [])
    if not isinstance(obstacles_raw, list) or len(obstacles_raw) > MAX_OBSTACLES:
        raise WorldError("obstacles must be a list")
    obstacles = [validate_rect(item, width, height) for item in obstacles_raw]
    check_open(width, height, obstacles, places)
    need_memories = raw.get("need_memories", False)
    if not isinstance(need_memories, bool):
        raise WorldError("need_memories must be a boolean")
    agents = {agent["id"] for agent in scenario["agents"]}
    residents_raw = raw.get("residents")
    if not isinstance(residents_raw, list) or not residents_raw:
        raise WorldError("residents must be a non-empty list")
    residents: list[dict[str, Any]] = []
    seen_residents: set[str] = set()
    for item in residents_raw:
        if not isinstance(item, dict):
            raise WorldError("resident must be an object")
        only_keys(item, {"agent", "home", "place", "satiety", "energy", "schedule"})
        agent_id = item.get("agent")
        if not member(agent_id, agents) or agent_id in seen_residents:
            raise WorldError("invalid resident agent")
        seen_residents.add(agent_id)
        home = item.get("home")
        if not member(home, seen_places):
            raise WorldError("invalid home")
        place = item.get("place", home)
        if not member(place, seen_places):
            raise WorldError("invalid start place")
        satiety = bounded(item.get("satiety", 100), 0, 100)
        energy = bounded(item.get("energy", 100), 0, 100)
        schedule_raw = item.get("schedule", [])
        if not isinstance(schedule_raw, list) or len(schedule_raw) > 24:
            raise WorldError("invalid schedule")
        schedule: list[dict[str, Any]] = []
        for block in schedule_raw:
            if not isinstance(block, dict):
                raise WorldError("invalid schedule block")
            only_keys(block, {"from_hour", "to_hour", "place"})
            from_hour = bounded(block.get("from_hour"), 0, 23)
            to_hour = bounded(block.get("to_hour"), 1, 24)
            if to_hour <= from_hour or not member(block.get("place"), seen_places):
                raise WorldError("invalid schedule block")
            schedule.append(
                {"from_hour": from_hour, "to_hour": to_hour, "place": block["place"]}
            )
        residents.append(
            {
                "agent_id": agent_id,
                "home": home,
                "place": place,
                "satiety": satiety,
                "energy": energy,
                "schedule": schedule,
            }
        )
    residents.sort(key=lambda resident: resident["agent_id"])
    return {
        "width": width,
        "height": height,
        "start_minute": start_minute,
        "minutes_per_tick": MINUTES_PER_DAY // ticks_per_day,
        "speed": speed,
        "needs": needs,
        "places": places,
        "residents": residents,
        "obstacles": obstacles,
        "need_memories": need_memories,
    }


def validate_rect(item: Any, width: int, height: int) -> dict[str, int]:
    """A blocked rectangle ``{x, y, width=1, height=1}`` inside the grid."""
    if not isinstance(item, dict):
        raise WorldError("obstacle must be an object")
    only_keys(item, {"x", "y", "width", "height"})
    x = bounded(item.get("x"), 0, width - 1)
    y = bounded(item.get("y"), 0, height - 1)
    rect_width = bounded(item.get("width", 1), 1, width - x)
    rect_height = bounded(item.get("height", 1), 1, height - y)
    return {"x": x, "y": y, "width": rect_width, "height": rect_height}


def check_open(
    width: int,
    height: int,
    obstacles: list[dict[str, int]],
    places: list[dict[str, Any]],
) -> None:
    """Reject a place on a blocked cell or a place unreachable from another."""
    if not obstacles:
        return
    blocked = world_path.blocked_grid(width, height, obstacles)
    cells = [(place["x"], place["y"]) for place in places]
    if not world_path.places_connected(width, height, blocked, cells):
        raise WorldError("blocked or unreachable place")


def initial_state(config: dict[str, Any]) -> dict[str, Any]:
    cells = {place["place_id"]: place for place in config["places"]}
    state = {
        "width": config["width"],
        "height": config["height"],
        "start_minute": config["start_minute"],
        "minutes_per_tick": config["minutes_per_tick"],
        "places": copy.deepcopy(config["places"]),
        "residents": [
            {
                "agent_id": resident["agent_id"],
                "home_id": resident["home"],
                "x": cells[resident["place"]]["x"],
                "y": cells[resident["place"]]["y"],
                "place_id": resident["place"],
                "destination_id": None,
                "goal": "idle",
                "scripted_to": None,
                "hold_until": None,
                "satiety": resident["satiety"],
                "energy": resident["energy"],
            }
            for resident in config["residents"]
        ],
    }
    # Optional keys appear only when used, so worlds without obstacles or need
    # memories keep their original snapshots and digests.
    if config["obstacles"]:
        state["obstacles"] = copy.deepcopy(config["obstacles"])
    if config["need_memories"]:
        for resident in state["residents"]:
            resident["hungry_since"] = None
            resident["tired_since"] = None
    return state


def clock(state: dict[str, Any], tick: int) -> dict[str, Any]:
    minutes = state["start_minute"] + tick * state["minutes_per_tick"]
    of_day = minutes % MINUTES_PER_DAY
    hour = of_day // 60
    if hour < 6:
        phase = "night"
    elif hour < 12:
        phase = "morning"
    elif hour < 18:
        phase = "afternoon"
    else:
        phase = "evening"
    return {
        "day": minutes // MINUTES_PER_DAY + 1,
        "hour": hour,
        "minute": of_day % 60,
        "phase": phase,
    }


def snapshot_view(state: dict[str, Any], tick: int) -> dict[str, Any]:
    view = copy.deepcopy(state)
    view["clock"] = clock(state, tick)
    return view


def validate_move_event(event: dict[str, Any], config: dict[str, Any] | None) -> None:
    if config is None:
        raise WorldError("scenario has no world")
    residents = {resident["agent_id"] for resident in config["residents"]}
    places = {place["place_id"] for place in config["places"]}
    if not member(event.get("agent"), residents) or not member(
        event.get("place"), places
    ):
        raise WorldError("unknown resident or place")
    until = event.get("until_tick")
    if until is not None and (
        not is_int(until) or until < event["tick"] or until > 2_147_483_647
    ):
        raise WorldError("invalid until_tick")


def validate_block_event(event: dict[str, Any], config: dict[str, Any] | None) -> None:
    """A ``block`` event closes a rectangle; it must keep every place open."""
    if config is None:
        raise WorldError("scenario has no world")
    rect = {key: event[key] for key in ("x", "y", "width", "height") if key in event}
    obstacles = [
        *config["obstacles"],
        validate_rect(rect, config["width"], config["height"]),
    ]
    check_open(config["width"], config["height"], obstacles, config["places"])


def apply_block(state: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    next_state = copy.deepcopy(state)
    rect = {key: event[key] for key in ("x", "y", "width", "height") if key in event}
    obstacles = [
        *next_state.get("obstacles", []),
        validate_rect(rect, next_state["width"], next_state["height"]),
    ]
    check_open(
        next_state["width"], next_state["height"], obstacles, next_state["places"]
    )
    next_state["obstacles"] = obstacles
    return next_state


def apply_move(state: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    next_state = copy.deepcopy(state)
    places = {place["place_id"] for place in next_state["places"]}
    if not member(event.get("place"), places):
        raise WorldError("unknown place")
    for resident in next_state["residents"]:
        if resident["agent_id"] == event.get("agent"):
            resident["scripted_to"] = event["place"]
            resident["hold_until"] = event.get("until_tick")
            return next_state
    raise WorldError("unknown resident")


def scripted_active(resident: dict[str, Any], tick: int) -> bool:
    """A scripted move holds until arrival, or through ``hold_until`` when set."""
    if resident["scripted_to"] is None:
        return False
    if resident["hold_until"] is None:
        return resident["place_id"] != resident["scripted_to"]
    return tick <= resident["hold_until"]


def step(
    state: dict[str, Any],
    config: dict[str, Any],
    tick: int,
    inactive: set[str] | frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    next_state = copy.deepcopy(state)
    places = {place["place_id"]: place for place in next_state["places"]}
    food = [place for place in next_state["places"] if place["restores"]["satiety"] > 0]
    schedules = {
        resident["agent_id"]: resident["schedule"] for resident in config["residents"]
    }
    needs = config["needs"]
    hour = clock(next_state, tick)["hour"]
    width, height = next_state["width"], next_state["height"]
    obstacles = next_state.get("obstacles", [])
    blocked = world_path.blocked_grid(width, height, obstacles) if obstacles else None
    fields: dict[str, list[int]] = {}

    def field(place: dict[str, Any]) -> list[int]:
        if place["place_id"] not in fields:
            fields[place["place_id"]] = world_path.distance_field(
                width, height, blocked or bytearray(), (place["x"], place["y"])
            )
        return fields[place["place_id"]]

    def distance(place: dict[str, Any], x: int, y: int) -> int:
        manhattan = abs(place["x"] - x) + abs(place["y"] - y)
        if blocked is None:
            return manhattan
        steps = world_path.path_distance(field(place), width, height, x, y)
        return manhattan if steps is None else steps

    events: list[dict[str, Any]] = []
    for resident in next_state["residents"]:
        agent_id = resident["agent_id"]
        if agent_id in inactive:
            # Inactive residents (departed, dead, unborn) are frozen in place.
            continue
        before = {key: resident[key] for key in NEED_KEYS}
        current = resident["place_id"]
        if current is not None:
            restores = places[current]["restores"]
            for key in NEED_KEYS:
                resident[key] = min(100, resident[key] + restores[key])
        resident["satiety"] = max(0, resident["satiety"] - needs["satiety_decay"])
        resident["energy"] = max(0, resident["energy"] - needs["energy_decay"])
        for key, threshold in (
            ("satiety", needs["hungry_below"]),
            ("energy", needs["tired_below"]),
        ):
            if before[key] >= threshold > resident[key]:
                events.append(
                    {
                        "id": f"need_{agent_id}_{key}_{tick}",
                        "kind": "need",
                        "tick": tick,
                        "agent": agent_id,
                        "need": key,
                        "value": resident[key],
                        "visible_to": [agent_id],
                    }
                )
        goal = resident["goal"]
        target: str | None = None
        if resident["energy"] < needs["tired_below"] or (
            goal == "energy" and resident["energy"] < needs["satisfied_at"]
        ):
            goal, target = "energy", resident["home_id"]
        elif food and (
            resident["satiety"] < needs["hungry_below"]
            or (goal == "satiety" and resident["satiety"] < needs["satisfied_at"])
        ):
            nearest = min(
                food,
                key=lambda place: (
                    distance(place, resident["x"], resident["y"]),
                    place["place_id"],
                ),
            )
            goal, target = "satiety", nearest["place_id"]
        elif scripted_active(resident, tick):
            goal, target = "scripted", resident["scripted_to"]
        else:
            resident["scripted_to"] = None
            resident["hold_until"] = None
            goal, target = "home", resident["home_id"]
            for block in schedules.get(agent_id, []):
                if block["from_hour"] <= hour < block["to_hour"]:
                    goal, target = "schedule", block["place"]
                    break
        resident["goal"] = goal
        resident["destination_id"] = target
        destination = places[target]
        tx, ty = destination["x"], destination["y"]
        x, y = resident["x"], resident["y"]
        if (x, y) != (tx, ty) and current is not None:
            events.append(
                {
                    "id": f"depart_{agent_id}_{tick}",
                    "kind": "depart",
                    "tick": tick,
                    "agent": agent_id,
                    "from": current,
                    "to": target,
                    "reason": goal,
                    "visible_to": [agent_id],
                }
            )
            resident["place_id"] = None
        remaining = config["speed"]
        while remaining > 0 and (x, y) != (tx, ty):
            if blocked is not None:
                x, y = world_path.next_cell(
                    field(destination), width, height, x, y, tx, ty
                )
            elif x != tx:
                x += 1 if tx > x else -1
            else:
                y += 1 if ty > y else -1
            remaining -= 1
        resident["x"], resident["y"] = x, y
        if (x, y) == (tx, ty) and resident["place_id"] != target:
            resident["place_id"] = target
            events.append(
                {
                    "id": f"arrive_{agent_id}_{tick}",
                    "kind": "arrive",
                    "tick": tick,
                    "agent": agent_id,
                    "place": target,
                    "reason": goal,
                    "visible_to": [agent_id],
                }
            )
    return next_state, events
