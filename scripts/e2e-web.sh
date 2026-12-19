#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${E2E_PORT:-3000}"
BASE_URL="http://127.0.0.1:${PORT}"
LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/anga-e2e.XXXXXX")"
ENGINE_PID=""
WEB_PID=""

cleanup() {
	local status=$?
	set +e
	trap - EXIT INT TERM
	if [[ -n "$WEB_PID" ]] && kill -0 "$WEB_PID" 2>/dev/null; then
		kill "$WEB_PID" 2>/dev/null
		wait "$WEB_PID" 2>/dev/null
	fi
	if [[ -n "$ENGINE_PID" ]] && kill -0 "$ENGINE_PID" 2>/dev/null; then
		if [[ "${ENGINE_GROUP:-0}" == "1" ]]; then
			kill -INT -- "-$ENGINE_PID" 2>/dev/null
		else
			kill -INT "$ENGINE_PID" 2>/dev/null
		fi
		for _ in $(seq 1 120); do
			kill -0 "$ENGINE_PID" 2>/dev/null || break
			sleep 0.25
		done
		if kill -0 "$ENGINE_PID" 2>/dev/null; then
			if [[ "${ENGINE_GROUP:-0}" == "1" ]]; then
				kill -TERM -- "-$ENGINE_PID" 2>/dev/null
			else
				kill -TERM "$ENGINE_PID" 2>/dev/null
			fi
			wait "$ENGINE_PID" 2>/dev/null
		fi
	fi
	if [[ "$status" -ne 0 && "${KEEP_E2E_LOGS:-0}" != "1" ]]; then
		echo "--- engines log ---" >&2
		tail -60 "$LOG_DIR/engines.log" >&2 2>/dev/null || true
		echo "--- web log ---" >&2
		tail -60 "$LOG_DIR/web.log" >&2 2>/dev/null || true
	fi
	if [[ "${KEEP_E2E_LOGS:-0}" != "1" ]]; then
		rm -rf "$LOG_DIR"
	fi
	exit "$status"
}
trap cleanup EXIT INT TERM

cd "$ROOT"
PYTHON="$ROOT/engines/python/.venv/bin/python3"
if [[ ! -x "$PYTHON" ]]; then
	echo "missing Python venv; run 'make build' first" >&2
	exit 1
fi
if [[ ! -f "apps/web/build/index.js" ]]; then
	echo "missing web build; run 'make web-check' first" >&2
	exit 1
fi

if command -v setsid >/dev/null 2>&1; then
	setsid "$PYTHON" "$ROOT/engines/python/local.py" >"$LOG_DIR/engines.log" 2>&1 &
	ENGINE_PID=$!
	ENGINE_GROUP=1
else
	"$PYTHON" "$ROOT/engines/python/local.py" >"$LOG_DIR/engines.log" 2>&1 &
	ENGINE_PID=$!
	ENGINE_GROUP=0
fi

for _ in $(seq 1 120); do
	if curl -fsS http://127.0.0.1:8101/ready >/dev/null 2>&1 && curl -fsS http://127.0.0.1:8102/ready >/dev/null 2>&1; then
		break
	fi
	if ! kill -0 "$ENGINE_PID" 2>/dev/null; then
		echo "engines exited before becoming ready" >&2
		exit 1
	fi
	sleep 0.5
done
if ! curl -fsS http://127.0.0.1:8101/ready >/dev/null 2>&1 || ! curl -fsS http://127.0.0.1:8102/ready >/dev/null 2>&1; then
	echo "engines did not become ready in time" >&2
	exit 1
fi

(
	cd "$ROOT/apps/web"
	HOST=127.0.0.1 PORT="$PORT" exec node server.js
) >"$LOG_DIR/web.log" 2>&1 &
WEB_PID=$!

for _ in $(seq 1 80); do
	if curl -fsS "$BASE_URL/" >/dev/null 2>&1; then
		break
	fi
	if ! kill -0 "$WEB_PID" 2>/dev/null; then
		echo "web client exited before becoming ready" >&2
		exit 1
	fi
	sleep 0.25
done
if ! curl -fsS "$BASE_URL/" >/dev/null 2>&1; then
	echo "web client did not become ready in time" >&2
	exit 1
fi

cd "$ROOT/apps/web"
E2E_BASE_URL="$BASE_URL" npx playwright test "$@"
