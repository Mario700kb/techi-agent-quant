# Local Docker foundation — runbook (Phase 3.2a / M6)

Audience: the operator or a developer on their own machine. **Local only:** nothing is pushed.
*(Update R5-B10, 2026-11-16: the Linode VM exists (D-53) but runs no TECHI component. The cloud
configuration is `compose.yaml` + `compose.linode.yaml` without Caddy; see
[deploy/README.md](../../deploy/README.md). This runbook stays the local/CI one.)* Design: [ADR-0015](../adr/0015-local-security-foundation.md) §15,
[DOCKER_TOPOLOGY](../phase-3/DOCKER_TOPOLOGY.md).

> **BLOCKED for real use until PostgreSQL 18.7 is verified (M0-D4 / D-48).**
> `compose.yaml` has no default database image: `TECHI_POSTGRES_IMAGE` must be set to the
> verified `postgres:18.7-bookworm@sha256:…` digest (eligible under the 7-day rule on or after
> 2026-11-19). PostgreSQL 18.6 is allowed **only** in throw-away CI/test stacks.
>
> **Container scan gate: passes locally (B-OP-1 resolved, D-49).** The api image is built on
> `python:3.13-slim-trixie@sha256:e48f59cd…` (Grype: 0 Critical, no waivers; 19 High CVEs
> reviewed in the implementation report §12). The bookworm base it replaced had 3 Critical
> won't-fix CVEs. The GitHub Security workflow has not run yet (B-CI-1).

## 1. Services

| Service | Image | Network | Ports | Notes |
|---|---|---|---|---|
| `proxy` | `caddy:2.11.8-alpine@sha256:f6228111…` | `edge` (172.30.0.2) | `127.0.0.1:8443` only | `tls internal`; replaces forwarding headers; 1 MB body limit; non-root 10002 |
| `api` | `techi-api:local` (built here) | `edge`, `backend` | none | UID 10001, read-only root, `--behind-proxy` |
| `migrate` | same image | `backend` | none | `maq-api db upgrade`, DB password only |
| `postgres` | `${TECHI_POSTGRES_IMAGE}` (required) | `backend` (internal, no egress) | none | volume at `/var/lib/postgresql` (PG 18 layout) |
| `backup` | built from `${TECHI_POSTGRES_IMAGE}` | `backend` | none | profile `backup`; custom-format dump + SHA-256; runs as UID 10001 (reads `techi_db_password`) |

## 2. Secrets (files, never environment values)

Create them **outside the repository** (synthetic for a local test):

```bash
export TECHI_SECRETS_DIR=$HOME/.techi-local/secrets
install -d -m 0700 "$TECHI_SECRETS_DIR"
python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(24))" > "$TECHI_SECRETS_DIR/techi_db_password"
python3 -c "import secrets,sys; sys.stdout.write(secrets.token_urlsafe(48))" > "$TECHI_SECRETS_DIR/techi_session_key"
head -c 32 /dev/urandom > "$TECHI_SECRETS_DIR/techi_kek_v1"
cp "$TECHI_SECRETS_DIR/techi_db_password" "$TECHI_SECRETS_DIR/techi_db_password_pg"
chmod 0400 "$TECHI_SECRETS_DIR"/*
# Linux: api/migrate/backup read as UID 10001; the postgres entrypoint reads its copy as UID 999
sudo chown 10001:10001 "$TECHI_SECRETS_DIR"/techi_kek_v1 "$TECHI_SECRETS_DIR"/techi_session_key \
  "$TECHI_SECRETS_DIR"/techi_db_password
sudo chown 999:999 "$TECHI_SECRETS_DIR/techi_db_password_pg"
# The backup service runs as 10001 (compose.yaml `user:`), so its output directory must be too:
export TECHI_BACKUP_DIR=$HOME/.techi-local/backups
install -d -m 0700 "$TECHI_BACKUP_DIR" && sudo chown 10001:10001 "$TECHI_BACKUP_DIR"
```

Before review R3 the `backup` service ran as the postgres image's own user (UID 999), so on
native Linux it could not read the 10001-owned `techi_db_password`. macOS hid this, as with
F-5. It now runs as `10001:10001`, and `tests/test_ci_security.py::TestComposeHardening` checks
that every service mounting a 10001-owned secret runs as 10001. Verified on macOS Docker
Desktop (PG 18.6 throw-away stack, 2026-11-15): dump and SHA-256 written. **Native Linux
confirmation is still open** (first Linux `docker compose --profile backup run backup`); it is
automated in the CI job `compose-linux` and closes with that job's first green run.

