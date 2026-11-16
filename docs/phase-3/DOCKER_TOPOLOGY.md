# Docker Compose Topology (Phase 3.1B)

- Status: **Architecture accepted (ADR-0014, 2026-11-14).** Written as a design before 3.2a;
  the snippets below are design sketches, not files to copy.
- **Update R5-B10 (2026-11-16), what exists now:** `docker/api/Dockerfile`,
  `docker/backup/Dockerfile`, `compose.yaml` (local/CI, with Caddy) since 3.2a, and the cloud
  overlay `compose.linode.yaml` (R5-B1). The overlay differs from this design in its networks:
  `ingress` (NPM ↔ api, **internal**), `backend` (postgres, internal) and `egress` (api
  outbound) replace `edge`; no service publishes a port because NPM (D-53) runs outside the
  project and joins `ingress`. Backups are sealed on the host (`deploy/bin/techi-backupctl`,
  age) instead of inside the backup container, and the off-site upload is a host step
  (R5-B5). Nothing is deployed.
- Decisions: [D-29, D-30, D-32, D-42](DECISIONS.md#d-26).

---

## 1. Services

### 1.1 Initial set

| Service | Kind | Why it is its own container |
|---|---|---|
| `proxy` | long-running | Only public listener; TLS/ACME; different image, privileges and exposure |
| `api` | long-running | The application: REST API, SPA, auth, Configuration Center, engines (MT5 client, Binance monitor), paper engine, analysis service |
| `postgres` | long-running | Stateful database with its own lifecycle and upgrade procedure |
| `migrate` | one-shot (api image) | Runs `maq-api db upgrade` explicitly before an api release; the api itself runs with `MAQ_API_AUTO_MIGRATE=0` |
| `backup` | one-shot (own image) | Needs Object Storage credentials and the age public key that the api must not have |

**Not created initially, and why:**

- `frontend`: the SPA is static and versioned with the API contract (`dashboard/src/api/types.ts`
  must match the API). Building it into the api image keeps one artifact per release. The
  API already serves it (D-24).
- `worker` / `market-data` / `scheduler`: the API's state is in-process (market monitor
  snapshot, analysis executor, SSE counters, rate-limit buckets). Splitting it now would need
  IPC (Postgres `LISTEN/NOTIFY` or a queue) and a change to every reader of the in-memory
  snapshot. The Binance design already tolerates a restart: WS reconnect plus REST gap
  backfill (BINANCE_INTEGRATION §4–5). Scheduling inside the app stays as today
  (asyncio tasks); host-level schedules (backup) use systemd timers.
- A Redis/queue service: nothing needs it at this scale.
- An alert container: the email alert agent and the pre-snapshot dump timer run as **host**
  systemd units (CLOUD_OPERATIONS §2.3, §5.1). They use the host's Docker CLI, so no
  container ever gets the Docker socket, and the mail key never enters a container.

### 1.2 When to split out `engine` (market-data + paper + schedules)

Split only when one of these is measured or required:
1. A deploy-time gap in Binance data or paper valuation is unacceptable (today: a restart
   costs ≈ 10–30 s, recovered by REST backfill).
2. API request latency suffers from engine work (p95 > 500 ms on dashboard reads).
3. More than one API worker is needed.
Then `engine` takes the monitors and paper valuation, writes to Postgres, and the API reads
from Postgres (and `LISTEN/NOTIFY` for change events). That design is deferred, not rejected.

## 2. Per-service design

