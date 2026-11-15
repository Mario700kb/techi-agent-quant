# Phase 3.2a — Implementation report (M1–M8)

- Date: 2026-11-15 (one local session). Repository `Mario700kb/techi-agent-quant`, branch
  `techi/development`, baseline `dbbe6efe7f90b692ab6a651c6199f8fb14b630fb`.
- **Authorization:** the operator authorized M1–M8 for **local** implementation and decided
  M0-D2 … M0-D7 in this session (recorded as [D-48](DECISIONS.md#d-48)). ADR-0015 stays
  **Proposed** (M0-D8).
- **Update 2026-11-15 (B-OP-1 remediation, D-49):** the operator authorised a narrowly scoped
  switch of the api Python base to `python:3.13-slim-trixie`. The Grype gate now passes locally.
  Evidence is in §12; the rows below that mention B-OP-1 have been updated.
- **Update 2026-11-15 (Windows host checks, D-51):** R3 was committed (`541fc5f`, `54feac1`);
  CI 43722408086 and Security 43722408084 are green on `54feac1`. On the Windows host at
  `54feac1`, W-7 is **Verified PASS** and W-3 … W-6 are **Reported PASS**. W-7 found F-W7-1
  (`serve --port` vs `HostOriginGuard`), fixed locally and uncommitted. The rows on B-WIN-1,
  B-CI-1 and the §13.9 conditions are updated below.
- **Not done, by rule:** no commit, push, merge or PR; no Linode or cloud resource; no change to
  the Windows MT5 gateway (`services/mt5-gateway` untouched); no broker write
  (`BROKER_WRITES_LOCKED: Final = True` unchanged); no paid AI inference; no real secret; no
  GitHub setting changed; no real data touched (synthetic data only).
- **Update 2026-11-15 (review R3, §13):** commits `a8d730b` and `669869b` were pushed by the
  operator. CI [43711666056](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666056)
  and Security [43711666099](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666099)
  are green (W-1, T-SEC-C02 and the first CI Grype run pass). An independent review found and
  fixed defects locally (R3-1 … R3-10); they are **uncommitted**. Rows below that say "not run on
  GitHub" are superseded by §13.1.
- Everything in §1–§12 below was run on macOS arm64 (Docker Desktop 29.6.2, Compose 5.3.1, Python 3.13,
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
| ~~B-CI-1~~ | — | operator | **RESOLVED for `669869b`** (§13.1): CI 43711666056 and Security 43711666099 green, incl. Windows and Grype on amd64. Re-opens for the R3 changes until they are committed and green |
| ~~B-WIN-1~~ | — | operator | **RESOLVED 2026-11-15 (D-51):** W-1 Verified PASS (CI); W-7 Verified PASS on `54feac1`; W-3 … W-6 Reported PASS (operator summary, script output not supplied). Guide: the [R3 operator guide](../operations/phase-3-2a-windows-prerequisites.md#w-2--w-7--operator-guide-prepared-in-review-r3-2026-11-15-not-yet-executed) |
| ~~B-SEC-1~~ | — | CI | **RESOLVED** (§13.1): T-SEC-C02 PASS on `ubuntu-latest`. Follow-up: native-Linux run of the *real* `compose.yaml` incl. the backup profile (R3-4) |
| **B-ADR-1** | treating the design as final | operator | review and accept ADR-0015 (M0-D8) |
| **B-REV-1** | cloud exposure | operator | independent human review of B1–B6 (R2 here is the agent's own review) |
| B-REH-1 | migration readiness | operator | authorize and run T-MIG-05 on a private P4 copy ([procedure](../operations/migration-rehearsal.md)) |
| B-OP-3 | — | operator | M0-D1 (`gh repo set-default`) still open |

## 7. Windows verification checklist

See [Windows guide — M2 checklist](../operations/phase-3-2a-windows-prerequisites.md#m2--windows-verification-checklist-w-1-pass-in-ci-w-2--w-7-pending-on-the-host):
W-1 CI on `windows-latest`; W-2 M2 pre-check; W-3 resolution mode (codex → A/B, never fallback;
claude → native); W-4 `--version` through the runner; W-5 check 7 with a grandchild double
(< 8 s, 0 leftovers); W-6 child environment; W-7 dashboard probe. **Performed on `54feac1` (D-51):** W-7 Verified,
W-3 … W-6 Reported PASS.

## 8. Linode migration readiness checklist (3.2b — not authorized)

| # | Item | State |
|---|---|---|
| 1 | B1–B6 closed in code | done locally (B1, B2, B3, B4, B5, B6) |
| 2 | B1–B6 independently reviewed | **open** (B-REV-1) |
| 3 | B7 closed on Windows | **done** (D-51; W-3 … W-6 at Reported strength) |
| 4 | CI + Security workflows green on the commit, incl. Windows | **done for `54feac1`** (R3 commit); re-run needed for the F-W7-1 fix commit |
| 5 | Image scan gate passing | **passes in CI** (0 Critical, 0 waivers); Caddy gated and PostgreSQL reported from D-52 (A-2), pending the next CI run |
| 6 | PostgreSQL 18.7 verified and pinned | **open** (B-OP-2) |
| 7 | T-SEC-C02 on native Linux | **done** (CI); real-compose Linux run automated (`compose-linux`, D-52), pending its first run |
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

## 13. Final independent review R3 (2026-11-15, on `669869b`)

Reviewer: a separate Claude Code session acting as an independent reviewer. It used the
repository, the GitHub API and local throw-away containers only. **R3 is not the independent
*human* review that B-REV-1 requires**: it is a second engineering review, and it found defects
that the implementation's own tests did not cover. No commit, push, PR, Linode access,
deployment, Windows-host action, real-data access, paid inference or broker write was made.
`BROKER_WRITES_LOCKED: Final = True` is unchanged.

Status vocabulary in this section: **Verified PASS** = checked here from primary evidence
(GitHub API/logs, a local run); **Reported PASS** = stated by someone else and not re-checked;
**Pending** = not yet executed; **FAIL** = executed and failed.

### 13.1 GitHub baseline (Verified, `gh api` with `-R Mario700kb/techi-agent-quant`)

| Item | Result |
|---|---|
| Branch / HEAD | `techi/development` @ `669869bc076e194a699de575b7c39735c4cafa90`, equal to `origin/techi/development`; working tree clean before R3 |
| Commits | `a8d730b` feat(security) Phase 3.2a M1–M8; `669869b` test(api) exact rejected-account leak check (F-19) |
| CI run [43711666056](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666056) | push, `669869b`, created 2026-11-15T12:00:46Z, completed 12:05:58Z, **success**. Jobs: Lint/format/types/config ✔; Dashboard ✔ (87 tests); Tests ubuntu 3.13 ✔ (1140 passed, 12 skipped); Tests ubuntu 3.11 ✔ (1140 / 12); **Tests windows-latest 3.13 ✔ (1136 passed, 16 skipped) = W-1** |
| Security run [43711666099](https://github.com/Mario700kb/techi-agent-quant/actions/runs/43711666099) | push, `669869b`, created 12:00:46Z, completed 12:03:42Z, **success**. Jobs: policy ✔, gitleaks full history ✔, isolated pip-audit ✔, npm audit ✔, migrations + API on **PostgreSQL 18.6** ✔, container build + Grype ✔ |
| Grype (from the job log) | Grype v0.121.2, DB schema v6.1.10 built 2026-11-15T06:19:39Z, `0 reviewed waiver(s); fail-on-severity: critical`: **0 Critical, 61 High**, 64 Medium, 17 Low, 49 Negligible, 16 Unknown. All 61 High are Debian OS packages; 59 are *won't fix*. 2 (`zlib1g` CVE-2026-76844 / -85091) have a fix in `+deb13u1`, as already reviewed in §12.4 |
| T-SEC-C02 (same job) | **Verified PASS** on native Linux: `mounted as: 10001:10001 400`; KEK provider accepts it (v1); UID 10002 cannot read it; a service without the secret has no mount |
| Earlier Security run 43711065371 (`a8d730b`) | **FAIL**: job *Migrations and API on PostgreSQL 18*, the flaky substring check fixed by `669869b` (F-19). Superseded |
| ResourceWarnings | CI shows **3** (not 2) `unclosed database` warnings per test job (ubuntu 3.13, windows). Locally, with `-W default::ResourceWarning`, more appear. The allocation traces end in SQLAlchemy pool checkouts of engines that the tests never dispose (`Database.upgrade` / session). No production path was identified. **Non-blocking follow-up** (test hygiene, subject to review): dispose engines in the fixtures, then turn ResourceWarning into an error in `pyproject.toml` |

### 13.2 Findings and fixes

| # | Sev. | Where | Defect, reproduction, root cause | Fix | Regression test | Remaining risk |
|---|---|---|---|---|---|---|
| R3-1 | **Medium** | `security/auth.py` `reauth` (L495–523), used by `POST /auth/recovery-codes` | With a stolen full session, `reauth` **ignored the per-operator lockout**: password and TOTP guesses continued while the operator was locked, limited only by the per-IP rate limit (10/min, 50/h). The worst outcome is a guessed password + TOTP code, and with it **new recovery codes**, i.e. access that outlives the session. It also answered `invalid_credentials` vs `invalid_code` depending on which factor failed. That is a minor information difference, not a new capability: password correctness is already observable through the public `/auth/login` (by design, see R3-2). Preconditions: a stolen `HttpOnly; Secure; SameSite=Strict` session cookie, and then guessing a 6-digit TOTP code (±1 step) under the IP limit. Root cause: no `_locked()` check; two error codes | lockout honoured; one generic `invalid_credentials` for every failure; step claimed atomically (R3-3) | `test_auth.py::TestRecoveryCodes::test_reauth_hides_the_failed_factor_and_honours_the_lockout` (fails on `669869b`) | needs a stolen session cookie in the first place |
| R3-2 | **Low** | `security/auth.py` `login` (L252–267) | For an admin **not yet enrolled**, a *correct* password from outside loopback/admin network got `403 enrolment_not_allowed`; a wrong one got `401 invalid_credentials`. This is **not** a unique password oracle. For every **enrolled** operator, a correct password already returns `200 {stage: "totp"}` from anywhere: the design is password first, then TOTP (ADR-0015 §2). Wrong guesses still count towards the lockout. The fix only makes the un-enrolled state answer like a failure from outside, so that state (password alone + admin network = enrolment) is not singled out. Root cause: the network refusal used a distinct code after the password check | outside the admin network → the same 401 as a wrong password; 403 stays only for the legitimate case (admin network, window closed); audit records `admin_network` | `TestEnrolment::test_correct_password_from_outside_looks_like_a_wrong_one`; `…refused_from_outside_loopback_or_after_the_window` updated | an operator on the wrong network now sees "sign-in failed" (the audit log says why); password validity stays observable for enrolled accounts by design |
| R3-3 | **Low** | `security/auth.py` second factor / enrolment / reauth (L301, L449, L517; helper `_claim_step` L359) | The TOTP replay guard was a plain ORM write. Two concurrent requests that read the same old `totp_last_step` both accepted **one code**. **Reproduced on PostgreSQL 18.6**: two threads behind a barrier, 5/5 trials accepted the same step twice. Root cause: check-then-write without a condition | conditional `UPDATE … WHERE totp_last_step IS NULL OR totp_last_step < :step`, rowcount must be 1 (READ COMMITTED re-evaluates the WHERE after the lock). After the fix: 5/5 trials accepted once | `TestSignIn::test_two_concurrent_requests_cannot_both_accept_one_step` (SQLite; the PostgreSQL race script was ad hoc, see 13.6) | none known |
| R3-4 | **Medium (Linux)** | `compose.yaml` `backup` (now L171) | `backup` ran as the postgres image's `USER postgres` (UID 999), but `local-docker.md` §2 makes `techi_db_password` `10001:10001 0400`. On native Linux `cat /run/secrets/techi_db_password` fails, so **no backup can be taken** (exit ≠ 0). Hidden by macOS Docker Desktop, as F-5 was. T-SEC-C02 uses a synthetic compose file, so it never covered the real services | `user: "10001:10001"`; runbook: `TECHI_BACKUP_DIR` owned by 10001 | `tests/test_ci_security.py::TestComposeHardening` (5 tests on the real `compose.yaml`: secret-UID rule, privilege drop, loopback-only publishing, no secret in `environment`; the UID test fails on `669869b`). Verified on macOS with a throw-away PG 18.6 stack: dump + SHA-256 written as UID 10001 | **native-Linux run of the backup profile still Pending** |
| R3-5 | Low | `db/copy.py` `WorkingCopy` (L137) | A non-empty `-journal` (hot rollback journal from an interrupted write) was not checked; only `-wal` was. The main file alone can then be inconsistent | refused with a clear message, before any copy | `test_db_copy.py::test_hot_rollback_journal_is_refused` | — |
| R3-6 | **Medium (doc)** | `migration-rehearsal.md` §5, `credential-store.md` §4 | The rollback for a KEK rotation said "point `MAQ_API_KEK_FILE` back to the old version". The keyring loads the named version and **older** siblings only (`kek.py:142`), so after a committed rotation every v2 row is `credential_key_missing` and TOTP sign-in fails (503) | corrected: keep v2; a true rollback = DB restore + v1; documents the commit→restart 503 window | behaviour pinned by the existing `test_older_versions_are_loaded_for_decryption` | operator must follow the corrected text |
| R3-7 | Medium (doc) | `migration-rehearsal.md` §5, ADR-0015 §14/§17, 0004 docstring | The rollback of migration 0004 names `maq-api db downgrade … --i-have-a-backup`, which **does not exist** (`db` offers `upgrade / current / copy`; T-DB-04 is a 3.2 item) | runbook: restore the pre-upgrade backup; hand-run `alembic downgrade` is data-destroying and unsupported | — | ADR text still says "existing rule" (§13.5) |
| R3-8 | Medium (procedure) | Windows host, `Start-TechiDashboard.ps1:67` | Running W-7 (or the dashboard at all) with 3.2a code on the Windows host runs `db upgrade` on `logs\techi_dashboard.db` (0003 → 0004). That modifies the real DB and breaks the P4/D-46 assumption of the rehearsal | W-7 guide uses an isolated DB, KEK, event DB and port; the real DB's SHA-256 is compared before and after; rehearsal precondition P-7 added | — (procedure) | relies on the operator following the guide |
| R3-9 | Low (doc) | `migration-rehearsal.md` §2 | The target URL (with password) was passed as `--target` (visible in `ps` and shell history). There was no guidance on WAL files or on recovery after a failed copy | `MAQ_DB_COPY_TARGET_URL` read silently; WAL/journal rules; "drop and re-create the target, never empty it by hand" | — | — |
| R3-10 | Info | new `scripts/phase32a_w_checks.py` | gitleaks (`dir`) flagged its 7 synthetic canary literals; they would have failed the CI history scan after a commit | values assigned by name from one obvious fake constant; no allowlist entry added | `gitleaks git` and `dir` clean | — |

### 13.3 Reviewed without a defect (B1–B7 and the extra topics)

- **B1:** Argon2id with a dummy hash for unknown users; pre-auth token in the body only,
  single-use, 5 min, 5 attempts; failure state committed even on refusal (errors are caught
  inside the DB session); session rows store only SHA-256(token); idle 30 min / absolute 12 h;
  rotation at TOTP and at enrolment (no fixation); `__Host-` cookie, `HttpOnly; Secure;
  SameSite=Strict`; reset-password and reset-mfa revoke every session; no bypass flag. The
  global gate (`routes/deps.authorize`) fails closed on unclassified routes; the public list is
  exactly 4.
- **B2:** `/livez` = `{"status":"ok"}`; `/health` is session-only; 500 bodies carry no class
  outside development; 422 bodies do not echo input.
- **B3:** Host allowlist (duplicate headers are poisoned); Origin, or failing that Referer,
  required on every non-GET (login included); `null` refused; CSRF =
  HMAC(session_key, token) with a constant-time compare; the SPA holds it in memory only.
- **B4:** non-loopback needs `--behind-proxy`, which refuses without explicit hosts, exact
  trusted proxies (no `*`/CIDR), public origin, file secrets and a session key, and refuses
  docs, `--reload`, `--workers > 1` and Windows. uvicorn `proxy_headers=False`;
  `ProxyHeadersMiddleware` is outermost with the exact list. Caddy replaces XFF.
- **B5:** `*_FILE` fails closed (regular file, ≤ 64 KiB, single line, UTF-8, never both
  forms). KEK: exactly 32 bytes, no symlink, POSIX mode `& 0o077 == 0`, O_EXCL 0400 writes, no
  fallback. AES-256-GCM with a fresh nonce and AAD bound to id/kind/owner, never retried with
  another key. Recovery files: scrypt cost pinned (a lower N is refused, so no DoS through the
  file), AAD binds version and key id. Rotation is one transaction and is re-verified.
- **B6:** FastAPI docs routes are never mounted; with docs enabled they sit behind the gate
  and are refused behind the proxy.
- **B7:** argv list, `shell=False`, executable re-hashed before every call, approved templates
  only, prompt on stdin, allowlisted environment with a forbidden-name backstop, private empty
  working directory, verified tree kill (POSIX group; Windows Job Object with suspended
  spawn, failing closed on any Job error). No other process spawn on a provider path
  (repository-wide search).
- **Rate limits / brute force**: per-IP 10/min and 50/h, plus a global failure delay; the IP
  comes from the trusted proxy only.
- **Audit log**: chained over canonical JSON, timestamps normalised to UTC
  (`UtcDateTime`), `UNIQUE(prev_hash)` prevents a fork; no secret in the details.
- **Container privileges**: every service has `cap_drop: ALL` and `no-new-privileges`, read-only
  roots (except postgres), non-root UIDs, no socket, postgres on an internal network, and only
  the proxy publishes, on 127.0.0.1 (now tested).
- **Supply chain**: actions pinned by SHA, images by digest, gitleaks/Grype by SHA-256;
  pip-audit isolated and hash-pinned; `--fail-on critical`; waivers validated (none exist).
- **Trading lock**: `BROKER_WRITES_LOCKED: Final = True`; `tests/test_execution_lockdown.py`
  is part of the passing suite.

### 13.4 Not changed: recommendations and accepted risks (operator decision)

| # | Item | Recommendation |
|---|---|---|
| A-1 | The audit chain is **unkeyed** SHA-256, and append-only is enforced by the ORM only. Anyone with DB write access can rewrite the whole chain consistently, or truncate the tail, without detection | before 3.2b: a DB-level append-only rule (PostgreSQL trigger / REVOKE UPDATE, DELETE), and an external anchor (periodic head hash in the off-site backup manifest) or an HMAC with a KEK-derived key (trade-off: verification then needs the KEK) |
| A-2 | **Grype scans only the api image.** `postgres:18.7-bookworm` (and the backup image built from it) shares the bookworm glibc/SQLite line that carried 3 Critical won't-fix CVEs in the api image (D-49). Caddy is not scanned either | add Grype steps for the pinned postgres and caddy images before B-OP-2 is closed; decide bookworm vs trixie for PostgreSQL (see 13.6) |
| A-3 | `MAQ_API_ADMIN_NETWORKS` accepts any CIDR, `0.0.0.0/0` included (enrolment from anywhere) | refuse /0 and global ranges with `--behind-proxy` (WireGuard peers are private) |
| A-4 | During a global failure storm, `_fail` sleeps 1 s **inside** the DB transaction (SQLite: it holds the write lock) | sleep after the commit |
| A-5 | `/stream` keeps a revoked session's connection open (L-4); a locked operator's existing sessions remain valid | accepted in 3.2a; revisit with roles (3.3) |
| A-6 | Recovery-code verification costs up to 10 Argon2 hashes per attempt (CPU) | covered by the rate limit; acceptable |
| A-7 | `zlib1g` fix (`+deb13u1`) | re-pin the trixie base when an official digest carrying it passes the 7-day rule (§12.4) |

### 13.5 ADR-0015 against the implementation: **revised in text** (§13.10); status stays Proposed

The design matches the code in substance: B1–B7, schema option (d), the migration order,
fail-closed behaviour and the CI policy. The text has drifted in these places:

| ADR § | ADR says | Implementation / decision | Revision |
|---|---|---|---|
| §4 | `TrustedHostMiddleware` | own `HostOriginGuard` (Host + Origin/Referer, duplicate-header poisoning) | describe the guard |
| §5 | uvicorn `--forwarded-allow-ips` = the list | uvicorn `proxy_headers=False`; the app applies `ProxyHeadersMiddleware` itself (F-1) | update; note why (127.0.0.1 default trust) |
| §6 | `--behind-proxy` needs "an admin exists", hosts, proxies | also public origin, file secrets, session key, no docs/reload/Windows; an admin **enrolled or inside its window** (F-3) | update to the implemented list |
| §10 | `/run/secrets/techi_kek` | must be versioned `…_v<N>` (`techi_kek_v1`); older siblings in the same directory | update; add the rotation-rollback semantics of R3-6 |
| §14, §17 | "the **existing** `--i-have-a-backup` rule applies" | no `db downgrade` command exists in 3.2a (R3-7) | say "planned (T-DB-04)"; rollback = restore |
| §15 | image set approval (M0-D5) | api base switched to trixie (D-49); the backup image inherits the PostgreSQL image | reference D-49; add A-2 |
| §16 | `anchore/scan-action` as the approved path | SHA-256-pinned Grype binary (M0-D3, decided in D-48) | record the decision |
| §2 / CLOUD_SECURITY §2.2 | — | reauth lockout and generic errors (R3-1), conditional step claim (R3-3), generic refusal of an un-enrolled login from outside the admin network (R3-2) | **corrected** in the ADR text (§13.10) |
| §11 | no `NODE_*` | `NODE_EXTRA_CA_CERTS` is allowed only when named in the configuration (`NETWORK_OPTIONAL`) | state the exception |

Recommendation: **Revised** (text only, no design change), then submitted for operator
acceptance. Status stays **Proposed**. *Update:* the operator-authorized documentation pass
(§13.10) applied every row above to the ADR, plus §3 (CSRF token delivery), §13 (timeout
bounds) and §10 (Windows KEK location = guidance, not enforced). Each changed passage is
marked *(R3)*.

### 13.6 PostgreSQL migration readiness (synthetic data only)

| Item | State |
|---|---|
| 18.7 release / digest | Docker Hub (read 2026-11-15): `18.7-bookworm` index `sha256:ece55f78…dc0f`, last pushed **2026-11-12T22:18Z**, so eligible **2026-11-19**. `18.7` = `18.7-trixie` `sha256:2ea8630d…1bbc`, pushed **2026-11-15T01:08Z**, so eligible **2026-11-22**. Digests can change before then, so re-read on the day. **Not pinned** (B-OP-2, operator). The version gate in `compose.yaml` still refuses without `TECHI_POSTGRES_IMAGE` (verified) |
| Data directory | volume at `/var/lib/postgresql` (PG 18 layout), correct |
| Migrations | 0001→0004 round trip, drift and FK acyclicity: **Verified PASS** on PostgreSQL 18.6 (local throw-away container, 415 maq-api tests, 0 skipped) and in CI |
| Copy tool | private working copy, SHA-256 before/after, integrity + FK check, empty-target rule, source revision first, per-table digests, sequence reset, audit-chain verification. R3-5 added the journal check. **Idempotency**: a failed run leaves a non-empty target that the tool refuses. Recovery is a dropped and re-created target (now documented) |
| WAL | the P4 backup is self-contained (backup API + `journal_mode=DELETE`). The live DB must never be copied as a single file (documented, R3-9) |
| Backup / restore | backup profile fixed for Linux (R3-4); **restore has never been rehearsed** (`pg_restore` into a fresh DB, then `db copy`-style digest comparison): Pending |
| Secret files on Linux | T-SEC-C02 Verified PASS (synthetic compose); the real-compose UID rule is now tested (R3-4) |
| **Blockers** | B-OP-2 (18.7 digest + bookworm/trixie choice + A-2 scan); first native-Linux run of the real `compose.yaml` incl. backup and restore; B-REH-1 authorization; P-7 confirmed on Windows (source still 0003) |

### 13.7 Tests after R3 (macOS arm64, 2026-11-15)

| Check | Result |
|---|---|
| pytest (SQLite) | **Verified PASS**: 1156 passed, 12 skipped (baseline 1140 + 16 new: 3 auth, 1 copy, 5 compose, 7 host-check script) |
| pytest `packages/maq-api` on PostgreSQL 18.6 (throw-away) | **Verified PASS**: 415 passed, 0 skipped |
| mutation checks | the 4 new or changed auth tests fail on `669869b`'s `auth.py`; the compose UID test fails on the old `compose.yaml`; W-5/W-6 script tests fail with a leaking environment or a survivor process |
| ruff (incl. S), ruff format, mypy strict (101 files), `maq config validate` | **Verified PASS** |
| dashboard tsc / vitest / build / npm audit | **Verified PASS**: clean / 87 passed / built / 0 vulnerabilities |
| pip-audit 2.10.1 (isolated, hash-pinned, full locked graph) | **Verified PASS**: no known vulnerabilities |
| gitleaks 8.30.1 `git` and `dir` | **Verified PASS** (after R3-10) |
| `check_ci_policy.py` / `check_image.py` (rebuilt api image) / `docker compose config` | **Verified PASS**: 0 / 0 violations / valid |
| Grype | **not run locally** (no binary here). The CI result above is for `669869b`; the R3 changes touch no OS package, but CI must re-run on the next commit |
| Windows W-2 … W-7 | W-7 **Verified PASS**, W-3 … W-6 **Reported PASS** on `54feac1` (D-51) |
| flaky watch | the W-5 script test failed once on its very first run (returned early, ≈ 2 s) and passed in 9 reruns; not explained. The test now prints the script's own report on failure |

### 13.8 Status register

| Item | Status |
|---|---|
| CI 43711666056, Security 43711666099 on `669869b` | **Verified PASS** |
| W-1 (Windows GitHub runner) | **Verified PASS** (CI job log) |
| T-SEC-C02 on native Linux | **Verified PASS** (CI job log) |
| Grype 0 Critical / 61 High / 0 waivers | **Verified PASS** (CI job log) |
| P4 backup / D-46 census, P7 / D-47 | **Reported PASS** (operator-supplied, not re-checked) |
| R3 fixes R3-1 … R3-5, R3-10 | **Verified PASS locally**; CI on a new commit **Pending** (not committed: needs approval) |
| W-2 … W-7 on the Windows host | W-7 **Verified PASS**; W-3 … W-6 **Reported PASS** (D-51) |
| CI 43722408086, Security 43722408084 on `54feac1` (R3 committed) | **Verified PASS** (`gh run list`) |
| F-W7-1 `serve --port` fix | **PASS locally** (1159 passed, 12 skipped; ruff, mypy); uncommitted |
| PostgreSQL 18.7 (B-OP-2) | **Pending** (eligible 2026-11-19 bookworm / 2026-11-22 trixie) |
| Native-Linux run of the real `compose.yaml` (backup + restore) | **Pending** |
| Real-data rehearsal T-MIG-05 (B-REH-1) | **Pending**; needs its own authorization |
| Independent human review (B-REV-1), ADR-0015 acceptance (B-ADR-1) | **Pending** |
| Any FAIL outstanding | none on the current tree; the only FAIL on record is the superseded run 43711065371 |

### 13.9 Verdict

**CONDITIONAL — not yet GO for the migration rehearsal.** The 3.2a code is sound and the CI
evidence on `669869b` is green. R3 found and fixed three authentication weaknesses, one Linux-only
Compose defect and one copy-tool gap. It also corrected two rollback procedures that would
have failed in use. These fixes are uncommitted and need operator review, a commit and green
CI before they count.

Conditions for GO to the **controlled rehearsal** (not to Linode):
1. ~~operator review and commit of R3, then CI + Security green on that commit~~ **met**
   (`54feac1`, D-51);
2. ~~W-2 … W-7 on the Windows host with the supplied output checked (W-7 isolated; the real DB's
   hash unchanged)~~ **met** (D-51: W-7 Verified, W-3 … W-6 Reported);
3. B-OP-2: the 18.7 digest verified and pinned on or after its eligibility date, the
   bookworm/trixie choice made, and those images scanned (A-2);
4. a native-Linux run of the real `compose.yaml`: migrate, backup **and** restore;
5. B-REH-1 authorization.

B-REV-1 (a human review) and B-ADR-1 remain required before any cloud exposure.

### 13.10 Pre-commit review and documentation correction pass (2026-11-15)

The pre-commit review of the 15 uncommitted R3 files found **no code defect**. It returned
FAIL on documentation only. The operator authorized a documentation-only correction pass: no
Python, TypeScript, test, Docker or application file was changed in it.

Correction to an earlier statement: the R3 change set is **15 files (14 modified, 1 new)**, not
"16 (15 + 1)" as first reported in chat.

| Finding | Correction applied | File |
|---|---|---|
| M-1: W-7 commands had no guard. In the wrong window, `db upgrade` or `serve` would have migrated the live `techi_dashboard.db`. A stale pre-3.2a `dashboard\dist` would have been reused | W-7 now runs only in window B. Every `maq-api` command is preceded by `Assert-W7` (stops unless the isolated DB, KEK and event-store paths are set, and no `*_URL_FILE` or paid switch is present). A read-only gate `db current` must print `revision: None (head 0004)` before anything writes. The dashboard is rebuilt **unconditionally**, with `npm` failures stopping the run. A decisive check in window A compares the live DB hash and read-only revision (0003) before and after, plus `git status` | Windows guide |
| M-2: R3-1/R3-2 overstated | R3-1 (Medium) is now described as a **lockout bypass**: the "password oracle" part adds nothing, because password validity is observable through `/auth/login` by design. R3-2 is downgraded to **Low**: it aligns the un-enrolled state with the password-first design, which is not a unique oracle. CLAUDE.md wording aligned | this report §13.2, CLAUDE.md |
| L-1: `uv run` without `--frozen` | every `uv run` in the Windows instructions (W-3 … W-8, the summary table, and P4/P7 for re-runs) uses `--frozen`. The recorded 2026-11-14 runs are noted as equivalent | Windows guide |
| L-2: cleanup could not delete the read-only KEK | `Remove-Item -Recurse -Force C:\techi-w7`, then `Test-Path` = False, after stopping the server | Windows guide |
| L-5: ADR drift (11 items) | applied in ADR-0015 (§2, §3, §4, §5, §6, §10, §11, §13, §14, §15, §16, §17), marked *(R3)*; status **Proposed** | ADR-0015 |
| Windows notes from the review | W-5 exit 2 may also mean a non-ASCII interpreter path (the `.cmd` double is ASCII); the W-7 cookie fallback to `http://localhost:8765`; a non-default `CODEX_HOME` gives a false "not signed in" | Windows guide |

**Not changed (code, outside this pass; recorded for a later code change):**
- L-3, in `scripts/phase32a_w_checks.py`:
  - it writes the `.cmd` double with `\r\n` in text mode, which gives `\r\r\n` on Windows
    (harmless to cmd);
  - it uses ASCII encoding for that file.
- L-4: the R3-3 test exercises `_claim_step` directly, not its use in `second_factor`.
- A code comment in `auth.py` still calls R3-2 a "password oracle".

STOP — Awaiting operator review. No commit, push, deployment or real-data migration authorized.

---

## 14. Closing the 3.2a gaps before GO (2026-11-15, D-51, D-52)

Local work only: no commit, push, Linode resource, real-data access, paid inference or broker
write. `BROKER_WRITES_LOCKED: Final = True` is unchanged.

### 14.1 Changes

| Item | Change | Tests |
|---|---|---|
| F-W7-1 (Low) | `serve --port` sets `MAQ_API_PORT` for the app; out-of-range port refused | `test_web_security.py::TestBindPolicy::test_port_*` (fail on `54feac1`) |
| A-1 | migration **0004a**: append-only triggers (PG: UPDATE/DELETE/TRUNCATE; SQLite: UPDATE/DELETE); `maq-api audit head`, `audit verify-config --anchor`; backup writes `.anchor`; `restore.sh` + compose `restore` service (new database only) | `test_audit_anchor.py` (10), `test_migrations_roundtrip.py::test_audit_table_is_append_only_in_the_database` (SQLite + PG), `test_auth.py::test_raw_sql_cannot_change_or_delete_audit_rows` |
| A-2 | Grype: Caddy gated (`--fail-on critical`); PostgreSQL CI image as a report until B-OP-2 | `test_ci_security.py::test_proxy_image_is_scanned` |
| A-3 | `--behind-proxy` refuses `/0` and non-private admin networks | `test_web_security.py::…admin_networks` (11 cases) |
| A-4 | failure-storm delay slept after the commit (`AuthError.delay`) | `test_auth.py::test_failure_storm_delay_runs_after_the_commit` |
| §13.6 cond. 4 | `tools/ci/compose-rehearsal.sh` + Security job `compose-linux` (real `compose.yaml`, native Linux) | `test_ci_security.py::test_real_compose_rehearsal_*` |

### 14.2 Results (macOS arm64)

| Check | Result |
|---|---|
| pytest (SQLite) | **1183 passed**, 13 skipped |
| `packages/maq-api` on PostgreSQL 18.6 (throw-away) | **431 passed, 0 skipped** |
| ruff, ruff format, mypy strict (102 files), `check_ci_policy.py` | clean / 0 violations |
| Real `compose.yaml` on Docker Desktop (PG 18.6, synthetic) | migrate → `0004a`; live triggers refuse UPDATE/DELETE/TRUNCATE; backup with anchor; restore into `techi_restore` (20 tables, `0004a`); restore into an existing target and into `techi` refused; live = restored (triggers 2, operators 1, events 3, equal chain digest); `verify-config --anchor` PASS; owner-level truncation detected only with the anchor |
| Same flow via `compose-rehearsal.sh` (sudo lines removed for macOS) | `COMPOSE REHEARSAL: PASS` |
| Native Linux (UID 10001/999 ownership) | **Pending**: first `compose-linux` run after a commit |

### 14.3 GO checklist

Two separate gates: **GO for the controlled rehearsal (T-MIG-05)**, and then **GO for 3.2b
(Linode)**.

| # | Condition | Gate | State | Owner |
|---|---|---|---|---|
| 1 | R3 committed, CI + Security green | rehearsal | ✅ `54feac1` (D-51) | — |
| 2 | Windows W-2 … W-7 | rehearsal | ✅ W-7 Verified, W-3 … W-6 Reported (D-51) | — |
| 3 | §14 changes committed; CI + Security green, **including `compose-linux`** | rehearsal | ⏳ ready locally | operator: review, commit, push |
| 4 | B-OP-2: PG 18.7 digest verified + pinned; bookworm/trixie choice (A-2 report); CI service switched from 18.6 | rehearsal | ⏳ eligible 2026-11-19 (bookworm) / 2026-11-22 (trixie) | operator + agent |
| 5 | B-REH-1: T-MIG-05 on a private copy of the P4 backup (authorization) | 3.2b | ⏳ procedure ready ([migration-rehearsal.md](../operations/migration-rehearsal.md)) | operator |
| 6 | B-REV-1: independent **human** review of B1–B6 (+ 0004a, restore) | 3.2b | ⏳ | operator / reviewer |
| 7 | B-ADR-1: ADR-0015 accepted (incl. 0004a, A-3) | 3.2b | ⏳ Proposed | operator |
| 8 | A-1 … A-4 | 3.2b | ✅ locally (D-52); counts after item 3 | — |
| 9 | 3.2b authorization: VM, Cloud Firewall, Object Storage, DNS (≈ $35/month), operator IPs, `age` keypair, OD-10 (registry), OD-12 (email provider) | 3.2b | ⏳ | operator |

**Verdict: still NO-GO**, but no engineering item remains open except item 3, which waits for
the commit. Everything else is an operator decision or depends on a date.
