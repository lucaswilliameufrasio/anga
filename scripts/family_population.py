#!/usr/bin/env python3
"""Measure the per-tick cost of the family subsystem at several population sizes.

Usage (from the repository root, Docker available):

    uv run --locked --project engines/python python scripts/family_population.py \\
        [--sizes 16,64,256,1024] [--ticks 16] [--rust-binary PATH] [--output FILE]

For each size N it writes a synthetic scenario ``family-pop-N`` into a
temporary ``ANGA_ROOT`` (never into ``packages/scenarios``): N/4 households of
an elder (frail, so natural deaths and estates happen), a partnered couple and
one unborn child pre-declared ``"active": false`` who is born at tick 2, all
paying a shared grocer. Population is bounded by the scenario agent list. It
starts disposable PostgreSQL stores (``compose.yaml``) and both engines, then
times every ``advance`` call tick by tick with ``family`` enabled and with the
disabled control, checks Python/Rust digest parity at the last tick and prints
a JSON report (also written to ``--output``). See docs/society-family.md.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engines/python"))

import local

TIMEOUT = 600


def post(url: str, path: str, payload: dict[str, Any]) -> Any:
    request = Request(
        url + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=TIMEOUT) as response:
        return json.load(response)


def create(url: str, run_id: str, scenario_id: str, branch: str, disabled) -> Any:
    payload: dict[str, Any] = {
        "version": 1,
        "run_id": run_id,
        "scenario": scenario_id,
        "branch": branch,
    }
    if disabled is not None:
        payload["disabled_subsystems"] = disabled
    return post(url, "/runs", payload)


def advance(url: str, run_id: str, tick: int) -> Any:
    payload = {"version": 1, "run_id": run_id, "until_tick": tick}
    return post(url, f"/runs/{run_id}/advance", payload)


def checkpoint(url: str, run_id: str, tick: int) -> Any:
    payload = {"version": 1, "run_id": run_id, "tick": tick}
    return post(url, f"/runs/{run_id}/checkpoints/query", payload)


GROCER = "grocer"


def scenario(size: int, ticks: int) -> dict[str, Any]:
    households = max(1, size // 4)
    agents: list[dict[str, Any]] = [
        {"id": GROCER, "balance": 1000, "persona": "Grocer paid by every household."}
    ]
    family: dict[str, Any] = {
        "partners": [],
        "kin": [],
        "ages": [{"agent": GROCER, "age": 40}],
        "households": [],
        "year_ticks": 4,
        "adult_age": 16,
        "frail_age": 78,
        "mortality": 150,
    }
    events: list[dict[str, Any]] = []
    for index in range(households):
        elder, a, b, child = (
            f"e{index:04d}",
            f"a{index:04d}",
            f"b{index:04d}",
            f"c{index:04d}",
        )
        members = [elder, a, b]
        for agent_id, balance in ((elder, 300), (a, 120), (b, 80)):
            agents.append({"id": agent_id, "balance": balance, "persona": "Resident."})
        agents.append(
            {"id": child, "balance": 0, "active": False, "persona": "Unborn."}
        )
        family["partners"].append({"a": a, "b": b})
        family["kin"].append({"parent": elder, "child": a})
        family["ages"].extend(
            [
                {"agent": elder, "age": 78 + index % 4},
                {"agent": a, "age": 40},
                {"agent": b, "age": 38},
            ]
        )
        family["households"].append(
            {
                "id": f"h{index:04d}",
                "members": members,
                "payee": GROCER,
                "expense": 6,
                "per_member": 2,
                "every": 2,
            }
        )
        events.append(
            {
                "tick": 2,
                "id": f"born_{child}",
                "kind": "family.birth",
                "child": child,
                "parents": [a, b],
                "visible_to": members,
            }
        )
    return {
        "version": 1,
        "id": f"family-pop-{size}",
        "seed": 7,
        "ticks_per_day": 4,
        "last_tick": ticks,
        "description": "Synthetic family population benchmark (not shipped).",
        "agents": agents,
        "subsystems": {"family": family},
        "events": events,
        "branches": {"main": []},
    }


def measure(url: str, run_id: str, scenario_id: str, ticks: int, disabled) -> dict:
    create(url, run_id, scenario_id, "main", disabled)
    samples: list[float] = []
    for tick in range(1, ticks + 1):
        started = time.perf_counter()
        advance(url, run_id, tick)
        samples.append((time.perf_counter() - started) * 1000)
    ordered = sorted(samples)
    final = checkpoint(url, run_id, ticks)
    family = final["snapshot"].get("subsystems", {}).get("family", {})
    return {
        "median_ms": round(statistics.median(samples), 1),
        "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 1),
        "max_ms": round(ordered[-1], 1),
        "total_ms": round(sum(samples), 1),
        "births": family.get("births"),
        "deaths": family.get("deaths"),
        "memories": len(final["snapshot"]["memories"]),
        "events": len(final["snapshot"]["events"]),
        "digest": final["state_digest"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="16,64,256,1024")
    parser.add_argument("--ticks", type=int, default=16)
    parser.add_argument("--rust-binary", default=str(local.ENGINES["rust"][0]))
    parser.add_argument("--output")
    args = parser.parse_args()
    sizes = [int(item) for item in args.sizes.split(",")]
    engines = {"python": local.ENGINES["python"], "rust": [args.rust_binary]}
    password = secrets.token_hex(24)
    compose = ["docker", "compose", "-f", str(ROOT / "compose.yaml")]
    compose += ["-p", "anga-pop-" + secrets.token_hex(4)]
    env = {**os.environ, "ANGA_DB_PASSWORD": password, "COMPOSE_DISABLE_ENV_FILE": "1"}
    report: dict[str, Any] = {
        "ticks": args.ticks,
        "rust_binary": args.rust_binary,
        "host": {
            "platform": platform.platform(),
            "processor": platform.processor() or platform.machine(),
            "cpus": os.cpu_count(),
        },
        "sizes": [],
    }
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        (root / "packages/scenarios").mkdir(parents=True)
        for size in sizes:
            path = root / f"packages/scenarios/family-pop-{size}.json"
            path.write_text(json.dumps(scenario(size, args.ticks)))
        stack.callback(subprocess.run, compose + ["down", "-v"], check=True, env=env)
        subprocess.run(
            compose + ["up", "-d", "--wait", "--wait-timeout", "60"],
            check=True,
            env=env,
        )
        urls = {}
        for engine, command in engines.items():
            address = subprocess.check_output(
                compose + ["port", engine + "-db", "5432"], text=True, env=env
            ).strip()
            db = f"postgresql://postgres:{password}@{address}/postgres"
            local.initialize(db, [])
            process = subprocess.Popen(
                command,
                env={
                    **os.environ,
                    "ANGA_DB_URL": db,
                    "ANGA_PORT": str(port := local.free_port()),
                    "ANGA_ROOT": str(root),
                    "ANGA_MAX_RESIDENTS": str(max(sizes) + 5),
                },
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            stack.callback(local.stop, process)
            urls[engine] = f"http://127.0.0.1:{port}"
            local.wait_ready(process, urls[engine])
        for size in sizes:
            entry: dict[str, Any] = {
                "requested": size,
                "residents": 1 + 4 * max(1, size // 4),
                "results": {},
            }
            for engine, url in urls.items():
                for label, disabled in (("enabled", None), ("disabled", ["family"])):
                    run_id = f"pop-{size}-{label}"
                    result = measure(
                        url, run_id, f"family-pop-{size}", args.ticks, disabled
                    )
                    entry["results"][f"{engine}:{label}"] = result
                    print(f"{engine} N={size} {label}: {result}", file=sys.stderr)
            for label in ("enabled", "disabled"):
                left = entry["results"][f"python:{label}"]["digest"]
                right = entry["results"][f"rust:{label}"]["digest"]
                if left != right:
                    raise AssertionError(f"digest mismatch N={size} {label}")
            report["sizes"].append(entry)
    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
