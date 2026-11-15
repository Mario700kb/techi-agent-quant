# Cloud Test Matrix (Phase 3.1B)

- Status: **Accepted with ADR-0014 (2026-11-14); not implemented.** Updated at the Phase 3.1B
  closure for OD-2/4/5/6/7. These tests are added to [TEST_MATRIX](TEST_MATRIX.md),
  whose IDs (T-AUTH-01..14, T-CRED-*, T-CLI-*, T-SAFE-*, T-BIN-*, …) stay valid. New IDs use
  new prefixes or continue existing numbering. Subphase numbers refer to the **revised**
  roadmap (PHASE_3_REVISED_ROADMAP).
- Kinds: **U** unit · **I** integration (local Docker / CI) · **D** against the deployed VM ·
  **M** manual with recorded evidence.
- Not run in this phase. The Phase 3.1B validation actually executed is in §10.

---

## 1. Containers and images

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-IMG-01 | I | api image builds from a clean checkout with `uv sync --locked` and `npm ci`; the build fails if `uv.lock`/`package-lock.json` drift | 3.2a |
| T-IMG-02 | I | the api container runs as UID 10001 with a read-only rootfs; writes are possible only in `/tmp` and `/var/lib/techi/state` | 3.2a |
| T-IMG-03 | I | no file in the image matches `*.db`, `.env*`, `*credentials*`, `auth.json`, `.git/`; no `node_modules` in the runtime stage | 3.2a |
| T-IMG-04 | I | the full pytest suite (or the api + CLI-runner subset) passes **inside** the image | 3.2a |
| T-IMG-05 | I | image scan: no critical vulnerability without a recorded waiver; SBOM produced | 3.2a |
| T-IMG-06 | I | `/api/v1/runtime` reports the image's `MAQ_BUILD_COMMIT` with no `.git` present | 3.2a |
| T-IMG-07 | I | reproducibility: two builds of the same commit yield identical layer digests (or the documented, explained differences) | 3.2a |
| T-CMP-01 | I | `docker compose config -q` passes; only `proxy` has `ports:`; no service mounts `/var/run/docker.sock`; every service has `no-new-privileges`, and `cap_drop: [ALL]` where specified | 3.2a |
| T-CMP-02 | I | `postgres` is only on the internal `backend` network; from `postgres`, an outbound connection fails | 3.2a |
| T-CMP-03 | I | killing `api` restarts it (`unless-stopped`); `/livez` healthy within 60 s; in-flight analysis becomes `interrupted` (never resumed) | 3.2a |
| T-CMP-04 | I | `migrate` runs and exits 0; `api` with `MAQ_API_AUTO_MIGRATE=0` refuses to start on a schema older than its head (clear error, no auto-upgrade) | 3.2a |

## 2. Web security and proxy

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-AUTH-15 | U | `serve --workers 2` is refused while state is in-process | 3.2a |
| T-AUTH-16 | U/I | `serve --behind-proxy` refuses to start without an admin, allowed hosts and trusted proxies; a non-loopback bind without `--behind-proxy` is refused | 3.2a |
| T-AUTH-17 | U | TOTP: RFC 6238 test vectors; ±1 step window; replay of the same code within its window refused; recovery code works once | 3.2a |
| T-AUTH-18 | U | login → TOTP step → full session; a pre-auth token cannot call any protected route | 3.2a |
| T-AUTH-19 | U | session cookie is `__Host-techi_session`, `Secure; HttpOnly; SameSite=Strict; Path=/`, no `Domain` | 3.2a |
| T-AUTH-20 | U | brute force: per-user lockout, per-IP limit using the proxy-supplied client IP, generic error message, similar timing for unknown users | 3.2a |
| T-WEB-01 | U | Host not in the allowlist → 400 (api); the edge proxy answers no other site (NPM *Default Site* 444/404, never forwards; D-53) | 3.2a / 3.2b |
| T-WEB-02 | U | non-GET with a missing/foreign `Origin` (and no matching `Referer`) → 403, login included | 3.2a |
| T-WEB-03 | U | every `/api/v1` response has `Cache-Control: no-store` and the §2.5 header set; the SPA HTML has the CSP | 3.2a |
| T-WEB-04 | U | `/api/v1/docs` and `/openapi.json` are 404 unless `MAQ_API_ENABLE_DOCS=1` | 3.2a |
| T-WEB-05 | D | TLS: only TLS 1.2/1.3; HSTS present; HTTP → HTTPS redirect; certificate for the domain only; checked against NPM's settings (D-53) | 3.2b |
| T-WEB-06 | U | the 500 handler returns no exception class name in production mode | 3.2a |
| T-WEB-07 | U | the dashboard has no `dangerouslySetInnerHTML`; an AI rationale containing `<script>` renders as text (vitest) | 3.2a |
| T-PROXY-01 | I | the api derives the client IP and scheme from `X-Forwarded-*` **only** when the peer is the proxy address; a direct peer's headers are ignored | 3.2a |
| T-PROXY-02 | I | a client sending `X-Forwarded-For: 1.2.3.4` through the edge proxy: the api sees the real client IP. NPM appends (D-53), so the api's right-to-left parsing must ignore the spoofed value; repeat with several spoofed entries and with the NPM address itself as the spoofed value | 3.2a (Caddy, local) / **3.2b (NPM)** |
| T-PROXY-03 | I | request bodies > 1 MB rejected by the proxy; slow-header requests time out | 3.2a (Caddy, local) / **3.2b (NPM Advanced config, D-53)** |
| T-LIVE-01 | U | `/livez` returns exactly `{"status":"ok"}`; `/health` without a session → 401 | 3.2a |

