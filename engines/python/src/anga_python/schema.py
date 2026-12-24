"""Idempotent schema initialization shared by the engine CLI and local.py.

`database/schema.order` lists the load order; any other `*.sql` file in the
directory is applied afterwards in name order. Every file must be idempotent
(`IF NOT EXISTS`, `OR REPLACE`, `ON CONFLICT DO NOTHING`), so running the
command again on an initialized database changes nothing. The Rust engine
(`anga-rust init-db`, engines/rust/src/schema.rs) applies the same files in
the same order and prints the same canonical JSON report.
"""

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import LiteralString, cast

import psycopg

# Serializes concurrent initializers on one database ("anga" in ASCII).
ADVISORY_LOCK = 0x616E6761


def schema_files(root: Path) -> list[Path]:
    directory = root / "database"
    order = directory / "schema.order"
    listed: list[str] = []
    for line in order.read_text(encoding="utf-8").splitlines():
        name = line.strip()
        if name and not name.startswith("#"):
            listed.append(name)
    extra = sorted(
        path.name for path in directory.glob("*.sql") if path.name not in listed
    )
    files = [directory / name for name in listed + extra]
    missing = [path.name for path in files if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"schema files listed but missing: {missing}")
    return files


def schema_report(files: list[Path]) -> dict:
    entries = [
        {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in files
    ]
    combined = "".join(f"{item['name']}\0{item['sha256']}\n" for item in entries)
    return {
        "version": 1,
        "files": entries,
        "schema_sha256": hashlib.sha256(combined.encode()).hexdigest(),
    }


def apply_schema(db_url: str, root: Path) -> dict:
    files = schema_files(root)
    with psycopg.connect(db_url) as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK,))
        for path in files:
            # Fixed repository SQL, with no runtime interpolation.
            conn.execute(cast(LiteralString, path.read_text(encoding="utf-8")))
    return schema_report(files)


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def init_db_main() -> None:
    db_url = os.environ.get("ANGA_DB_URL")
    if not db_url:
        print("ANGA_DB_URL is required", file=sys.stderr)
        raise SystemExit(2)
    root = Path(os.environ.get("ANGA_ROOT", "."))
    print(canonical_json(apply_schema(db_url, root)))
