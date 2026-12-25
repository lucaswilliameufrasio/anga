# Portable runs: export and import · Phases 17–18

`anga-python export|import` moves runs between databases. Both engines share
one PostgreSQL schema, so a file exported from either engine's store imports
into an empty store of either engine and yields identical digests. The CLI
ships with the Python engine (also inside the `anga-python` image); the Rust
engine binary has no export command, but its store can be exported with the
Python CLI (`ANGA_DB_URL` pointing at it).

```sh
ANGA_DB_URL=postgresql://… ANGA_ROOT=. anga-python export --run fd-receipt-py --output runs.json
ANGA_DB_URL=postgresql://… ANGA_ROOT=. anga-python export --all --output -
ANGA_DB_URL=postgresql://… ANGA_ROOT=. anga-python import runs.json   # or - for stdin
make export OUT=runs.json [RUN=id]   # uses ANGA_DB_URL
make import FILE=runs.json
scripts/dist.sh export python runs.json   # Compose distribution
scripts/dist.sh import rust runs.json
```

## File format (`anga-run-export`, version 1)

One UTF-8 JSON object, written canonically (sorted keys, no whitespace):

| Field | Meaning |
|---|---|
| `format` | Always `"anga-run-export"`. |
| `version` | `1`. Any other value is refused. |
| `schema` | The `init-db` report at export time (`files[].sha256`, `schema_sha256`); informational. |
| `run_ids` | Sorted run IDs in the file. Selecting a fork also selects its `parent_run_id` ancestors. |
| `digests` | Per run in `runs`: `current_tick` and the stored checkpoint `state_digest` at that tick. |
| `columns` | Column names of every exported table. |
| `tables` | Rows per table as `to_jsonb(row)` objects, ordered by primary key. |
| `skipped_tables` | Tables without a `run_id` column that were not exported (normally empty). |
| `integrity` | `{"algorithm":"sha256","payload_sha256":…}` over the canonical JSON of every other field. |

Rows are discovered from the catalog rather than a fixed table list: every
public table with a `run_id` column contributes the selected runs' rows, and
`model_cassettes` contributes the cassettes referenced by the runs' model
profiles and calls, and `embedding_cassettes` those referenced by
`run_embedding_models`. Partitions are read only through their parent table
(`memory_embeddings`), so semantic vectors travel once. New tables added by
later phases are therefore exported without changing the tool, as long as
they carry `run_id`. Exports made before embedding models existed, and exports
of `local-hash-v1` runs, have no embedding tables and import unchanged.

## Import rules

1. Parse, check `format`, refuse any `version` other than `1`
   (`unknown_version`) and verify the SHA-256 (`corrupted`, also for truncated
   or non-JSON files). Refusals happen before any database statement.
2. Apply the idempotent schema (`init-db`), so an empty database works.
3. In one transaction under the schema advisory lock: refuse a table whose
   columns differ from the file (`schema_mismatch`); refuse if any selected
   run ID already exists in any run table (`conflict`); skip identical
   cassettes and refuse a different cassette with the same key (`conflict`).
4. Insert tables in foreign-key order with `jsonb_populate_recordset`, move
   serial sequences past the imported keys, and check that the stored
   checkpoint digest of every run equals `digests` (`digest_mismatch`).

Refusals exit with status `3` and print `{"error": code, "message": …}` on
stderr; nothing is written. Success prints the imported row counts.

## Verification

- `make test` (`engines/python/dist_checks.py`): exports a partial run and a
  fork (with its ancestor) from the Python store, imports the file into fresh
  databases served by the Python and the Rust engine, rebuilds every
  checkpoint through `POST /runs/{id}/checkpoints` and compares digests,
  resumes the partial run to tick 10 and compares it with the uninterrupted
  run, re-exports from the Rust-served store (identical checkpoint rows), and checks the
  `conflict`, `corrupted` (edited and truncated) and `unknown_version`
  refusals.
- `make dist-rehearsal` repeats export/import on the Compose distribution,
  crossing stores (Rust store file into the Python store and vice versa).

Limits: exports hold plain data, not secrets, but include model cassettes
and prompts; treat them like the database. Files are uncompressed JSON.
