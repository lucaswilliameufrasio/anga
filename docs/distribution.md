# Distribution: Compose, native binaries, backup and recovery · Phases 17–18

Three ways to run Angá outside the development launcher, all built from this
repository with no publishing step (no registry push, no release upload):

| Artifact | Command | Tested on |
|---|---|---|
| Compose distribution (2 stores, 2 engines, web) | `make dist-secrets dist-up` | Linux x86_64, rootless Docker 29.4.1 |
| Native Rust engine tarball | `make dist-rust` / `make dist-rust-check` | linux-x86_64 in clean Debian 12 and Debian 13 containers |
| Portable run files | `anga-python export\|import` | Python and Rust stores ([portable.md](portable.md)) |

**Declared targets** are the ones exercised for real: Compose on Linux x86_64
with rootless Docker, and the `linux-x86_64` tarball (glibc ≥ 2.36) on
Debian 12 (`bookworm`) and Debian 13 (`trixie`). **Not tested:**
`linux-aarch64` (the tarball cross-builds with `make dist-rust ARCH=aarch64`,
but this machine has no arm64 emulation to run it), macOS, Windows, rootful
Docker, Podman and other distributions.

## Schema initialization

`database/schema.order` lists the load order of the idempotent
`database/*.sql` files; unlisted `*.sql` files follow in name order. Both
engines apply them in one transaction under an advisory lock and print the
same canonical report (file SHA-256s and a combined `schema_sha256`):

```sh
ANGA_DB_URL=postgresql://USER:PASSWORD@HOST:5432/DB ANGA_ROOT=. anga-rust init-db
ANGA_DB_URL=… ANGA_ROOT=. anga-python init-db      # same report
make schema-init                                   # Python CLI via uv, uses ANGA_DB_URL
```

`engines/python/local.py` (`make local`, `make test`) uses the same function,
the container entrypoint runs `init-db` before every engine start, and
`make test` re-runs both CLIs on populated stores to prove idempotency.

## Compose distribution (`compose.dist.yaml`)

```sh
make dist-secrets   # random 64-hex DB password in deploy/compose/secrets/ (dir 0700)
make dist-up        # build images, start, wait for health; prints http://127.0.0.1:3000/
make dist-down      # stop (volumes kept)
```

- **Services:** `python-db` and `rust-db` (pgvector 1.0.0 on PostgreSQL 19,
  named volumes `python-db-data`/`rust-db-data`), `python` and `rust` engines,
  and `web` (adapter-node build + same-origin proxy).
- **Network exposure:** only `web:3000` is published, on
  `${ANGA_WEB_BIND:-127.0.0.1}:${ANGA_WEB_PORT:-3000}`. Stores and engines sit
  on an `internal` network with no egress, so live model providers are
  unreachable by default (the offline `local-policy-v1` works). The web runs
  in local mode: it binds inside its container (`ANGA_LOCAL_CONTAINER=1`) and
  still refuses any request whose `Host` is not loopback. Do not publish it on
  a public interface; use [deploy.md](deploy.md) (`AUTH_MODE=oidc` behind TLS)
  for remote access.
- **Secrets:** no default password. The stores read `POSTGRES_PASSWORD_FILE`
  and the engine entrypoint builds `ANGA_DB_URL` from the same Docker secret,
  so the password never appears in the Compose environment. Override the
  path with `ANGA_DB_PASSWORD_FILE`.
