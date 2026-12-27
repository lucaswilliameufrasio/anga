"""Portable run export/import (`anga-python export|import`).

The file is a versioned JSON document holding every row that belongs to the
selected runs, read generically from the PostgreSQL catalog: each table with
a `run_id` column contributes the rows of the selected runs, ancestors of
forks are included, and `model_cassettes` / `embedding_cassettes` contribute
the cassettes those runs reference. Partitions are read through their parent
table (`memory_embeddings`), never on their own. Both engines share one
schema, so a file exported from either engine imports into an empty database
of either engine. See docs/portable.md.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from .schema import ADVISORY_LOCK, apply_schema, schema_files, schema_report

FORMAT = "anga-run-export"
VERSION = 1
STATIC_TABLES = {"probe"}
CASSETTE_TABLE = "model_cassettes"
# Cassette tables keyed by cassette_id, and the run tables that reference them.
CASSETTE_SOURCES = {
    CASSETTE_TABLE: ("agent_model_profiles", "model_calls"),
    "embedding_cassettes": ("run_embedding_models",),
}
# Model policy and spend rows covered by the per-run `model_state_sha256`.
MODEL_STATE_TABLES = (
    "agent_model_profiles",
    "run_model_budgets",
    "agent_model_budgets",
    "model_spend",
)
# Covered too, but only when a run has rows: older files' digests still hold.
OPTIONAL_MODEL_STATE_TABLES = ("run_context_limits",)


class PortableError(Exception):
    """A refused export/import with a stable machine-readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def payload_digest(document: dict[str, Any]) -> str:
    body = {key: value for key, value in document.items() if key != "integrity"}
    return hashlib.sha256(canonical_bytes(body)).hexdigest()


def table_catalog(conn) -> dict[str, dict[str, Any]]:
    tables: dict[str, dict[str, Any]] = {}
    rows = conn.execute(
        "SELECT c.table_name, c.column_name, c.column_default "
        "FROM information_schema.columns c "
        "JOIN information_schema.tables t "
        "ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
        "JOIN pg_class pc ON pc.relname = c.table_name "
        "AND pc.relnamespace = 'public'::regnamespace "
        "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' "
        "AND NOT pc.relispartition "
        "ORDER BY c.table_name, c.ordinal_position"
    ).fetchall()
    for table, column, default in rows:
        entry = tables.setdefault(table, {"columns": [], "serial": [], "key": []})
        entry["columns"].append(column)
        if isinstance(default, str) and default.startswith("nextval("):
            entry["serial"].append(column)
    keys = conn.execute(
        "SELECT cl.relname, a.attname FROM pg_index i "
        "JOIN pg_class cl ON cl.oid = i.indrelid "
        "JOIN pg_namespace n ON n.oid = cl.relnamespace "
        "JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, position) ON true "
        "JOIN pg_attribute a ON a.attrelid = cl.oid AND a.attnum = k.attnum "
        "WHERE i.indisprimary AND n.nspname = 'public' "
        "ORDER BY cl.relname, k.position"
    ).fetchall()
    for table, column in keys:
        if table in tables:
            tables[table]["key"].append(column)
    return tables


def insert_order(conn, tables: dict[str, dict[str, Any]]) -> list[str]:
    """Tables sorted so that referenced tables come first (FK topological)."""
    edges = conn.execute(
        "SELECT child.relname, parent.relname FROM pg_constraint c "
        "JOIN pg_class child ON child.oid = c.conrelid "
        "JOIN pg_class parent ON parent.oid = c.confrelid "
        "JOIN pg_namespace n ON n.oid = child.relnamespace "
        "WHERE c.contype = 'f' AND n.nspname = 'public'"
    ).fetchall()
    depends: dict[str, set[str]] = {name: set() for name in tables}
    for child, parent in edges:
        if child in depends and parent in depends and child != parent:
            depends[child].add(parent)
    ordered: list[str] = []
    while depends:
        ready = sorted(name for name, parents in depends.items() if not parents)
        if not ready:
            raise PortableError("schema_cycle", "foreign keys form a cycle")
        for name in ready:
            ordered.append(name)
            del depends[name]
        for parents in depends.values():
            parents.difference_update(ready)
    return ordered


def order_clause(entry: dict[str, Any]) -> sql.Composable:
    columns = entry["key"] or entry["columns"]
    return sql.SQL(", ").join(sql.Identifier(column) for column in columns)


def select_rows(conn, table: str, entry: dict[str, Any], where: sql.Composable, params):
    query = sql.SQL("SELECT to_jsonb(t) FROM {} AS t WHERE {} ORDER BY {}").format(
        sql.Identifier(table), where, order_clause(entry)
    )
    return [row[0] for row in conn.execute(query, params).fetchall()]


