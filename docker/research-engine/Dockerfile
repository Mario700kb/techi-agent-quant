# TECHI research-engine images (IRE-1, A3 Integrated Research Engine; development line).
#
# Two images from one Dockerfile; the LAST stage (`sandbox`) is the default target, so a build without --target is
# the execution sandbox exactly as before:
#
#   SANDBOX (default target; no database driver; pinned by image ID in the host launcher config, never changes
#   because of a worker release):
#     docker buildx build -f docker/research-engine/Dockerfile --build-arg MAQ_BUILD_COMMIT=<commit> \
#       -t techi-research-engine:<label> .
#
#   WORKER (control plane; PostgreSQL driver; carries its own control-plane code at /opt/research-worker, P0-01):
#     docker buildx build -f docker/research-engine/Dockerfile --target worker \
#       --build-arg UV_EXTRAS="--extra postgres" --build-arg MAQ_BUILD_COMMIT=<commit> \
#       --build-arg TECHI_WORKER_CODE_SHA256=$(sha256sum deploy/research-worker/research_worker.py | cut -d' ' -f1) \
#       -t techi-research-worker:<label> .
#   (macOS: `shasum -a 256` instead of `sha256sum`.) The build fails when the build arg does not match the file it
#   copied, so the label org.techi.worker-code.sha256 always names the code in the image. The worker code is deployed
#   ONLY by a new worker image, never by copying files to the host (deploy/research-worker/README.md).
#
# The sandbox runs ONE research job per container: `python -m research_engine.runner` reads read-only inputs and
# writes one result file. Started by research_engine/broker.py with --network none, --read-only, --cap-drop ALL,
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
# As in docker/api/Dockerfile: nothing at run time uses Perl, so the package is removed, not waived (CVE-2026-151128 / -151129, no Debian
# fix). glibc stays as pinned by the base image: another libm could change a result of the engine.
RUN dpkg --purge --force-remove-essential --force-depends perl-base \
 && ! command -v perl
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

# P0-01: the worker (control plane) image. The control-plane code is part of the image (root-owned, read-only to
# uid 10001), so the running worker always matches the image it was started from; compose binds no host code over it.
FROM runtime AS worker
ARG TECHI_WORKER_CODE_SHA256=unknown
ARG MAQ_BUILD_COMMIT=unknown
USER root
COPY --chown=root:root --chmod=0644 \
    deploy/research-worker/research_worker.py \
    deploy/research-worker/limits.json \
    deploy/research-worker/stage_inputs.py \
    deploy/research-worker/merge_histdata.py \
    deploy/research-worker/healthcheck.py \
    /opt/research-worker/
RUN chown root:root /opt/research-worker && chmod 0755 /opt/research-worker \
 && echo "${TECHI_WORKER_CODE_SHA256}  /opt/research-worker/research_worker.py" | sha256sum --check --strict -
LABEL org.opencontainers.image.title="techi-research-worker" \
      org.opencontainers.image.description="TECHI research worker: control plane with its own code at /opt/research-worker" \
      org.opencontainers.image.revision="${MAQ_BUILD_COMMIT}" \
      org.techi.worker-code.sha256="${TECHI_WORKER_CODE_SHA256}"
USER 10001:10001
ENTRYPOINT ["python", "/opt/research-worker/research_worker.py"]

# The default target: the execution sandbox, identical to the `runtime` stage (no added instruction). Keep it LAST.
FROM runtime AS sandbox
