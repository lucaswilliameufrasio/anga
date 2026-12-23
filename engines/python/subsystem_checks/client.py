"""Small HTTP client for subsystem integration checks (no local.py imports)."""

import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

JSON_HEADERS = {"Content-Type": "application/json"}


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def post(url: str, path: str, payload: dict[str, Any], expected: int = 200) -> Any:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(url + path, data=body, headers=JSON_HEADERS)
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=10) as response:
            actual = response.status
            result = json.load(response)
    except HTTPError as exc:
        actual = exc.code
        result = None
    if actual != expected:
        raise AssertionError(f"{url}{path}: expected {expected}, got {actual}")
    return result


def create(
    url: str,
    run_id: str,
    scenario: str,
    branch: str,
    disabled: list[str] | None = None,
    expected: int = 200,
) -> Any:
    payload: dict[str, Any] = {
        "version": 1,
        "run_id": run_id,
        "scenario": scenario,
        "branch": branch,
    }
    if disabled is not None:
        payload["disabled_subsystems"] = disabled
    return post(url, "/runs", payload, expected)


def state(url: str, run_id: str) -> Any:
    return post(url, f"/runs/{run_id}/state", {"version": 1, "run_id": run_id})


def advance(url: str, run_id: str, until_tick: int, expected: int = 200) -> Any:
    payload = {"version": 1, "run_id": run_id, "until_tick": until_tick}
    return post(url, f"/runs/{run_id}/advance", payload, expected)


def checkpoint(url: str, run_id: str, tick: int, expected: int = 200) -> Any:
    payload = {"version": 1, "run_id": run_id, "tick": tick}
    return post(url, f"/runs/{run_id}/checkpoints/query", payload, expected)


def fork(
    url: str,
    run_id: str,
    fork_run_id: str,
    tick: int,
    branch: str | None = None,
    expected: int = 200,
) -> Any:
    payload: dict[str, Any] = {
        "version": 1,
        "run_id": run_id,
        "fork_run_id": fork_run_id,
        "tick": tick,
    }
    if branch is not None:
        payload["branch"] = branch
    return post(url, f"/runs/{run_id}/fork", payload, expected)


def intervene(
    url: str,
    run_id: str,
    fork_run_id: str,
    tick: int,
    events: list[dict[str, Any]],
    expected: int = 200,
) -> Any:
    payload = {
        "version": 1,
        "run_id": run_id,
        "intervention_id": f"iv-{fork_run_id}",
        "fork_run_id": fork_run_id,
        "tick": tick,
        "actor": "subsystem-check",
        "origin": "subsystem_checks",
        "events": events,
    }
    return post(url, f"/runs/{run_id}/interventions", payload, expected)


def command(
    url: str,
    run_id: str,
    command_id: str,
    agent_id: str,
    to: str,
    text: str,
    expected: int = 200,
) -> Any:
    payload = {
        "version": 1,
        "run_id": run_id,
        "command_id": command_id,
        "agent_id": agent_id,
        "kind": "say",
        "to": to,
        "text": text,
    }
    return post(url, f"/runs/{run_id}/commands", payload, expected)


def slot(
    url: str, action: str, run_id: str, agent_id: str, controller: str, expected=200
) -> Any:
    payload = {
        "version": 1,
        "run_id": run_id,
        "agent_id": agent_id,
        "controller": controller,
    }
    return post(url, f"/runs/{run_id}/slots/{action}", payload, expected)


def event_ids(snapshot: dict[str, Any]) -> list[str]:
    return [item["event_id"] for item in snapshot["events"]]


def memory_ids(snapshot: dict[str, Any]) -> set[str]:
    return {item["memory_id"] for item in snapshot["memories"]}


def balances(snapshot: dict[str, Any]) -> dict[str, int]:
    return {item["agent_id"]: item["balance"] for item in snapshot["agents"]}


def skill(snapshot: dict[str, Any], agent: str, topic: str) -> int:
    for record in snapshot["subsystems"]["education"]["skills"]:
        if record["agent"] == agent and record["topic"] == topic:
            return int(record["level"])
    return 0


def check(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)
