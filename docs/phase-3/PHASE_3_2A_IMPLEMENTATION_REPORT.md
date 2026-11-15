# Phase 3.2a — Implementation report (M1–M8)

- Date: 2026-11-15 (one local session). Repository `Mario700kb/techi-agent-quant`, branch
  `techi/development`, baseline `dbbe6efe7f90b692ab6a651c6199f8fb14b630fb`.
- **Authorization:** the operator authorized M1–M8 for **local** implementation and decided
  M0-D2 … M0-D7 in this session (recorded as [D-48](DECISIONS.md#d-48)). ADR-0015 stays
  **Proposed** (M0-D8).
- **Update 2026-11-15 (B-OP-1 remediation, D-49):** the operator authorised a narrowly scoped
  switch of the api Python base to `python:3.13-slim-trixie`. The Grype gate now passes locally.
  Evidence is in §12; the rows below that mention B-OP-1 have been updated.
- **Not done, by rule:** no commit, push, merge or PR; no Linode or cloud resource; no change to
  the Windows MT5 gateway (`services/mt5-gateway` untouched); no broker write
  (`BROKER_WRITES_LOCKED: Final = True` unchanged); no paid AI inference; no real secret; no
  GitHub setting changed; no real data touched (synthetic data only).
- Everything below was run on macOS arm64 (Docker Desktop 29.6.2, Compose 5.3.1, Python 3.13,
  Node 26). **Nothing was run on Windows, on Linux CI or on GitHub Actions.**

---

## 1. Milestones

| M | Scope | Result | Evidence |
|---|---|---|---|
| M1 | CI security gates | **PASS (local)**; CI run **not executed** (no push) | `.github/workflows/security.yml` (policy, gitleaks binary v8.30.1 SHA-256, isolated hash-pinned pip-audit 2.10.1, npm audit, PostgreSQL 18.6 service, image build + Grype v0.121.2 binary with `GRYPE_DB_REQUIRE_UPDATE_CHECK=true`, T-SEC-C02); ruff `S` enabled; uv pinned 0.13.7 in CI; `tools/ci/*`; 28 tests in `tests/test_ci_security.py` |
| M2 | Safe CLI runner (B7) | **PASS on POSIX; Windows UNVERIFIED** | `maq_core.process` (resolve, templates, environment, runner, winjob); `agents/cli_agent.py` and the API probes use it; 58 runner tests (6 Windows-only skipped here) |
| M3 | Exposure hardening (B3 Host/Origin, B4, B5, B6) | **PASS (local)** | `web_security.py`, `secret_files.py`, settings, `serve_refusals`, docs gated, `/livez`, permission classification; `test_web_security.py` |
| M4 | Credential-store crypto core | **PASS (local)** | `maq_api.security.{kek,envelope,recovery,secrets_cli}`; T-KEK-01/02/04/05; `test_credential_store.py` (47) |
| M5 | Operator auth + migration 0004 (B1, B2, CSRF) | **PASS (local)**; R2 recorded in §3 | `security.{auth,totp,passwords,ratelimit,audit,rotation,admin_cli}`, `routes/auth.py`, global `authorize`; dashboard sign-in/TOTP/enrolment; `test_auth.py` (48), 8 dashboard auth tests; T-KEK-03 |
| M6 | Local Docker foundation | **CONDITIONAL**: built and integration-tested; image scan gate **passes locally** on the trixie base (B-OP-1 resolved, D-49; not yet run in CI); Compose **BLOCKED** for real use until PostgreSQL 18.7 (D-48) | `docker/api/Dockerfile`, `docker/backup/`, `compose.yaml`, `compose.dev.yaml`, `docker/caddy/Caddyfile`, `.dockerignore`, `tools/ci/check_image.py` (0 violations); throw-away stack checks (§4.3) |
| M7 | SQLite → PostgreSQL copy tooling | **PASS (synthetic)**; real-data rehearsal **prepared, not executed** | `maq_api.db.copy`, `maq-api db copy`; `test_db_copy.py` (13, SQLite + PostgreSQL 18.6 targets); [rehearsal procedure](../operations/migration-rehearsal.md) |
| M8 | Final engineering review | **DONE** (§3); verdict §11 | this report |

## 2. Decisions applied (D-48)

| ID | Applied as |
|---|---|
| M0-D2 | `tools/ci/pip-audit/requirements.txt`: pip-audit 2.10.1 + 28 transitive pins, all hash-pinned, resolved with `--exclude-newer 2026-11-08`; not in `uv.lock` (test asserts it) |
| M0-D3 | Grype v0.121.2 release binary, SHA-256 `9c8965ce…8f12` (linux_amd64; cross-checked against `checksums.txt` and the GitHub asset digest); DB update check fails closed; `--fail-on critical`; waivers validated with ≤ 90-day expiry (none exist) |
| M0-D4 | PostgreSQL 18.6 (`sha256:f1ea2a1a…294c5`) only in the CI service and throw-away local test containers; `compose.yaml` has **no** default database image |
| M0-D5 | api Python base **superseded by D-49**: now `python:3.13-slim-trixie@e48f59cd…` (§12); originally `python:3.13-slim-bookworm@a5a7017e…` (pushed 11-05), `node:24.22.2-bookworm-slim@01d566e8…` (11-05, build stage only), `ghcr.io/astral-sh/uv:0.13.7@96f40d39…` (released 11-03), `caddy:2.11.8-alpine@f6228111…` (11-05). Registry digests match the Docker Hub API. The newer Node 24.22.3 / Caddy 2.11.9 images fail the 7-day rule; their fixes were reviewed and do not apply (build-only Node; Caddy fixes are FastCGI, mTLS `client_auth`, go-jose/ACME — none used locally). Re-check on/after 2026-11-20 |
| M0-D6 | Migration 0004 `operator_auth`: operators → operator_sessions → operator_recovery_codes → credentials → config_audit_events; no `operators → credentials` FK; planning docs amended (DATABASE_DESIGN §2, CLOUD_DATABASE_MIGRATION §3, roadmap row, DOCKER_TOPOLOGY volume path) |
| M0-D7 | No exception was used. The 7-day rule chose the older Node/Caddy images; the failing Grype gate was **not** waived |
| Deps | `cryptography 50.0.2`, `argon2-cffi 25.1.0`, `argon2-cffi-bindings 26.1.0` (constraint until 2026-11-20), `cffi 2.1.1`, `pycparser 3.12` — exactly the M0-reviewed versions; nothing else changed in `uv.lock`; `requirements.txt` regenerated with the hook's command |

## 3. Review and bug-fix log

Reviews: after each milestone (targeted tests, ruff, mypy, self-review); **R2 (security review of
M2–M5)** after M5; **M8** over all changed components against the brief's list. Selected
mutation checks confirmed the tests bite: disabling CSRF, removing TOTP replay protection and
dropping the last copy batch each made tests fail.

| # | Found in | Severity | Defect | Fix / test |
|---|---|---|---|---|
| F-1 | baseline (M3 review) | **High** | uvicorn's default `proxy_headers=True` trusted `X-Forwarded-*` from 127.0.0.1/::1 (`FORWARDED_ALLOW_IPS` default), so any local peer could spoof client IP/scheme | `serve` passes `proxy_headers=False`; the app applies `ProxyHeadersMiddleware` only for the exact `MAQ_API_TRUSTED_PROXIES` (T-PROXY-01 tests) |
| F-2 | M5 | **Critical if shipped** | with nested routers `scope["route"].path` is relative to the router prefix, so the auth gate could not classify routes | full templates resolved via a `(method, endpoint)` map; anything unresolvable under `/api/` is refused (fail closed); full route sweep test |
| F-3 | M6 stack run | **High** | `--behind-proxy` readiness required an already TOTP-enrolled admin, making a fresh bootstrap impossible (enrolment needs the running api) | aligned with D-42: an active admin that is enrolled **or** inside its 24 h window; enrolment still loopback/admin-network only |
| F-4 | M6 | **High** | the default Docker build target was the `test` stage (last in file): the "runtime" image was the test image | runtime stage moved last; caught by `check_image.py` (user ≠ 10001) |
| F-5 | M6 docs review | **High (Linux)** | one DB password secret owned by 10001 is unreadable by the postgres entrypoint (drops to UID 999 before reading) — masked on macOS | separate `techi_db_password_pg` secret; re-verified |
| F-6 | M2 review | Medium (Windows) | a Job Object query error in cleanup would escape instead of failing closed | treated as `cleanup_incomplete`, handle kept, account blocked; tests with a fake job |
| F-7 | M5 review | Medium | rate-limiter memory unbounded under a distributed attack (>10k IPs with recent entries) | prune by age, then LRU cap; test |
| F-8 | M6 | Medium | api ran on an older schema when `MAQ_API_AUTO_MIGRATE=0` (T-CMP-04 gap; pre-existing) | start refused with a clear error; engine disposed; test |
| F-9 | M7 review | Medium | core insert would apply model Python defaults to columns absent at the source revision | insert through a source-columns-only table without defaults |
| F-10 | M3 | Medium | `GET /gateway/diagnostics` had a side effect (event row) | now POST (API, dashboard, tests) |
| F-11 | M3 | Medium | 422 bodies echoed submitted input | handler returns `loc`/`msg`/`type` only; test |
| F-12 | M6 | Medium | `migrate` shared an env naming KEK/session-key files it does not mount (refused to start — fail closed working) | DB-only environment for `migrate` |
| F-13 | M5 | Low | HEAD requests and the SPA catch-all were mis-classified (403 instead of normal handling/404) | HEAD → GET lookup; non-`/api` templates pass |
| F-14 | M5 | Low | raw-SQL datetime binding (deprecated SQLite adapter, string compare) | ORM query |
| F-15 | M4/M5 | Low | audit-chain savepoint retry unreliable on pysqlite | no retry: UNIQUE(`prev_hash`) makes a concurrent fork fail the transaction |
| F-16 | M2 | Low | template check rejected literal arguments containing braces | only whole-argument `{name}` placeholders are variables |
| F-17 | M1 | Info | gitleaks: 2 historical findings, both synthetic test values | inline `gitleaks:allow` + exact fingerprints in `.gitleaksignore` |
| F-18 | M6 | Info | `check_image.py` flagged public CA bundles and a library module named `credentials.py`; used `eval` | narrowed patterns; JSON instead of `eval` |
| F-19 | first GitHub CI run (Security `postgres` job, run 43711065371) | Low (pre-existing, flaky) | `test_api_broker.py` checked that a rejected account's balance never reaches `/overview` by searching the response text for the substring `10000`; a health-check latency of `0.47669100000291564` matched by chance | the account gets distinctive values (login, balance, equity, free margin) and the test walks the JSON: no number may equal them and no string may contain them. Mutation-checked: the same detector finds all three values on a DEMO account's overview |

**Unresolved defects and accepted limitations**

| # | Severity | Item | Disposition |
|---|---|---|---|
| L-1 | Medium | POSIX: a CLI child that calls `setsid()` leaves the process group and escapes `killpg`; not detectable without cgroups | accepted for 3.2a; Windows uses a Job Object; container: `init: true` + pids limit; revisit for the cloud CLI runtime |
| L-2 | Low | the executable pin lives per process/run (resolved when the agent is built), not persisted per account | 3.3 account records |
| L-3 | Low | proxy variables (`HTTPS_PROXY`…) are never passed to CLIs (no config key to name them) | add with 3.3 account settings |
| L-4 | Low | `/api/v1/stream` (SSE) is authorized at connect; a session revoked mid-stream keeps receiving change counters (no data) | accepted |
| L-5 | Low | a known username can be locked out by repeated wrong passwords (design trade-off) | accepted (CLOUD_SECURITY §2.3); host `reset-password` |
| L-6 | Low | best-effort memory zeroing; the base32 TOTP secret shown at enrolment is an immutable `str` | documented (ADR-0015) |
| L-7 | Low | with docs enabled, Swagger UI's CDN assets are blocked by the unchanged CSP (`openapi.json` works) | by design (ADR-0015 §8) |
| L-8 | — | Windows code paths of the runner are untested | §7 checklist |

## 4. Final test results (2026-11-15, macOS)

### 4.1 Suites

| Check | Result |
|---|---|
| pytest (with `MAQ_TEST_POSTGRES_URL` → PostgreSQL 18.6 test container) | **1144 passed, 7 skipped**, coverage 78 % (gate 60 %) |
| pytest (SQLite only) | 1139 passed, 12 skipped |
| skipped | 6 Windows-only runner tests; 1 live MT5 test (`MT5_INTEGRATION`); (+5 PostgreSQL tests without the URL) |
| baseline | 862 passed, 2 skipped → **+282 tests** |
| `tests/test_execution_lockdown.py` | 71 passed (without `simulated_broker_writes`) |
| ruff check (incl. `S`) / ruff format / mypy strict (101 files) / `maq config validate` | all clean |
| dashboard `tsc --noEmit` / vitest / build | clean / **87 passed** (baseline 79) / built |
| migrations 0001→0004 round-trip + drift + acyclic FKs | pass on SQLite **and** PostgreSQL 18.6 |
| documentation links (docs/phase-3, adr, operations, CLAUDE/AGENTS, tools/ci) | 80 links, 0 broken |

### 4.2 Security scans

| Scan | Result |
|---|---|
| pip-audit 2.10.1 (isolated, `--require-hashes --strict`) over the full locked graph (69 packages, all extras/groups) | **no known vulnerabilities** |
| npm audit (dashboard) | 0 vulnerabilities |
| gitleaks 8.30.1 `git` (47 commits) and `dir` | no leaks |
| CI supply-chain policy (`check_ci_policy.py`) | 0 violations |
| api image policy (`check_image.py techi-api:local`) | 0 violations (UID 10001, read-only root, no secrets/DBs/.git/node_modules, lock = True) |
| Grype v0.121.2 on the **bookworm** `techi-api:local` (DB 2026-11-14; rescanned with DB 2026-11-15) | FAIL: 3 Critical (CVE-2026-5450 `libc6`/`libc-bin`, CVE-2025-7458 `libsqlite3-0`, both Debian *won't-fix*); 54 High, then 58 with the newer DB. No waiver was added, which became **B-OP-1** |
| **Grype v0.121.2** on the **trixie** `techi-api:local`, arm64 and amd64 (DB built 2026-11-15T06:19Z, max age 24 h, empty waiver file, `--fail-on critical`) | **PASS: 0 Critical**, exit 0, 0 ignored matches; 61 High (19 CVEs, all Debian packages; reviewed in §12.4); Python/npm packages: max Medium |

### 4.3 Throw-away Compose stack (PostgreSQL 18.6, synthetic secrets, destroyed afterwards)

Passed: unknown SNI/Host refused (T-WEB-01 at the proxy); `/health` 401 without a session
(T-LIVE-01); docs 404 (T-WEB-04); non-GET without Origin 403 (T-WEB-02); complete enrolment and
TOTP sign-in through Caddy; cookie attributes (T-AUTH-19); missing CSRF → 403; body > 1 MB → 413
(T-PROXY-03 body); forged `X-Forwarded-For` replaced by the real client address (T-PROXY-02); no
secret value in any container `Config.Env` or the api's `/proc/1/environ` (T-SEC-C01, local);
proxy has no secrets; postgres has no egress (T-CMP-02); only the proxy publishes a port, on
127.0.0.1, every service `cap_drop: ALL` + `no-new-privileges` (T-CMP-01); restart after a crash,
healthy in 6 s (T-CMP-03); `migrate` exit 0 (T-CMP-04); backup dump + SHA-256 verified.
**Not covered:** T-SEC-C02 (needs native Linux; the script refuses on macOS), slow-header
timeouts (T-PROXY-03 second half), T-IMG-05 SBOM, T-IMG-07 reproducibility. T-IMG-04 (tests
inside the image) and the whole stack run were repeated on the trixie base (§12.3), and all pass.

## 5. Security acceptance criteria (M0 report §10)

| Criterion | Status |
|---|---|
| No `shell=True` / `list2cmdline` / `cmd /c` on provider paths; Codex without the shim; tree kill + cleanup verification on Linux **and Windows CI** and host re-check | **POSIX done** (AST test, timeout/cancel/orphan tests); Windows CI and host re-check **pending** |
| Exact public route list; everything else 401 without a session | done (route sweep test) |
| No session without TOTP; replay refused; attempt limits; enrolment window; single-use recovery codes; no bypass flag | done |
| Every non-GET Origin- and CSRF-checked; unknown Host 400 | done |
| Bind, proxy and worker refusals (ADR-0015 §6) | done (T-AUTH-15/16) |
| Docs/OpenAPI 404 unless enabled on loopback (and then session-only) | done |
| `*_FILE` fail closed; no secret in `docker inspect`; T-SEC-C02 on Linux | first two done; **T-SEC-C02 pending (Linux CI)** |
| KEK failure modes fail closed (T-KEK-01..05); no route returns value/ciphertext/nonce | done |
| Migrations round-trip on SQLite and PostgreSQL 18; no FK cycle; `db copy` validation | done (18.6) |
| CI: SHA-pinned actions, digest-pinned images, SHA-256 binaries; Grype DB fail-closed; no critical without an expiring waiver | configured and policy-tested; gate **passes locally** with 0 waivers (D-49, §12); **never run on GitHub** |
| `BROKER_WRITES_LOCKED = True`; lockdown tests pass without the fixture | done |
| No paid AI call during 3.2a | done (none made; tests use doubles) |

## 6. Remaining blockers

| ID | Blocks | Owner | What resolves it |
|---|---|---|---|
| ~~B-OP-1~~ | — | operator | **RESOLVED locally 2026-11-15 (D-49):** trixie base, 0 Critical, no waiver (§12). The CI confirmation is part of B-CI-1 |
| **B-OP-2** | Compose real use, M7 rehearsal | operator (on/after 2026-11-19) | verify PostgreSQL 18.7 release + `18.7-bookworm` digest; set `TECHI_POSTGRES_IMAGE`; switch the CI service from 18.6 |
| **B-CI-1** | every "CI" claim | operator | commit/push (not done by the agent) and run CI + Security workflows; Windows test job must pass; the Security `container` job must pass on the trixie image (its first real Grype run, on amd64) |
| **B-WIN-1** | closing B7 on Windows | operator | Windows checklist §7 (W-1…W-7) |
| **B-SEC-1** | credential store relying on file secrets in the cloud | CI | T-SEC-C02 on `ubuntu-latest` (`tools/ci/compose-secret-check.sh`) |
| **B-ADR-1** | treating the design as final | operator | review and accept ADR-0015 (M0-D8) |
| **B-REV-1** | cloud exposure | operator | independent human review of B1–B6 (R2 here is the agent's own review) |
| B-REH-1 | migration readiness | operator | authorize and run T-MIG-05 on a private P4 copy ([procedure](../operations/migration-rehearsal.md)) |
| B-OP-3 | — | operator | M0-D1 (`gh repo set-default`) still open |

## 7. Windows verification checklist

See [Windows guide — M2 checklist](../operations/phase-3-2a-windows-prerequisites.md#m2--windows-verification-checklist-after-m2-not-yet-performed):
W-1 CI on `windows-latest`; W-2 M2 pre-check; W-3 resolution mode (codex → A/B, never fallback;
claude → native); W-4 `--version` through the runner; W-5 check 7 with a grandchild double
(< 8 s, 0 leftovers); W-6 child environment; W-7 dashboard probe. **None performed.**

## 8. Linode migration readiness checklist (3.2b — not authorized)

| # | Item | State |
|---|---|---|
| 1 | B1–B6 closed in code | done locally (B1, B2, B3, B4, B5, B6) |
| 2 | B1–B6 independently reviewed | **open** (B-REV-1) |
| 3 | B7 closed on Windows | **open** (B-WIN-1) |
| 4 | CI + Security workflows green on the commit, incl. Windows | **open** (B-CI-1) |
| 5 | Image scan gate passing | **passes locally** (D-49); CI run open (B-CI-1) |
| 6 | PostgreSQL 18.7 verified and pinned | **open** (B-OP-2) |
| 7 | T-SEC-C02 on native Linux | **open** (B-SEC-1) |
| 8 | ADR-0015 accepted | **open** (B-ADR-1) |
| 9 | T-MIG-05 rehearsal on a private P4 copy passed | **open** (B-REH-1) |
| 10 | 3.2b items: domain + ACME Caddyfile, Cloud Firewall, WireGuard admin network (D-44), host KEK placement (0400, UID 10001), age-encrypted off-site backups, alerting, TLS tests (T-WEB-05), slow-header timeouts | not started (out of 3.2a scope) |
| 11 | Explicit operator authorization of 3.2b | **not given** |

## 9. Deployment and rollback runbook

[migration-rehearsal.md](../operations/migration-rehearsal.md) §4–5 (deployment, rollback per
change), [local-docker.md](../operations/local-docker.md) (bootstrap, teardown),
[credential-store.md](../operations/credential-store.md) (KEK lifecycle, recovery, admin).

## 10. Changed files (uncommitted)

- **New:** `.github/workflows/security.yml`, `.gitleaksignore`, `.dockerignore`, `compose.yaml`,
  `compose.dev.yaml`, `docker/{api/Dockerfile,backup/Dockerfile,backup/backup.sh,caddy/Caddyfile}`,
  `security/grype-waivers.yaml`, `tools/ci/*`, `packages/maq-core/src/maq_core/process/*`,
  `packages/maq-api/src/maq_api/{auth_readiness,permissions,secret_files,web_security}.py`,
  `packages/maq-api/src/maq_api/security/*`, `packages/maq-api/src/maq_api/routes/auth.py`,
  `packages/maq-api/src/maq_api/db/copy.py`, migration `0004_operator_auth.py`,
  `dashboard/src/lib/auth.tsx`, tests (`test_process_runner`, `test_web_security`,
  `test_credential_store`, `test_auth`, `test_db_copy`, `test_migrations_roundtrip`,
  `test_ci_security`, `tests/auth_support.py`, `dashboard/src/test/auth.test.tsx`), runbooks
  (`docs/operations/{credential-store,local-docker,migration-rehearsal}.md`), this report.
- **Modified:** CI workflow (uv pin), `pyproject.toml` (ruff `S`, constraint), `uv.lock`,
  `requirements.txt`, maq-api app/cli/context/settings/models/deps/trading/agent_probe/analysis/
  runtime, `agents/cli_agent.py`, `data/market_snapshot.py` (noqa only), `scripts/version_alignment.py`,
  dashboard client/App/Layout and tests, existing API tests (sign-in by default, head 0004),
  DECISIONS (D-48), DATABASE_DESIGN, CLOUD_DATABASE_MIGRATION, DOCKER_TOPOLOGY, roadmap,
  Windows guide, CLAUDE.md, AGENTS.md.
- **Untouched:** `services/mt5-gateway/**`, `packages/maq-core/src/maq_core/safety.py`, existing
  migrations 0001–0003, `config/*.yaml`.

## 11. Verdict

**CONDITIONAL — VALIDATION REQUIRED**

The 3.2a code, tests, Docker foundation, migration tooling and runbooks are complete, and every
locally runnable check passes. That now includes the container scan gate, after the
operator-approved trixie base switch (B-OP-1 resolved, D-49, §12). The codebase is **not yet
ready** for a controlled migration rehearsal. These must happen first: PostgreSQL 18.7 verified (B-OP-2), CI and Security workflows green on GitHub including
Windows (B-CI-1), T-SEC-C02 passed on Linux (B-SEC-1), and the Windows checklist completed
(B-WIN-1). The real-data rehearsal also needs its own authorization (B-REH-1). Nothing here is
evidence of Linode readiness, and no deployment is authorized.

## 12. B-OP-1 remediation (2026-11-15)

Authorised by the operator as a narrowly scoped local change (recorded as
[D-49](DECISIONS.md#d-49)). No waiver was added, and nothing was committed, pushed or run on
GitHub. No Linode or production database was touched.

### 12.1 The three Critical findings (bookworm base, `techi-api:local`)

From the original report (Grype DB 2026-11-14), confirmed by a rescan with the 2026-11-15 DB:

| CVE | Package(s) | Installed | Fix | CVSS | What it is |
|---|---|---|---|---|---|
| CVE-2026-5450 | `libc6`, `libc-bin` | 2.36-9+deb12u14 | none; Debian **won't-fix** for bookworm | 9.8 (3.1, AV:N) | glibc `scanf` family `%mc` with an explicit width > 1024 (glibc 2.7–2.43) |
| CVE-2025-7458 | `libsqlite3-0` | 3.40.1-2+deb12u2 | none; Debian **won't-fix** for bookworm | 9.1 (3.1) / 6.9 (4.0) | integer overflow in `sqlite3KeyInfoFromExprList` (SQLite 3.39.2–3.41.1); needs arbitrary SQL |

So 2 CVEs produce 3 matches, and none of them can be fixed by upgrading packages inside
bookworm.

### 12.2 New base image

| Item | Value |
|---|---|
| Source | Docker Hub `library/python` (Docker Official Image); OCI annotations: `github.com/docker-library/python` @ `152874b1…`, base `debian:trixie-slim` |
| Tag / index digest | `python:3.13-slim-trixie@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90`. `docker buildx imagetools inspect` and the Docker Hub API return the same digest |
| Platforms used | linux/amd64 `sha256:48d884813cf44e927cf64c5529dd630dd3b18338c6dc727991eef9b71e934a20` (Linode); linux/arm64/v8 `sha256:7e9b0661d175b176a592d3969ccaf702c11b6769a485fa8b0d3769dd07bf1720` (local Mac); both created 2026-11-05 |
| 7-day rule | index last pushed 2026-11-08T02:07Z (only riscv64 was added), so it is eligible on 2026-11-15 |
| Contents | Python 3.13.18 (same as the bookworm pin), Debian 13.7, glibc 2.41-12+deb13u4, SQLite 3.46.1, system OpenSSL 3.5.7 |
| Change | `docker/api/Dockerfile`: the `PYTHON_IMAGE` ARG and its comment (2 lines). The `build` and `runtime` stages share it, so the venv is built against the glibc it runs on. Node (build only), uv, Caddy, postgres and backup are unchanged |
| Regression guard | `tests/test_ci_security.py::test_api_python_base_is_the_approved_trixie_digest`. It fails when the bookworm pin is restored (mutation checked) |

### 12.3 Verification

| Check | Result |
|---|---|
| `docker build` runtime (arm64) and runtime `--platform linux/amd64` | both built |
| `docker build --target test` (T-IMG-04, tests **inside** the trixie image) | **558 passed, 13 skipped**. The skips: 6 Windows-only, 5 PostgreSQL tests with no database attached, 2 that need `git` (not in the image by design) |
| In-image PostgreSQL tests against a throw-away PG 18.6 on an `--internal` network | `test_api_database`, `test_db_copy`, `test_migrations_roundtrip`: **30 passed** |
| In-image auth / credential store / web security / runner | `test_credential_store`, `test_auth`, `test_web_security`, `test_process_runner`: **227 passed**, 6 skipped (Windows only) |
| Runtime image, read-only root, no network | AES-256-GCM and Argon2id round trip OK; cryptography 50.0.2 (bundled OpenSSL 4.0.3); psycopg 3.3.9 with libpq 18.0.6; `maq-api --help` OK |
| `check_image.py` on arm64 and amd64 | 0 violations each (UID 10001, read-only root, no secrets/DBs/.git, lock = True) |
| `check_ci_policy.py` | 0 violations |
| Host pytest with PostgreSQL 18.6 | **1144 passed, 7 skipped** (same as before the switch); `tests/test_ci_security.py` 29 passed |
| Throw-away Compose stack (trixie api, PG 18.6, synthetic secrets mode 0400) | all §4.3 checks pass again:<br>• api refuses `serve` with no admin<br>• `migrate` reaches 0004<br>• unknown SNI refused; 401 without a session; docs 404; 403 without an Origin<br>• enrolment and TOTP sign-in through Caddy; cookie `HttpOnly; Secure; SameSite=strict; Path=/`<br>• CSRF 403; 413 over 1 MB<br>• forged XFF recorded as `172.30.0.1`<br>• no secret in any `Config.Env` or `/proc/1/environ`; the proxy has no secrets<br>• postgres has no egress; only the proxy publishes a port, on 127.0.0.1; `cap_drop: ALL` and `no-new-privileges` everywhere<br>• process exit leads to a restart, healthy again in 7 s<br>• backup dump and SHA-256 written<br>• `broker_writes_locked: true`<br>Torn down with `down -v`; secrets and dump deleted |
| Grype v0.121.2, DB 2026-11-15T06:19Z (`GRYPE_DB_VALIDATE_AGE`, 24 h), waivers from `security/grype-waivers.yaml` (empty), `--fail-on critical` | arm64 and amd64: **0 Critical**, exit 0, 0 ignored; the two platforms have identical High/Critical sets |

Two harness mistakes during the stack run (my scripts, not the product):
- The first attempt created the secrets with mode 0444. The credential store refused the KEK
  ("mode 0444 allows group/other"), so the api failed closed as designed.
- The old T-PROXY-02 query read the DB password file postgres no longer mounts (F-5). Both were
  fixed in the scratch scripts and the run was repeated.

### 12.4 High findings, all reviewed (trixie base: 19 CVEs, 61 package matches)

Nothing is in CISA KEV, and the highest EPSS is 0.007. Two findings have a Debian fix; the
other 17 are Debian *won't-fix* in trixie. Compared with bookworm, 16 CVEs are shared, 7 are
gone, and 3 are new (util-linux CVE-2026-76642/78408/78409).

| CVE(s) | Package | Fix | Reachable in the api container? |
|---|---|---|---|
| CVE-2026-85091, CVE-2026-76844 | `zlib1g` 1:1.3.dfsg+really1.3.1-1+b1 | **`…-1+deb13u1`** | No. The bug is in `gz_write` (gzFile API); in the image only `apt`/`dpkg-deb` link `gzwrite`, and Python's `zlib`/`binascii` modules do not. The api never runs apt (non-root, read-only root). The NVD text for 76844 describes webpack-dev-middleware, so the Debian record looks misattributed. **Pick up** with the next official base digest (≥ 7 days); no `apt-get` step was added (keeps digest reproducibility) |
| CVE-2026-19499, CVE-2026-5435, CVE-2026-84243 | `libc6`, `libc-bin` 2.41 | won't-fix | No. They need `strfmon`, the deprecated `ns_printrr`/`fp_nquery`, or an attacker-set `LANGUAGE`. The code uses none of these functions; `LANGUAGE` is not in the CLI runner's environment allowlist, and the image sets only `LANG=C.UTF-8` |
| CVE-2026-119373, -119374, -119379 | `libsqlite3-0` 3.46.1 | won't-fix | No. They need FTS5 or the session extension, and the code uses neither. The Compose stack uses PostgreSQL; SQLite opens only local state and the operator's own backup copy (`db copy`) |
| CVE-2026-102010, CVE-2026-95619 | `libstdc++6`, `libgcc-s1`, `gcc-14-base` 14.2.0 | won't-fix | Low. They need specific libstdc++ APIs (`erase_if` on a heap priority queue, aligned `new` on huge sizes) fed attacker-controlled input; the api is Python, and every route except the 4 public ones requires TOTP |
| CVE-2026-76642, -78408, -78409, -78410 | util-linux (`mount`, `libmount1`, `bsdutils`, …) 2.41.5 | won't-fix | No. These are local mount/nsenter privilege issues. The setuid `mount`/`su` bits are inert under `no-new-privileges`, `cap_drop: ALL` and UID 10001, and the api never mounts |
| CVE-2026-54369, -54370 | `libacl1` 2.3.2 | won't-fix | No. They are local symlink/TOCTOU issues in ACL path functions; the api has no CAP_FOWNER and no root |
| CVE-2025-69720 | ncurses 6.5 | won't-fix | No. The bug is in the `infocmp` tool, which is never executed |
| CVE-2026-82560, CVE-2026-9538 | `perl-base` 5.40.1 | won't-fix | No. They are in Pod::Text and Archive::Tar; perl is never invoked by the api |

The review leaves nothing to fix now. One follow-up: re-pin the base digest when an official
image carrying `zlib1g …+deb13u1` meets the 7-day rule. These are not waivers: no High finding
fails the gate (`--fail-on critical`), and no Critical is ignored.

### 12.5 Result

**PASS (local).** The acceptance criteria hold:
- **Critical:** 0 unwaived, with 0 waivers in total.
- **High:** all reviewed (§12.4).
- **Tests:** all affected suites pass on the host, in the image and in the stack.
- **Controls:** no security control weakened and no change to credential handling; only the
  base digest changed.
- **Broker lock:** `BROKER_WRITES_LOCKED: Final = True` is unchanged.

Still open: the CI confirmation on GitHub (part of B-CI-1, amd64, the workflow's own Grype
run), and the remaining blockers in §6.

STOP — Awaiting operator review and migration authorization.
