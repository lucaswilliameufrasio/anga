#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${E2E_PORT:-3000}"
BASE_URL="http://127.0.0.1:${PORT}"
OIDC_PORT="${E2E_OIDC_PORT:-3001}"
IDP_PORT="${E2E_IDP_PORT:-3998}"
EMBEDDINGS_PORT="${E2E_EMBEDDINGS_PORT:-3997}"
LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/anga-e2e.XXXXXX")"
ENGINE_PID=""
WEB_PID=""
OIDC_WEB_PID=""
IDP_PID=""
EMBEDDINGS_PID=""

cleanup() {
	local status=$?
	set +e
	trap - EXIT INT TERM
	for pid in "$OIDC_WEB_PID" "$WEB_PID" "$IDP_PID" "$EMBEDDINGS_PID"; do
		if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
			kill "$pid" 2>/dev/null
			wait "$pid" 2>/dev/null
		fi
	done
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
		echo "--- oidc web log ---" >&2
		tail -60 "$LOG_DIR/web-oidc.log" >&2 2>/dev/null || true
		echo "--- fake idp log ---" >&2
		tail -60 "$LOG_DIR/idp.log" >&2 2>/dev/null || true
	fi
	if [[ "${KEEP_E2E_LOGS:-0}" == "1" ]]; then
		echo "kept E2E logs at $LOG_DIR" >&2
	else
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

PORT="$EMBEDDINGS_PORT" node "$ROOT/apps/web/e2e/fake-embeddings.mjs" >"$LOG_DIR/embeddings.log" 2>&1 &
EMBEDDINGS_PID=$!
export ANGA_OPENAI_BASE_URL="http://127.0.0.1:${EMBEDDINGS_PORT}/v1"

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
	ANGA_EMBEDDINGS_URL="http://127.0.0.1:${EMBEDDINGS_PORT}" \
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
E2E_BASE_URL="$BASE_URL" npx playwright test e2e/live.spec.ts e2e/hardening.spec.ts e2e/paired.spec.ts e2e/family.spec.ts e2e/society-*.spec.ts e2e/health-disasters.spec.ts e2e/models.spec.ts e2e/world-paths.spec.ts e2e/memory-search.spec.ts "$@"

if [[ "${E2E_SKIP_OIDC:-0}" == "1" ]]; then
	exit 0
fi

MEMBERSHIP_FILE="$LOG_DIR/memberships.json"
cat >"$MEMBERSHIP_FILE" <<'JSON'
{
	"members": {
		"sub-evaluator": { "role": "evaluator" },
		"sub-participant": {
			"role": "participant",
			"agentId": "carlos",
			"runs": ["fd-receipt-py", "fd-receipt-rs", "fd-rumor-py", "fd-rumor-rs"]
		}
	}
}
JSON

OIDC_ISSUER="http://127.0.0.1:${IDP_PORT}"
OIDC_REDIRECT_URI="http://127.0.0.1:${OIDC_PORT}/auth/callback"
HOST=127.0.0.1 PORT="$IDP_PORT" \
	OIDC_CLIENT_ID="anga-e2e" \
	OIDC_CLIENT_SECRET="anga-e2e-secret" \
	OIDC_REDIRECT_URI="$OIDC_REDIRECT_URI" \
	node "$ROOT/apps/web/e2e/fake-idp.mjs" >"$LOG_DIR/idp.log" 2>&1 &
IDP_PID=$!

for _ in $(seq 1 80); do
	if curl -fsS "$OIDC_ISSUER/health" >/dev/null 2>&1; then
		break
	fi
	if ! kill -0 "$IDP_PID" 2>/dev/null; then
		echo "fake IdP exited before becoming ready" >&2
		exit 1
	fi
	sleep 0.25
done
if ! curl -fsS "$OIDC_ISSUER/health" >/dev/null 2>&1; then
	echo "fake IdP did not become ready in time" >&2
	exit 1
fi

(
	cd "$ROOT/apps/web"
	AUTH_MODE=oidc \
		HOST=127.0.0.1 \
		PORT="$OIDC_PORT" \
		OIDC_ISSUER="$OIDC_ISSUER" \
		OIDC_CLIENT_ID="anga-e2e" \
		OIDC_CLIENT_SECRET="anga-e2e-secret" \
		OIDC_REDIRECT_URI="$OIDC_REDIRECT_URI" \
		SESSION_SECRET="anga-e2e-session-secret-at-least-32-characters" \
		ANGA_MEMBERSHIP_FILE="$MEMBERSHIP_FILE" \
		ORIGIN="http://127.0.0.1:${OIDC_PORT}" \
		exec node server.js
) >"$LOG_DIR/web-oidc.log" 2>&1 &
OIDC_WEB_PID=$!

for _ in $(seq 1 80); do
	if curl -fsS "http://127.0.0.1:${OIDC_PORT}/auth/denied" >/dev/null 2>&1; then
		break
	fi
	if ! kill -0 "$OIDC_WEB_PID" 2>/dev/null; then
		echo "OIDC web client exited before becoming ready" >&2
		exit 1
	fi
	sleep 0.25
done
if ! curl -fsS "http://127.0.0.1:${OIDC_PORT}/auth/denied" >/dev/null 2>&1; then
	echo "OIDC web client did not become ready in time" >&2
	exit 1
fi

E2E_BASE_URL="http://127.0.0.1:${OIDC_PORT}" \
	E2E_IDP_ORIGIN="$OIDC_ISSUER" \
	npx playwright test e2e/oidc.spec.ts
