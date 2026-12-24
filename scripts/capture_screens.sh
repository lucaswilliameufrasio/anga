#!/usr/bin/env bash
# Start a throwaway Compose distribution on a random loopback port, capture the
# README screenshots into docs/screens/ with Playwright, then remove it.
# Optional: KEEP=1 leaves the stack running and prints its URL (for japu).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/anga-screens.XXXXXX")"
export ANGA_DIST_PROJECT="anga-screens-$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
export ANGA_DB_PASSWORD_FILE="$WORK/secrets/db_password"
export ANGA_WEB_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
export COMPOSE_DISABLE_ENV_FILE=1
cleanup() {
    if [ "${KEEP:-0}" != "1" ]; then
        docker compose -f "$ROOT/compose.dist.yaml" down -v >/dev/null 2>&1 || true
        rm -rf "$WORK"
    fi
}
trap cleanup EXIT
"$ROOT/scripts/dist.sh" secrets >/dev/null
"$ROOT/scripts/dist.sh" up >"$WORK/up.log" 2>&1 || { cat "$WORK/up.log"; exit 1; }
(cd "$ROOT/apps/web" && BASE_URL="http://127.0.0.1:$ANGA_WEB_PORT" \
    node scripts/capture-readme-screens.mjs "$ROOT/docs/screens")
if [ "${KEEP:-0}" = "1" ]; then
    echo "stack $ANGA_DIST_PROJECT kept at http://127.0.0.1:$ANGA_WEB_PORT/"
    echo "remove with: ANGA_DIST_PROJECT=$ANGA_DIST_PROJECT ANGA_DB_PASSWORD_FILE=$ANGA_DB_PASSWORD_FILE docker compose -f compose.dist.yaml down -v"
fi
