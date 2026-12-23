#!/usr/bin/env python3
"""Run paired Python/Rust benchmarks and exclude intervention runs.

This is the standalone paired benchmark runner. It creates fresh run pairs (or
uses explicitly supplied existing run IDs), advances them through the scenario,
compares per-tick checkpoint digests/snapshots and the engine benchmark summary,
and refuses to include intervention runs in paired results.

A fresh pair is ``SCENARIO:BRANCH`` or ``SCENARIO:BRANCH:NAME[,NAME...]``; the
optional third field is the subsystem disabled control sent as
``disabled_subsystems`` when both runs are created.

Worker imbalance comes from each engine's ``/runs/{id}/timings`` telemetry
(wall-clock microseconds per committed tick). It is reported next to, never
inside, the parity comparison: timings cannot make a pair divergent.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_PAIRS = [
    ("forgotten-debt", "receipt"),
    ("forgotten-debt", "rumor"),
    ("escrow-relay", "settled"),
    ("escrow-relay", "delayed"),
    ("harbor-works", "steady"),
    ("harbor-works", "layoff"),
    ("quay-days", "ordinary"),
    ("quay-days", "festival"),
    ("evening-school", "weekly"),
    ("evening-school", "lapsed"),
    ("evening-school", "weekly", ("education",)),
]


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def post_json(
    base_url: str, path: str, payload: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    request = Request(
        f"{base_url.rstrip('/')}/{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            body = response.read()
            return response.status, json.loads(body) if body else {}
    except HTTPError as error:
        body = error.read()
        return error.code, json.loads(body) if body else {}
    except URLError as error:
        raise RuntimeError(f"{base_url}: {error.reason}") from error


def require(status: int, body: Any, path: str) -> dict[str, Any]:
    if status != 200:
        raise RuntimeError(f"{path} returned {status}: {body!r}")
    return body


def state(base_url: str, run_id: str) -> dict[str, Any]:
    status, body = post_json(
        base_url, f"runs/{run_id}/state", {"version": 1, "run_id": run_id}
    )
    return require(status, body, f"{base_url} runs/{run_id}/state")


def benchmark(base_url: str, run_id: str) -> tuple[int, dict[str, Any]]:
    return post_json(
        base_url, f"runs/{run_id}/benchmark", {"version": 1, "run_id": run_id}
    )


def checkpoints(base_url: str, run_id: str, last_tick: int) -> list[dict[str, Any]]:
    result = []
    for tick in range(last_tick + 1):
        status, body = post_json(
            base_url,
            f"runs/{run_id}/checkpoints/query",
            {"version": 1, "run_id": run_id, "tick": tick},
        )
        result.append(require(status, body, f"{base_url} tick {tick}"))
    return result


def timings(base_url: str, run_id: str) -> dict[str, Any] | None:
    status, body = post_json(
        base_url, f"runs/{run_id}/timings", {"version": 1, "run_id": run_id}
    )
    # Engines older than phase 15 have no timings endpoint.
    return body if status == 200 else None


def ratio(numerator: int | None, denominator: int | None) -> float | None:
    if numerator is None or not denominator:
        return None
    return round(numerator / denominator, 3)


def imbalance(
    python_url: str, rust_url: str, python_run: str, rust_run: str
) -> dict[str, Any]:
    """Median/p95/max per engine and Python÷Rust ratios (wall clock, not parity)."""
    py_timings = timings(python_url, python_run)
    rs_timings = timings(rust_url, rust_run)
    empty = {
        "count": 0,
        "total_us": 0,
        "median_us": None,
        "p95_us": None,
        "max_us": None,
    }
    py_summary = py_timings["summary"] if py_timings else empty
    rs_summary = rs_timings["summary"] if rs_timings else empty
    return {
        "unit": "us",
        "python": py_summary,
        "rust": rs_summary,
        "median_ratio": ratio(py_summary["median_us"], rs_summary["median_us"]),
        "p95_ratio": ratio(py_summary["p95_us"], rs_summary["p95_us"]),
        "max_ratio": ratio(py_summary["max_us"], rs_summary["max_us"]),
    }


def median(values: list[float]) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[(len(ordered) + 1) // 2 - 1]


def compare_pair(
    scenario: str,
    branch: str,
    python_url: str,
    rust_url: str,
    python_run: str,
    rust_run: str,
    last_tick: int,
) -> dict[str, Any]:
    py_state = state(python_url, python_run)
    rs_state = state(rust_url, rust_run)
    py_intervention = py_state.get("intervention")
    rs_intervention = rs_state.get("intervention")
    base: dict[str, Any] = {
        "scenario": scenario or py_state.get("scenario"),
        "branch": branch or py_state.get("branch"),
        "python_run_id": python_run,
        "rust_run_id": rust_run,
    }
    if "disabled_subsystems" in py_state or "disabled_subsystems" in rs_state:
        base["disabled_subsystems"] = py_state.get("disabled_subsystems")
        if canonical(py_state.get("disabled_subsystems")) != canonical(
            rs_state.get("disabled_subsystems")
        ):
            base["disabled_mismatch"] = rs_state.get("disabled_subsystems")
    if py_intervention is not None or rs_intervention is not None:
        return {
            **base,
            "status": "excluded",
            "excluded_reason": "intervention_excluded",
            "python_intervention": py_intervention,
            "rust_intervention": rs_intervention,
            "parity": None,
        }
    py_status, py_bench = benchmark(python_url, python_run)
    rs_status, rs_bench = benchmark(rust_url, rust_run)
    if py_status == 409 or rs_status == 409:
        return {
            **base,
            "status": "excluded",
            "excluded_reason": "intervention_excluded",
            "parity": None,
        }
    py_bench = require(py_status, py_bench, f"{python_url} benchmark")
    rs_bench = require(rs_status, rs_bench, f"{rust_url} benchmark")
    tick_count = max(int(py_bench["current_tick"]), int(rs_bench["current_tick"]))
    py_checkpoints = checkpoints(python_url, python_run, tick_count)
    rs_checkpoints = checkpoints(rust_url, rust_run, tick_count)
    digest_divergences = [
        tick
        for tick in range(tick_count + 1)
        if py_checkpoints[tick].get("state_digest")
        != rs_checkpoints[tick].get("state_digest")
        or canonical(py_checkpoints[tick].get("snapshot"))
        != canonical(rs_checkpoints[tick].get("snapshot"))
    ]
    fields = [
        "scenario",
        "branch",
        "seed",
        "ticks_per_day",
        "last_tick",
        "current_tick",
        "completed",
        "final_digest",
        "total_balance",
        "balances",
        "event_count",
        "stream_entries",
    ]
    differences = [
        field
        for field in fields
        if canonical(py_bench.get(field)) != canonical(rs_bench.get(field))
    ]
    if "disabled_mismatch" in base:
        differences.append("disabled_subsystems")
    if digest_divergences:
        differences.append("tick_snapshots")
    return {
        **base,
        "status": "compared",
        "excluded_reason": None,
        "python": {
            "run_id": python_run,
            "final_digest": py_bench["final_digest"],
            "total_balance": py_bench["total_balance"],
            "balances": py_bench["balances"],
            "current_tick": py_bench["current_tick"],
            "event_count": py_bench["event_count"],
            "stream_entries": py_bench["stream_entries"],
        },
        "rust": {
            "run_id": rust_run,
            "final_digest": rs_bench["final_digest"],
            "total_balance": rs_bench["total_balance"],
            "balances": rs_bench["balances"],
            "current_tick": rs_bench["current_tick"],
            "event_count": rs_bench["event_count"],
            "stream_entries": rs_bench["stream_entries"],
        },
        "imbalance": imbalance(python_url, rust_url, python_run, rust_run),
        "ticks_compared": tick_count + 1,
        "digest_divergences": digest_divergences,
        "differences": differences,
        "parity": not differences,
    }


def create_and_advance(
    base_url: str,
    run_id: str,
    scenario: str,
    branch: str,
    disabled: tuple[str, ...] = (),
) -> int:
    payload: dict[str, Any] = {
        "version": 1,
        "run_id": run_id,
        "scenario": scenario,
        "branch": branch,
    }
    if disabled:
        payload["disabled_subsystems"] = list(disabled)
    status, body = post_json(base_url, "runs", payload)
    created = require(status, body, f"{base_url} runs")
    last_tick = int(created["last_tick"])
    status, body = post_json(
        base_url,
        f"runs/{run_id}/advance",
        {"version": 1, "run_id": run_id, "until_tick": last_tick},
    )
    require(status, body, f"{base_url} advance")
    return last_tick


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--python-url", default="http://127.0.0.1:8101")
    parser.add_argument("--rust-url", default="http://127.0.0.1:8102")
    parser.add_argument(
        "--pair",
        action="append",
        default=[],
        metavar="SCENARIO:BRANCH[:DISABLED,...]",
        help=(
            "fresh pair to run (repeatable; defaults to all shipped scenarios); "
            "the optional third field lists disabled subsystems"
        ),
    )
    parser.add_argument("--python-run")
    parser.add_argument("--rust-run")
    parser.add_argument("--json", action="store_true", help="accepted for symmetry")
    args = parser.parse_args()

    entries: list[dict[str, Any]] = []
    if bool(args.python_run) != bool(args.rust_run):
        parser.error("--python-run and --rust-run must be supplied together")
    if args.python_run and args.rust_run:
        py_state = state(args.python_url, args.python_run)
        entries.append(
            compare_pair(
                str(py_state["scenario"]),
                str(py_state["branch"]),
                args.python_url,
                args.rust_url,
                args.python_run,
                args.rust_run,
                int(py_state["last_tick"]),
            )
        )
    else:
        pairs: list[tuple[str, str, tuple[str, ...]]] = []
        if args.pair:
            for item in args.pair:
                parts = item.split(":")
                if len(parts) not in (2, 3) or not all(parts[:2]):
                    parser.error(
                        f"invalid --pair {item!r}; expected SCENARIO:BRANCH[:DISABLED,...]"
                    )
                disabled = tuple(
                    name for name in (parts[2:] or [""])[0].split(",") if name
                )
                pairs.append((parts[0], parts[1], disabled))
        else:
            pairs = [
                (item[0], item[1], tuple(item[2]) if len(item) > 2 else ())
                for item in DEFAULT_PAIRS
            ]
        suffix = secrets.token_hex(4)
        for scenario, branch, disabled in pairs:
            label = f"{scenario}-{branch}" + "".join(
                f"-off-{name}" for name in disabled
            )
            py_run = f"bench-{label}-py-{suffix}"
            rs_run = f"bench-{label}-rs-{suffix}"
            last_tick = create_and_advance(
                args.python_url, py_run, scenario, branch, disabled
            )
            create_and_advance(args.rust_url, rs_run, scenario, branch, disabled)
            entries.append(
                compare_pair(
                    scenario,
                    branch,
                    args.python_url,
                    args.rust_url,
                    py_run,
                    rs_run,
                    last_tick,
                )
            )
    compared = [entry for entry in entries if entry["status"] == "compared"]
    excluded = [entry for entry in entries if entry["status"] == "excluded"]
    divergent = [entry for entry in compared if not entry["parity"]]
    ratios = [
        entry["imbalance"]["median_ratio"]
        for entry in compared
        if entry["imbalance"]["median_ratio"] is not None
    ]
    report = {
        "version": 1,
        "pairs": entries,
        "summary": {
            "compared": len(compared),
            "excluded": len(excluded),
            "divergent": len(divergent),
            "excluded_reasons": [entry.get("excluded_reason") for entry in excluded],
        },
        # Wall-clock telemetry, reported beside (never inside) the parity summary.
        "imbalance": {
            "unit": "us",
            "pairs_with_timings": len(ratios),
            "median_of_median_ratios": median(ratios),
            "max_median_ratio": max(ratios) if ratios else None,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if divergent else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(json.dumps({"version": 1, "error": str(error)}), file=sys.stderr)
        sys.exit(2)
