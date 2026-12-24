#!/usr/bin/env bash
# Install check for the native Rust tarball in clean containers.
#   scripts/dist_rust_check.sh [x86_64]
# For each declared target image: verify the tarball checksum, extract as a
# non-root user, verify SHA256SUMS, run `init-db` twice (idempotent) against a
# fresh pgvector container, start the engine and compare every uninterrupted
# run of evaluations/experiments/baseline.json with its expected digests.
# Creates its own network and containers and removes them on exit.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${1:-x86_64}"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/engines/rust/Cargo.toml" | head -1)"
NAME="anga-rust-$VERSION-linux-$ARCH"
[ -f "$ROOT/dist/$NAME.tar.gz" ] || { echo "missing dist/$NAME.tar.gz: run make dist-rust" >&2; exit 2; }
PG_IMAGE="pgvector/pgvector@sha256:982950097fbc56a7e66f3e2a064d767c7421bd58cf879d9ea1e4be403e2bb837"
# Declared targets: Debian 12 (glibc 2.36, the build floor) and Debian 13.
TARGETS=(
    "debian:bookworm-20261218-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c"
    "debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979"
)
TAG="anga-install-$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
cleanup() {
    docker rm -f "$TAG-db" "$TAG-engine" >/dev/null 2>&1 || true
    docker network rm "$TAG" >/dev/null 2>&1 || true
}
trap cleanup EXIT

for image in "${TARGETS[@]}"; do
    cleanup
    echo "== $image"
    docker network create "$TAG" >/dev/null
    docker run -d --name "$TAG-db" --network "$TAG" -e POSTGRES_PASSWORD="$PASSWORD" \
        --tmpfs /var/lib/postgresql "$PG_IMAGE" >/dev/null
    until docker exec "$TAG-db" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do sleep 1; done
    docker run -d --name "$TAG-engine" --network "$TAG" --user 10001:10001 \
        -v "$ROOT/dist:/dist:ro" -p 127.0.0.1::8102 \
        -e ANGA_DB_URL="postgresql://postgres:$PASSWORD@$TAG-db:5432/postgres" \
        -e ANGA_HOST=0.0.0.0 -e ANGA_PORT=8102 -e NAME="$NAME" \
        "$image" sh -euc '
            cd /dist && sha256sum -c "$NAME.tar.gz.sha256"
            mkdir -p /tmp/opt && tar -xzf "/dist/$NAME.tar.gz" -C /tmp/opt
            cd "/tmp/opt/$NAME" && sha256sum -c --quiet SHA256SUMS && echo "SHA256SUMS OK"
            export ANGA_ROOT="$PWD"
            bin/anga-rust init-db >/tmp/first.json
            bin/anga-rust init-db >/tmp/second.json
            cmp /tmp/first.json /tmp/second.json && echo "init-db idempotent"
            exec bin/anga-rust' >/dev/null
    port="$(docker port "$TAG-engine" 8102/tcp | head -1 | sed 's/.*://')"
    for _ in $(seq 1 60); do
        if curl -fsS "http://127.0.0.1:$port/ready" 2>/dev/null | grep -q '"nearest":"near"'; then break; fi
        if [ "$(docker inspect -f '{{.State.Running}}' "$TAG-engine")" != "true" ]; then
            docker logs "$TAG-engine"; exit 1
        fi
        sleep 1
    done
    docker logs "$TAG-engine" 2>&1 | grep -E "OK|idempotent"
    python3 "$ROOT/scripts/check_engine_manifest.py" --url "http://127.0.0.1:$port" \
        "$ROOT/evaluations/experiments/baseline.json"
done
cleanup
echo "install check PASSED for ${#TARGETS[@]} target images"
