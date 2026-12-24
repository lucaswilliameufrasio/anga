#!/bin/sh
# Builds ANGA_DB_URL from a password file (Docker secret) so no password lives
# in the environment of the Compose file, then initializes the schema
# idempotently with the engine's own `init-db` before running the command.
set -eu
if [ -z "${ANGA_DB_URL:-}" ]; then
    password_file="${ANGA_DB_PASSWORD_FILE:-/run/secrets/db_password}"
    if [ ! -r "$password_file" ]; then
        echo "anga-entrypoint: cannot read $password_file" >&2
        exit 2
    fi
    password="$(cat "$password_file")"
    case "$password" in
        *[!A-Za-z0-9]*|"") echo "anga-entrypoint: password must be non-empty alphanumeric" >&2; exit 2 ;;
    esac
    ANGA_DB_URL="postgresql://${ANGA_DB_USER:-anga}:${password}@${ANGA_DB_HOST:?}:${ANGA_DB_PORT:-5432}/${ANGA_DB_NAME:-anga}"
    export ANGA_DB_URL
fi
engine="${ANGA_ENGINE_BIN:-$1}"
if [ "${ANGA_INIT_SCHEMA:-1}" = "1" ]; then
    # Report on stderr so `export --output -` keeps a clean stdout.
    "$engine" init-db >&2
fi
exec "$@"
