.PHONY: build local test benchmark backend-check check web-install web-check web-e2e web-container-check \
	schema-init experiments experiments-update export import \
	dist-secrets dist-up dist-embeddings dist-embeddings-check dist-down dist-backup dist-restore dist-export dist-import dist-rehearsal \
	dist-rust dist-rust-check desktop-probe screens

build:
	cargo build --locked --manifest-path engines/rust/Cargo.toml
	uv sync --locked --project engines/python

local: build
	uv run --locked --project engines/python engines/python/local.py

test: build
	uv run --locked --project engines/python engines/python/local.py --test

benchmark:
	python3 scripts/benchmark_pairs.py --python-url http://127.0.0.1:8101 --rust-url http://127.0.0.1:8102

backend-check:
	cargo fmt --manifest-path engines/rust/Cargo.toml --check
	cargo clippy --manifest-path engines/rust/Cargo.toml --locked --all-targets -- -D warnings
	cargo test --manifest-path engines/rust/Cargo.toml --locked
	uv run --locked --directory engines/python ruff format --check .
	uv run --locked --directory engines/python ruff check .
	uv run --locked --directory engines/python ty check
	$(MAKE) test

web-install:
	cd apps/web && npm ci --no-audit --no-fund

web-check: web-install
	cd apps/web && npm run check && npm run lint && npm test && npm run build

web-e2e: build web-check
	bash scripts/e2e-web.sh

web-container-check:
	docker compose -f compose.web.yaml config >/dev/null
	docker build -t anga-web:check apps/web
	docker run --rm --entrypoint node anga-web:check -e "import('./src/lib/server/membership-store.js').then(() => console.log('runtime ok'))"
	docker image rm anga-web:check >/dev/null

check: backend-check web-check

# --- Phases 17-18: evaluation and distribution (docs/distribution.md) ---
PY_RUN = uv run --locked --project engines/python
ARCH ?= x86_64

# Initialize ANGA_DB_URL idempotently from database/*.sql (schema.order).
schema-init: build
	ANGA_ROOT=$(CURDIR) $(PY_RUN) anga-python init-db

# Reproducible experiments from empty databases (docs/evaluation.md).
experiments: build
	$(PY_RUN) scripts/experiments.py evaluations/experiments/baseline.json

experiments-update: build
	$(PY_RUN) scripts/experiments.py evaluations/experiments/baseline.json --update

# Portable runs: make export OUT=runs.json [RUN=id]; make import FILE=runs.json
export: build
	ANGA_ROOT=$(CURDIR) $(PY_RUN) anga-python export $(if $(RUN),--run $(RUN),--all) --output $(OUT)

import: build
	ANGA_ROOT=$(CURDIR) $(PY_RUN) anga-python import $(FILE)

# Compose distribution (compose.dist.yaml).
dist-secrets:
	scripts/dist.sh secrets

dist-up:
	scripts/dist.sh up

# Same, plus bge-m3 for semantic runs (downloads 634 MB the first time).
dist-embeddings:
	scripts/dist.sh embeddings

dist-embeddings-check:
	scripts/dist_embeddings_check.sh

dist-down:
	scripts/dist.sh down

dist-backup:
	scripts/dist.sh backup $(DIR)

dist-restore:
	scripts/dist.sh restore $(DIR)

dist-export:
	scripts/dist.sh export $(STORE) $(FILE)

dist-import:
	scripts/dist.sh import $(STORE) $(FILE)

dist-rehearsal:
	scripts/dist_rehearsal.sh $(LOG_DIR)

# Native Rust engine tarball and clean-container install check.
dist-rust:
	scripts/dist_rust.sh $(ARCH)

dist-rust-check: dist-rust
	scripts/dist_rust_check.sh $(ARCH)

# Desktop feasibility probe (needs a running web client at BASE_URL).
desktop-probe: web-install
	cd apps/web && BASE_URL=$(BASE_URL) node scripts/measure-world-frames.mjs
	xvfb-run -a -s "-screen 0 1440x900x24" /usr/bin/python3 prototypes/desktop/webkit_shell.py $(BASE_URL) --probe /dev/stdout

# README screenshots from a throwaway Compose distribution on a random port.
screens: web-install
	scripts/capture_screens.sh
