# syntax=docker/dockerfile:1.7
# The control plane: the API, the reaper, the publisher. No agent runtime, Docker
# socket or build-time credential. The host source it carries is never imported
# (import-boundary tests), and the archive below is for automatic Server setup.

# Only this credential-free archive reaches the runtime filesystem.
FROM python:3.12.16-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS host-release
ARG SOURCE_COMMIT=unknown
COPY deploy/release/build_host_bundle.py /builder/build_host_bundle.py
RUN --mount=type=bind,source=.,target=/source,ro \
    python /builder/build_host_bundle.py --root /source --source-commit "${SOURCE_COMMIT}" \
    --output /compute-host-release --allow-unknown

FROM python:3.12.16-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS base

# asyncpg and cryptography compile where they have no wheel; git publishes;
# pg_dump makes Admin's backup download, of any server up to its own major
# version.
ARG DEBIAN_MIRROR=http://deb.debian.org
RUN sed -i "s|http://deb.debian.org|${DEBIAN_MIRROR%/}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update \
    && apt-get install -y --no-install-recommends \
        git \
        openssh-client \
        postgresql-client \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1

# Every start imports the app: the API, both relays, migrate and keys. With no
# bytecode in the image each one compiles its imports again. uv compiles what it
# installs; this compiles the standard library, which the base image ships as
# source. Checked against source hashes, so a rewritten build timestamp does not
# invalidate them.
RUN python -m compileall -q -j 0 --invalidation-mode checked-hash \
        -x '/(site-packages|idlelib|tkinter|turtledemo|lib2to3|pydoc_data|ensurepip)/' \
        "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')"

WORKDIR /app

ARG PIP_DEFAULT_TIMEOUT=120
ARG UV_HTTP_TIMEOUT=120
ARG UV_VERSION=0.9.7
RUN pip install --no-cache-dir "uv==${UV_VERSION}"
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH"

COPY apps/backend/cloud_agent/ apps/backend/cloud_agent/
COPY apps/backend/cloud_agent_shared/ apps/backend/cloud_agent_shared/
COPY apps/backend/cloud_agent_host/ apps/backend/cloud_agent_host/

# Alembic owns the schema; nothing creates a table at startup.
COPY apps/backend/migrations/ apps/backend/migrations/
COPY --from=host-release /compute-host-release/ /app/compute-host-release/

# /app stays root's: the service writes nothing there, and a recursive chown would
# copy the whole virtualenv into this layer, which every commit rebuilds. The
# chmod is for a checkout made under a restrictive umask; Alembic reads
# pyproject.toml.
RUN uv sync --frozen --no-dev --no-editable \
    && chmod -R a+rX apps compute-host-release pyproject.toml \
    && useradd --create-home --uid 10001 cloudagent \
    && install -d -m 0750 -o cloudagent -g cloudagent /var/lib/cloud-agent/pgadmin-bootstrap

# Never root: this process holds a git credential and a database.
# A resolver compares these labels with the release manifest, so a build matrix
# that swaps two digests is caught. A build by hand says `unknown`, which it
# refuses.
ARG SOURCE_COMMIT=unknown
LABEL org.opencontainers.image.source="https://github.com/HarvardMadSys/cloud-agent" \
      org.opencontainers.image.revision="${SOURCE_COMMIT}" \
      io.hybridinference.artifact.role="control"

USER cloudagent

EXPOSE 8000

# `--no-proxy-headers`: uvicorn would otherwise believe `X-Forwarded-For` from a
# loopback peer. Only `AGENT_TRUST_PROXY_HEADERS` decides that, or a caller
# could pick the address the sign-in limits and the audit trail record.
# The access log stays on: it is the only record of requests from hosts and the
# web app's server. The keep-alive timeout stays at 5 s, above the edge's
# keepalive_timeout, so the edge always closes an idle connection first.
# Metrics are on port 9464, kept out of EXPOSE so `docker run -P` does not
# publish them.
# A service that stops cuts the requests still open after ten seconds. Without a
# limit it would wait for every event stream, which ends only when its browser
# tab closes, and be killed before it finished the token refreshes in flight.
CMD ["uvicorn", "cloud_agent.app:create_control_plane_app", "--factory", "--no-proxy-headers", \
     "--timeout-graceful-shutdown", "10", "--host", "0.0.0.0", "--port", "8000"]