The postgres entrypoint drops to UID 999 *before* it reads `POSTGRES_PASSWORD_FILE`, hence the
second file. Docker Desktop on macOS ignores host ownership for bind mounts (the 3.2a local run
worked with one file); the authoritative check is T-SEC-C02 on Linux CI
(`tools/ci/compose-secret-check.sh`).
Back up the KEK with `maq-api secrets export-recovery` before storing anything (credential-store.md).

## 3. Bootstrap ("dark until authenticated")

```bash
export TECHI_POSTGRES_IMAGE=postgres:18.7-bookworm@sha256:<verified digest>
docker compose build
docker compose up -d postgres migrate                       # migrate exits 0 at the head revision
docker compose run --rm -T --no-deps api admin create --username <name>   # password prompted
docker compose up -d                                        # api (--behind-proxy) + proxy
```

`api` refuses to start until an admin exists (enrolled, or inside its 24 h enrolment window),
the KEK and session key are file secrets, and the allowed hosts, public origin and trusted proxy
are set (D-42). Then open <https://localhost:8443>, accept the local CA warning, sign in and
enrol TOTP. Enrolment is accepted only from the edge gateway (the host), `MAQ_API_ADMIN_NETWORKS`.

## 4. Checks performed in the 3.2a throw-away run (2026-11-15, PG 18.6, synthetic)

Unknown SNI/Host refused at TLS; `/health` 401 without a session; docs 404; non-GET without
Origin 403; full enrolment + TOTP sign-in through Caddy; cookie
`__Host-techi_session; HttpOnly; Secure; SameSite=Strict; Path=/`; non-GET without CSRF 403;
body > 1 MB → 413; forged `X-Forwarded-For: 1.2.3.4` replaced by the real client address
(T-PROXY-02); no secret value in any `Config.Env` or the api's `/proc/1/environ` (T-SEC-C01);
the proxy has no secret mounted; postgres has no route out (T-CMP-02); only the proxy publishes a
port, on 127.0.0.1 (T-CMP-01); the api restarts after a process crash and is healthy within 6 s
(T-CMP-03); `migrate` exits 0 and the api refuses an older schema with `MAQ_API_AUTO_MIGRATE=0`
(T-CMP-04, unit test); the backup profile writes a verified dump. Docker 29.6.2, Compose 5.3.1
(Docker Desktop, macOS arm64). Repeated on the trixie api image the same day, with the same
results (process restart healthy in 7 s); see the implementation report §12.3.

## 4a. Backup, restore drill and audit anchor (A-1, D-52)

```bash
docker compose --profile backup run --rm backup      # dump + .sha256 + .anchor in TECHI_BACKUP_DIR
docker compose --profile backup run --rm -e TECHI_RESTORE_DB=techi_restore restore techi-<stamp>.dump
docker compose run --rm -T --no-deps \
  -e MAQ_API_DATABASE_URL=postgresql+psycopg://techi@postgres:5432/techi_restore \
  migrate audit verify-config --anchor "$(cat "$TECHI_BACKUP_DIR"/techi-<stamp>.anchor)"
```

- `techi-<stamp>.anchor` is `<id> <hash>` of the newest `config_audit_events` row, read before
  the dump. Since migration 0004a the database refuses UPDATE, DELETE and TRUNCATE on that
  table. The owner role can still drop the triggers, so **keep a copy of the anchor away from
  the database host** (3.2b: with the encrypted off-site backup). A rewritten or cut-off chain
  then fails `verify-config --anchor` (exit 1).
- `restore` checks the SHA-256, refuses the live name `techi`, and creates the target itself.
  If the target already exists it stops: drop it (`DROP DATABASE techi_restore`) and run again.
  Never empty a half-restored database by hand.
- `maq-api audit head` prints the current anchor at any time (read-only).
- The whole sequence, with tamper checks, runs on native Linux in CI
  (`tools/ci/compose-rehearsal.sh`, job `compose-linux`). On 2026-11-15 it passed on macOS Docker
  Desktop with PostgreSQL 18.6 (synthetic data, Linux ownership not exercised there).

## 5. Teardown

```bash
docker compose --profile backup down -v     # -v deletes the pgdata and api_state volumes
```

## 6. Development override

`docker compose -f compose.yaml -f compose.dev.yaml up -d` only adds `MAQ_API_ENV=development`
(exception class in 500 bodies). Authentication, TOTP, Host/Origin checks and file secrets are
identical.