def model_state_digest(conn, tables: dict[str, dict[str, Any]], run_id: str) -> str:
    """SHA-256 of a run's model policy, limits and spend rows as stored."""
    where = sql.SQL("t.run_id = %s")
    state = {
        table: select_rows(conn, table, tables[table], where, (run_id,))
        for table in MODEL_STATE_TABLES
        if table in tables
    }
    for table in OPTIONAL_MODEL_STATE_TABLES:
        if table not in tables:
            continue
        rows = select_rows(conn, table, tables[table], where, (run_id,))
        if rows:
            state[table] = rows
    return hashlib.sha256(canonical_bytes(state)).hexdigest()


def run_tables(tables: dict[str, dict[str, Any]]) -> list[str]:
    return sorted(
        name for name, entry in tables.items() if "run_id" in entry["columns"]
    )


def resolve_runs(conn, tables, requested: list[str] | None) -> list[str]:
    known: set[str] = set()
    for table in run_tables(tables):
        query = sql.SQL("SELECT DISTINCT run_id FROM {}").format(sql.Identifier(table))
        known.update(row[0] for row in conn.execute(query).fetchall())
    if requested is None:
        return sorted(known)
    missing = sorted(set(requested) - known)
    if missing:
        raise PortableError("unknown_run", f"runs not found: {missing}")
    selected = set(requested)
    if "runs" in tables:
        pending = list(selected)
        while pending:
            row = conn.execute(
                "SELECT parent_run_id FROM runs WHERE run_id = %s", (pending.pop(),)
            ).fetchone()
            if row and row[0] and row[0] not in selected:
                selected.add(row[0])
                pending.append(row[0])
    return sorted(selected)


def export_document(db_url: str, root: Path, requested: list[str] | None) -> dict:
    with psycopg.connect(db_url) as conn, conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        tables = table_catalog(conn)
        run_ids = resolve_runs(conn, tables, requested)
        if not run_ids:
            raise PortableError("empty", "no runs to export")
        data: dict[str, Any] = {}
        columns: dict[str, list[str]] = {}
        skipped: list[str] = []
        where = sql.SQL("t.run_id = ANY(%s)")
        for table in run_tables(tables):
            rows = select_rows(conn, table, tables[table], where, (run_ids,))
            if rows:
                data[table] = rows
                columns[table] = tables[table]["columns"]
        for cassette_table, sources in CASSETTE_SOURCES.items():
            if cassette_table not in tables:
                continue
            referenced = sorted(
                {
                    row["cassette_id"]
                    for table in sources
                    for row in data.get(table, [])
                    if row.get("cassette_id")
                }
            )
            cassette_where = sql.SQL("t.cassette_id = ANY(%s)")
            rows = select_rows(
                conn,
                cassette_table,
                tables[cassette_table],
                cassette_where,
                (referenced,),
            )
            if rows:
                data[cassette_table] = rows
                columns[cassette_table] = tables[cassette_table]["columns"]
        for table in sorted(tables):
            if table in STATIC_TABLES or table in CASSETTE_SOURCES:
                continue
            if "run_id" not in tables[table]["columns"]:
                skipped.append(table)
        digests: dict[str, Any] = {}
        for row in data.get("runs", []):
            checkpoint = conn.execute(
                "SELECT state_digest FROM checkpoints WHERE run_id=%s AND tick=%s",
                (row["run_id"], row["current_tick"]),
            ).fetchone()
            digests[row["run_id"]] = {
                "tick": row["current_tick"],
                "state_digest": checkpoint[0] if checkpoint else None,
                "model_state_sha256": model_state_digest(conn, tables, row["run_id"]),
            }
    document: dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "schema": schema_report(schema_files(root)),
        "run_ids": run_ids,
        "digests": digests,
        "columns": columns,
        "tables": data,
        "skipped_tables": skipped,
    }
    document["integrity"] = {
        "algorithm": "sha256",
        "payload_sha256": payload_digest(document),
    }
    return document


def load_document(raw: bytes) -> dict[str, Any]:
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PortableError("corrupted", f"not a valid export file: {exc}") from exc
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise PortableError("unknown_format", "not an Angá run export")
    if document.get("version") != VERSION:
        raise PortableError(
            "unknown_version", f"unsupported export version {document.get('version')!r}"
        )
    integrity = document.get("integrity")
    if (
        not isinstance(integrity, dict)
        or integrity.get("algorithm") != "sha256"
        or integrity.get("payload_sha256") != payload_digest(document)
    ):
        raise PortableError("corrupted", "integrity checksum mismatch")
    return document


