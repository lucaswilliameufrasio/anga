"""World obstacles, pathfinding and need memories (``footbridge``).

Imported by local.py. Runs the shared path fixture in Python, then the
``footbridge`` scenario on both live engines: the closed footbridge forces a
detour, so Cauã reaches the market later and remembers a longer hunger. It
checks the episodes and their evidence, owner-only knowledge, emotions,
retrieval, same-tick composition with a core event, forks, interventions,
runtime ``block`` rejections, parity and restart persistence, and measures
the cost of a 64x64 grid with 256 residents.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from subsystem_checks.client import (
    advance,
    canonical,
    check,
    checkpoint,
    create,
    fork,
    intervene,
    post,
    state,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIO = "footbridge"
LAST = 24
# Generous budget per tick of the 64x64/256-resident world; the measured
# values are printed and recorded in docs/world-paths.md.
TICK_BUDGET_SECONDS = 5.0


def accepts(action, *args) -> bool:
    from anga_python.world import WorldError

    try:
        action(*args)
    except WorldError:
        return False
    return True


def verify_path_fixture() -> None:
    from anga_python import world as world_model

    fixture = json.loads((ROOT / "packages/fixtures/world-paths.json").read_text())
    agents = [{"id": fixture["agent"]}]
    for case in fixture["walks"]:
        scenario = {"ticks_per_day": fixture["ticks_per_day"], "agents": agents}
        config = world_model.validate_world({**scenario, "world": case["world"]})
        check(config is not None, case["name"])
        assert config is not None
        world = world_model.initial_state(config)
        cells = []
        block = case.get("block")
        for tick in range(1, len(case["cells"]) + 1):
            if block is not None and block["tick"] == tick:
                world = world_model.apply_block(world, block)
            world, _ = world_model.step(world, config, tick)
            walker = world["residents"][0]
            cells.append([walker["x"], walker["y"]])
        check(cells == case["cells"], f"path fixture {case['name']}: {cells}")
        if "destination" in case:
            check(
                world["residents"][0]["destination_id"] == case["destination"],
                f"path fixture destination {case['name']}",
            )
    for case in fixture["blocks"]:
        scenario = {"ticks_per_day": fixture["ticks_per_day"], "agents": agents}
        config = world_model.validate_world({**scenario, "world": case["world"]})
        assert config is not None
        world = world_model.initial_state(config)
        check(
            accepts(world_model.validate_block_event, case["block"], config)
            == accepts(world_model.apply_block, world, case["block"])
            == case["valid"],
            f"block fixture {case['name']}",
        )
    base = json.loads((ROOT / f"packages/scenarios/{SCENARIO}.json").read_text())
    for count, valid in ((256, True), (257, False)):
        scenario = json.loads(json.dumps(base))
        scenario["world"]["obstacles"] = [{"x": 0, "y": 7}] * count
        check(
            accepts(world_model.validate_world, scenario) == valid,
            f"{count} obstacles validity",
        )
    print(
        f"python: world path fixture OK ({len(fixture['walks'])} walks, "
        f"{len(fixture['blocks'])} blocks)"
    )


def resident(snapshot: dict[str, Any], agent: str) -> dict[str, Any]:
    return next(r for r in snapshot["world"]["residents"] if r["agent_id"] == agent)


def memories(snapshot: dict[str, Any], agent: str) -> dict[str, dict[str, Any]]:
    return {
        item["memory_id"]: item
        for item in snapshot["memories"]
        if item["agent_id"] == agent
    }


def need_memories(snapshot: dict[str, Any], agent: str) -> dict[str, str]:
    return {
        memory_id: item["text"]
        for memory_id, item in memories(snapshot, agent).items()
        if memory_id.startswith(("need_", "relief_"))
    }


def emotion(snapshot: dict[str, Any], agent: str, tick: int) -> dict[str, Any]:
    rows = [
        item
        for item in snapshot["emotions"]
        if item["agent_id"] == agent and item["tick"] == tick
    ]
    check(len(rows) == 1, f"emotion {agent}@{tick}: {rows}")
    return rows[0]


def retrieve(url: str, run_id: str, agent: str, query: str) -> list[dict[str, Any]]:
    payload = {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent,
        "tick": LAST,
        "query": query,
        "top_k": 3,
        "ticks_per_day": 24,
    }
    result = post(url, f"/runs/{run_id}/memories/retrieve", payload)
    return result["memories"]


def verify_branches(url: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    for branch in ("open", "closed"):
        create(url, f"fb-{branch}", SCENARIO, branch)
        advance(url, f"fb-{branch}", LAST)
    start = checkpoint(url, "fb-open", 0)["snapshot"]["world"]
    check(
        start["obstacles"]
        == [
            {"x": 6, "y": 0, "width": 1, "height": 2},
            {"x": 6, "y": 3, "width": 1, "height": 4},
            {"x": 3, "y": 3, "width": 2, "height": 1},
        ]
        and resident({"world": start}, "caua")["hungry_since"] is None,
        f"footbridge initial world: {start}",
    )
    open_end = checkpoint(url, "fb-open", LAST)
    closed_end = checkpoint(url, "fb-closed", LAST)
    opened, closed = open_end["snapshot"], closed_end["snapshot"]
    check(
        open_end["state_digest"] != closed_end["state_digest"],
        "footbridge branches should diverge",
    )
    check(
        len(closed["world"]["obstacles"]) == 4
        and closed["world"]["obstacles"][3]
        == {"x": 6, "y": 2, "width": 1, "height": 1},
        "closed footbridge obstacle missing",
    )
    # Both branches start the same episode; the detour delays the relief.
    check(
        need_memories(opened, "caua")
        == {
            "need_caua_satiety_6_caua": "I got hungry at Estaleiro.",
            "relief_caua_satiety_13_caua": (
                "I finally ate at Mercado da margem after 7 hours hungry."
            ),
        },
        f"open need memories: {need_memories(opened, 'caua')}",
    )
    check(
        need_memories(closed, "caua")
        == {
            "need_caua_satiety_6_caua": "I got hungry at Estaleiro.",
            "relief_caua_satiety_23_caua": (
                "I finally ate at Mercado da margem after 17 hours hungry."
            ),
        },
        f"closed need memories: {need_memories(closed, 'caua')}",
    )
    # Only the resident knows: no other perception or memory of the episode.
    for snapshot in (opened, closed):
        check(not need_memories(snapshot, "bia"), "bia learned caua's hunger")
        owners = {
            item["agent_id"]
            for item in snapshot["perceptions"]
            if item["event_id"].startswith(("need_", "relief_"))
        }
        check(owners == {"caua"}, f"need perceptions leaked: {owners}")
    evidence = [
        item
        for item in closed["memory_evidence"]
        if item["memory_id"] == "relief_caua_satiety_23_caua"
    ]
    check(
        [item["event_id"] for item in evidence] == ["relief_caua_satiety_23"],
        f"relief evidence: {evidence}",
    )
    relief = next(
        item["payload"]
        for item in closed["events"]
        if item["event_id"] == "relief_caua_satiety_23"
    )
    check(
        relief
        == {
            "id": "relief_caua_satiety_23",
            "kind": "relief",
            "tick": 23,
            "agent": "caua",
            "need": "satiety",
            "place": "market",
            "waited_minutes": 1020,
            "value": 50,
            "visible_to": ["caua"],
        },
        f"relief payload: {relief}",
    )
    # Appraisal: hardship when hunger starts, a stronger relief after 17 hours.
    check(emotion(opened, "caua", 6)["appraisal"] == "hardship", "hardship emotion")
    open_relief = emotion(opened, "caua", 13)
    closed_relief = emotion(closed, "caua", 23)
    check(
        open_relief["appraisal"] == closed_relief["appraisal"] == "relief"
        and closed_relief["intensity"] > open_relief["intensity"],
        f"relief emotions: {open_relief} {closed_relief}",
    )
    # The detour is visible on the map: Cauã walks south of the river.
    detour = checkpoint(url, "fb-closed", 12)["snapshot"]
    straight = checkpoint(url, "fb-open", 9)["snapshot"]
    check(
        (resident(detour, "caua")["x"], resident(detour, "caua")["y"]) == (5, 7)
        and (resident(straight, "caua")["x"], resident(straight, "caua")["y"])
        == (7, 2),
        "footbridge trajectories",
    )
    # Retrieval: the longer wait is more important, so it ranks higher.
    open_top = retrieve(url, "fb-open", "caua", "hungry at the market")
    closed_top = retrieve(url, "fb-closed", "caua", "hungry at the market")
    check(
        closed_top[0]["memory_id"] == "relief_caua_satiety_23_caua"
        and open_top[0]["memory_id"] in need_memories(opened, "caua")
        and closed_top[0]["score"] > open_top[0]["score"],
        f"need memory retrieval: {open_top[0]} {closed_top[0]}",
    )
    parity.update(
        fb_start=start,
        fb_open=open_end,
        fb_closed=closed_end,
        fb_open_top=open_top,
        fb_closed_top=closed_top,
    )
    return parity


def verify_fork_and_interventions(url: str, closed_digest: str) -> dict[str, Any]:
    parity: dict[str, Any] = {}
    # A fork mid-episode keeps the open hunger (hungry_since) and finishes it.
    fork(url, "fb-closed", "fb-closed-fork", 10)
    middle = checkpoint(url, "fb-closed-fork", 10)["snapshot"]
    check(resident(middle, "caua")["hungry_since"] == 6, "fork lost hungry_since")
    advance(url, "fb-closed-fork", LAST)
    again = checkpoint(url, "fb-closed-fork", LAST)
    check(again["state_digest"] == closed_digest, "footbridge fork diverged")
    # Closing the bridge by intervention reproduces the closed episode.
    bridge = {
        "tick": 3,
        "id": "iv_bridge",
        "kind": "block",
        "x": 6,
        "y": 2,
        "visible_to": ["caua"],
    }
    intervene(url, "fb-open", "fb-iv", 2, [bridge])
    advance(url, "fb-iv", LAST)
    iv_end = checkpoint(url, "fb-iv", LAST)
    check(
        set(need_memories(iv_end["snapshot"], "caua"))
        == {"need_caua_satiety_6_caua", "relief_caua_satiety_23_caua"},
        "intervention did not delay the relief",
    )
    # Same-tick composition: an overdue loan (core emotion) and the hunger
    # (world emotion) hit Cauã at tick 6; the appraisals compose.
    loan = [
        {
            "tick": 5,
            "id": "iv_loan",
            "kind": "lend",
            "from": "caua",
            "to": "bia",
            "amount": 50,
            "due_tick": 6,
            "visible_to": ["caua", "bia"],
        },
        {
            "tick": 6,
            "id": "iv_late",
            "kind": "overdue",
            "loan_id": "iv_loan",
            "visible_to": ["caua", "bia"],
        },
    ]
    intervene(url, "fb-open", "fb-compose", 4, loan)
    advance(url, "fb-compose", 8)
    composed = checkpoint(url, "fb-compose", 8)["snapshot"]
    merged = [
        item
        for item in composed.get("cognition_merges", [])
        if item["target"] == "emotion" and item["agent_id"] == "caua"
    ]
    row = emotion(composed, "caua", 6)
    check(
        len(merged) == 1
        and merged[0]["tick"] == 6
        and merged[0]["replaced"]["appraisal"] == "default"
        and row["appraisal"] == "hardship"
        and row["source_memory_id"] == "need_caua_satiety_6_caua",
        f"need emotion did not compose: {merged} {row}",
    )
    # Runtime rejections: static ones at intervention time, dynamic at advance.
    for index, bad in enumerate(
        (
            dict(bridge, x=9, y=2),  # the market cell
            dict(bridge, y=0, height=8),  # the whole river: the banks split
            dict(bridge, x=11, width=2),  # past the east edge
            {key: value for key, value in bridge.items() if key != "x"},
        )
    ):
        intervene(url, "fb-open", f"fb-bad-{index}", 2, [bad], 422)
    # Each crossing may close alone; closing the second one cuts the banks,
    # so that tick fails with 409 and the run stays where it was.
    both = [bridge, dict(bridge, tick=4, id="iv_ford", x=6, y=7)]
    intervene(url, "fb-open", "fb-cut", 2, both)
    advance(url, "fb-cut", 3)
    advance(url, "fb-cut", 4, expected=409)
    check(state(url, "fb-cut")["current_tick"] == 3, "cut run advanced")
    create(url, "fb-no-world", "harbor-works", "steady")
    intervene(url, "fb-no-world", "fb-no-world-iv", 0, [dict(bridge, tick=1)], 422)
    parity.update(fb_iv=iv_end, fb_compose=checkpoint(url, "fb-compose", 8))
    return parity


def persisted_snapshot(url: str) -> dict[str, Any]:
    return {
        run_id: checkpoint(url, run_id, tick)
        for run_id, tick in (
            ("fb-open", LAST),
            ("fb-closed", LAST),
            ("fb-closed-fork", LAST),
            ("fb-iv", LAST),
            ("fb-compose", 8),
            ("fb-cut", 3),
        )
    }


def verify_all(instances: dict[str, tuple[str, str]]) -> dict[str, Any]:
    verify_path_fixture()
    parities: dict[str, dict[str, Any]] = {}
    persisted: dict[str, Any] = {}
    for engine, (url, _) in instances.items():
        parity = verify_branches(url)
        parity.update(
            verify_fork_and_interventions(url, parity["fb_closed"]["state_digest"])
        )
        parities[engine] = parity
        persisted[engine] = persisted_snapshot(url)
        print(f"{engine}: world obstacles, paths and need memories OK")
    for key in parities["python"]:
        check(
            canonical(parities["python"][key]) == canonical(parities["rust"][key]),
            f"footbridge parity mismatch in {key}",
        )
    check(
        canonical(persisted["python"]) == canonical(persisted["rust"]),
        "footbridge snapshot parity mismatch",
    )
    return persisted


def verify_after_restart(instances, persisted) -> None:
    for engine, (url, _) in instances.items():
        check(
            canonical(persisted_snapshot(url)) == canonical(persisted[engine]),
            f"{engine}: footbridge state did not survive restart",
        )
        print(f"{engine}: persisted footbridge state survived restart")


# Cost --------------------------------------------------------------------


def crowded_world(residents: int = 256) -> dict[str, Any]:
    """64x64 grid, 64 places (32 with food), maze walls and 256 residents."""
    places = []
    for index in range(64):
        x, y = (index % 8) * 8 + 1, (index // 8) * 8 + 1
        place: dict[str, Any] = {
            "id": f"p{index:02d}",
            "title": f"Place {index}",
            "x": x,
            "y": y,
        }
        if index % 2:
            place["restores"] = {"satiety": 20}
        places.append(place)
    # Horizontal walls on rows 4, 12, ... with one gap that alternates sides,
    # so most routes snake through the grid.
    obstacles = []
    for row in range(8):
        gap = 0 if row % 2 else 63
        obstacles.append(
            {"x": 1 if gap == 0 else 0, "y": row * 8 + 4, "width": 63, "height": 1}
        )
    agents = [
        {"id": f"r{index:03d}", "balance": 1, "persona": "Resident."}
        for index in range(residents)
    ]
    world_residents = [
        {
            "agent": agent["id"],
            "home": f"p{index % 64:02d}",
            "satiety": 30 + index % 40,
            "schedule": [
                {"from_hour": 0, "to_hour": 24, "place": f"p{(index * 7 + 3) % 64:02d}"}
            ],
        }
        for index, agent in enumerate(agents)
    ]
    return {
        "version": 1,
        "id": "crowded-paths",
        "seed": 1,
        "ticks_per_day": 24,
        "last_tick": 6,
        "agents": agents,
        "world": {
            "width": 64,
            "height": 64,
            "speed": 8,
            "need_memories": True,
            "obstacles": obstacles,
            "places": places,
            "residents": world_residents,
        },
        "events": [],
        "branches": {"main": []},
    }


def verify_cost(commands, start, stack, free_port) -> None:
    root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    folder = root / "packages/scenarios"
    folder.mkdir(parents=True)
    (folder / "crowded-paths.json").write_text(json.dumps(crowded_world()))
    digests = {}
    for engine, (command, db, _) in commands.items():
        url = start(engine, command, db, free_port(), stack, {"ANGA_ROOT": str(root)})[
            1
        ]
        create(url, "crowded-paths", "crowded-paths", "main")
        timings = []
        for tick in range(1, 7):
            began = time.perf_counter()
            advance(url, "crowded-paths", tick)
            timings.append(time.perf_counter() - began)
        digests[engine] = checkpoint(url, "crowded-paths", 6)["state_digest"]
        worst = max(timings)
        print(
            f"{engine}: 64x64 world, 256 residents, 8 walls: "
            f"mean {sum(timings) / len(timings) * 1000:.0f} ms, "
            f"max {worst * 1000:.0f} ms per tick"
        )
        check(worst < TICK_BUDGET_SECONDS, f"{engine}: crowded tick too slow")
    check(digests["python"] == digests["rust"], "crowded world parity mismatch")
