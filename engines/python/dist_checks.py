"""Integration checks for schema initialization and portable export/import.

Imported by local.py. The engine start helper is passed in to avoid importing
local.py (it runs as __main__).
"""

import json
import os
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]


def cli(command, db, *args, input_bytes=None, expect=0):
    done = subprocess.run(
        [*command, *args],
        env={**os.environ, "ANGA_DB_URL": db, "ANGA_ROOT": str(ROOT)},
        input=input_bytes,
        capture_output=True,
        check=False,
    )
    if done.returncode != expect:
        raise AssertionError(
            f"{args[0]} exited {done.returncode}, expected {expect}: "
            f"{done.stderr.decode(errors='replace')[-400:]}"
        )
    return done


def refused_code(done):
    return json.loads(done.stderr.decode().strip().splitlines()[-1])["error"]


def verify_init_db(commands):
    """Both CLIs re-run on populated stores: same report, no changes."""
    reports = {}
    for engine, (command, db, _port) in commands.items():
        with psycopg.connect(db) as conn:
            before = conn.execute("SELECT count(*) FROM probe").fetchone()
        reports[engine] = cli(command, db, "init-db").stdout
        with psycopg.connect(db) as conn:
            after = conn.execute("SELECT count(*) FROM probe").fetchone()
        if before != after or after != (2,):
            raise AssertionError(f"{engine}: init-db is not idempotent")
    if reports["python"] != reports["rust"]:
        raise AssertionError("init-db reports differ between engines")
    print("python/rust: init-db idempotent with identical schema report")


def post(url, path, payload, http):
    body = json.dumps(payload).encode()
    return http(url + path, body)


def create_database(admin_db, name):
    with psycopg.connect(admin_db, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return admin_db.rsplit("/", 1)[0] + "/" + name


def verify_portable(instances, commands, start, stack, http, free_port):
    python_cmd, python_db, _ = commands["python"]
    url = instances["python"][0]
    run = {"version": 1, "scenario": "forgotten-debt", "branch": "receipt"}
    post(url, "/runs", {**run, "run_id": "port-a"}, http)
    post(
        url,
        "/runs/port-a/advance",
        {"version": 1, "run_id": "port-a", "until_tick": 10},
        http,
    )
    post(url, "/runs", {**run, "run_id": "port-b"}, http)
    post(
        url,
        "/runs/port-b/advance",
        {"version": 1, "run_id": "port-b", "until_tick": 4},
        http,
    )
    post(
        url,
        "/runs/port-a/fork",
        {"version": 1, "run_id": "port-a", "fork_run_id": "port-c", "tick": 6},
        http,
    )
    reference = post(
        url,
        "/runs/port-a/checkpoints/query",
        {"version": 1, "run_id": "port-a", "tick": 10},
        http,
    )["state_digest"]

    exported = cli(
        python_cmd,
        python_db,
        "export",
        "--run",
        "port-c",
        "--run",
        "port-b",
        "--output",
        "-",
    ).stdout
    document = json.loads(exported)
    if document["run_ids"] != ["port-a", "port-b", "port-c"]:
        raise AssertionError(f"fork ancestors not exported: {document['run_ids']}")

    # Import into empty databases served by each engine and rebuild digests.
    for index, engine in enumerate(("python", "rust")):
        command = commands[engine][0]
        target = create_database(python_db, f"anga_import_{engine}")
        # The portable CLI ships with anga-python; the target store can be
        # served by either engine.
        cli(python_cmd, target, "import", "-", input_bytes=exported)
        port = free_port()
        _process, target_url = start(engine, command, target, port, stack)
        for run_id, expected in document["digests"].items():
            rebuilt = post(
                target_url,
                f"/runs/{run_id}/checkpoints",
                {"version": 1, "run_id": run_id},
                http,
            )
            if rebuilt["state_digest"] != expected["state_digest"]:
                raise AssertionError(f"{engine}: imported {run_id} digest differs")
        post(
            target_url,
            "/runs/port-b/advance",
            {"version": 1, "run_id": "port-b", "until_tick": 10},
            http,
        )
        resumed = post(
            target_url,
            "/runs/port-b/checkpoints/query",
            {"version": 1, "run_id": "port-b", "tick": 10},
            http,
        )["state_digest"]
        if resumed != reference:
            raise AssertionError(f"{engine}: resumed imported run diverged")
        again = cli(python_cmd, target, "import", "-", input_bytes=exported, expect=3)
        if refused_code(again) != "conflict":
            raise AssertionError("conflicting run IDs were not refused")
        if index == 1:
            round_trip = json.loads(
                cli(
                    python_cmd, target, "export", "--run", "port-a", "--output", "-"
                ).stdout
            )
            if round_trip["tables"]["checkpoints"] != [
                row
                for row in document["tables"]["checkpoints"]
                if row["run_id"] == "port-a"
            ]:
                raise AssertionError("re-export of imported run differs")

    empty = create_database(python_db, "anga_import_refusals")
    corrupted = exported.replace(b'"port-b"', b'"port-x"', 1)
    truncated = exported[: len(exported) // 2]
    versioned = dict(document, version=2)
    cases = {
        "corrupted": corrupted,
        "truncated": truncated,
        "unknown_version": json.dumps(versioned).encode(),
    }
    expected_codes = {
        "corrupted": "corrupted",
        "truncated": "corrupted",
        "unknown_version": "unknown_version",
    }
    for name, payload in cases.items():
        done = cli(python_cmd, empty, "import", "-", input_bytes=payload, expect=3)
        if refused_code(done) != expected_codes[name]:
            raise AssertionError(f"{name} file not refused correctly")
    with psycopg.connect(empty) as conn:
        # Refusal happens before any statement: not even the schema is created.
        if conn.execute("SELECT to_regclass('public.runs')").fetchone() != (None,):
            raise AssertionError("refused import changed the database")
    print(
        "python→python/rust: export/import with fork ancestors, rebuilt digests, "
        "resume parity and refusals OK"
    )
