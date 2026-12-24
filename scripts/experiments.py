#!/usr/bin/env python3
"""Reproducible Python/Rust experiments from empty databases.

Usage (from the repository root, after `make build`):

    uv run --locked --project engines/python scripts/experiments.py \
        evaluations/experiments/baseline.json [--update] [--rust-bin PATH]

The runner starts two fresh PostgreSQL stores from compose.yaml (tmpfs, random
loopback ports, random password), initializes each with its own engine's
`init-db` command, starts both engines, creates every manifest run in both
engines with a fixed run ID, advances it (optionally restarting both engines
mid-run), compares every per-tick checkpoint digest and snapshot across
engines and checks the final digest and trajectory hash against the
manifest. `--update` discovers every scenario/branch from
`packages/scenarios/*.json`, runs them and rewrites the manifest's expected
values: expected digests are only ever produced by running.

It writes `evaluations/results/<name>.json` (machine-readable) and
`<name>.md` (readable report). Neither contains timings or timestamps, so two
runs on the same commit and environment produce identical files.
See docs/evaluation.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_FORMAT = "anga-experiment"
RESULT_FORMAT = "anga-experiment-result"
ENGINE_NAMES = ("python", "rust")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def http(url: str, payload: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=60) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, None


def call(base: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    status, body = http(f"{base}/{path}", payload)
    if status != 200:
        raise RuntimeError(f"{base}/{path} returned {status}")
    return body


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_only(scenario: dict[str, Any]) -> bool:
    """Scenarios for the env-gated `probe` subsystem are rejected by real engines."""
    return "probe" in scenario.get("subsystems", {})


def discover(scenarios_dir: Path) -> list[dict[str, Any]]:
    """Every scenario/branch pair found on disk, uninterrupted, to the last tick."""
    entries = []
    for path in sorted(scenarios_dir.glob("*.json")):
        scenario = json.loads(path.read_text(encoding="utf-8"))
        if test_only(scenario):
            continue
        scenario_id = scenario.get("id", path.stem)
        last_tick = int(scenario["last_tick"])
        for branch in sorted(scenario.get("branches", {})):
            entries.append(
                {
                    "id": f"{scenario_id}/{branch}",
                    "scenario": scenario_id,
                    "branch": branch,
                    "ticks": last_tick,
                    "restart_at": None,
                }
            )
            entries.append(
                {
                    "id": f"{scenario_id}/{branch}/restart",
                    "scenario": scenario_id,
                    "branch": branch,
                    "ticks": last_tick,
                    "restart_at": last_tick // 2,
                }
            )
    return entries


def run_id_for(entry: dict[str, Any]) -> str:
    return "exp-" + entry["id"].replace("/", "-")


class Engines:
    """Two disposable stores plus both engine processes."""

    def __init__(self, stack: ExitStack, rust_bin: Path):
        self.stack = stack
        self.commands = {
            "python": [str(Path(sys.executable).parent / "anga-python")],
            "rust": [str(rust_bin)],
        }
        self.password = secrets.token_hex(24)
        self.compose = [
            "docker",
            "compose",
            "-f",
            str(ROOT / "compose.yaml"),
            "-p",
            "anga-exp-" + secrets.token_hex(6),
        ]
        self.env = {
            **os.environ,
            "ANGA_DB_PASSWORD": self.password,
            "COMPOSE_DISABLE_ENV_FILE": "1",
        }
        self.dbs: dict[str, str] = {}
        self.ports: dict[str, int] = {}
        self.processes: dict[str, subprocess.Popen] = {}
        self.schema: dict[str, Any] = {}
        self.ready: dict[str, Any] = {}

    def up(self) -> None:
        self.stack.callback(
            subprocess.run, self.compose + ["down", "-v"], check=False, env=self.env
        )
        for attempt in range(3):
            done = subprocess.run(
                self.compose + ["up", "-d", "--wait", "--wait-timeout", "90"],
                env=self.env,
                check=False,
            )
            if done.returncode == 0:
                break
            # Known transient: random loopback port already in use while starting.
            subprocess.run(self.compose + ["down", "-v"], check=False, env=self.env)
            if attempt == 2:
                raise RuntimeError("database containers failed to start")
        for engine in ENGINE_NAMES:
            address = subprocess.check_output(
                self.compose + ["port", f"{engine}-db", "5432"], text=True, env=self.env
            ).strip()
            self.dbs[engine] = (
                f"postgresql://postgres:{self.password}@{address}/postgres"
            )
            report = subprocess.check_output(
                self.commands[engine] + ["init-db"],
                text=True,
                env=self.engine_env(engine),
            )
            self.schema[engine] = json.loads(report)
            self.ports[engine] = free_port()
            self.start(engine)

    def engine_env(self, engine: str) -> dict[str, str]:
        return {
            **os.environ,
            "ANGA_DB_URL": self.dbs[engine],
            "ANGA_ROOT": str(ROOT),
            "ANGA_PORT": str(self.ports.get(engine, 0)),
        }

    def url(self, engine: str) -> str:
        return f"http://127.0.0.1:{self.ports[engine]}"

    def start(self, engine: str) -> None:
        process = subprocess.Popen(self.commands[engine], env=self.engine_env(engine))
        self.processes[engine] = process
        self.stack.callback(stop, process)
        deadline = time.monotonic() + 60
        while process.poll() is None and time.monotonic() < deadline:
            try:
                status, body = http(self.url(engine) + "/ready")
            except URLError:
                time.sleep(0.1)
                continue
            if status == 200:
                self.ready[engine] = body
                return
            time.sleep(0.1)
        raise RuntimeError(f"{engine} engine failed to start")

    def restart(self) -> None:
        for engine in ENGINE_NAMES:
            stop(self.processes[engine])
            self.start(engine)


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def advance(base: str, run_id: str, tick: int) -> None:
    call(
        base,
        f"runs/{run_id}/advance",
        {"version": 1, "run_id": run_id, "until_tick": tick},
    )


def collect(base: str, run_id: str, ticks: int) -> list[dict[str, Any]]:
    return [
        call(
            base,
            f"runs/{run_id}/checkpoints/query",
            {"version": 1, "run_id": run_id, "tick": tick},
        )
        for tick in range(ticks + 1)
    ]


def trajectory_hash(checkpoints: list[dict[str, Any]]) -> str:
    lines = "".join(f"{item['tick']}:{item['state_digest']}\n" for item in checkpoints)
    return sha256_bytes(lines.encode())


def execute(engines: Engines, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for entry in entries:
        run_id = run_id_for(entry)
        for engine in ENGINE_NAMES:
            created = call(
                engines.url(engine),
                "runs",
                {
                    "version": 1,
                    "run_id": run_id,
                    "scenario": entry["scenario"],
                    "branch": entry["branch"],
                },
            )
            if entry["ticks"] > created["last_tick"]:
                raise RuntimeError(f"{entry['id']}: ticks beyond the scenario end")
            first_stop = entry["restart_at"] or entry["ticks"]
            advance(engines.url(engine), run_id, first_stop)
    if any(entry["restart_at"] for entry in entries):
        engines.restart()
        for entry in entries:
            if entry["restart_at"]:
                for engine in ENGINE_NAMES:
                    advance(engines.url(engine), run_id_for(entry), entry["ticks"])
    outcomes = []
    for entry in entries:
        run_id = run_id_for(entry)
        series = {
            e: collect(engines.url(e), run_id, entry["ticks"]) for e in ENGINE_NAMES
        }
        divergent = None
        for left, right in zip(series["python"], series["rust"], strict=True):
            if canonical(left) != canonical(right):
                divergent = left["tick"]
                break
        outcomes.append(
            {
                "id": entry["id"],
                "run_id": run_id,
                "scenario": entry["scenario"],
                "branch": entry["branch"],
                "ticks": entry["ticks"],
                "restart_at": entry["restart_at"],
                "engines": {
                    engine: {
                        "final_digest": series[engine][-1]["state_digest"],
                        "trajectory_sha256": trajectory_hash(series[engine]),
                    }
                    for engine in ENGINE_NAMES
                },
                "parity": divergent is None,
                "first_divergent_tick": divergent,
            }
        )
    return outcomes


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def tool_version(command: list[str]) -> str:
    try:
        return subprocess.check_output(
            command, text=True, stderr=subprocess.STDOUT
        ).strip()
    except OSError, subprocess.CalledProcessError:
        return "unavailable"


def database_image() -> str:
    for line in (ROOT / "compose.yaml").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("image:"):
            return line.split("image:", 1)[1].strip()
    return "unknown"


def environment(engines: Engines, rust_bin: Path) -> dict[str, Any]:
    return {
        "platform": f"{platform.system()}-{platform.machine()}",
        "python": platform.python_version(),
        "rustc": tool_version(["rustc", "--version"]),
        "docker_server": tool_version(
            ["docker", "version", "--format", "{{.Server.Version}}"]
        ),
        "database_image": database_image(),
        "ready": engines.ready,
        "schema_sha256": engines.schema["python"]["schema_sha256"],
        "rust_binary": str(rust_bin.relative_to(ROOT))
        if rust_bin.is_relative_to(ROOT)
        else rust_bin.name,
        "locks": {
            "engines/rust/Cargo.lock": sha256_file(ROOT / "engines/rust/Cargo.lock"),
            "engines/python/uv.lock": sha256_file(ROOT / "engines/python/uv.lock"),
        },
        "scenarios": {
            path.name: sha256_file(path)
            for path in sorted((ROOT / "packages/scenarios").glob("*.json"))
        },
    }


def markdown(result: dict[str, Any]) -> str:
    summary = result["summary"]
    env = result["environment"]
    lines = [
        f"# Experiment `{result['experiment']}`",
        "",
        f"- Commit: `{result['commit']['sha']}`"
        + (
            " (working tree had uncommitted changes)"
            if result["commit"]["dirty"]
            else ""
        ),
        f"- Manifest SHA-256: `{result['manifest_sha256']}`",
        (
            f"- Verdict: **{'PASS' if summary['passed'] else 'FAIL'}** — "
            f"{summary['parity']}/{summary['runs']} runs with Python = Rust parity, "
            f"{summary['expected']}/{summary['runs']} matching the expected digests"
        ),
        (
            f"- Platform `{env['platform']}`, Python `{env['python']}`, `{env['rustc']}`, "
            f"Docker server `{env['docker_server']}`"
        ),
        (
            f"- Database image `{env['database_image']}`; ready probe "
            f"`{canonical(env['ready']['python'])}`"
        ),
        f"- Schema SHA-256 `{env['schema_sha256']}`",
        "",
        (
            "Generated by `scripts/experiments.py` from empty databases. Timings are "
            "deliberately excluded; see `docs/evaluation.md`."
        ),
        "",
        "| Run | Ticks | Restart at | Final digest | Parity | Expected |",
        "|---|---:|---:|---|---|---|",
    ]
    for run in result["runs"]:
        lines.append(
            f"| `{run['id']}` | {run['ticks']} | {run['restart_at'] or '—'} | "
            f"`{run['engines']['python']['final_digest'][:16]}…` | "
            f"{'yes' if run['parity'] else 'NO (tick ' + str(run['first_divergent_tick']) + ')'} | "
            f"{'yes' if run['expected_match'] else 'NO'} |"
        )
    if result["restart_equivalence"]:
        lines += [
            "",
            "Restarted runs whose final digest equals the uninterrupted run:",
            "",
        ]
        for item in result["restart_equivalence"]:
            lines.append(f"- `{item['id']}`: {'yes' if item['equal'] else 'NO'}")
    if result["uncovered"]:
        lines += ["", "Scenario/branch pairs on disk not covered by the manifest:", ""]
        lines += [f"- `{item}`" for item in result["uncovered"]]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("manifest", type=Path)
    parser.add_argument(
        "--update", action="store_true", help="regenerate expected values"
    )
    parser.add_argument(
        "--rust-bin", type=Path, default=ROOT / "engines/rust/target/debug/anga-rust"
    )
    parser.add_argument("--results", type=Path, default=ROOT / "evaluations/results")
    args = parser.parse_args()
    manifest_path = args.manifest.resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != MANIFEST_FORMAT or manifest.get("version") != 1:
        raise SystemExit("unsupported experiment manifest")
    if manifest.get("engines") != list(ENGINE_NAMES):
        raise SystemExit("manifest engines must be ['python', 'rust']")
    scenarios_dir = ROOT / manifest.get("scenarios_dir", "packages/scenarios")
    discovered = discover(scenarios_dir)
    if args.update:
        entries = discovered
    else:
        entries = [
            {
                key: run[key]
                for key in ("id", "scenario", "branch", "ticks", "restart_at")
            }
            for run in manifest["runs"]
        ]
    with ExitStack() as stack:
        engines = Engines(stack, args.rust_bin.resolve())
        engines.up()
        if canonical(engines.schema["python"]) != canonical(engines.schema["rust"]):
            raise RuntimeError("init-db reports differ between engines")
        outcomes = execute(engines, entries)
        env = environment(engines, args.rust_bin.resolve())
    expected = {run["id"]: run.get("expected") for run in manifest.get("runs", [])}
    if args.update:
        if not all(outcome["parity"] for outcome in outcomes):
            bad = [o["id"] for o in outcomes if not o["parity"]]
            print(f"parity failed, manifest not updated: {bad}", file=sys.stderr)
            return 1
        manifest["runs"] = [
            {
                **{
                    key: o[key]
                    for key in ("id", "scenario", "branch", "ticks", "restart_at")
                },
                "expected": {
                    "final_digest": o["engines"]["python"]["final_digest"],
                    "trajectory_sha256": o["engines"]["python"]["trajectory_sha256"],
                },
            }
            for o in outcomes
        ]
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        expected = {run["id"]: run["expected"] for run in manifest["runs"]}
    for outcome in outcomes:
        want = expected.get(outcome["id"]) or {}
        outcome["expected_match"] = all(
            outcome["engines"][engine]["final_digest"] == want.get("final_digest")
            and outcome["engines"][engine]["trajectory_sha256"]
            == want.get("trajectory_sha256")
            for engine in ENGINE_NAMES
        )
    finals = {o["id"]: o["engines"]["python"]["final_digest"] for o in outcomes}
    restart_equivalence = [
        {
            "id": o["id"],
            "equal": finals.get(o["id"].removesuffix("/restart")) == finals[o["id"]],
        }
        for o in outcomes
        if o["restart_at"] and o["id"].removesuffix("/restart") in finals
    ]
    covered = {(e["scenario"], e["branch"]) for e in entries}
    uncovered = sorted(
        {f"{e['scenario']}/{e['branch']}" for e in discovered}
        - {f"{s}/{b}" for s, b in covered}
    )
    summary = {
        "runs": len(outcomes),
        "parity": sum(o["parity"] for o in outcomes),
        "expected": sum(o["expected_match"] for o in outcomes),
        "restart_equivalent": sum(item["equal"] for item in restart_equivalence),
    }
    summary["passed"] = summary["parity"] == summary["expected"] == len(
        outcomes
    ) and summary["restart_equivalent"] == len(restart_equivalence)
    result = {
        "format": RESULT_FORMAT,
        "version": 1,
        "experiment": manifest["name"],
        "manifest_sha256": sha256_file(manifest_path),
        "commit": {
            "sha": git("rev-parse", "HEAD"),
            "dirty": bool(git("status", "--porcelain")),
        },
        "environment": env,
        "runs": outcomes,
        "restart_equivalence": restart_equivalence,
        "uncovered": uncovered,
        "summary": summary,
    }
    args.results.mkdir(parents=True, exist_ok=True)
    stem = args.results / manifest["name"]
    stem.with_suffix(".json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    stem.with_suffix(".md").write_text(markdown(result), encoding="utf-8")
    print(markdown(result))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