- **Population:** `ANGA_MAX_RESIDENTS` (default 256) reaches both engines; see
  [runtime.md](runtime.md#population-cap).
- **Images:** engines run as UID 10001, web as `node` (UID 1000), all with
  `read_only`, `cap_drop: ALL` and `no-new-privileges`; the stores use the
  upstream image, whose entrypoint drops to the `postgres` user.
- **Health:** stores use `pg_isready`; engines `GET /ready` (PG 19, pgvector,
  nearest-neighbour probe) through a bash `/dev/tcp` check; web fetches `/`.
  Start order follows health (`depends_on: service_healthy`).
- **Embeddings (optional):** see [below](#semantic-embeddings-make-dist-embeddings).
- **Pinned bases** (resolved from the registries on 2026-12-23 with
  `docker buildx imagetools inspect`):

| Image | Tag | Digest |
|---|---|---|
| Stores | `pgvector/pgvector:1.0.0-pg19` | `sha256:982950097fbc56a7e66f3e2a064d767c7421bd58cf879d9ea1e4be403e2bb837` |
| Python engine | `python:3.14.11-slim-trixie` | `sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0` |
| uv (build stage) | `ghcr.io/astral-sh/uv:0.14.0` | `sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f` |
| Rust build | `rust:1.100.1-slim-trixie` | `sha256:bdf548b9314415469f081d13981d641e7720fb716ca288af2006993cdf8fd819` |
| Rust runtime | `debian:trixie-20261218-slim` | `sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979` |
| Web | `node:26.15.1-trixie-slim` | `sha256:a74d637856659a6f5bb7e8e815a0c9c0be1901711ae0d0279c1e8a53e8d0c27e` |
| Embeddings (optional) | `ghcr.io/ggml-org/llama.cpp:server` (b13709, 2026-12-25) | `sha256:0bdbfe8a95b3dfb83830697b688eaf14dbd2ca890eab3eb88626d7d42e28d1e9` |

To refresh: `docker buildx imagetools inspect <image:tag>` for the new tag,
update the `FROM`/`image:` line and its digest together, then rerun
`make dist-rehearsal`.

### Semantic embeddings (`make dist-embeddings`)

```sh
make dist-secrets       # once, as above
make dist-embeddings    # instead of dist-up; `make dist-down` stops everything
```

Starts the same distribution plus `embeddings`: llama.cpp serving `bge-m3`
(MIT) on the CPU. The first run downloads the 634 MB model to
`deploy/compose/models/` (`ANGA_MODELS_DIR` to change it), pinned by revision
and SHA-256; later runs only verify the file. `make dist-up` never downloads
or starts it.

The server has no published port and no internet access, runs as UID 10001 and
mounts the model read-only. Existing and default runs keep `local-hash-v1`: a
run uses the model only when it is created for it.

In the Lab, press **Nova execução** (New run), turn on **Buscar lembranças por
significado** (Search memories by meaning), advance the run and use the search
box under each resident. The option is disabled while the server is off. The
box lists memories by likeness to the question; the API below returns them in
the order the resident would recall them, where importance, emotion and time
also count. The same through the web port:

```sh
API=http://127.0.0.1:3000/api/engine/python    # or /rust
curl -sS --json '{"version":1,"run_id":"town","scenario":"forgotten-debt","branch":"receipt",
  "embedding":{"provider":"openai-compatible","model":"bge-m3","dimension":1024}}' $API/runs
curl -sS --json '{"version":1,"run_id":"town","until_tick":10}' $API/runs/town/advance
curl -sS --json '{"version":1,"run_id":"town","agent_id":"carlos","tick":10,
  "query":"ele quitou a dívida?","top_k":3}' $API/runs/town/memories/retrieve
```

- **While the server is off**, default runs work normally, but a semantic run
  cannot advance or search (`502`). Start it again and retry.
- **Threads:** `ANGA_EMBEDDINGS_THREADS`, default 4. With one thread per core
  (24) on a busy machine a short text took 1640 ms; with 4 it took 33 ms and
  the vectors were identical.
- **Long texts:** a 10,000-character memory took 12 s with 4 threads, beyond
  the default `ANGA_MODEL_TIMEOUT_SECONDS` of 10. Raise the timeout or the
  threads if you store such texts. The web proxy itself gives up after 15 s.
- **Chat models:** `ANGA_OPENAI_BASE_URL` points to this server, which only
  answers embeddings. Live chat models stay unreachable, as before.

`make dist-embeddings-check` verifies this on a throwaway project: isolation,
the bilingual retrieval set on both engines through the web port, a
10,000-character text, and both kinds of run with the server off.

## Backup and restore (runbook)

```sh
make dist-backup [DIR=backups/2026-12-23]   # pg_dump -Fc of both stores + SHA256SUMS
make dist-restore DIR=backups/2026-12-23
```

`backup` dumps each store over the container's local socket (custom format,
`--no-owner`) into a `0700` directory with `server_version` and
`SHA256SUMS`. `restore` checks `SHA256SUMS`, stops `web`, `python` and
`rust`, recreates each database (`dropdb --force`, `createdb`), runs
`pg_restore --exit-on-error --single-transaction`, and starts the engines,
whose entrypoint re-runs the idempotent `init-db`. Restore into a store of
the same PostgreSQL major (19). Backups contain all simulation data,
including model cassettes: store them like the database.

## Rehearsal (`make dist-rehearsal`)

`scripts/dist_rehearsal.sh` uses a throwaway project, secret and random web
port, and removes everything it created on exit. It verifies, in order:

1. all services healthy; engines run as UID 10001 and web as UID 1000;
2. exactly one published port, `127.0.0.1:<port>->3000`; `GET /` returns
   `200` and a foreign `Host` returns `403`;
3. seeds `dist-a` (receipt, tick 10) and `dist-b` (tick 5) in both engines;
   digests survive `docker compose restart` (persistent volumes);
4. backup and portable export of both stores; `down -v` destroys the volumes
   and a fresh start has no runs;
5. restore: stored and rebuilt digests equal the seed, and `dist-b` resumed
   to tick 10 equals the uninterrupted `dist-a` in both engines;
6. `down -v` again, cross import (Rust-store file into the Python store and
   vice versa) with identical digests;
7. refusals: re-import (`conflict`), edited file (`corrupted`), version 99
   (`unknown_version`).

Last run: PASS on the branch commit reported in the delivery notes.

## Native Rust engine tarball

```sh
make dist-rust [ARCH=x86_64|aarch64]   # dist/anga-rust-<version>-linux-<arch>.tar.gz + .sha256
make dist-rust-check                   # install check in clean containers
```

`scripts/dist_rust.sh` cross-compiles with `cargo zigbuild` (zig 0.17.1)
against glibc 2.36, so one binary serves Debian 12 and newer. The archive
holds `bin/anga-rust`, `database/*.sql` + `schema.order`,
`packages/scenarios/*.json`, `LICENSE`, `INSTALL.txt` (commit and usage) and
`SHA256SUMS`; entries are sorted, owned by 0:0, dated at the commit time and
gzip'd with `-n`. `scripts/dist_rust_check.sh` mounts it read-only into
digest-pinned `debian:bookworm-20261218-slim` and `debian:trixie-20261218-slim`
containers with no Rust or Python, verifies the outer checksum and
`SHA256SUMS` as UID 10001, runs `init-db` twice (identical reports), starts
the engine against a fresh pgvector container and replays every
uninterrupted run of `evaluations/experiments/baseline.json`, comparing final
digests and trajectory hashes (8/8 per image).

The tarball has no service unit or export CLI; use the Python CLI or the
Compose image for export/import, and run it behind a supervisor of your
choice with `ANGA_DB_URL`, `ANGA_ROOT` and optionally `ANGA_HOST`/`ANGA_PORT`.
