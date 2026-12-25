#!/usr/bin/env bash
# Operate the Compose distribution (compose.dist.yaml).
#
#   scripts/dist.sh secrets            create the DB password file once
#   scripts/dist.sh up | down | ps     start (build + wait) / stop / status
#   scripts/dist.sh embeddings         download bge-m3 once, then up with it
#   scripts/dist.sh backup [DIR]       pg_dump both stores + SHA256SUMS
#   scripts/dist.sh restore DIR        verify SHA256SUMS, restore both stores
#   scripts/dist.sh export STORE FILE  export every run of STORE (python|rust)
#   scripts/dist.sh import STORE FILE  import a portable file into STORE
#
# Environment: ANGA_DIST_PROJECT (Compose project, default anga),
# ANGA_DB_PASSWORD_FILE, ANGA_WEB_BIND, ANGA_WEB_PORT, ANGA_MODELS_DIR.
# See docs/distribution.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRET_FILE="${ANGA_DB_PASSWORD_FILE:-$ROOT/deploy/compose/secrets/db_password}"
export ANGA_DB_PASSWORD_FILE="$SECRET_FILE"
export COMPOSE_DISABLE_ENV_FILE=1
export ANGA_MODELS_DIR="${ANGA_MODELS_DIR:-$ROOT/deploy/compose/models}"
# bge-m3 (MIT), 634 MB, pinned by repository revision and SHA-256.
MODEL_FILE="bge-m3-q8_0.gguf"
MODEL_URL="https://huggingface.co/ggml-org/bge-m3-Q8_0-GGUF/resolve/9eba04c5d75ba5a1595e45de734d36bef4e5cb98/$MODEL_FILE"
MODEL_SHA256="aa473d51f451a22f0fcf39ba3330c14bed38a385712b1113440f69df4047a173"
compose() { docker compose -f "$ROOT/compose.dist.yaml" "$@"; }

store_service() {
    case "${1:-}" in
        python) echo python-db ;;
        rust) echo rust-db ;;
        *) echo "store must be python or rust" >&2; exit 2 ;;
    esac
}

cmd_secrets() {
    local dir
    dir="$(dirname "$SECRET_FILE")"
    if [ -s "$SECRET_FILE" ]; then
        echo "secret already present: $SECRET_FILE"
        return
    fi
    mkdir -p "$dir"
    chmod 700 "$dir"
    # Alphanumeric so it can be embedded in a connection URL unescaped. The
    # file is world-readable inside a 0700 directory: containers running as
    # non-root users must read the bind-mounted secret.
    (umask 022 && python3 -c 'import secrets; print(secrets.token_hex(32))' >"$SECRET_FILE")
    echo "created $SECRET_FILE"
}

cmd_up() {
    if [ ! -s "$SECRET_FILE" ]; then
        echo "missing $SECRET_FILE: run 'make dist-secrets' first" >&2
        exit 2
    fi
    compose up -d --build --wait --wait-timeout 300
    compose ps
    echo "web: http://${ANGA_WEB_BIND:-127.0.0.1}:${ANGA_WEB_PORT:-3000}/"
}

model_matches() { echo "$MODEL_SHA256  $1" | sha256sum --check --status; }

cmd_embeddings() {
    local target="$ANGA_MODELS_DIR/$MODEL_FILE"
    if [ -f "$target" ]; then
        model_matches "$target" || {
            echo "$target does not match the pinned SHA-256; remove it and retry" >&2
            exit 1
        }
    else
        mkdir -p "$ANGA_MODELS_DIR"
        echo "downloading $MODEL_FILE (634 MB) to $ANGA_MODELS_DIR"
        # A partial file is resumed; it gets its final name only once verified.
        curl --fail --location --show-error --progress-bar --continue-at - \
            --output "$target.part" "$MODEL_URL"
        model_matches "$target.part" || {
            rm -f "$target.part"
            echo "download does not match the pinned SHA-256" >&2
            exit 1
        }
        chmod 644 "$target.part"
        mv "$target.part" "$target"
    fi
    export COMPOSE_PROFILES=embeddings
    cmd_up
}

cmd_backup() {
    local dir="${1:-$ROOT/backups/$(date -u +%Y%m%dT%H%M%SZ)}"
    mkdir -p "$dir"
    chmod 700 "$dir"
    for store in python rust; do
        # Custom-format dump over the container's local socket (no password).
        compose exec -T "$(store_service "$store")" \
            pg_dump --username anga --dbname anga --format custom --no-owner \
            >"$dir/$store.dump"
    done
    compose exec -T python-db psql --username anga --dbname anga -Atc 'SHOW server_version' \
        >"$dir/server_version"
    (cd "$dir" && sha256sum python.dump rust.dump server_version >SHA256SUMS)
    echo "backup written to $dir"
}

cmd_restore() {
    local dir="${1:?usage: restore DIR}"
    (cd "$dir" && sha256sum --check --quiet SHA256SUMS)
    compose stop web python rust
    for store in python rust; do
        local service
        service="$(store_service "$store")"
        compose exec -T "$service" dropdb --username anga --if-exists --force anga
        compose exec -T "$service" createdb --username anga --owner anga anga
        compose exec -T "$service" pg_restore --username anga --dbname anga \
            --no-owner --exit-on-error --single-transaction <"$dir/$store.dump"
    done
    # Engines re-run their idempotent init-db on start.
    compose up -d --wait --wait-timeout 300 python rust web
    echo "restored $dir"
}

cmd_export() {
    local store="${1:?usage: export STORE FILE}" file="${2:?usage: export STORE FILE}"
    store_service "$store" >/dev/null
    # The portable CLI ships in the Python engine image and works on either store.
    compose run --rm --no-deps -T -e "ANGA_DB_HOST=$(store_service "$store")" \
        python anga-python export --all --output - >"$file"
    echo "exported $store runs to $file"
}

cmd_import() {
    local store="${1:?usage: import STORE FILE}" file="${2:?usage: import STORE FILE}"
    store_service "$store" >/dev/null
    compose run --rm --no-deps -T -e "ANGA_DB_HOST=$(store_service "$store")" \
        python anga-python import - <"$file"
}

case "${1:-}" in
    secrets) cmd_secrets ;;
    up) cmd_up ;;
    embeddings) cmd_embeddings ;;
    # Include the optional profile, so down never leaves its container behind.
    down) compose --profile embeddings down ;;
    ps) compose --profile embeddings ps ;;
    backup) shift; cmd_backup "$@" ;;
    restore) shift; cmd_restore "$@" ;;
    export) shift; cmd_export "$@" ;;
    import) shift; cmd_import "$@" ;;
    *) sed -n '2,15p' "$0"; exit 2 ;;
esac
