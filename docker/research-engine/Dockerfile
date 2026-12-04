# TECHI research-engine image (IRE-1, A3 Integrated Research Engine; development line).
#
#   docker buildx build -f docker/research-engine/Dockerfile -t techi-research-engine:dev .
#
# Runs ONE research job per container: `python -m research_engine.runner` reads read-only inputs and writes one
# result file. Started by research_engine/broker.py with --network none, --read-only, --cap-drop ALL,
# no-new-privileges, CPU / memory / pids limits and a non-root user. It holds no broker path, no DEMO key, no MT5
# password and no database credential. Same pinned bases as the API image.

ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
# OD-09 (2026-12-04): the production worker (control plane) image adds the PostgreSQL driver with
# --build-arg UV_EXTRAS="--extra postgres"; the execution sandbox image is built without it (no database at all)
ARG UV_EXTRAS=""
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LOCKED=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_CACHE_DIR=/root/.cache/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/maq-api/pyproject.toml packages/maq-api/
COPY packages/maq-brokers/pyproject.toml packages/maq-brokers/
COPY packages/maq-cli/pyproject.toml packages/maq-cli/
COPY packages/maq-core/pyproject.toml packages/maq-core/
COPY packages/maq-engine/pyproject.toml packages/maq-engine/
COPY packages/maq-markets/pyproject.toml packages/maq-markets/
COPY packages/maq-risk/pyproject.toml packages/maq-risk/
COPY services/mt5-gateway/pyproject.toml services/mt5-gateway/
RUN --mount=type=cache,target=/root/.cache/uv,id=techi-uv \
    uv sync --locked --no-dev --all-packages ${UV_EXTRAS} --no-install-workspace
COPY packages/ ./packages/
COPY services/ ./services/
RUN --mount=type=cache,target=/root/.cache/uv,id=techi-uv \
    uv sync --locked --no-dev --all-packages ${UV_EXTRAS} --no-editable

FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 techi \
 && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin techi
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
# the engine, its runner and the broker's shared helpers; no tests, data, secrets or configuration
COPY --chown=root:root research_engine/ ./research_engine/
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONHASHSEED=0
ARG MAQ_BUILD_COMMIT=unknown
LABEL org.opencontainers.image.title="techi-research-engine" \
      org.opencontainers.image.description="TECHI research engine: one typed job per container, network none" \
      org.opencontainers.image.revision="${MAQ_BUILD_COMMIT}"
USER 10001:10001
ENTRYPOINT ["python", "-m", "research_engine.runner"]
