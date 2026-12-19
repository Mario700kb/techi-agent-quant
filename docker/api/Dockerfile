# TECHI Agent Quant api image (Phase 3.2a / M6; ADR-0015 §15, DOCKER_TOPOLOGY, D-48 M0-D5).
#
# Local Docker and CI only: never pushed to a registry in 3.2a.
#   docker build -f docker/api/Dockerfile -t techi-api:local .
#   docker build -f docker/api/Dockerfile --target test -t techi-api:test .   # T-IMG-04
#
# Every base image is an official image pinned by digest (7-day rule checked 2026-11-15):
#   python:3.13-slim-trixie     index 7249d558 pushed 2026-11-24 (Debian 13.8: glibc deb13u5, zlib deb13u1,
#                               openssl 3.5.9): one-time operator exception to the 7-day rule, 2026-11-25
#                               (v03.4.7; BASE_IMAGE_POLICY_EXCEPTION_2026-11-25). Previous: e48f59cd (2026-11-08)
#                               (Python 3.13.18; B-OP-1: replaces slim-bookworm, whose glibc and
#                               SQLite carry Critical won't-fix CVEs; operator-approved 2026-11-15)
#   node:24.22.2-bookworm-slim  pushed 2026-11-05 (build stage only; 24.22.3's fixes do not
#                               apply to a build step that runs no server; not in the runtime)
#   ghcr.io/astral-sh/uv:0.13.7 released 2026-11-03 (matches the CI pin)

ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:7249d5587b78209a006dc4a3b5340678f84ea729239193aa559962cd8c1fce50
ARG NODE_IMAGE=node:24.22.2-bookworm-slim@sha256:01d566e8d94d8c619591d78652babfccd3c6992a3dffa9ed5ab39e11cf6c70e9
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------- dashboard (build stage only)
FROM ${NODE_IMAGE} AS web
WORKDIR /src/dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
# T-IMG-01: `npm ci` fails if package-lock.json drifts; no install scripts run. The npm download cache is a
# BuildKit cache mount (never part of an image): a lockfile change re-downloads only what changed.
RUN --mount=type=cache,target=/root/.npm,id=techi-npm npm ci --ignore-scripts --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# ---------------------------------------------------------------- Python environment
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LOCKED=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_CACHE_DIR=/root/.cache/uv
WORKDIR /app
# Layer 1: third-party dependencies only. Rebuilt only when uv.lock or a member's pyproject.toml changes, so a
# code change does not reinstall the dependency tree. The uv cache is a BuildKit cache mount (not in the image).
COPY pyproject.toml uv.lock ./
COPY packages/maq-api/pyproject.toml packages/maq-api/
COPY packages/maq-brokers/pyproject.toml packages/maq-brokers/
COPY packages/maq-cli/pyproject.toml packages/maq-cli/
COPY packages/maq-core/pyproject.toml packages/maq-core/
COPY packages/maq-engine/pyproject.toml packages/maq-engine/
COPY packages/maq-markets/pyproject.toml packages/maq-markets/
COPY packages/maq-risk/pyproject.toml packages/maq-risk/
COPY services/mt5-gateway/pyproject.toml services/mt5-gateway/
# T-IMG-01: --locked fails if uv.lock drifts from pyproject.toml. Runtime dependencies only.
RUN --mount=type=cache,target=/root/.cache/uv,id=techi-uv \
    uv sync --locked --no-dev --all-packages --extra postgres --no-install-workspace
# Layer 2: the workspace packages themselves (seconds).
COPY packages/ ./packages/
COPY services/ ./services/
RUN --mount=type=cache,target=/root/.cache/uv,id=techi-uv \
    uv sync --locked --no-dev --all-packages --extra postgres --no-editable

# ---------------------------------------------------------------- tests inside the image (T-IMG-04)
FROM build AS test
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN uv sync --locked --all-packages --extra postgres --no-editable
COPY . /app
RUN uv run --no-sync pytest -q -p no:cacheprovider packages/maq-api packages/maq-core packages/maq-markets tests/test_cli_agent.py tests/test_no_live_order_paths.py

# ---------------------------------------------------------------- development (dev/techi-dev only)
# Python + uv only; the source is bind-mounted and the environment lives in a named volume, so code changes
# never rebuild anything (FastAPI --reload). Never used for a release image.
FROM ${PYTHON_IMAGE} AS dev
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv UV_CACHE_DIR=/root/.cache/uv \
    PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# The runtime stage is LAST, so it is the default build target (never the test image).
# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 techi \
 && useradd --system --uid 10001 --gid 10001 --home-dir /var/lib/techi --no-create-home \
      --shell /usr/sbin/nologin techi \
 && install -d -o 10001 -g 10001 -m 0700 /var/lib/techi /var/lib/techi/state
# Debian security fixes that the newest official Python image does not have yet (AQ #18): exact versions from the dated archive, so a
# rebuild gives the same packages; apt checks Debian's signature. Remove this step when a newer pinned base image contains them.
# Every package met the 7-day rule on 2026-12-19 (openssl 2026-12-04, glibc before 2026-12-12); shadow 1:4.17.5 (2026-12-15) does not yet.
ARG DEBIAN_SECURITY_SNAPSHOT=20261212T000000Z
RUN mv /etc/apt/sources.list.d/debian.sources /tmp/debian.sources \
 && echo "deb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/${DEBIAN_SECURITY_SNAPSHOT} trixie-security main" \
      > /etc/apt/sources.list.d/snapshot.list \
 && apt-get -o Acquire::Retries=3 update \
 && DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 install -y --only-upgrade --no-install-recommends \
      libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
      openssl=3.5.10-1~deb13u1 libssl3t64=3.5.10-1~deb13u1 openssl-provider-legacy=3.5.10-1~deb13u1 \
 && rm -rf /etc/apt/sources.list.d/snapshot.list /var/lib/apt/lists/* /var/cache/apt/archives/* /var/log/apt /var/log/dpkg.log \
 && mv /tmp/debian.sources /etc/apt/sources.list.d/debian.sources
# Nothing at run time uses Perl; only Debian's package scripts do, and no package is installed after this line. The package
# is removed, not waived (GOVERNANCE: no waiver for a Critical finding; CVE-2026-151128 / -151129, no Debian fix on 2026-12-17).
RUN dpkg --purge --force-remove-essential --force-depends perl-base \
 && ! command -v perl
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
# Application code the api reads at run time (config schema, legacy agent modules for the
# operator-confirmed analysis path, prompts). No tests, docs, .git, databases or secrets.
COPY --chown=root:root config/ ./config/
COPY --chown=root:root agents/ ./agents/
COPY --chown=root:root data/ ./data/
COPY --chown=root:root deepseek/ ./deepseek/
COPY --chown=root:root execution/ ./execution/
COPY --chown=root:root fusion/ ./fusion/
COPY --chown=root:root orchestrator/ ./orchestrator/
COPY --chown=root:root plugins/ ./plugins/
COPY --chown=root:root risk/ ./risk/
COPY --chown=root:root tools/ ./tools/
COPY --chown=root:root validation/ ./validation/
COPY --from=web --chown=root:root /src/dashboard/dist ./dashboard/dist
# logs/ is the writable state volume (read-only root filesystem, T-IMG-02).
RUN ln -s /var/lib/techi/state/logs /app/logs
# Build metadata last: a new commit or release name changes only the image config, never a filesystem layer,
# so a release reuses every unchanged layer of the previous one.
ARG MAQ_BUILD_COMMIT=unknown
ARG MAQ_BUILD_BRANCH=unknown
ARG MAQ_BUILD_RELEASE=
LABEL org.opencontainers.image.title="techi-api" \
      org.opencontainers.image.description="TECHI Agent Quant dashboard API (execution disabled)" \
      org.opencontainers.image.revision="${MAQ_BUILD_COMMIT}" \
      org.opencontainers.image.version="${MAQ_BUILD_RELEASE}"
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MAQ_HOME=/app \
    MAQ_EVENT_DB=/var/lib/techi/state/logs/events.db \
    MAQ_KILL_SWITCH_FILE=/var/lib/techi/state/kill_switch.json \
    MAQ_BUILD_COMMIT=${MAQ_BUILD_COMMIT} MAQ_BUILD_BRANCH=${MAQ_BUILD_BRANCH} \
    MAQ_BUILD_RELEASE=${MAQ_BUILD_RELEASE} \
    MAQ_API_AUTO_MIGRATE=0 MAQ_API_PORT=8000
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=4 \
  CMD ["python", "-c", "import urllib.request,sys; r=urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8000/api/v1/livez', headers={'Host': '127.0.0.1'}), timeout=4); sys.exit(0 if r.status == 200 else 1)"]
ENTRYPOINT ["maq-api"]
# --behind-proxy refuses to start until an operator has enrolled TOTP, the KEK and the session
# key are file secrets and the allowed hosts / trusted proxy are set (D-42). Bootstrap first.
CMD ["serve", "--host", "0.0.0.0", "--behind-proxy"]
