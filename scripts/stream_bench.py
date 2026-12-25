"""Measure live stream WebSocket cost and latency (docs/stream-notify.md).

For each engine this starts a throwaway PostgreSQL (compose.yaml, random
project, ephemeral ports), initializes it with the engine's own `init-db`,
creates one run and measures:

- idle database transactions per second with 0, 1 and 50 connected WebSocket
  clients and no new stream rows (`xact_commit + xact_rollback` deltas from
  `pg_stat_database`, minus the measuring connection's own reads);
- commit-to-frame latency: time from issuing an autocommitted INSERT into
  `run_stream` to receiving the matching `entries` frame on one client.

Run it against any checkout to compare before/after:

    uv run --locked --project engines/python scripts/stream_bench.py \
        --output "$TMPDIR/after.json"
    uv run --locked --project engines/python scripts/stream_bench.py \
        --root OTHER_CHECKOUT --python OTHER_CHECKOUT/.../anga-python \
        --rust OTHER_TARGET/debug/anga-rust --output "$TMPDIR/before.json"
"""

import argparse
import asyncio
import json
import os
import platform
import random
import secrets
import socket
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

import psycopg
import websockets

REPO = Path(__file__).resolve().parents[1]
RUN = "bench-stream"
CLIENT_COUNTS = (0, 1, 50)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def post(url, path, payload):
    request = Request(
        url + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=30) as response:
        return json.load(response)


def wait_ready(url, process):
    for _ in range(300):
        if process.poll() is not None:
            raise RuntimeError(f"engine exited with {process.returncode}")
        try:
            with build_opener(ProxyHandler({})).open(url + "/ready", timeout=2):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("engine not ready")


def transactions(db):
    with psycopg.connect(db, autocommit=True) as conn:
        row = conn.execute(
            "SELECT xact_commit + xact_rollback FROM pg_stat_database "
            "WHERE datname = current_database()"
        ).fetchone()
    return int(row[0]) if row else 0


async def idle_rate(url, db, clients, warmup, window):
    ws = url.replace("http://", "ws://", 1)
    sockets = []
    try:
        for _ in range(clients):
            client = await websockets.connect(
                f"{ws}/runs/{RUN}/stream/ws?after_seq=1000000", open_timeout=10
            )
            await asyncio.wait_for(client.recv(), 10)
            sockets.append(client)
        await asyncio.sleep(warmup)
        before = await asyncio.to_thread(transactions, db)
        await asyncio.sleep(window)
        after = await asyncio.to_thread(transactions, db)
    finally:
        for client in sockets:
            await client.close()
    # Each `transactions` call is one autocommitted read by this script.
    return max(after - before - 1, 0) / window


async def latency(url, db, samples):
    ws = url.replace("http://", "ws://", 1)
    rng = random.Random(7)
    values = []
    with psycopg.connect(db, autocommit=True) as conn:
        last = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM run_stream WHERE run_id=%s", (RUN,)
        ).fetchone()
        cursor = int(last[0]) if last else 0
        async with websockets.connect(
            f"{ws}/runs/{RUN}/stream/ws?after_seq={cursor}", open_timeout=10
        ) as client:
            await asyncio.wait_for(client.recv(), 10)
            for _ in range(samples):
                # Random spacing so commits do not line up with a poll phase.
                await asyncio.sleep(0.2 + rng.random() * 0.3)
                cursor += 1
                began = time.perf_counter()
                await asyncio.to_thread(
                    conn.execute,
                    "INSERT INTO run_stream (run_id, seq, tick, kind, payload) "
                    "VALUES (%s, %s, 0, 'bench', '{}'::jsonb)",
                    (RUN, cursor),
                )
                while True:
                    frame = json.loads(await asyncio.wait_for(client.recv(), 30))
                    if frame.get("next_seq", 0) >= cursor:
                        break
                values.append((time.perf_counter() - began) * 1000)
    ordered = sorted(values)
    return {
        "samples": samples,
        "p50_ms": round(statistics.median(ordered), 1),
        "p95_ms": round(ordered[max(int(len(ordered) * 0.95) - 1, 0)], 1),
        "max_ms": round(ordered[-1], 1),
    }


def hardware():
    model = ""
    memory = ""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal"):
                memory = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return {
        "cpu": model,
        "logical_cpus": os.cpu_count(),
        "memory": memory,
        "kernel": platform.release(),
        "python": platform.python_version(),
    }


def measure(engine, command, db, root, args, stack):
    environment = {**os.environ, "ANGA_DB_URL": db, "ANGA_ROOT": str(root)}
    subprocess.run(
        [*command, "init-db"], env=environment, check=True, capture_output=True
    )
    port = free_port()
    process = subprocess.Popen(
        command,
        env={**environment, "ANGA_PORT": str(port)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    stack.callback(process.wait)
    stack.callback(process.terminate)
    url = f"http://127.0.0.1:{port}"
    wait_ready(url, process)
    post(
        url,
        "/runs",
        {
            "version": 1,
            "run_id": RUN,
            "scenario": "forgotten-debt",
            "branch": "receipt",
        },
    )
    post(url, f"/runs/{RUN}/advance", {"version": 1, "run_id": RUN, "until_tick": 2})
    result = {"idle_transactions_per_second": {}}
    for clients in CLIENT_COUNTS:
        rate = asyncio.run(idle_rate(url, db, clients, args.warmup, args.window))
        result["idle_transactions_per_second"][str(clients)] = round(rate, 1)
        print(f"{engine}: {clients} clients -> {rate:.1f} idle tx/s", flush=True)
    result["commit_to_frame"] = asyncio.run(latency(url, db, args.samples))
    print(f"{engine}: latency {result['commit_to_frame']}", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=REPO)
    parser.add_argument(
        "--python", default=str(Path(sys.executable).parent / "anga-python")
    )
    parser.add_argument(
        "--rust", default=str(REPO / "engines/rust/target/debug/anga-rust")
    )
    parser.add_argument("--label", default="")
    parser.add_argument("--warmup", type=float, default=3.0)
    parser.add_argument("--window", type=float, default=15.0)
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    password = secrets.token_hex(24)
    compose = [
        "docker",
        "compose",
        "-f",
        str(REPO / "compose.yaml"),
        "-p",
        "anga-bench-" + secrets.token_hex(4),
    ]
    env = {**os.environ, "ANGA_DB_PASSWORD": password, "COMPOSE_DISABLE_ENV_FILE": "1"}
    report = {
        "label": args.label,
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "hardware": hardware(),
        "settings": {
            "warmup_s": args.warmup,
            "window_s": args.window,
            "samples": args.samples,
        },
        "engines": {},
    }
    with ExitStack() as stack:
        stack.callback(
            subprocess.run,
            compose + ["down", "-v"],
            check=True,
            env=env,
            capture_output=True,
        )
        subprocess.run(
            compose + ["up", "-d", "--wait", "--wait-timeout", "60"],
            check=True,
            env=env,
            capture_output=True,
        )
        for engine, command in (("python", [args.python]), ("rust", [args.rust])):
            address = subprocess.check_output(
                compose + ["port", f"{engine}-db", "5432"], text=True, env=env
            ).strip()
            db = f"postgresql://postgres:{password}@{address}/postgres"
            with ExitStack() as engine_stack:
                report["engines"][engine] = measure(
                    engine, command, db, args.root, args, engine_stack
                )
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
