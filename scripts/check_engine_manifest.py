#!/usr/bin/env python3
"""Check a running engine against an experiment manifest (stdlib only).

    python3 scripts/check_engine_manifest.py --url http://127.0.0.1:PORT \
        evaluations/experiments/baseline.json

Creates every uninterrupted manifest run (fixed run IDs, so use an empty
database), advances it and compares the final digest and trajectory hash with
the manifest's expected values. Used by the native-binary install check.
"""

import argparse
import hashlib
import json
import sys
from urllib.request import ProxyHandler, Request, build_opener


def call(base, path, payload):
    request = Request(
        f"{base}/{path}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=60) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest")
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    manifest = json.load(open(args.manifest, encoding="utf-8"))
    failures = 0
    checked = 0
    for entry in manifest["runs"]:
        if entry["restart_at"]:
            continue
        run_id = "install-" + entry["id"].replace("/", "-")
        call(
            args.url,
            "runs",
            {
                "version": 1,
                "run_id": run_id,
                "scenario": entry["scenario"],
                "branch": entry["branch"],
            },
        )
        call(
            args.url,
            f"runs/{run_id}/advance",
            {"version": 1, "run_id": run_id, "until_tick": entry["ticks"]},
        )
        lines = []
        for tick in range(entry["ticks"] + 1):
            checkpoint = call(
                args.url,
                f"runs/{run_id}/checkpoints/query",
                {"version": 1, "run_id": run_id, "tick": tick},
            )
            lines.append(f"{tick}:{checkpoint['state_digest']}\n")
        final = lines[-1].split(":", 1)[1].strip()
        trajectory = hashlib.sha256("".join(lines).encode()).hexdigest()
        ok = (
            final == entry["expected"]["final_digest"]
            and trajectory == entry["expected"]["trajectory_sha256"]
        )
        failures += not ok
        checked += 1
        print(f"{'ok ' if ok else 'BAD'} {entry['id']} {final[:16]}")
    print(f"{checked - failures}/{checked} runs match {args.manifest}")
    return 1 if failures or not checked else 0


if __name__ == "__main__":
    sys.exit(main())
