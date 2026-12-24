# Angá Rust engine (distribution image). Build context: repository root.
# Base images are pinned by digest; see docs/distribution.md to refresh them.
FROM rust:1.100.1-slim-trixie@sha256:bdf548b9314415469f081d13981d641e7720fb716ca288af2006993cdf8fd819 AS build
WORKDIR /src
COPY engines/rust/Cargo.toml engines/rust/Cargo.lock ./
COPY engines/rust/src ./src
RUN cargo build --release --locked

FROM debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
# CA roots are only needed for live model providers over HTTPS.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --user-group --home-dir /opt/anga --no-create-home \
        --shell /usr/sbin/nologin anga
COPY --from=build /src/target/release/anga-rust /opt/anga/bin/anga-rust
COPY LICENSE /opt/anga/LICENSE
COPY database /opt/anga/database
COPY packages/scenarios /opt/anga/packages/scenarios
COPY deploy/docker/entrypoint.sh /usr/local/bin/anga-entrypoint
COPY deploy/docker/healthcheck.sh /usr/local/bin/anga-healthcheck
ENV PATH=/opt/anga/bin:$PATH \
    ANGA_ROOT=/opt/anga \
    ANGA_HOST=0.0.0.0 \
    ANGA_PORT=8102
USER 10001:10001
EXPOSE 8102
HEALTHCHECK --interval=5s --timeout=3s --start-period=20s --retries=12 CMD ["anga-healthcheck"]
ENTRYPOINT ["anga-entrypoint"]
CMD ["anga-rust"]
