.PHONY: build local test benchmark backend-check check web-install web-check web-e2e web-container-check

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