def import_document(
    db_url: str, root: Path, document: dict[str, Any]
) -> dict[str, Any]:
    apply_schema(db_url, root)
    run_ids: list[str] = document["run_ids"]
    data: dict[str, list[dict[str, Any]]] = document["tables"]
    with psycopg.connect(db_url) as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (ADVISORY_LOCK,))
        tables = table_catalog(conn)
        for table, columns in document["columns"].items():
            if table not in tables or set(tables[table]["columns"]) != set(columns):
                raise PortableError("schema_mismatch", f"table {table} differs")
        conflicts: set[str] = set()
        for table in run_tables(tables):
            query = sql.SQL(
                "SELECT DISTINCT run_id FROM {} WHERE run_id = ANY(%s)"
            ).format(sql.Identifier(table))
            conflicts.update(
                row[0] for row in conn.execute(query, (run_ids,)).fetchall()
            )
        if conflicts:
            raise PortableError(
                "conflict", f"run IDs already present: {sorted(conflicts)}"
            )
        imported: dict[str, int] = {}
        for table in insert_order(conn, tables):
            rows = data.get(table)
            if not rows:
                continue
            if table in CASSETTE_SOURCES:
                rows = new_cassettes(conn, table, rows)
                if not rows:
                    continue
            conn.execute(
                sql.SQL(
                    "INSERT INTO {0} SELECT * FROM jsonb_populate_recordset(NULL::{0}, %s)"
                ).format(sql.Identifier(table)),
                (Jsonb(rows),),
            )
            imported[table] = len(rows)
            for column in tables[table]["serial"]:
                conn.execute(
                    sql.SQL(
                        "SELECT setval(pg_get_serial_sequence(%s, %s), "
                        "GREATEST((SELECT MAX({}) FROM {}), 1))"
                    ).format(sql.Identifier(column), sql.Identifier(table)),
                    (table, column),
                )
        verify_stored_digests(conn, document)
        verify_model_state(conn, tables, document)
    return {"version": 1, "run_ids": run_ids, "rows": imported}


def new_cassettes(conn, table, rows):
    """Skip identical existing cassettes; refuse a different one with the same key."""
    fresh = []
    query = sql.SQL(
        "SELECT to_jsonb(t) FROM {} AS t WHERE cassette_id=%s AND request_digest=%s"
    ).format(sql.Identifier(table))
    for row in rows:
        existing = conn.execute(
            query, (row["cassette_id"], row["request_digest"])
        ).fetchone()
        if existing is None:
            fresh.append(row)
        elif canonical_bytes(existing[0]) != canonical_bytes(row):
            raise PortableError(
                "conflict",
                f"cassette {row['cassette_id']} differs from the existing one",
            )
    return fresh


def verify_stored_digests(conn, document):
    for run_id, expected in document["digests"].items():
        row = conn.execute(
            "SELECT state_digest FROM checkpoints WHERE run_id=%s AND tick=%s",
            (run_id, expected["tick"]),
        ).fetchone()
        if (row[0] if row else None) != expected["state_digest"]:
            raise PortableError(
                "digest_mismatch", f"imported digest differs for {run_id}"
            )


def verify_model_state(conn, tables, document):
    """Files exported before model budgets carry no digest and are accepted."""
    for run_id, expected in document["digests"].items():
        if "model_state_sha256" not in expected:
            continue
        if model_state_digest(conn, tables, run_id) != expected["model_state_sha256"]:
            raise PortableError(
                "digest_mismatch",
                f"imported model policy or spend differs for {run_id}",
            )


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="anga-python")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="export runs to a portable file")
    selection = export.add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "--run", action="append", dest="runs", help="run ID (repeatable)"
    )
    selection.add_argument(
        "--all", action="store_true", help="every run in the database"
    )
    export.add_argument("--output", required=True, help="output file, or - for stdout")
    imp = commands.add_parser("import", help="import a portable file")
    imp.add_argument("file", help="export file, or - for stdin")
    args = parser.parse_args(argv)
    db_url = os.environ.get("ANGA_DB_URL")
    if not db_url:
        print("ANGA_DB_URL is required", file=sys.stderr)
        raise SystemExit(2)
    root = Path(os.environ.get("ANGA_ROOT", "."))
    try:
        if args.command == "export":
            document = export_document(db_url, root, None if args.all else args.runs)
            body = canonical_bytes(document) + b"\n"
            if args.output == "-":
                sys.stdout.buffer.write(body)
            else:
                Path(args.output).write_bytes(body)
            summary = {
                "version": 1,
                "run_ids": document["run_ids"],
                "payload_sha256": document["integrity"]["payload_sha256"],
            }
            print(json.dumps(summary, sort_keys=True), file=sys.stderr)
        else:
            raw = (
                sys.stdin.buffer.read()
                if args.file == "-"
                else Path(args.file).read_bytes()
            )
            result = import_document(db_url, root, load_document(raw))
            print(json.dumps(result, sort_keys=True))
    except PortableError as exc:
        print(json.dumps({"error": exc.code, "message": str(exc)}), file=sys.stderr)
        raise SystemExit(3) from exc
    except psycopg.errors.IntegrityError as exc:
        # Raced or overlapping rows (for example a reused serial key).
        message = exc.diag.message_primary or "integrity violation"
        print(json.dumps({"error": "conflict", "message": message}), file=sys.stderr)
        raise SystemExit(3) from exc
