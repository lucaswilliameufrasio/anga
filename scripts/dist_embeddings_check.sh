#!/usr/bin/env bash
# Check the optional bge-m3 profile on a throwaway Compose project: isolation,
# retrieval quality through the web port on both engines, the longest memory
# text, and what happens when the model server is off. The model file is kept
# in ANGA_MODELS_DIR; everything else is removed on exit.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/anga-embeddings.XXXXXX")"
export ANGA_DIST_PROJECT="anga-embeddings-$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
export ANGA_DB_PASSWORD_FILE="$WORK/secrets/db_password"
export ANGA_WEB_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')"
export ANGA_MODELS_DIR="${ANGA_MODELS_DIR:-$ROOT/deploy/compose/models}"
export COMPOSE_DISABLE_ENV_FILE=1
DIST="$ROOT/scripts/dist.sh"
BASE="http://127.0.0.1:$ANGA_WEB_PORT/api/engine"
compose() { docker compose -f "$ROOT/compose.dist.yaml" --profile embeddings "$@"; }
cleanup() {
    compose down -v --remove-orphans >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap cleanup EXIT
# create ENGINE RUN MODEL|lexical -> HTTP status
create() {
    python3 - "$BASE/$1" "$2" "$3" <<'PY'
import json, sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen
base, run, model = sys.argv[1:]
body = {"version": 1, "run_id": run, "scenario": "forgotten-debt", "branch": "receipt"}
if model != "lexical":
    body["embedding"] = {"provider": "openai-compatible", "model": model, "dimension": 1024}
def post(path, payload):
    request = Request(base + path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=60) as response:
            return response.status
    except HTTPError as error:
        return error.code
created = post("/runs", body)
advanced = post(f"/runs/{run}/advance", {"version": 1, "run_id": run, "until_tick": 10})
print(created, advanced)
PY
}
expect() {
    echo "$1: $2"
    [ "$2" = "$3" ] || { echo "expected $3" >&2; exit 1; }
}

for attempt in 1 2 3; do
    if "$DIST" secrets >/dev/null && "$DIST" embeddings >"$WORK/up.log" 2>&1; then break; fi
    # Known transient rootless port race: retry from scratch.
    compose down -v >/dev/null 2>&1 || true
    [ "$attempt" -lt 3 ] || { cat "$WORK/up.log"; exit 1; }
done

expect "embeddings uid" "$(compose exec -T embeddings id -u)" 10001
expect "published ports" "$(docker ps --filter "label=com.docker.compose.project=$ANGA_DIST_PROJECT" --format '{{.Ports}}' | grep -c -- '->')" 1
if compose exec -T embeddings curl -sS --max-time 5 -o /dev/null https://huggingface.co 2>/dev/null; then
    echo "the model server can reach the internet" >&2
    exit 1
fi
echo "embeddings has no egress"

for engine in python rust; do
    python3 "$ROOT/retrieval-eval/evaluate.py" --url "$BASE/$engine" \
        --provider openai-compatible --model bge-m3 --dimension 1024 \
        --prefix check --queries "$ROOT/retrieval-eval/bilingual.json" >"$WORK/$engine.json"
done
cmp "$WORK/python.json" "$WORK/rust.json"
python3 - "$WORK/python.json" <<'PY'
import json, sys
models = json.load(open(sys.argv[1]))["models"]
scores = {name: value["recall_at_3"] for name, value in models.items()}
print("recall@3, equal in both engines:", scores)
assert scores["openai-compatible:bge-m3:1024"] >= 0.9, "bge-m3 recall dropped"
PY

# A Portuguese memory of the maximum length (10,000 characters) must fit.
compose exec -T python python - <<'PY'
import json
from urllib.request import Request, urlopen
text = ("O barco de Cauã voltou do mar com pouca pesca. " * 220)[:10_000]
assert len(text) == 10_000
body = json.dumps({"model": "bge-m3", "input": [text] * 2}).encode()
request = Request("http://embeddings:8080/v1/embeddings", body, {"Content-Type": "application/json"})
with urlopen(request, timeout=120) as response:
    data = json.load(response)
assert [len(item["embedding"]) for item in data["data"]] == [1024, 1024]
print("10,000-character memory accepted, tokens per text:", data["usage"]["prompt_tokens"] // 2)
PY
docker stats --no-stream --format 'embeddings memory: {{.MemUsage}}' "$(compose ps -q embeddings)"

lab_option() { curl -fsS "http://127.0.0.1:$ANGA_WEB_PORT/api/embeddings"; }
expect "Lab option with the server" "$(lab_option)" '{"available":true}'
for engine in python rust; do
    expect "$engine semantic run (create, advance)" "$(create "$engine" on bge-m3)" "200 200"
done
compose stop embeddings >/dev/null
expect "Lab option without the server" "$(lab_option)" '{"available":false}'
for engine in python rust; do
    expect "$engine default run without the server" "$(create "$engine" lexical lexical)" "200 200"
    expect "$engine semantic run without the server" "$(create "$engine" off bge-m3)" "200 502"
done
"$DIST" down >/dev/null 2>&1
expect "containers left by down" "$(docker ps -aq --filter "label=com.docker.compose.project=$ANGA_DIST_PROJECT" | wc -l)" 0
echo "embeddings check PASSED"