> **Cloud edge changed by [D-53](DECISIONS.md#d-53) (2026-11-15):** on the Linode VM the
> `proxy` column below (Caddy) is **not deployed**. The edge is Nginx Proxy Manager
> (`jc21/nginx-proxy-manager`, pinned by version and digest), run outside this Compose project.
> It publishes 80/443, keeps its admin UI on `127.0.0.1:81`, stores its state in the `npm_data`
> and `npm_letsencrypt` volumes, runs as root inside its container (vendor image, never with
> a Docker socket mount), and forwards directly to `api:8000`. The Caddy column stays valid
> for local Docker and the CI `compose-linux` rehearsal.

| | `proxy` | `api` | `postgres` | `migrate` | `backup` |
|---|---|---|---|---|---|
| Responsibility | TLS termination, ACME, HSTS, redirects 80→443, header hygiene, body/time limits, reverse proxy to `api:8000` | everything in §1.1 | authoritative DB | schema upgrade | dump → encrypt → upload → prune |
| Image | `caddy:2.x-alpine` **pinned by digest** | `techi/api:<version>` built in CI (§3) | official `postgres:<major>-bookworm` pinned by digest; supported major validated in CI | same as api | `techi/backup:<version>` (postgres client of the same major + `age` + an S3 client), built in CI |
| Networks | `edge` | `edge`, `backend` | `backend` only (internal) | `backend` | `backend`, `egress` |
| Published ports | **80, 443** (only service with `ports:`) | none | none | none | none |
| Volumes | `caddy_data` (certs), `caddy_config`; Caddyfile mounted read-only | `api_state` → `/var/lib/techi/state` (kill switch, `events.db`, `alerts/outbox.jsonl`); `/opt/techi/allowlist` read-only (admin network, D-44); `tmpfs /tmp` | `pgdata` → `/var/lib/postgresql` (PostgreSQL 18 layout: `PGDATA=/var/lib/postgresql/18/docker`; corrected in 3.2a M6, ADR-0015 §15 / R-13) | none | `tmpfs /work` (dumps never hit the persistent disk) |
| Resource limits (4 GB VM) | `mem_limit: 128m`, `cpus: 0.5`, `pids_limit: 100` | `mem_limit: 1536m`, `cpus: 1.5`, `pids_limit: 256` | `mem_limit: 1024m`, `cpus: 1.0`, `shm_size: 256m` | `mem_limit: 512m` | `mem_limit: 256m`, `cpus: 1.0` |
| Health check | busybox `wget -qO- http://127.0.0.1:8081/caddy-health` against a loopback-only `respond 200` site (Caddy admin API disabled) | `python -c` urllib GET `http://127.0.0.1:8000/api/v1/livez` (no curl in the image) every 15 s, start period 60 s | `pg_isready -U techi -d techi` every 10 s | exit code | exit code + heartbeat ping |
| Restart | `unless-stopped` | `unless-stopped` | `unless-stopped` | `no` | `no` |
| Depends on | `api` (healthy) | `postgres` (healthy) | — | `postgres` (healthy) | `postgres` (healthy) |
| Secrets | none (ACME needs none) | `techi_db_password`, `techi_kek`, `techi_session_key`, `techi_bootstrap` (optional) | `techi_db_password` (`POSTGRES_PASSWORD_FILE`) | `techi_db_password` | `techi_backup_db_password` (read-only role), `techi_s3_credentials` |
| User | caddy image default non-root after binding (needs `cap_add: NET_BIND_SERVICE` only) | UID 10001, non-root | image's `postgres` user | UID 10001 | non-root UID |
| Filesystem | `read_only: true` + data volumes | `read_only: true`, `tmpfs: /tmp` | default (Postgres needs writable run dirs) | `read_only: true` | `read_only: true`, `tmpfs: /work` |
| Capabilities | `cap_drop: [ALL]`, `cap_add: [NET_BIND_SERVICE]` | `cap_drop: [ALL]` | default minus `NET_RAW` | `cap_drop: [ALL]` | `cap_drop: [ALL]` |
| Logging | json-file, `max-size: 10m`, `max-file: 5`; access log JSON with the `Authorization`, `Cookie` and `X-CSRF-Token` fields removed | JSON to stdout (redacted, `MAQ_LOG_FORMAT=json`) | stderr, `log_min_duration_statement=1000`, never `log_statement=all` | stdout | stdout (no secrets) |
| Update / rollback | bump digest; `caddy validate` in CI; previous digest kept | §6 | minor: new digest; major: dump/restore runbook (CLOUD_OPERATIONS §4) | with api | with release |

Common to all services: `security_opt: ["no-new-privileges:true"]`, no `privileged`, no
`network_mode: host`, **no Docker socket mount**, no `/proc`/`/sys` mounts, explicit
`init: true` on `api` and `backup` for signal forwarding and zombie reaping (process-tree
cleanup, CLOUD_AI_RUNTIME §7).

## 3. The api image

Multi-stage build (`docker/api.Dockerfile`):

1. **dashboard stage**: `node:<LTS>-bookworm-slim@sha256:…` → `npm ci` → `npm run build`
   (typecheck + Vite). Output: `dashboard/dist`.
2. **python build stage**: `python:3.13-slim-trixie@sha256:…` (D-49; bookworm's base had
   Critical won't-fix CVEs) + the `uv` binary copied
   from its pinned image → `uv sync --locked --no-dev` with the PostgreSQL driver into
   `/app/.venv`. The root project is `package = false` and the legacy modules (`agents/`,
   `fusion/`, `risk/`, `data/`, `tools/`, …) are imported from the source tree, so the
   build copies the repository source (filtered by `.dockerignore`) and sets
   `PYTHONPATH=/app`, `MAQ_HOME=/app`. **To decide in 3.2:** the exact uv invocation that
   installs the root dependencies plus `maq-api[postgres]` (for example a root extra
   `postgres = ["maq-api[postgres]"]`). The MetaTrader5 marker already excludes Linux.
3. **runtime stage**: same Python base; copy `.venv`, the source and `dashboard/dist`; create
   UID/GID 10001; `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`;
   `ENV MAQ_BUILD_COMMIT=<sha> MAQ_BUILD_BRANCH=<branch>` (build args) so
   `services.runtime` reports the real commit without `.git`; `USER 10001`;
   `CMD ["maq-api", "serve", "--behind-proxy", "--host", "0.0.0.0", "--port", "8000"]`.

`.dockerignore` excludes `.git`, `.venv`, `node_modules`, `logs/`, `reports/`, `.env*`,
caches, `*.db`, `.coverage`, `.hypothesis`, `.claude/`, so no runtime data or secret can be
baked into an image. CI fails the build if the image contains a file matching
`*.db|.env*|*credentials*|auth.json` (T-IMG-03).

Not in the image: Codex/Claude/Gemini CLIs, Node.js runtime, compilers, `curl`, a shell is
present (slim base) but nothing runs through it.

## 4. Networks

```yaml
networks:
  edge:            # proxy <-> api; api egress to Binance/AI APIs via Docker NAT
    driver: bridge
  backend:         # api/migrate/backup <-> postgres
    driver: bridge
    internal: true # no route out, nothing published
  egress:          # backup -> Object Storage only
    driver: bridge
```

- `postgres` is only on `backend` (internal): it has no egress and nothing can reach it from
  the host's public interface.
- The api reaches the Windows gateway over the host's ZeroTier interface (`zt*`, D-54) through
  Docker's outbound NAT. Validation T-NET-03 confirms the route, and T-NET-04 confirms that
  the gateway is not reachable from `proxy` or `postgres`. An iptables `DOCKER-USER` rule
  limits the ZeroTier range to the api's fixed address (see the cloud note below).
- No container gets `extra_hosts` or host networking.
- **Cloud (D-53):** NPM joins the project's `edge` network (Compose names it `<project>_edge`)
  as an external member with a fixed address. That address is `MAQ_API_TRUSTED_PROXIES`.
  Because NPM is then on `edge`, the `DOCKER-USER` rule for the ZeroTier range must name the
  **api's fixed address**, not the whole `edge` subnet. Otherwise NPM could reach the
  Windows gateway, and T-NET-04 would fail.

## 5. Secrets

```yaml
secrets:
  techi_db_password:  { file: /etc/techi/secrets/db_password }
  techi_kek:          { file: /etc/techi/secrets/kek_v1 }
  techi_session_key:  { file: /etc/techi/secrets/session_key }
  techi_backup_db_password: { file: /etc/techi/secrets/backup_db_password }
  techi_s3_credentials:     { file: /etc/techi/secrets/s3_backup.env }
```

- In plain Compose (no Swarm), file secrets are **bind mounts** of the host file into
  `/run/secrets/<name>`. They are not encrypted at rest by Docker. Protection comes from the
  host file permissions (directory `root:root 0700`; file owned by the consuming container's
  UID, mode `0400`) and from mounting each secret only into the services that need it.
  **To verify in 3.2 (T-SEC-C02):** whether the long-syntax `uid`/`gid`/`mode` fields are
  honoured for file secrets outside Swarm. The design does not rely on them.
- The application reads `MAQ_API_DATABASE_URL_FILE`, `MAQ_API_KEK_FILE` and so on
  (new `*_FILE` settings). It never exports these values to `os.environ` or to child
  processes.
- Non-secret configuration lives in `/opt/techi/.env` (git-ignored, mode 0600 anyway):
  domain, allowed hosts, instruments, `MAQ_API_ENABLE_PAID_ANALYSIS` (D-13), image digests.
  `docker compose config` output is never pasted into tickets because it expands variables.

## 6. Release, update and rollback

```
CI (tag vX.Y.Z on techi/development, after review)
  → build api + backup images (reproducible inputs: locked deps, pinned base digests)
  → tests, image scan, SBOM → push to registry (needs approval to configure)
Operator (manual, over SSH, after approval)
  1. backup now           docker compose run --rm backup
  2. pin new digests      edit /opt/techi/.env (API_IMAGE=…@sha256:…)
  3. pull                 docker compose pull api migrate
  4. migrate              docker compose run --rm migrate   (additive migrations only)
  5. restart api          docker compose up -d api          (≈ 10–30 s gap; WS/REST recovery)
  6. verify               /livez, authenticated /health, revision, build commit on /runtime
Rollback
  a. code only            set the previous digest, `up -d api` (old code ignores new
                          nullable columns/tables; DATABASE_DESIGN §5)
  b. code + schema        `docker compose run --rm migrate maq-api db downgrade <rev>
                          --i-have-a-backup`, then the previous digest
  c. data loss / corrupt  restore the last good backup (CLOUD_OPERATIONS §3)
```

The previous three api images stay on the VM (`docker image prune` keeps them by label), so
rollback does not depend on the registry. There is no Watchtower or other auto-updater: they
need the Docker socket and deploy without approval.

## 7. Development use of the same files

`compose.dev.yaml` (override) runs the same images locally on macOS/Windows with Docker
Desktop: Postgres on `127.0.0.1:5432` (loopback only), api on `127.0.0.1:8000`, no proxy
(Vite dev server proxies `/api`), secrets from `./.secrets/` (git-ignored). This is how the
SQLite→PostgreSQL rehearsal (CLOUD_DATABASE_MIGRATION §5) runs without any cloud resource.
