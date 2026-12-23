# Angá Python engine (distribution image). Build context: repository root.
# Base images are pinned by digest; see docs/distribution.md to refresh them.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/anga/venv
WORKDIR /src/engines/python
COPY engines/python/pyproject.toml engines/python/uv.lock engines/python/README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY engines/python/src ./src
RUN uv sync --locked --no-dev --no-editable

FROM python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
RUN useradd --system --uid 10001 --user-group --home-dir /opt/anga --no-create-home \
        --shell /usr/sbin/nologin anga
COPY --from=build /opt/anga/venv /opt/anga/venv
COPY LICENSE /opt/anga/LICENSE
COPY database /opt/anga/database
COPY packages/scenarios /opt/anga/packages/scenarios
COPY deploy/docker/entrypoint.sh /usr/local/bin/anga-entrypoint
COPY deploy/docker/healthcheck.sh /usr/local/bin/anga-healthcheck
ENV PATH=/opt/anga/venv/bin:$PATH \
    ANGA_ROOT=/opt/anga \
    ANGA_HOST=0.0.0.0 \
    ANGA_PORT=8101
USER 10001:10001
EXPOSE 8101
HEALTHCHECK --interval=5s --timeout=3s --start-period=20s --retries=12 CMD ["anga-healthcheck"]
ENTRYPOINT ["anga-entrypoint"]
CMD ["anga-python"]
