.PHONY: build local test backend-check check web-install web-check web-e2e

build:
	cargo build --locked --manifest-path engines/rust/Cargo.toml
	uv sync --locked --project engines/python

local: build
	uv run --locked --project engines/python engines/python/local.py

test: build
	uv run --locked --project engines/python engines/python/local.py --test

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

check: backend-check web-check
