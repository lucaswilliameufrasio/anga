#!/usr/bin/env bash
# Rehearse the Compose distribution end to end on a throwaway project:
# start, non-root and published-port checks, seed runs, restart persistence,
# pg_dump backup, portable export, destroy volumes, restore, resume parity,
# cross-store import, refusals. Everything it creates is removed on exit.
# Usage: scripts/dist_rehearsal.sh [LOG_DIR]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/anga-rehearsal.XXXXXX")"
LOG_DIR="${1:-$WORK}"
mkdir -p "$LOG_DIR"
export ANGA_DIST_PROJECT="anga-rehearsal-$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
export ANGA_DB_PASSWORD_FILE="$WORK/secrets/db_password"
export ANGA_WEB_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
export ANGA_VERSION="${ANGA_VERSION:-local}"
export COMPOSE_DISABLE_ENV_FILE=1
DIST="$ROOT/scripts/dist.sh"
compose() { docker compose -f "$ROOT/compose.dist.yaml" "$@"; }
cleanup() {
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$WORK/secrets"
    if [ "$LOG_DIR" != "$WORK" ]; then rm -rf "$WORK"; fi
}
trap cleanup EXIT

step() { printf '\n== %s\n' "$*"; }
probe() { compose exec -T python python - "$1" <"$ROOT/scripts/dist_probe.py"; }
same() {
    python3 - "$@" <<'EOF'
import json, sys
left, right, label = json.load(open(sys.argv[1])), json.load(open(sys.argv[2])), sys.argv[3]
def norm(value):
    # A rebuilt digest must equal the stored one; compare stored digests.
    return {e: {r: (v and (v["tick"], v["stored"])) for r, v in runs.items()}
            for e, runs in value.items()}
for engine, runs in right.items():
    for run, item in runs.items():
        if item and item["stored"] != item["rebuilt"]:
            sys.exit(f"{label}: {engine}/{run} rebuilt digest differs from stored")
if norm(left) != norm(right):
    sys.exit(f"{label}: digests differ\n{norm(left)}\n{norm(right)}")
print(f"{label}: identical digests")
EOF
}
expect_refusal() {
    local file="$1" code="$2" status=0 output
    output="$("$DIST" import rust "$file" 2>&1)" || status=$?
    if [ "$status" -ne 3 ] || ! grep -q "\"error\": \"$code\"" <<<"$output"; then
        echo "expected refusal $code, got status $status: $output" >&2
        exit 1
    fi
    echo "refused $(basename "$file"): $code"
}

step "start project $ANGA_DIST_PROJECT (web on 127.0.0.1:$ANGA_WEB_PORT)"
"$DIST" secrets
for attempt in 1 2 3; do
    if "$DIST" up >"$LOG_DIR/up.log" 2>&1; then break; fi
    # Known transient rootless port race: retry from scratch.
    compose down -v >/dev/null 2>&1 || true
    [ "$attempt" -lt 3 ] || { cat "$LOG_DIR/up.log"; exit 1; }
done
compose ps --format '{{.Service}} {{.Status}}' | tee "$LOG_DIR/ps.txt"

step "isolation and users"
for service in python rust web; do
    echo "$service runs as uid $(compose exec -T "$service" id -u)"
    [ "$(compose exec -T "$service" id -u)" != "0" ]
done
published="$(docker ps --filter "label=com.docker.compose.project=$ANGA_DIST_PROJECT" --format '{{.Names}} {{.Ports}}' | grep -- '->' || true)"
echo "published: $published"
[ "$(grep -c -- '->' <<<"$published")" = "1" ] && grep -q "web-1 127.0.0.1:$ANGA_WEB_PORT->3000/tcp" <<<"$published"
curl -fsS -o /dev/null -w 'web GET / -> %{http_code}\n' "http://127.0.0.1:$ANGA_WEB_PORT/"
status="$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: anga.example' "http://127.0.0.1:$ANGA_WEB_PORT/")"
echo "web with foreign Host -> $status"
[ "$status" = "403" ]

step "seed runs and restart persistence"
probe seed >"$WORK/seed.json"
cat "$WORK/seed.json"
compose restart >/dev/null
compose up -d --wait --wait-timeout 300 >/dev/null
probe digests >"$WORK/restarted.json"
same "$WORK/seed.json" "$WORK/restarted.json" "restart"

step "backup and portable export"
"$DIST" backup "$WORK/backup"
cat "$WORK/backup/SHA256SUMS"
"$DIST" export python "$WORK/python-runs.json"
"$DIST" export rust "$WORK/rust-runs.json"

step "destroy volumes and start empty"
compose down -v >/dev/null
"$DIST" up >/dev/null 2>&1
probe digests >"$WORK/empty.json"
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); assert all(v is None for r in d.values() for v in r.values()); print('fresh volumes: no runs')" "$WORK/empty.json"

step "restore backup"
"$DIST" restore "$WORK/backup" >/dev/null
probe digests >"$WORK/restored.json"
same "$WORK/seed.json" "$WORK/restored.json" "restore"
probe resume >"$WORK/resumed.json"
python3 - "$WORK/seed.json" "$WORK/resumed.json" <<'EOF'
import json, sys
seed, resumed = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
for engine, digest in resumed.items():
    assert digest == seed[engine]["dist-a"]["stored"], engine
print("restored dist-b resumed to tick 10 equals uninterrupted dist-a in both engines")
EOF

step "destroy volumes, cross-store import"
compose down -v >/dev/null
"$DIST" up >/dev/null 2>&1
"$DIST" import python "$WORK/rust-runs.json"
"$DIST" import rust "$WORK/python-runs.json"
probe digests >"$WORK/imported.json"
same "$WORK/seed.json" "$WORK/imported.json" "import (rust file → python store, python file → rust store)"

step "refusals"
expect_refusal "$WORK/python-runs.json" conflict
sed 's/"dist-b"/"dist-x"/' "$WORK/python-runs.json" >"$WORK/corrupted.json"
expect_refusal "$WORK/corrupted.json" corrupted
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); d['version']=99; json.dump(d, open(sys.argv[2],'w'))" \
    "$WORK/python-runs.json" "$WORK/future.json"
expect_refusal "$WORK/future.json" unknown_version

cp "$WORK"/*.json "$LOG_DIR"/ 2>/dev/null || true
cp "$WORK/backup/SHA256SUMS" "$LOG_DIR/backup-SHA256SUMS"
step "rehearsal PASSED ($ANGA_DIST_PROJECT removed on exit)"
