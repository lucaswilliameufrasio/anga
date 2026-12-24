#!/usr/bin/env bash
# Build the native Rust engine release tarball.
#   scripts/dist_rust.sh [x86_64|aarch64]     (default x86_64)
# Output: dist/anga-rust-<version>-linux-<arch>.tar.gz and .sha256.
# Cross-compiles with cargo-zigbuild against glibc 2.36 (Debian 12 baseline);
# the archive is reproducible for a given commit and toolchain
# (sorted entries, fixed owner, mtime = commit time, gzip -n).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCH="${1:-x86_64}"
GLIBC="2.36"
case "$ARCH" in
    x86_64|aarch64) ;;
    *) echo "unsupported arch: $ARCH" >&2; exit 2 ;;
esac
TARGET="$ARCH-unknown-linux-gnu"
command -v cargo-zigbuild >/dev/null || { echo "cargo-zigbuild and zig are required" >&2; exit 2; }

VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/engines/rust/Cargo.toml" | head -1)"
COMMIT="$(git -C "$ROOT" rev-parse HEAD)"
EPOCH="$(git -C "$ROOT" log -1 --format=%ct)"
NAME="anga-rust-$VERSION-linux-$ARCH"
OUT="$ROOT/dist"
STAGE="$OUT/$NAME"

cargo zigbuild --release --locked --manifest-path "$ROOT/engines/rust/Cargo.toml" \
    --target "$TARGET.$GLIBC"

rm -rf "$STAGE" "$OUT/$NAME.tar.gz" "$OUT/$NAME.tar.gz.sha256"
mkdir -p "$STAGE/bin" "$STAGE/database" "$STAGE/packages/scenarios"
install -m 0755 "$ROOT/engines/rust/target/$TARGET/release/anga-rust" "$STAGE/bin/anga-rust"
install -m 0644 "$ROOT"/database/*.sql "$ROOT/database/schema.order" "$STAGE/database/"
install -m 0644 "$ROOT"/packages/scenarios/*.json "$STAGE/packages/scenarios/"
# Needs the test-only `probe` subsystem; not part of the distribution.
rm "$STAGE/packages/scenarios/subsystem-probe.json"
install -m 0644 "$ROOT/LICENSE" "$STAGE/LICENSE"
cat >"$STAGE/INSTALL.txt" <<TXT
Angá Rust engine $VERSION for linux-$ARCH (glibc >= $GLIBC)
Commit: $COMMIT

Requires PostgreSQL 19 with pgvector 1.0.0 (pgvector/pgvector:1.0.0-pg19).

  sha256sum -c SHA256SUMS
  export ANGA_ROOT="\$PWD" ANGA_DB_URL=postgresql://USER:PASSWORD@HOST:5432/DB
  bin/anga-rust init-db                  # idempotent schema initialization
  ANGA_PORT=8102 bin/anga-rust           # serves on 127.0.0.1:8102

ANGA_HOST changes the bind address (default 127.0.0.1). Export/import of runs
uses the Python engine CLI (anga-python export|import); see docs/portable.md.
TXT
(cd "$STAGE" && find . -type f ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort \
    | xargs sha256sum >SHA256SUMS)
find "$STAGE" -exec touch -h -d "@$EPOCH" {} +
tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$EPOCH" \
    -C "$OUT" -cf - "$NAME" | gzip -n -9 >"$OUT/$NAME.tar.gz"
(cd "$OUT" && sha256sum "$NAME.tar.gz" >"$NAME.tar.gz.sha256")
cat "$OUT/$NAME.tar.gz.sha256"
