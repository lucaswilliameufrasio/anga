"""Probe the distribution engines from inside the Python engine container.

Piped to `python - ACTION` by scripts/dist_rehearsal.sh, because the engines
are only reachable on the internal Compose network. Prints canonical JSON.

  seed     create dist-a (to tick 10) and dist-b (to tick 5) in both engines
  digests  current tick, stored and rebuilt checkpoint digest of each run
  resume   advance dist-b to tick 10 and report its digest
"""

import json
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ENGINES = {"python": "http://127.0.0.1:8101", "rust": "http://rust:8102"}
RUNS = {"dist-a": 10, "dist-b": 5}


def post(base, path, payload, allow_missing=False):
    request = Request(
        base + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        raise


def digests():
    result = {}
    for engine, base in ENGINES.items():
        result[engine] = {}
        for run_id in RUNS:
            state = post(
                base, f"/runs/{run_id}/state", {"version": 1, "run_id": run_id}, True
            )
            if state is None:
                result[engine][run_id] = None
                continue
            tick = state["current_tick"]
            stored = post(
                base,
                f"/runs/{run_id}/checkpoints/query",
                {"version": 1, "run_id": run_id, "tick": tick},
            )["state_digest"]
            rebuilt = post(
                base, f"/runs/{run_id}/checkpoints", {"version": 1, "run_id": run_id}
            )["state_digest"]
            result[engine][run_id] = {"tick": tick, "stored": stored, "rebuilt": rebuilt}
    return result


def seed():
    for base in ENGINES.values():
        for run_id, tick in RUNS.items():
            post(
                base,
                "/runs",
                {
                    "version": 1,
                    "run_id": run_id,
                    "scenario": "forgotten-debt",
                    "branch": "receipt",
                },
            )
            post(
                base,
                f"/runs/{run_id}/advance",
                {"version": 1, "run_id": run_id, "until_tick": tick},
            )
    return digests()


def resume():
    result = {}
    for engine, base in ENGINES.items():
        post(base, "/runs/dist-b/advance", {"version": 1, "run_id": "dist-b", "until_tick": 10})
        result[engine] = post(
            base,
            "/runs/dist-b/checkpoints/query",
            {"version": 1, "run_id": "dist-b", "tick": 10},
        )["state_digest"]
    return result


ACTIONS = {"seed": seed, "digests": digests, "resume": resume}
print(json.dumps(ACTIONS[sys.argv[1]](), sort_keys=True))
