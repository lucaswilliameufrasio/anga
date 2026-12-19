.PHONY: build local test check

build:
	cargo build --locked --manifest-path engines/rust/Cargo.toml
	uv sync --locked --project engines/python

local: build
	uv run --locked --project engines/python engines/python/local.py

test: build
	uv run --locked --project engines/python engines/python/local.py --test

check:
	cargo fmt --manifest-path engines/rust/Cargo.toml --check
	cargo clippy --manifest-path engines/rust/Cargo.toml --locked --all-targets -- -D warnings
	cargo test --manifest-path engines/rust/Cargo.toml --locked
	uv run --locked --directory engines/python ruff format --check .
	uv run --locked --directory engines/python ruff check .
	uv run --locked --directory engines/python ty check
	$(MAKE) test