## 3. Secrets and credential store (cloud)

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-SEC-C01 | I/D | `docker inspect` of every container: no secret value in `Config.Env`; `/proc/1/environ` of `api` contains no secret | 3.2a / 3.2b |
| T-SEC-C02 | I/D | **Pre-implementation gate (OD-5):** the CLOUD_SECURITY §4.6 procedure. The secret is mounted only into the listed services; host file ownership/mode (10001:10001 0400) are preserved; another UID cannot read it; `uid/gid/mode` behaviour outside Swarm recorded with Docker/Compose versions. It must pass **before** the credential store relies on file secrets | 3.2a (local), 3.2b (VM) |
| T-SEC-C03 | U | every `*_FILE` setting: missing file → fail closed with a clear error, no fallback to env | 3.2a |
| T-KEK-01 | U | file KEK provider: wrong size / unreadable / missing → store `unavailable`, credential routes 503, public market data unaffected | 3.2a |
| T-KEK-02 | U | `secrets init` refuses when a KEK exists; never runs at start-up or from a web route | 3.2a |
| T-KEK-03 | U | rotation v1 → v2 re-encrypts every row in one transaction; a failure midway rolls back; old KEK still decrypts until retired | 3.2a |
| T-KEK-04 | U | export/import recovery round-trip; wrong passphrase refused; audit events written | 3.2a |
| T-KEK-05 | U | the KEK never appears in DB rows, dumps, logs or responses (scan of a full test run's artifacts) | 3.2a |
| T-KEK-06 | I | restore drill D5: delete the KEK on a scratch stack → `import-recovery` → all credentials decrypt | 3.3 |
| T-KEK-07 | D | host reboot: `techi.service` brings the stack up; the api reads the KEK without operator action; credentials decrypt; KEK removed before reboot → store `unavailable` + CRITICAL email, public data unaffected | 3.2b |
| T-KEK-08 | U | the KEK is not present in the api image, Git, env, logs or the off-site dump; it **is** expected in VM snapshots (documented, OD-6) | 3.2a / 3.2b |

## 4. Network and MT5 link

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-NET-01 | D | external port scan from outside: open only 443, 80, 22 (operator IPs only); no tunnel port (ZeroTier, D-54); Postgres/8000/8765 closed | 3.2b |
| T-NET-02 | D | Cloud Firewall rules exported and matching the design | 3.2b |
| T-NET-03 | D | api container reaches `<zt-gateway-ip>:8765` over the host's `zt*` interface (D-54); the gateway answers `/health` | 3.3 |
| T-NET-04 | D | `proxy` (NPM) and `postgres` cannot reach the ZeroTier range; only the api's fixed address can (DOCKER-USER rule, D-53/D-54) | 3.3 |
| T-NET-05 | D | ZeroTier trust controls (D-54): network private, every member authorized and on a static IP from the runbook list; a member that is not listed is refused by the VM's `zt*` filter; the api refuses a gateway whose TLS certificate does not match the pinned one | 3.3 |
| T-NET-05 | U | `check_gateway_url` classifies the configured tunnel CIDR as an encrypted transport (no "unencrypted" warning); public addresses still refused | 3.3 |
| T-MT5C-01 | M | Windows: gateway binds only to its ZeroTier IP; the Windows firewall admits 8765 only from the VM's ZeroTier IP (D-54); nothing listens on the public interface | 3.3 |
| T-MT5C-02 | D | tunnel down (stop ZeroTier on Windows) → MT5 engine `unreachable` within 30 s; MT5 analysis refused `no_data`; Binance and paper unaffected; recovery within 60 s of the tunnel returning | 3.3 / 3.7 |
| T-MT5C-03 | D | gateway token rotation: new token on both sides; the old token gets 401 | 3.3 |
| T-MT5C-04 | M | 7-day availability measurement of the Windows host during market hours (target ≥ 99 %) | 3.7 |
| T-MT5C-05 | M | Wine PoC acceptance criteria 1–9 (MT5_CLOUD_OPTIONS §3.1) | 3.7 |

### 4.1 Administrative access and recovery (OD-4)

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-ADM-01 | U | after the dark launch, `manage_credentials`, `manage_operators`, TOTP/recovery management and audit export from a non-allowlisted IP → `403 admin_network_required` (audited); from an allowlisted IP or an operator ZeroTier member → allowed (still needs TOTP re-auth) | 3.2a |
| T-ADM-02 | D | browser traffic from an operator ZeroTier member (travel path, D-54) reaches the edge proxy (NPM, D-53) with the member source address; public traffic arrives with the client address, for IPv4 and IPv6 (`userland-proxy: false`) | 3.2b |
| T-ADM-03 | U | allowlist file: an expired entry is ignored; malformed lines are refused with an error, never treated as "allow all"; each reload is audited | 3.2a |
| T-ADM-04 | U/I | recovery: recovery-code login works once; `admin reset-mfa` revokes sessions and forces enrolment before any other action; no config/env switch can disable TOTP (source scan + test) | 3.2a |
| T-ADM-05 | M | rehearsal on staging: lockout by IP → recovery via Cloud Manager firewall edit; Linode console availability with SSH firewalled; Linode 2FA scratch code stored offline | 3.2b |

## 5. Database and migration

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-DB-C01 | I | CI PostgreSQL job: upgrade → downgrade → upgrade for every revision; `alembic check` clean | 3.2a |
| T-DB-C02 | I | the full api test suite runs against PostgreSQL | 3.2a |
| T-MIG-01 | U/I | `db copy` refuses differing revisions and a non-empty target | 3.2a |
| T-MIG-02 | I | `db copy` on a synthetic SQLite DB covering every table and type edge case (JSON, naive timestamps, NULLs, unicode, large text): counts and per-table hashes equal; sequences reset | 3.2a |
| T-MIG-03 | I | invalid JSON or a naive timestamp in the source → the copy aborts with a row reference; the target is left empty | 3.2a |
| T-MIG-04 | I | post-copy API diff: runs list, run detail, provider statistics identical on SQLite and PostgreSQL | 3.2a |
| T-MIG-05 | M | rehearsal on a copy of the real Windows DB: §5.2 report attached; rehearsal data destroyed | 3.2a |
| T-MIG-06 | U | engine backfill command is idempotent (second run changes 0 rows); `--dry-run` writes nothing | 3.3 |
| T-MIG-07 | M | cutover report: counts, hashes, census, backfill summary, `import_batches` row, operator sign-off | 3.3 |

## 6. Backup and operations

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-BAK-01 | I | backup job produces an age-encrypted dump + manifest; plaintext never written outside tmpfs | 3.2a |
| T-BAK-02 | I | the backup container cannot read the KEK or the api's secrets (not mounted) | 3.2a |
| T-BAK-03 | D | drill D1: restore the latest object into a scratch DB; counts match; audit chain valid | 3.2b |
| T-BAK-04 | I | retention pruning keeps 7 × 6-hourly, 35 daily and 12 monthly backups on a simulated calendar | 3.2a |
| T-BAK-05 | D | a missed backup produces an alert within 13 h (heartbeat) | 3.2b |
| T-BAK-06 | D | drill D6: restore the latest Linode backup to a **new temporary** Linode; Postgres from the pre-snapshot dump; counts, `secrets status`; temporary Linode deleted; timing recorded | 3.2b |
| T-BAK-07 | D | the pre-snapshot dump timer runs before the backup window, keeps one file (root 0600), and a failure raises `backup.failed` | 3.2b |
| T-OPS-01 | D | measured steady and peak memory/CPU/disk per container over 72 h replaces the estimates in LINODE_DEPLOYMENT_DESIGN §3 | 3.2b, again at 3.5 |
| T-OPS-02 | D | drill D3: deploy N → rollback N-1 by digest | 3.2b |
| T-OPS-03 | M | drill D2: full rebuild within the RTO | 3.8 |
| T-OPS-04 | D | disk > 70 % and an unhealthy container each raise an alert | 3.2b |

## 7. Binance from the cloud

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-BINR-01 | D | **Blocking gate (OD-2):** Frankfurt reachability (LINODE_DEPLOYMENT_DESIGN §2): REST 200 on the data-api and api hosts; WS delivers kline messages; result recorded with the date. **Fail → Binance activation blocked, 3.4 does not start, region review** | 3.2b |
| T-BINR-04 | U | while T-BINR-01 is not recorded as passed, enabling a Binance connection is refused (`region_gate_not_passed`) | 3.3 |
| T-BINR-02 | D | 72 h WS run: reconnects at the 24 h rollover; REST gap backfill leaves no gap; freshness `fresh` while connected | 3.4 |
| T-BINR-03 | D | api restart during the run: gap ≤ 1 candle recovered by backfill; no duplicate or invented candle | 3.4 |
| (existing) T-BIN-01..14 | U/I | as in TEST_MATRIX, against `tests/fakes/binance_server.py` | 3.4 |

## 8. Email alerts (OD-7)

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-ALERT-01 | D | `techi-alert test` delivers; SPF/DKIM/DMARC pass; not classified as spam | 3.2b |
| T-ALERT-02 | D | `api.down` (stop api) and `db.down` (stop postgres): one email, a 6 h reminder (time-shifted test), a "resolved" email | 3.2b |
| T-ALERT-03 | D | `backup.failed` (wrong bucket) and `backup.missing` (heartbeat) | 3.2b |
| T-ALERT-04 | D | `disk.warn`/`disk.crit` through a lowered threshold (no disk filling) | 3.2b |
| T-ALERT-05 | I/D | api outbox → agent: synthetic `security.test`, `mt5.unreachable` (ZeroTier stopped), `binance.stale` (egress blocked); no secret or token in any email body (scan) | 3.2b / 3.3 / 3.4 |
| T-ALERT-06 | U | de-duplication, the 20/hour cap with an hourly digest, flap suppression | 3.2a |
| T-ALERT-07 | D | provider key broken → spool + `alert.delivery_failed` → delivery after the fix; the daily heartbeat email arrives | 3.2b |
| T-ALERT-08 | D | alert agent stopped / VM unreachable → the external uptime monitor and the backup heartbeat still email | 3.2b |
| T-ALERT-09 | U/I | the mail key is readable only by the `techi-alert` user; not mounted into any container; not in env | 3.2b |

## 9. AI API runtime

| ID | Kind | Test | Phase |
|---|---|---|---|
| T-AIAPI-01 | U | adapters construct SDK clients with `max_retries=0` and an explicit timeout; a timeout ends the call with status `timeout` and **no second request** (counted by a fake server) | 3.6 |
| T-AIAPI-02 | U | no `ANTHROPIC_API_KEY`/`OPENAI_API_KEY` in the process env; the key comes only from the credential store | 3.6 |
| T-AIAPI-03 | U | `stop_reason == "refusal"` → status `refused`; no fallback call | 3.6 |
| T-AIAPI-04 | U | usage tokens and exact cost recorded from the response `usage`; price table version stored | 3.6 |
| T-AIAPI-05 | U | budget exceeded → the call is refused before any request; the UI shows `budget_exceeded` | 3.6 |
| T-AIAPI-06 | U | base URL is not configurable from the UI; adapters refuse hosts outside the allowlist | 3.6 |
| T-AIAPI-07 | M | **only with explicit approval:** one controlled real run per provider on one MT5 and one Binance instrument (replaces A-3.5-4) | 3.6 |
| T-CLI-08 | U/I | POSIX process-group kill: a grandchild of a fake CLI is gone within timeout + 6 s, inside the api image too | 3.2a |
| T-CLI-09 | I | Windows Job Object kill of a grandchild (CI `windows-latest`) | 3.2a |

## 10. Phase 3.1B validation actually executed (2026-11-14)

| Check | Command | Result |
|---|---|---|
| Git state | `git branch --show-current`, `git log -1`, `git status --porcelain` | `techi/development`, `edc9d9c`, clean before this review |
| Python tests | `uv run pytest -q` | **862 passed, 2 skipped** (MT5 live; PostgreSQL without URL) in 38 s |
| Lint | `uv run ruff check .` | All checks passed |
| Format | `uv run ruff format --check .` | 224 files already formatted |
| Types | `uv run mypy` | no issues in 76 source files |
| Config | `uv run maq config validate` | config is valid |
| Dashboard types | `npm run typecheck` | clean |
| Dashboard tests | `npm test` | 4 files, **79 passed** |
| Local SQLite census (read-only, `immutable=1`) | python sqlite3 | revision 0001, 0 analysis runs, 5 agents, 2 broker_status, 4 system_events |
| Not run (by design) | paid inference, Binance private calls, MT5 operations, migrations, deployments, credential or auth changes | — |

### 10.1 Phase 3.1B closure re-run (2026-11-14)

| Check | Command | Result |
|---|---|---|
| Python tests | `uv run pytest -q -p no:cacheprovider` | **862 passed, 2 skipped** |
| Lint / format | `uv run ruff check .` · `uv run ruff format --check .` | all checks passed · 224 files formatted |
| Types | `uv run mypy` | no issues in 76 source files |
| Config | `uv run maq config validate` | valid |
| Dashboard | `npx tsc --noEmit` (exit 0) · `npm test` | clean · 4 files, **79 passed** |
| Docs | relative links + `#anchors`, decision IDs (D-01…D-44), test IDs, OD IDs | no broken link, no undefined ID |
| ADR consistency | ADR-0013 file + index | *Proposed* in both |
| | ADR-0014 file + index | *Accepted* in both |
| Git | `git status --porcelain` | documentation only (`docs/`); no source, dependency or lockfile change; branch `techi/development` at `edc9d9c`; nothing committed |
| Sensitive data | grep over the diff and new files (emails, API-key and token shapes, private keys, password assignments) | no match |
| `main` protection (P6), 2026-11-14 | `gh api …/branches/main/protection` · `…/branches/main` · `…/rulesets` | 404 "Branch not protected" · `protected: false` · `[]` (FAIL) |
| `main` protection (P6), 2026-11-15 | `gh api …/rulesets/27285875` · `…/rules/branches/main` · `…/rules/branches/techi%2Fdevelopment` · `…/branches` | active; `refs/heads/main` only; deletion + non_fast_forward + pull_request + 5 required checks; bypass `[]` · 4 rules on main · `[]` on techi/development · main protected (**PASS**; real-operation enforcement not yet exercised) |
| P4 scripts (runbook) | backup + census extracted from `docs/operations/phase-3-2a-windows-prerequisites.md`, run on copies (revision-0001 copy; synthetic WAL-mode DB) | integrity `ok`, 0 FK violations, source hash unchanged, WAL rows included, single-file copy |

### 10.3 Phase 3.1B final closure (2026-11-15)

| Check | Result |
|---|---|
| P4 evidence (operator-reported) | backup SHA-256 `de913c8c…960f`; source `8d150dfb…aaf` unchanged; integrity `ok`; 0 FK; revision 0003; census recorded (closure report §3). Rehearsal T-MIG-05 still to do |
| P7 evidence (operator-reported) | check 7: A 19.2 s / 0 leftover, B 3.2 s / 0 leftover; check 6: Codex via `codex.CMD`, Claude via `claude.EXE`, both exit 0 (closure report §4). T-CLI-08/09 still to do |
| Code checks | pytest 862 passed / 2 skipped; ruff + format clean; mypy clean (76 files); config valid; `tsc` exit 0; vitest 79 passed |
| Documentation | links/anchors and decision/test/open-decision IDs checked over `docs/phase-3`, `docs/adr`, `docs/operations`: no broken references (closure run) |
| Sensitive data | no email, key/token shape or private key in the diff or new files (closure run) |
